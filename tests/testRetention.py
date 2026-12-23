# SPDX-License-Identifier: Apache-2.0
"""Retention: what each storage area holds, the three forms of a rule, closing and holding a trial."""

import copy
import csv
import datetime
import hashlib
import json
import threading
from pathlib import Path

import pytest
from markupsafe import escape
from sqlalchemy import event, func, select, update
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from openfurrow import EditRefused, Observation, TrialPackage, Workspace, defaultConfig
from openfurrow.cli.main import main
from openfurrow.i18n import translatorFor
from openfurrow.identity import Actor, ActorKind, IdentityError, Permission, RoleAssignment, RoleDefinition
from openfurrow.identity.providers import Provider
from openfurrow.retention import (
  Period,
  PeriodUnit,
  PruneLine,
  RetentionError,
  RetentionPolicy,
  RetentionRule,
  StorageArea,
  defaultRuleOf,
  retentionTaskName,
)
from openfurrow.service import createApp
from openfurrow.settings import SettingError
from openfurrow.store import NotFoundError, StoreError
from openfurrow.store.database import AuthTokenRow, Base, PendingSignInRow, TrialRow, createDatabase
from openfurrow.store.providers import claimOnce
from openfurrow.store.repository import documentRows
from openfurrow.tasks.model import RunState, TaskError
from openfurrow.tasks.scheduler import Scheduler
from openfurrow.workspace import NotPermitted

from storeHelpers import standardPath, standardStudy

password = "correct horse battery"
origin = {"Origin": "http://localhost"}
start = datetime.datetime(2026, 1, 10, 12, 0, tzinfo=datetime.UTC)
otherPath = "station/trials/other"
days = datetime.timedelta


class Clock:
  def __init__(self, moment):
    self.moment = moment

  def __call__(self):
    return self.moment


@pytest.fixture
def clock():
  return Clock(start)


def populated(location, validPackageDict, clock):
  operator = Workspace.create(location, clock=clock)
  standardStudy(operator)
  operator.addPlace("station/trials", "other", "Other study")
  for code, place in (("TRIAL-A", standardPath), ("TRIAL-B", otherPath)):
    package = copy.deepcopy(validPackageDict)
    package["trial"]["trialCode"] = code
    operator.addPackage(TrialPackage.model_validate(package), place)
  return operator


@pytest.fixture
def location(newStore):
  return newStore("retention")


@pytest.fixture
def store(location, validPackageDict, clock):
  return populated(location, validPackageDict, clock)


def fileOf(workspace, trialCode, assessment="YIELD"):
  value = "low" if assessment == "SEV" else "5000.5"
  plots = sorted(plot.plotNumber for plot in workspace.layoutFor(trialCode).plots)
  return ("plotNumber,assessmentCode,value\n" + "".join(f"{plot},{assessment},{value}\n" for plot in plots)).encode()


def imported(workspace, trialCode, assessment="YIELD"):
  data = fileOf(workspace, trialCode, assessment)
  workspace.importObservationFile(trialCode, f"{assessment.lower()}.csv", data, defaultConfig().importProfile)
  return data


def sha256(content):
  return hashlib.sha256(content).hexdigest()


def withStandIn(operator, standIn, monkeypatch):
  monkeypatch.setenv("OPENFURROW_TEST_SECRET", "stand-in secret")
  operator.addProvider(Provider.of("standin", "openIDConnect", {
    "issuer": standIn.issuer("lab"), "clientID": "openfurrow", "clientSecretVariable": "OPENFURROW_TEST_SECRET",
    "returnURL": "https://openfurrow.example.org/signin/with/standin/return",
    "certificateAuthority": str(standIn.certificateAuthority)}))


def exportedBytes(workspace, trialCode, folder):
  path = Path(folder) / f"{trialCode}.json"
  workspace.exportDocument(trialCode, str(path))
  return len(json.dumps(json.loads(path.read_text(encoding="utf-8")), sort_keys=True, separators=(",", ":")).encode("utf-8"))


def eventBytes(event):
  texts = (event.actorKind, event.actorName or "", event.surface, event.action, event.scope,
           json.dumps(event.detail, sort_keys=True, default=str))
  return sum(len(text.encode("utf-8")) for text in texts)


def areas(workspace):
  return {area.area: (area.count, area.sizeBytes) for area in workspace.retentionStatus().areas}


def rules(workspace, scope):
  return {setting.key: (setting.value, setting.source) for setting in workspace.effectiveSettings(scope)
          if setting.key.startswith("retention.")}


def eventsAt(workspace, scope):
  return [event for event in workspace.auditEvents(limit=10000) if event.scope == scope]


def fileLine(trialCode, data, fileID, importedAt, rule, source, name="yield.csv", **detail):
  return PruneLine(area=StorageArea.receivedFiles, scope=f"trial:{trialCode}", count=1, sizeBytes=len(data), rule=rule,
                   source=source, detail=detail | {"files": [{
                     "fileID": fileID, "kind": "observations", "fileName": name, "sha256": sha256(data),
                     "sizeBytes": len(data), "importedAt": importedAt}]})


@pytest.mark.parametrize("text, policy, period", [
  ("keep", RetentionPolicy.keep, None),
  ("keepFor:P90D", RetentionPolicy.keepFor, Period(90, PeriodUnit.days)),
  ("keepFor:P18M", RetentionPolicy.keepFor, Period(18, PeriodUnit.months)),
  ("keepUntilClosed:P5Y", RetentionPolicy.keepUntilClosed, Period(5, PeriodUnit.years)),
])
def testARuleIsReadAndWrittenTheSame(text, policy, period):
  rule = RetentionRule.read(text)
  assert (rule.policy, rule.period, rule.text) == (policy, period, text)


@pytest.mark.parametrize("text, why", [
  ("forever", "is not a retention rule: keep, keepFor:<period> or keepUntilClosed:<period>"),
  ("keep:P1D", "keep takes no period"),
  ("keepFor", "keepFor needs its period, such as keepFor:P5Y"),
  ("keepFor:90", "'90' is not a period"),
  ("keepFor:P0D", "'P0D' is not a period"),
  ("keepFor:P2W", "'P2W' is not a period"),
  ("keepUntilClosed:P101Y", "'P101Y' is longer than a hundred years"),
])
def testWhatIsNotARuleIsRefused(text, why):
  with pytest.raises(RetentionError, match=why):
    RetentionRule.read(text)


def testAPeriodCountsBackKeepingTheDayOfTheMonth():
  assert Period.read("P90D").before(datetime.date(2026, 3, 31)) == datetime.date(2025, 12, 31)
  assert Period.read("P1M").before(datetime.date(2026, 3, 31)) == datetime.date(2026, 2, 28)
  assert Period.read("P1Y").before(datetime.date(2028, 2, 29)) == datetime.date(2027, 2, 28)
  assert Period.read("P4Y").before(datetime.date(2028, 2, 29)) == datetime.date(2024, 2, 29)
  moment = datetime.datetime(2026, 1, 15, 8, 30, tzinfo=datetime.UTC)
  assert Period.read("P18M").before(moment) == datetime.datetime(2024, 7, 15, 8, 30, tzinfo=datetime.UTC)


def testRecordsAreKeptByDefaultAndExpiredSessionsAndFinishedRunsForAPeriod(store):
  assert rules(store, "server") == rules(store, "trial:TRIAL-A") == {
    "retention.trialRecords": ("keep", "default"), "retention.receivedFiles": ("keep", "default"),
    "retention.auditLog": ("keep", "default"), "retention.sessionsAndTokens": ("keepFor:P30D", "default"),
    "retention.taskRuns": ("keepFor:P90D", "default")}


@pytest.mark.parametrize("scope, area, text, why", [
  ("server", "trialRecords", "keepFor:P1Y", "trialRecords is not kept by keepFor; it takes keep, keepUntilClosed"),
  ("server", "taskRuns", "keepUntilClosed:P1Y", "taskRuns is not kept by keepUntilClosed; it takes keep, keepFor"),
  ("server", "sessionsAndTokens", "keepUntilClosed:P1Y", "sessionsAndTokens is not kept by keepUntilClosed"),
  ("server", "auditLog", "P1Y", "'P1Y' is not a retention rule"),
  ("trial:TRIAL-A", "taskRuns", "keepFor:P1Y", "'retention.taskRuns' is not set at the trial level"),
  ("place:station", "sessionsAndTokens", "keepFor:P1Y", "'retention.sessionsAndTokens' is not set at the place level"),
])
def testAnAreaTakesOnlyTheRulesAndScopesThatFitIt(store, scope, area, text, why):
  with pytest.raises(SettingError, match=why):
    store.setSetting(scope, f"retention.{area}", text)
  assert rules(store, "trial:TRIAL-A")[f"retention.{area}"] == (defaultRuleOf[StorageArea(area)], "default")


def testTheNearestRuleAppliesAndSaysWhereItWasSet(store):
  store.setSetting("server", "retention.receivedFiles", " keepFor:P1Y ")
  store.setSetting("place:station/trials", "retention.receivedFiles", "keepUntilClosed:P5Y")
  store.setSetting("trial:TRIAL-A", "retention.receivedFiles", "keep")
  assert rules(store, "server")["retention.receivedFiles"] == ("keepFor:P1Y", "server")
  assert rules(store, "trial:TRIAL-B")["retention.receivedFiles"] == ("keepUntilClosed:P5Y", "place:station/trials")
  assert rules(store, "trial:TRIAL-A")["retention.receivedFiles"] == ("keep", "trial:TRIAL-A")
  [files] = [area for area in store.retentionStatus().areas if area.area is StorageArea.receivedFiles]
  assert (files.rule, files.source) == ("keepFor:P1Y", "server")
  assert [(below.scope, below.rule) for below in files.setBelow] == [
    ("place:station/trials", "keepUntilClosed:P5Y"), ("trial:TRIAL-A", "keep")]


def testEachAreaIsCountedAndWeighedByItsContent(location, validPackageDict, standIn, monkeypatch, tmp_path, capsys):
  operator = populated(location, validPackageDict, Clock(datetime.datetime.now(datetime.UTC)))
  assert areas(operator)[StorageArea.receivedFiles] == areas(operator)[StorageArea.sessionsAndTokens] == (0, 0)
  assert areas(operator)[StorageArea.taskRuns] == (0, 0)

  files = [imported(operator, "TRIAL-A"), imported(operator, "TRIAL-B", "SEV")]
  account = operator.createAccount("jos\u00e9", "Jos\u00e9", None, password)
  operator.assignRole(RoleAssignment(roleCode="administrator", scope="server", userName="jos\u00e9"))
  acting = operator.actingAs(Actor(kind=ActorKind.account, accountID=account.accountID, userName=account.userName,
                                   surface="web"))
  acting.addPlace("station", "campo", "Campo")
  operator.signIn("jos\u00e9", password, "web")
  acting.issueAPIToken("cl\u00e9", None)
  withStandIn(operator, standIn, monkeypatch)
  operator.beginProviderSignIn("standin", "/")
  engine = createDatabase(location, create=False)
  with Session(engine) as session:
    [pendingState] = session.execute(select(PendingSignInRow.stateJSON)).scalars().all()
  moment = datetime.datetime.now(datetime.UTC).timestamp()
  assert claimOnce(engine, "sc\u00e8ne", "used", moment + 60, moment)
  operator.runTaskNow(retentionTaskName)

  events = operator.auditEvents(limit=10000)
  assert "jos\u00e9" in {event.actorName for event in events}
  assert areas(operator) == {
    StorageArea.trialRecords: (2, sum(exportedBytes(operator, code, tmp_path) for code in ("TRIAL-A", "TRIAL-B"))),
    StorageArea.receivedFiles: (2, len(files[0]) + len(files[1])),
    StorageArea.auditLog: (len(events), sum(eventBytes(event) for event in events)),
    StorageArea.sessionsAndTokens: (4, (64 + len("session")) + (64 + len("api") + len("cl\u00e9".encode("utf-8")))
                                    + (64 + len("standin") + len(pendingState.encode("utf-8")))
                                    + (len("sc\u00e8ne".encode("utf-8")) + len("used"))),
    StorageArea.taskRuns: (1, len(retentionTaskName) + len("operator")),
  }

  assert main(["retention", "status", location]) == 0
  shown = capsys.readouterr().out.splitlines()
  assert shown[1] == f"receivedFiles\t2\t{len(files[0]) + len(files[1])} bytes\tkeep\tdefault"
  assert [line.split("\t")[0] for line in shown] == [area.value for area in StorageArea] + ["(no holds)"]
  assert [line.split("\t")[1] for line in shown[:5]] == ["2", "2", str(len(operator.auditEvents(limit=10000))), "4", "1"]


def testByDefaultNoRecordEverLeavesOnlyExpiredSessionsAndWithKeepNotEvenThose(location, validPackageDict):
  now = datetime.datetime.now(datetime.UTC)
  clock = Clock(now)
  operator = populated(location, validPackageDict, clock)
  imported(operator, "TRIAL-A")
  operator.closeTrial("TRIAL-A", now.date())
  operator.createAccount("ana", "Ana", None, password)
  operator.signIn("ana", password, "web")
  clock.moment = now + days(36500)
  [line] = operator.previewPruning().lines
  assert (line.area, line.scope, line.count, line.rule, line.source) == (
    StorageArea.sessionsAndTokens, "server", 1, "keepFor:P30D", "default")
  operator.setSetting("server", "retention.sessionsAndTokens", "keep")
  assert operator.previewPruning().lines == []
  before = areas(operator)
  assert operator.prune().lines == []
  assert areas(operator) == before


def testAFileKeptForAPeriodLeavesOnceItIsOlder(store, clock):
  first = imported(store, "TRIAL-A")
  clock.moment = start + days(20)
  second = imported(store, "TRIAL-A", "SEV")
  store.setSetting("server", "retention.receivedFiles", "keepFor:P30D")
  hashes = {code: store.contentHashFor(code) for code in ("TRIAL-A", "TRIAL-B")}

  clock.moment = start + days(30) - datetime.timedelta(seconds=1)
  assert store.previewPruning().lines == []
  clock.moment = start + days(30)
  preview = store.previewPruning()
  assert preview.lines == [fileLine("TRIAL-A", first, 1, "2026-01-10T12:00:00Z", "keepFor:P30D", "server")]
  assert len(store.receivedFiles("TRIAL-A")) == 2

  outcome = store.prune()
  assert outcome == preview and outcome.at == clock.moment
  [kept] = store.receivedFiles("TRIAL-A")
  assert (kept.fileName, store.receivedFile("TRIAL-A", kept.fileID)[1]) == ("sev.csv", second)
  assert {code: store.contentHashFor(code) for code in hashes} == hashes
  assert store.previewPruning().lines == []
  [pruned] = [event for event in store.auditEvents() if event.action == "retention.prune"]
  assert (pruned.scope, pruned.actorKind, pruned.at) == ("trial:TRIAL-A", "operator", "2026-02-09T12:00:00Z")
  assert pruned.detail == {"area": "receivedFiles", "count": 1, "sizeBytes": len(first), "rule": "keepFor:P30D",
                           "source": "server", "files": preview.lines[0].detail["files"]}


def testAFileKeptUntilItsTrialIsClosedLeavesAPeriodAfterTheClosedDate(store, clock):
  ofA, ofB = imported(store, "TRIAL-A"), imported(store, "TRIAL-B")
  store.setSetting("trial:TRIAL-A", "retention.receivedFiles", "keepUntilClosed:P1Y")
  clock.moment = start + days(3650)
  assert store.previewPruning().lines == []

  clock.moment = datetime.datetime(2026, 7, 1, 8, 0, tzinfo=datetime.UTC)
  store.closeTrial("TRIAL-A", datetime.date(2026, 6, 30))
  clock.moment = datetime.datetime(2027, 6, 29, 13, 0, tzinfo=datetime.UTC)
  assert store.previewPruning().lines == []
  expected = [fileLine("TRIAL-A", ofA, 1, "2026-01-10T12:00:00Z", "keepUntilClosed:P1Y", "trial:TRIAL-A")]
  store.setSetting("server", "tasks.timeZone", "Pacific/Auckland")
  assert store.previewPruning().lines == expected
  store.setSetting("server", "tasks.timeZone", "UTC")
  assert store.previewPruning().lines == []
  clock.moment = datetime.datetime(2027, 6, 30, 0, 0, tzinfo=datetime.UTC)
  assert store.prune().lines == expected
  assert store.receivedFiles("TRIAL-A") == []
  assert [store.receivedFile("TRIAL-B", file.fileID)[1] for file in store.receivedFiles("TRIAL-B")] == [ofB]


def testATrialsRecordLeavesWholeAPeriodAfterItIsClosedAndItsFilesWithIt(store, clock, tmp_path):
  ofA, ofB = imported(store, "TRIAL-A"), imported(store, "TRIAL-B")
  store.setSetting(f"place:{standardPath}", "retention.trialRecords", "keepUntilClosed:P5Y")
  for code in ("TRIAL-A", "TRIAL-B"):
    store.closeTrial(code, datetime.date(2026, 1, 10))
  hashOfA, hashOfB = store.contentHashFor("TRIAL-A"), store.contentHashFor("TRIAL-B")
  size = exportedBytes(store, "TRIAL-A", tmp_path)

  clock.moment = datetime.datetime(2031, 1, 9, 23, 59, tzinfo=datetime.UTC)
  assert store.previewPruning().lines == []
  clock.moment = datetime.datetime(2031, 1, 10, 0, 0, tzinfo=datetime.UTC)
  preview = store.previewPruning()
  rule, source = "keepUntilClosed:P5Y", f"place:{standardPath}"
  assert preview.lines == [
    PruneLine(area=StorageArea.trialRecords, scope="trial:TRIAL-A", count=1, sizeBytes=size, rule=rule, source=source,
              detail={"title": "Fungicide efficacy on winter wheat", "contentHash": hashOfA, "closedOn": "2026-01-10",
                      "season": "2025 Spring", "place": standardPath}),
    fileLine("TRIAL-A", ofA, 1, "2026-01-10T12:00:00Z", rule, source, withTheTrialRecord=True),
  ]
  assert store.prune() == preview

  assert store.listTrials() == [("TRIAL-B", "Fungicide efficacy on winter wheat")]
  assert store.contentHashFor("TRIAL-B") == hashOfB
  assert [store.receivedFile("TRIAL-B", file.fileID)[1] for file in store.receivedFiles("TRIAL-B")] == [ofB]
  assert areas(store)[StorageArea.receivedFiles] == (1, len(ofB))
  assert [(event.action, event.detail.get("area")) for event in eventsAt(store, "trial:TRIAL-A")] == [
    ("retention.prune", "receivedFiles"), ("retention.prune", "trialRecords"), ("trial.close", None),
    ("values.import", None), ("trial.add", None)]
  assert eventsAt(store, "trial:TRIAL-A")[1].detail["contentHash"] == hashOfA


def testAReopenedTrialIsNotPruned(store, clock):
  store.setSetting("server", "retention.trialRecords", "keepUntilClosed:P1M")
  store.closeTrial("TRIAL-A", start.date())
  store.reopenTrial("TRIAL-A")
  clock.moment = start + days(400)
  assert store.previewPruning().lines == []


def testEventsKeptForAPeriodLeaveByAgeWhateverTheyRecord(store, clock):
  clock.moment = start + days(10)
  store.setSetting("server", "analysis.significanceLevel", 0.1)
  store.setSetting("server", "retention.auditLog", "keepFor:P30D")
  clock.moment = start + days(30)
  old = [event for event in store.auditEvents(limit=10000) if event.at == "2026-01-10T12:00:00Z"]
  scopes = ["place:station", "place:station/trials", f"place:{otherPath}", f"place:{standardPath}", "trial:TRIAL-A",
            "trial:TRIAL-B"]
  assert sorted(event.scope for event in old) == scopes

  preview = store.previewPruning()
  assert [(line.area, line.scope, line.count, line.rule, line.source) for line in preview.lines] == [
    (StorageArea.auditLog, scope, 1, "keepFor:P30D", "server") for scope in scopes]
  byScope = {event.scope: event for event in old}
  assert [(line.sizeBytes, line.detail) for line in preview.lines] == [
    (eventBytes(byScope[scope]), {"oldest": "2026-01-10T12:00:00Z", "newest": "2026-01-10T12:00:00Z",
                                  "firstEventID": byScope[scope].eventID, "lastEventID": byScope[scope].eventID})
    for scope in scopes]

  assert store.prune() == preview
  left = store.auditEvents(limit=10000)
  assert [(event.action, event.scope) for event in left] == [
    ("retention.prune", "server"), ("setting.set", "server"), ("setting.set", "server")]
  assert left[0].detail == {
    "area": "auditLog", "count": 6, "sizeBytes": sum(line.sizeBytes for line in preview.lines),
    "scopes": [{"scope": line.scope, "count": 1, "sizeBytes": line.sizeBytes, "rule": "keepFor:P30D",
                "source": "server"} | line.detail for line in preview.lines]}

  clock.moment = start + days(40)
  assert [(line.scope, line.count) for line in store.prune().lines] == [("server", 2)]
  assert [(event.action, event.at) for event in store.auditEvents(limit=10000)] == [
    ("retention.prune", "2026-02-19T12:00:00Z"), ("retention.prune", "2026-02-09T12:00:00Z")]


def testATrialsEventsLeaveWithItsClosingButTheRecordsOfRetentionStayTheirOwnPeriod(store, clock):
  trial = "trial:TRIAL-A"
  store.setSetting(trial, "retention.auditLog", "keepUntilClosed:P1Y")
  clock.moment = datetime.datetime(2026, 2, 1, 12, 0, tzinfo=datetime.UTC)
  imported(store, "TRIAL-A")
  store.setSetting(trial, "analysis.significanceLevel", 0.1)
  clock.moment = datetime.datetime(2026, 3, 1, 12, 0, tzinfo=datetime.UTC)
  store.closeTrial("TRIAL-A", datetime.date(2026, 2, 28))
  clock.moment = datetime.datetime(2026, 12, 1, 12, 0, tzinfo=datetime.UTC)
  store.holdTrial("TRIAL-A", "Audit by the sponsor")
  store.releaseHold("TRIAL-A", "Audit closed")
  everyEvent = [event.action for event in eventsAt(store, trial)]
  assert everyEvent == ["retention.release", "retention.hold", "trial.close", "setting.set", "values.import",
                        "setting.set", "trial.add"]
  ofB = eventsAt(store, "trial:TRIAL-B")

  clock.moment = datetime.datetime(2027, 2, 27, 23, 0, tzinfo=datetime.UTC)
  assert store.previewPruning().lines == []
  clock.moment = datetime.datetime(2027, 2, 28, 0, 0, tzinfo=datetime.UTC)
  [line] = store.prune().lines
  assert (line.area, line.scope, line.count, line.rule, line.source) == (
    StorageArea.auditLog, trial, 4, "keepUntilClosed:P1Y", trial)
  assert (line.detail["oldest"], line.detail["newest"]) == ("2026-01-10T12:00:00Z", "2026-02-01T12:00:00Z")
  assert [event.action for event in eventsAt(store, trial)] == ["retention.release", "retention.hold", "trial.close"]
  assert eventsAt(store, "trial:TRIAL-B") == ofB
  [recorded] = [event for event in store.auditEvents() if event.action == "retention.prune"]
  assert (recorded.scope, recorded.detail["count"], [entry["scope"] for entry in recorded.detail["scopes"]]) == (
    "server", 4, [trial])

  clock.moment = datetime.datetime(2027, 3, 1, 12, 0, tzinfo=datetime.UTC)
  assert [(line.scope, line.count) for line in store.prune().lines] == [(trial, 1)]
  assert [event.action for event in eventsAt(store, trial)] == ["retention.release", "retention.hold"]
  clock.moment = datetime.datetime(2027, 12, 1, 12, 0, tzinfo=datetime.UTC)
  assert [(line.scope, line.count) for line in store.prune().lines] == [(trial, 2)]
  assert eventsAt(store, trial) == []


def testEventsOutsideAnyTrialCountTheirPeriodFromThemselves(store, clock):
  store.setSetting("server", "retention.auditLog", "keepUntilClosed:P1Y")
  clock.moment = start + days(1)
  store.deleteTrial("TRIAL-B")
  clock.moment = datetime.datetime(2027, 1, 10, 12, 0, tzinfo=datetime.UTC)
  assert [(line.scope, line.count, line.source) for line in store.previewPruning().lines] == [
    ("place:station", 1, "server"), ("place:station/trials", 1, "server"), (f"place:{otherPath}", 1, "server"),
    (f"place:{standardPath}", 1, "server"), ("server", 1, "server"), ("trial:TRIAL-B", 1, "server")]
  store.prune()
  assert [event.action for event in eventsAt(store, "trial:TRIAL-B")] == ["trial.delete"]
  assert [event.action for event in eventsAt(store, "trial:TRIAL-A")] == ["trial.add"]


def testExpiredSessionsTokensSignInsAndClaimsLeaveAPeriodAfterTheyExpire(location, standIn, monkeypatch):
  now = datetime.datetime.now(datetime.UTC)
  clock = Clock(now)
  operator = Workspace.create(location, clock=clock)
  operator.createAccount("ana", "Ana", None, password)
  operator.assignRole(RoleAssignment(roleCode="administrator", scope="server", userName="ana"))
  _, session = operator.signIn("ana", password, "web")
  _, stale = operator.signIn("ana", password, "web")
  ana = operator.actingAs(operator.actorForSession(session, "web"))
  operator.setSetting("server", "identity.longestTokenDays", 3650)
  forever, week = ana.issueAPIToken("forever", 3650), ana.issueAPIToken("week", 7)
  withStandIn(operator, standIn, monkeypatch)
  operator.beginProviderSignIn("standin", "/")
  engine = createDatabase(location, create=False)
  with Session(engine) as database:
    [pendingState] = database.execute(select(PendingSignInRow.stateJSON)).scalars().all()
    database.execute(update(AuthTokenRow).where(AuthTokenRow.tokenHash == hashlib.sha256(stale.encode()).hexdigest())
                     .values(expiresAt=(now - datetime.timedelta(hours=2)).replace(tzinfo=None)))
    database.commit()
  assert claimOnce(engine, "scope", "used", (now + datetime.timedelta(hours=1)).timestamp(), now.timestamp())
  operator.setSetting("server", "retention.sessionsAndTokens", "keepFor:P30D")
  with pytest.raises(IdentityError, match="the token has expired"):
    operator.actorForSession(stale, "web")
  assert areas(operator)[StorageArea.sessionsAndTokens][0] == 6

  clock.moment = now + days(29)
  assert operator.previewPruning().lines == []
  clock.moment = now + days(30)
  [line] = operator.prune().lines
  assert (line.count, line.sizeBytes, line.detail) == (1, 64 + len("session"), {
    "expiredSessions": 1, "expiredTokens": 0, "pendingSignIns": 0, "messageClaims": 0})
  assert operator.actorForSession(session, "web").userName == "ana"
  clock.moment = now + days(30) + datetime.timedelta(hours=13)
  preview = operator.previewPruning()
  size = (64 + len("session")) + (64 + len("standin") + len(pendingState)) + len("scope") + len("used")
  assert preview.lines == [PruneLine(
    area=StorageArea.sessionsAndTokens, scope="server", count=3, sizeBytes=size, rule="keepFor:P30D", source="server",
    detail={"expiredSessions": 1, "expiredTokens": 0, "pendingSignIns": 1, "messageClaims": 1})]
  assert operator.prune() == preview
  assert areas(operator)[StorageArea.sessionsAndTokens] == (2, 2 * (64 + len("api")) + len("forever") + len("week"))

  clock.moment = now + days(38)
  [line] = operator.prune().lines
  assert (line.count, line.detail) == (1, {"expiredSessions": 0, "expiredTokens": 1, "pendingSignIns": 0,
                                         "messageClaims": 0})
  clock.moment = now + days(3650)
  assert operator.prune().lines == []
  assert operator.actorForAPIToken(forever, "api").userName == "ana"
  with pytest.raises(IdentityError, match="the token is not valid"):
    operator.actorForAPIToken(week, "api")


def testStartingASignInSweepsTheExpiredOnesWhateverTheRuleSays(location, standIn, monkeypatch):
  operator = Workspace.create(location)
  operator.setSetting("server", "retention.sessionsAndTokens", "keep")
  withStandIn(operator, standIn, monkeypatch)
  operator.beginProviderSignIn("standin", "/")
  operator.beginProviderSignIn("standin", "/")
  engine = createDatabase(location, create=False)
  with Session(engine) as database:
    long = datetime.datetime.now(datetime.UTC).replace(tzinfo=None) - datetime.timedelta(minutes=1)
    database.execute(update(PendingSignInRow).values(expiresAt=long))
    database.commit()
  assert areas(operator)[StorageArea.sessionsAndTokens][0] == 2 and operator.previewPruning().lines == []
  operator.beginProviderSignIn("standin", "/")
  with Session(engine) as database:
    assert database.execute(select(func.count()).select_from(PendingSignInRow)).scalar_one() == 1
  assert areas(operator)[StorageArea.sessionsAndTokens][0] == 1


def settledRun(location, operator, seconds=120):
  operator.runTaskNow(retentionTaskName)
  scheduler = Scheduler(location, pollSeconds=0.1, stopGraceSeconds=0, killGraceSeconds=1)
  try:
    deadline = datetime.datetime.now() + datetime.timedelta(seconds=seconds)
    while datetime.datetime.now() < deadline:
      scheduler.tick()
      run = operator.taskRuns(retentionTaskName)[0]
      if run.state not in (RunState.requested, RunState.running) and not scheduler.children:
        return run
      threading.Event().wait(0.1)
  finally:
    scheduler.windDown()
  raise AssertionError(f"the run did not finish: {operator.taskRuns(retentionTaskName)}")


def testTheStoresOwnTaskPrunesEveryDayAndItsSummarySaysWhatWent(location, validPackageDict):
  now = datetime.datetime.now(datetime.UTC)
  data = imported(populated(location, validPackageDict, Clock(now - days(40))), "TRIAL-A")
  operator = Workspace.open(location)
  task = operator.task(retentionTaskName)
  assert (task.name, task.kind, task.parameters, task.schedule, task.enabled, task.timeLimitSeconds, task.ownerFeature,
          task.ownerProvider) == ("retentionPrune", "retentionPrune", {}, "15 3 * * *", True, 1800, "retention", None)
  assert (task.nextRunAt.hour, task.nextRunAt.minute) == (3, 15) and task.nextRunAt - now <= days(1)

  kept = settledRun(location, operator)
  assert (kept.state, kept.summary) == (RunState.succeeded, "nothing pruned: no retention rule lets anything go")
  assert len(operator.receivedFiles("TRIAL-A")) == 1

  operator.setSetting("server", "retention.receivedFiles", "keepFor:P30D")
  pruned = settledRun(location, operator)
  assert (pruned.state, pruned.summary) == (RunState.succeeded, f"pruned 1 received file ({len(data)} bytes)")
  assert f"pruned 1 of receivedFiles at trial:TRIAL-A ({len(data)} bytes) under keepFor:P30D, set at server" in pruned.output
  assert operator.receivedFiles("TRIAL-A") == []
  [event] = [event for event in operator.auditEvents() if event.action == "retention.prune"]
  assert (event.actorKind, event.actorName, event.surface, event.scope) == (
    "scheduler", retentionTaskName, "scheduler", "trial:TRIAL-A")

  operator.runTaskNow(retentionTaskName)
  later = Workspace.open(location, clock=Clock(now + days(89)))
  assert later.previewPruning().lines == []
  later = Workspace.open(location, clock=Clock(datetime.datetime.now(datetime.UTC) + days(91)))
  finished = [run for run in operator.taskRuns(retentionTaskName) if run.finishedAt is not None]
  [line] = later.prune().lines
  assert (line.area, line.scope, line.count, line.rule, line.source, line.detail["byTask"]) == (
    StorageArea.taskRuns, "server", 2, "keepFor:P90D", "default", {retentionTaskName: 2})
  assert line.sizeBytes == sum(len(text.encode("utf-8")) for run in finished
                               for text in (run.taskName, run.requestedBy, run.summary, run.output))
  assert [run.state for run in operator.taskRuns(retentionTaskName)] == [RunState.requested]


def testWhatAPreviewListsIsExactlyWhatPruningRemoves(location, validPackageDict):
  now = datetime.datetime.now(datetime.UTC)
  clock = Clock(now)
  operator = populated(location, validPackageDict, clock)
  ofA, ofB = imported(operator, "TRIAL-A"), imported(operator, "TRIAL-B")
  operator.createAccount("ana", "Ana", None, password)
  operator.signIn("ana", password, "web")
  for area in ("receivedFiles", "auditLog", "sessionsAndTokens", "taskRuns"):
    operator.setSetting("server", f"retention.{area}", "keepFor:P30D")
  operator.setSetting(f"place:{standardPath}", "retention.trialRecords", "keepUntilClosed:P1M")
  operator.closeTrial("TRIAL-A", now.date())
  operator.holdTrial("TRIAL-B", "Under review")
  hashOfB, eventsOfB = operator.contentHashFor("TRIAL-B"), eventsAt(operator, "trial:TRIAL-B")

  clock.moment = now + days(40)
  before, preview = areas(operator), operator.previewPruning()
  assert areas(operator) == before
  totals = preview.totals()
  assert {area: count for area, (count, _) in totals.items()} == {
    StorageArea.trialRecords: 1, StorageArea.receivedFiles: 1, StorageArea.sessionsAndTokens: 1,
    StorageArea.auditLog: before[StorageArea.auditLog][0] - len(eventsOfB)}
  assert "trial:TRIAL-B" not in {line.scope for line in preview.lines}

  outcome = operator.prune()
  assert outcome == preview
  after = areas(operator)
  written = [event for event in operator.auditEvents(limit=10000) if event.action == "retention.prune"]
  assert [(event.scope, event.detail["area"]) for event in written] == [
    ("server", "auditLog"), ("server", "sessionsAndTokens"), ("trial:TRIAL-A", "receivedFiles"),
    ("trial:TRIAL-A", "trialRecords")]
  for area in (StorageArea.trialRecords, StorageArea.receivedFiles, StorageArea.sessionsAndTokens):
    assert after[area] == (before[area][0] - totals[area][0], before[area][1] - totals[area][1])
  assert after[StorageArea.auditLog] == (
    before[StorageArea.auditLog][0] - totals[StorageArea.auditLog][0] + len(written),
    before[StorageArea.auditLog][1] - totals[StorageArea.auditLog][1] + sum(eventBytes(event) for event in written))
  assert after[StorageArea.taskRuns] == before[StorageArea.taskRuns] == (0, 0)
  assert operator.previewPruning().lines == []

  assert operator.listTrials() == [("TRIAL-B", "Fungicide efficacy on winter wheat")]
  assert operator.contentHashFor("TRIAL-B") == hashOfB
  assert [operator.receivedFile("TRIAL-B", file.fileID)[1] for file in operator.receivedFiles("TRIAL-B")] == [ofB]
  assert eventsAt(operator, "trial:TRIAL-B") == eventsOfB
  assert len(ofA) == totals[StorageArea.receivedFiles][1]


def testAHoldStopsEveryPruningThatConcernsItsTrial(store, clock):
  ofA = imported(store, "TRIAL-A")
  imported(store, "TRIAL-B")
  store.setSetting("server", "retention.receivedFiles", "keepFor:P30D")
  store.setSetting("server", "retention.auditLog", "keepFor:P30D")
  store.setSetting("server", "retention.trialRecords", "keepUntilClosed:P1M")
  for code in ("TRIAL-A", "TRIAL-B"):
    store.closeTrial(code, start.date())
  store.holdTrial("TRIAL-A", "Dispute over plot 7")
  hashOfA, eventsOfA = store.contentHashFor("TRIAL-A"), eventsAt(store, "trial:TRIAL-A")
  assert [event.action for event in eventsOfA] == ["retention.hold", "trial.close", "values.import", "trial.add"]

  clock.moment = start + days(60)
  preview = store.previewPruning()
  assert {line.scope for line in preview.lines if line.scope.startswith("trial:")} == {"trial:TRIAL-B"}
  assert [(line.area, line.count) for line in preview.lines if line.scope == "trial:TRIAL-B"] == [
    (StorageArea.trialRecords, 1), (StorageArea.receivedFiles, 1), (StorageArea.auditLog, 3)]
  assert store.prune() == preview
  assert store.listTrials() == [("TRIAL-A", "Fungicide efficacy on winter wheat")]
  assert store.contentHashFor("TRIAL-A") == hashOfA
  assert [store.receivedFile("TRIAL-A", file.fileID)[1] for file in store.receivedFiles("TRIAL-A")] == [ofA]
  assert eventsAt(store, "trial:TRIAL-A") == eventsOfA

  store.releaseHold("TRIAL-A", "Settled")
  released = store.prune()
  assert [(line.area, line.scope, line.count) for line in released.lines] == [
    (StorageArea.trialRecords, "trial:TRIAL-A", 1), (StorageArea.receivedFiles, "trial:TRIAL-A", 1),
    (StorageArea.auditLog, "trial:TRIAL-A", 4)]
  assert store.listTrials() == []


def testAHoldHasAReasonAndRefusesDeletion(store, clock):
  with pytest.raises(RetentionError, match="a hold needs its reason"):
    store.holdTrial("TRIAL-A", "   ")
  with pytest.raises(NotFoundError, match="trial 'NOPE' not found"):
    store.holdTrial("NOPE", "Dispute")
  hold = store.holdTrial("TRIAL-A", " Dispute over plot 7 ")
  assert (hold.trialCode, hold.reason, hold.heldByKind, hold.heldByName, hold.heldAt) == (
    "TRIAL-A", "Dispute over plot 7", "operator", None, start)
  assert store.holdsOn("TRIAL-A") == [hold] and store.holdsOn("TRIAL-B") == []
  assert store.retentionStatus().holds == [hold]
  with pytest.raises(RetentionError, match="trial 'TRIAL-A' is under a hold and is not deleted: Dispute over plot 7"):
    store.deleteTrial("TRIAL-A")
  assert [code for code, _ in store.listTrials()] == ["TRIAL-A", "TRIAL-B"]
  with pytest.raises(RetentionError, match="releasing a hold needs its reason"):
    store.releaseHold("TRIAL-A", "")
  with pytest.raises(RetentionError, match="trial 'TRIAL-B' is under no hold"):
    store.releaseHold("TRIAL-B", "Settled")
  clock.moment = start + days(5)
  store.releaseHold("TRIAL-A", "Settled")
  assert store.holdsOn("TRIAL-A") == [] and store.retentionStatus().holds == []
  assert [(event.action, event.at, event.detail) for event in eventsAt(store, "trial:TRIAL-A")][:2] == [
    ("retention.release", "2026-01-15T12:00:00Z", {"reason": "Settled", "hold": {
      "reason": "Dispute over plot 7", "heldByKind": "operator", "heldByName": None,
      "heldAt": "2026-01-10T12:00:00Z"}}),
    ("retention.hold", "2026-01-10T12:00:00Z", {"reason": "Dispute over plot 7"}),
  ]
  store.deleteTrial("TRIAL-A")
  assert [code for code, _ in store.listTrials()] == ["TRIAL-B"]


def testEachOfSeveralHoldsIsReleasedOnItsOwn(store, clock):
  audit = store.holdTrial("TRIAL-A", "Grant audit")
  clock.moment = start + days(1)
  dispute = store.holdTrial("TRIAL-A", "Dispute over plot 7")
  assert store.holdsOn("TRIAL-A") == [audit, dispute]
  with pytest.raises(RetentionError, match="trial 'TRIAL-A' is under 2 holds; say which"):
    store.releaseHold("TRIAL-A", "Settled")
  with pytest.raises(RetentionError, match="trial 'TRIAL-B' is under no hold"):
    store.releaseHold("TRIAL-B", "Settled", audit.holdID)
  store.releaseHold("TRIAL-A", "Audit closed", audit.holdID)
  assert store.holdsOn("TRIAL-A") == [dispute]
  with pytest.raises(RetentionError, match="is under a hold and is not deleted: Dispute over plot 7"):
    store.deleteTrial("TRIAL-A")
  store.releaseHold("TRIAL-A", "Settled", dispute.holdID)
  store.deleteTrial("TRIAL-A")
  assert [code for code, _ in store.listTrials()] == ["TRIAL-B"]


@pytest.mark.parametrize("closedOn, period, until", [
  ("2026-01-01", "P5Y", "2031-01-01"), ("2024-02-29", "P3Y", "2027-03-01"), ("2026-01-01", "P90D", "2026-04-01"),
])
def testATrialARuleKeepsIsDeletedSoonerOnlyByAHolderOfManageRetentionWithAReason(store, clock, closedOn, period, until):
  assert store.retainedUntil("TRIAL-A") is None
  store.setSetting("server", "retention.trialRecords", f"keepUntilClosed:{period}")
  assert store.retainedUntil("TRIAL-A").until is None
  with pytest.raises(RetentionError, match=f"kept by the rule keepUntilClosed:{period} set at server: its record is kept for {period} from "
                                           f"the day the trial is closed, and it is open"):
    store.deleteTrial("TRIAL-A")
  store.closeTrial("TRIAL-A", datetime.date.fromisoformat(closedOn))
  assert store.retainedUntil("TRIAL-A").until.isoformat() == until
  with pytest.raises(RetentionError, match=f"its record is kept until {until}"):
    store.deleteTrial("TRIAL-A", "  ")
  manager = store.actingAs(Actor.operator("test"))
  manager.deleteTrial("TRIAL-A", "Entered twice")
  gone = eventsAt(store, "trial:TRIAL-A")[0]
  assert gone.action == "trial.delete"
  assert {key: gone.detail[key] for key in ("rule", "ruleSource", "despiteRule")} == {
    "rule": f"keepUntilClosed:{period}", "ruleSource": "server", "despiteRule": "Entered twice"}

  store.closeTrial("TRIAL-B", datetime.date.fromisoformat(closedOn))
  clock.moment = datetime.datetime.combine(datetime.date.fromisoformat(until), datetime.time(12), datetime.UTC)
  assert store.retainedUntil("TRIAL-B") is None
  clock.moment -= days(1)
  assert store.retainedUntil("TRIAL-B").until.isoformat() == until
  clock.moment += days(1)
  store.deleteTrial("TRIAL-B")
  assert store.listTrials() == []


def testClosingIsADaySetAndClearedAndLeavesTheRecordAsItIs(store, clock):
  before = store.contentHashFor("TRIAL-A")
  assert store.closedOn("TRIAL-A") is None
  with pytest.raises(RetentionError, match="trial 'TRIAL-A' cannot be closed on 2026-01-11, a day that has not come; "
                                           "it is 2026-01-10 at the server"):
    store.closeTrial("TRIAL-A", datetime.date(2026, 1, 11))
  with pytest.raises(NotFoundError, match="trial 'NOPE' not found"):
    store.closeTrial("NOPE", datetime.date(2026, 1, 1))
  store.closeTrial("TRIAL-A", datetime.date(2025, 12, 31))
  assert (store.closedOn("TRIAL-A"), store.closedOn("TRIAL-B")) == (datetime.date(2025, 12, 31), None)
  assert store.contentHashFor("TRIAL-A") == before
  with pytest.raises(EditRefused, match=r"editing\.values \(default\): the values may be edited until the trial is closed"):
    imported(store, "TRIAL-A")
  store.closeTrial("TRIAL-A", datetime.date(2026, 1, 10))
  store.reopenTrial("TRIAL-A")
  assert store.closedOn("TRIAL-A") is None
  imported(store, "TRIAL-A")
  assert len(store.loadObservations("TRIAL-A")) == 12
  with pytest.raises(RetentionError, match="trial 'TRIAL-A' is not closed"):
    store.reopenTrial("TRIAL-A")
  assert [(event.action, event.detail) for event in eventsAt(store, "trial:TRIAL-A")
          if event.action.startswith("trial.") and event.action != "trial.add"] == [
    ("trial.reopen", {"before": "2026-01-10"}),
    ("trial.close", {"before": "2025-12-31", "after": "2026-01-10"}),
    ("trial.close", {"before": None, "after": "2025-12-31"}),
  ]


def keptSizes(location):
  with Session(createDatabase(location, create=False)) as session:
    return dict(session.execute(select(TrialRow.trialCode, TrialRow.documentBytes)).all())


def testATrialsSizeIsKeptWithItAndIsItsWeightAfterEveryKindOfChange(location, validPackageDict, tmp_path):
  now = datetime.datetime.now(datetime.UTC)
  operator = populated(location, validPackageDict, Clock(now))
  seen = []

  def weighed():
    kept = keptSizes(location)
    assert kept == {code: exportedBytes(operator, code, tmp_path) for code, _ in operator.listTrials()}
    assert areas(operator)[StorageArea.trialRecords] == (len(kept), sum(kept.values()))
    seen.append(kept)
    return kept

  added = weighed()
  assert set(added) == {"TRIAL-A", "TRIAL-B"} and added["TRIAL-A"] == added["TRIAL-B"] > 1000

  imported(operator, "TRIAL-A")
  assert weighed()["TRIAL-A"] > added["TRIAL-A"] and seen[-1]["TRIAL-B"] == added["TRIAL-B"]

  plots = sorted(plot.plotNumber for plot in operator.layoutFor("TRIAL-A").plots)
  operator.recordValues("TRIAL-A", "YIELD", [
    Observation(plotNumber=plot, assessmentCode="YIELD", value=123456.789) for plot in plots])
  changed = weighed()["TRIAL-A"]
  assert changed != seen[-2]["TRIAL-A"]
  operator.recordValues("TRIAL-A", "YIELD", [Observation(plotNumber=plot, assessmentCode="YIELD", value=None) for plot in plots[1:]])
  assert weighed()["TRIAL-A"] < changed
  operator.recordValues("TRIAL-A", "SEV", [Observation(plotNumber=plots[1], assessmentCode="SEV", value="high")])
  assert weighed()["TRIAL-A"] > seen[-2]["TRIAL-A"]

  operator.importWeatherFile("TRIAL-B", "weather.csv", b"date,rainfall [mm]\n2026-05-01,3\n2026-05-02,0\n")
  withWeather = weighed()["TRIAL-B"]
  assert withWeather > added["TRIAL-B"]
  operator.importWeatherFile("TRIAL-B", "weather.csv", b"date,rainfall [mm]\n2026-05-01,3\n")
  assert added["TRIAL-B"] < weighed()["TRIAL-B"] < withWeather

  document = tmp_path / "document.json"
  operator.exportDocument("TRIAL-A", str(document))
  copied = json.loads(document.read_text(encoding="utf-8"))
  copied["package"]["trial"]["trialCode"] = "TRIAL-C"
  document.write_text(json.dumps(copied), encoding="utf-8")
  assert operator.importDocument(str(document), otherPath) == "TRIAL-C"
  assert weighed()["TRIAL-C"] == seen[-1]["TRIAL-A"]

  bundle = operator.bundleFor("TRIAL-B")
  operator.deleteTrial("TRIAL-B")
  assert set(weighed()) == {"TRIAL-A", "TRIAL-C"}
  assert operator.addBundle(bundle, standardPath) == "TRIAL-B"
  assert weighed()["TRIAL-B"] == seen[-3]["TRIAL-B"]

  planted = copy.deepcopy(validPackageDict)
  planted["trial"]["trialCode"] = "TRIAL-D"
  planted["design"] = {"designType": "rcbd", "replications": 2, "randomizationMethod": "imported"}
  layout = "plotNumber,block,positionInBlock,treatmentCode\n" + "".join(
    f"{block}0{position},{block},{position},T{position}\n" for block in (1, 2) for position in (1, 2, 3))
  operator.addPackageAsPlanted(TrialPackage.model_validate(planted), otherPath, "layout.csv", layout.encode())
  assert 1000 < weighed()["TRIAL-D"] < added["TRIAL-A"]

  before = weighed()
  operator.moveTrial("TRIAL-A", otherPath)
  operator.setSetting("trial:TRIAL-A", "retention.trialRecords", "keepUntilClosed:P1D")
  operator.closeTrial("TRIAL-A", now.date() - days(30))
  operator.holdTrial("TRIAL-C", "Kept")
  operator.setSetting("trial:TRIAL-C", "retention.trialRecords", "keepUntilClosed:P1D")
  operator.closeTrial("TRIAL-C", now.date() - days(30))
  assert weighed() == before

  [gone] = [line for line in operator.prune().lines if line.area is StorageArea.trialRecords]
  assert (gone.scope, gone.sizeBytes) == ("trial:TRIAL-A", before["TRIAL-A"])
  assert weighed() == {code: size for code, size in before.items() if code != "TRIAL-A"}


def testEveryTableOfATrialIsWeighedWithItOrNamedAsStandingBesideItsDocument():
  # A BrAPI image is what a client said of a picture; its bytes are the attachment it names, which is weighed.
  # The archive says where the paper of a trial is held and what left the archive: the facility's record, not the trial's own.
  besideTheDocument = {"receivedFile", "trialHold", "observationRevision", "stagedUpload", "analysisRun", "attachment", "invitation", "signOff", "brapiImage",
                       "archivedTrial", "archiveRemoval", "inspection", "approval", "deposit"}
  ofATrial = {table.name for table in Base.metadata.tables.values()
              if any(key.column.table.name == "trial" for key in table.foreign_keys)}
  assert ofATrial == {row.__tablename__ for row in documentRows if row is not TrialRow} | besideTheDocument
  assert documentRows[0] is TrialRow


def testAChangeThatIsRefusedAfterItWasWrittenLeavesTheSizeAsItWas(store, location, tmp_path):
  before = keptSizes(location)
  with pytest.raises(StoreError, match="the file cannot be kept as received"):
    store.importWeatherFile("TRIAL-A", "weather\x01.csv", b"date,rainfall [mm]\n2026-05-01,3\n")
  assert store.loadPackage("TRIAL-A").weather == [] and keptSizes(location) == before
  store.importWeatherFile("TRIAL-A", "weather.csv", b"date,rainfall [mm]\n2026-05-01,3\n")
  after = keptSizes(location)
  assert after["TRIAL-A"] == exportedBytes(store, "TRIAL-A", tmp_path) > before["TRIAL-A"]
  assert after["TRIAL-B"] == before["TRIAL-B"]


@pytest.fixture
def statements():
  sent = []

  def note(connection, cursor, statement, parameters, context, executemany):
    sent.append(statement)

  def counted(action) -> int:
    sent.clear()
    action()
    return len(sent)

  event.listen(Engine, "before_cursor_execute", note)
  yield counted
  event.remove(Engine, "before_cursor_execute", note)


def testTheAreasAndAPreviewReadTheStoreInAsManyStatementsHoweverManyTrialsItHolds(location, validPackageDict, clock,
                                                                                statements):
  operator = populated(location, validPackageDict, clock)
  operator.setSetting("server", "retention.auditLog", "keepFor:P1Y")
  operator.setSetting(f"place:{otherPath}", "retention.auditLog", "keepUntilClosed:P1Y")
  operator.setSetting("server", "retention.receivedFiles", "keepFor:P1Y")
  operator.setSetting("server", "retention.trialRecords", "keepUntilClosed:P5Y")
  for code in ("TRIAL-A", "TRIAL-B"):
    imported(operator, code)

  def cost():
    return (statements(operator.retentionStatus), statements(operator.previewPruning), len(operator.previewPruning().lines))

  young = cost()
  clock.moment = start + days(800)
  aged = cost()
  assert young[2] == 0 and aged[2] == 2 + 6

  clock.moment = start
  for number in range(6):
    package = copy.deepcopy(validPackageDict)
    package["trial"]["trialCode"] = f"TRIAL-{number}"
    operator.addPackage(TrialPackage.model_validate(package), (standardPath, otherPath)[number % 2])
    imported(operator, f"TRIAL-{number}")
  assert cost()[:2] == young[:2]
  clock.moment = start + days(800)
  more = cost()
  assert more[:2] == aged[:2] and more[2] == 8 + 9


def testAPreviewsRulesAreThoseTheSettingsSayAtEachTrial(store, clock):
  store.setSetting("server", "retention.receivedFiles", "keepFor:P1Y")
  store.setSetting("place:station/trials", "retention.auditLog", "keepFor:P2Y")
  store.setSetting(f"place:{otherPath}", "retention.receivedFiles", "keepFor:P3M")
  store.setSetting("trial:TRIAL-A", "retention.receivedFiles", "keepFor:P30D")
  store.setSetting("trial:TRIAL-A", "retention.auditLog", "keepFor:P60D")
  for code in ("TRIAL-A", "TRIAL-B"):
    imported(store, code)
  clock.moment = start + days(1200)
  lines = {(line.area, line.scope): (line.rule, line.source) for line in store.previewPruning().lines}
  for code in ("TRIAL-A", "TRIAL-B"):
    said = rules(store, f"trial:{code}")
    assert lines[(StorageArea.receivedFiles, f"trial:{code}")] == said["retention.receivedFiles"]
    assert lines[(StorageArea.auditLog, f"trial:{code}")] == said["retention.auditLog"]
  assert lines[(StorageArea.receivedFiles, "trial:TRIAL-A")] == ("keepFor:P30D", "trial:TRIAL-A")
  assert lines[(StorageArea.receivedFiles, "trial:TRIAL-B")] == ("keepFor:P3M", f"place:{otherPath}")
  assert lines[(StorageArea.auditLog, "trial:TRIAL-B")] == ("keepFor:P2Y", "place:station/trials")
  assert lines[(StorageArea.auditLog, f"place:{otherPath}")] == ("keepFor:P2Y", "place:station/trials")
  assert lines[(StorageArea.auditLog, "place:station/trials")] == ("keepFor:P2Y", "place:station/trials")
  assert (StorageArea.auditLog, "place:station") not in lines and (StorageArea.auditLog, "server") not in lines


@pytest.fixture
def people(store):
  store.defineRole(RoleDefinition(roleCode="retentionOfficer", name="Retention officer",
                                  permissions=frozenset({Permission.view, Permission.manageRetention})))
  for userName, roleCode, scope in (("tia", "trialManager", "place:station"), ("vic", "viewer", "server"),
                                    ("rex", "retentionOfficer", f"place:{standardPath}"),
                                    ("ada", "administrator", "server")):
    store.createAccount(userName, userName.title(), None, password)
    store.assignRole(RoleAssignment(roleCode=roleCode, scope=scope, userName=userName))
  store.setSetting("server", "identity.signInMode", "accounts")
  return store


def actingAs(operator, userName):
  _, token = operator.signIn(userName, password, "web")
  return operator.actingAs(operator.actorForSession(token, "web"))


def testRetentionRulesHoldsAndPruningTakeManageRetention(people):
  tia, vic, rex, ada = (actingAs(people, userName) for userName in ("tia", "vic", "rex", "ada"))
  trial = "trial:TRIAL-A"

  tia.setSetting(trial, "analysis.significanceLevel", 0.1)
  for attempt in (lambda: tia.setSetting(trial, "retention.auditLog", "keepFor:P1D"),
                  lambda: tia.clearSetting(trial, "retention.auditLog"), lambda: tia.holdTrial("TRIAL-A", "Mine")):
    with pytest.raises(NotPermitted, match="tia may not manageRetention at trial:TRIAL-A"):
      attempt()
  for someone in (tia, vic, rex):
    for attempt in (someone.retentionStatus, someone.previewPruning, someone.prune):
      with pytest.raises(NotPermitted, match="may not manageRetention at server"):
        attempt()

  rex.setSetting(f"place:{standardPath}", "retention.receivedFiles", "keepFor:P1Y")
  assert rex.holdTrial("TRIAL-A", "Review").heldByName == "rex"
  rex.releaseHold("TRIAL-A", "Reviewed")
  with pytest.raises(NotPermitted, match="rex may not changeSettings at trial:TRIAL-A"):
    rex.setSetting(trial, "analysis.significanceLevel", 0.01)
  with pytest.raises(NotPermitted, match="rex may not manageRetention at server"):
    rex.setSetting("server", "retention.receivedFiles", "keepFor:P1Y")
  with pytest.raises(NotFoundError, match="trial 'TRIAL-B' not found"):
    rex.holdTrial("TRIAL-B", "Review")

  for someone, name in ((vic, "vic"), (rex, "rex")):
    with pytest.raises(NotPermitted, match=f"{name} may not manageTrials at trial:TRIAL-A"):
      someone.closeTrial("TRIAL-A", datetime.date(2026, 1, 1))
  tia.closeTrial("TRIAL-A", datetime.date(2026, 1, 1))
  assert vic.closedOn("TRIAL-A") == datetime.date(2026, 1, 1) and vic.holdsOn("TRIAL-A") == []
  with pytest.raises(NotPermitted, match="vic may not manageTrials at trial:TRIAL-A"):
    vic.reopenTrial("TRIAL-A")

  ada.setSetting("server", "retention.sessionsAndTokens", "keepFor:P30D")
  assert [area.area for area in ada.retentionStatus().areas] == list(StorageArea)
  assert ada.prune().lines == [] and ada.previewPruning().lines == []


def testRetentionThroughTheAPIIsItsStatusAPreviewAndPruningForThoseWhoManageIt(people, location):
  data = imported(people, "TRIAL-A")
  people.setSetting("server", "retention.receivedFiles", "keepFor:P30D")
  api = createApp(location).test_client()
  bearer = {userName: {"Authorization": f"Bearer {actingAs(people, userName).issueAPIToken('script', None)}"}
            for userName in ("ada", "rex", "vic")}
  for address, ask in (("/api/v1/retention", api.get), ("/api/v1/retention/preview", api.get), ("/api/v1/retention/prune", api.post)):
    assert ask(address).status_code == 401
    for userName in ("rex", "vic"):
      refused = ask(address, headers=bearer[userName])
      assert refused.status_code == 403 and refused.mimetype == "application/json"
      assert json.loads(refused.get_data()) == {"error": f"{userName} may not manageRetention at server"}
  assert len(people.receivedFiles("TRIAL-A")) == 1

  status = api.get("/api/v1/retention", headers=bearer["ada"])
  assert status.status_code == 200 and status.mimetype == "application/json"
  said = json.loads(status.get_data())
  assert said == json.loads(people.retentionStatus().model_dump_json())
  assert [area["area"] for area in said["areas"]] == [area.value for area in StorageArea] and said["holds"] == []
  assert said["areas"][1] == {"area": "receivedFiles", "count": 1, "sizeBytes": len(data), "rule": "keepFor:P30D",
                              "source": "server", "setBelow": []}

  preview = json.loads(api.get("/api/v1/retention/preview", headers=bearer["ada"]).get_data())
  [line] = preview["lines"]
  assert {key: line[key] for key in ("area", "scope", "count", "sizeBytes", "rule", "source")} == {
    "area": "receivedFiles", "scope": "trial:TRIAL-A", "count": 1, "sizeBytes": len(data), "rule": "keepFor:P30D",
    "source": "server"}
  assert [file["sha256"] for file in line["detail"]["files"]] == [sha256(data)]
  assert len(people.receivedFiles("TRIAL-A")) == 1

  pruned = api.post("/api/v1/retention/prune", headers=bearer["ada"])
  assert pruned.status_code == 200 and json.loads(pruned.get_data())["lines"] == preview["lines"]
  assert people.receivedFiles("TRIAL-A") == []
  [recorded] = [event for event in people.auditEvents(limit=1000) if event.action == "retention.prune"]
  assert (recorded.actorName, recorded.surface, recorded.scope, recorded.detail["count"]) == ("ada", "api", "trial:TRIAL-A", 1)
  assert json.loads(api.post("/api/v1/retention/prune", headers=bearer["ada"]).get_data())["lines"] == []
  assert api.get("/api/v1/retention/prune", headers=bearer["ada"]).status_code == 405


def testTheCommandLineShowsHoldsPreviewsAndPrunes(location, validPackageDict, capsys):
  data = imported(populated(location, validPackageDict, Clock(datetime.datetime.now(datetime.UTC) - days(40))), "TRIAL-A")

  def said(command, *arguments, code=0):
    assert main([*command.split(), location, *arguments]) == code
    captured = capsys.readouterr()
    return (captured.out if code == 0 else captured.err).strip()

  assert said("retention preview") == "(nothing to prune)"
  assert "trialRecords is not kept by keepFor" in said("setting set", "server", "retention.trialRecords", "keepFor:P30D", code=1)
  said("setting set", "place:station", "retention.receivedFiles", "keepFor:P30D")
  status = said("retention status").splitlines()
  assert status[1:3] == [f"receivedFiles\t1\t{len(data)} bytes\tkeep\tdefault",
                         "receivedFiles\tset at place:station\tkeepFor:P30D"]
  assert status[-1] == "(no holds)"

  assert said("retention hold", "TRIAL-A", "Dispute over plot 7") == "Trial 'TRIAL-A' is under hold 1: Dispute over plot 7"
  held = said("retention status").splitlines()[-1].split("\t")
  assert (held[0], held[1], held[2], held[4]) == ("hold 1", "TRIAL-A", "operator", "Dispute over plot 7")
  assert said("retention preview") == "(nothing to prune)"
  assert "is under a hold and is not deleted" in said("delete", "TRIAL-A", code=1)
  assert "releasing a hold needs its reason" in said("retention release", "TRIAL-A", "", code=1)
  assert said("retention release", "TRIAL-A", "Settled") == "Released the hold on trial 'TRIAL-A'"

  lines = [f"receivedFiles\ttrial:TRIAL-A\t1\t{len(data)} bytes\tkeepFor:P30D\tplace:station",
           f"  file 1\tyield.csv\t{len(data)} bytes\t{sha256(data)}"]
  assert said("retention preview").splitlines() == lines
  assert len(Workspace.open(location).receivedFiles("TRIAL-A")) == 1
  assert said("retention prune").splitlines() == lines + [f"pruned 1 received file ({len(data)} bytes)"]
  assert said("received list", "TRIAL-A") == "(no received files)"
  assert said("retention prune") == "nothing pruned: no retention rule lets anything go"

  assert "'2026-13-40' is not a day; write it YYYY-MM-DD" in said("close", "TRIAL-A", "2026-13-40", code=1)
  assert "a day that has not come" in said("close", "TRIAL-A", "2999-01-01", code=1)
  assert said("close", "TRIAL-A", "2026-01-05") == "Trial 'TRIAL-A' is closed on 2026-01-05"
  assert Workspace.open(location).closedOn("TRIAL-A") == datetime.date(2026, 1, 5)
  assert said("reopen", "TRIAL-A") == "Trial 'TRIAL-A' is open again"
  assert "trial 'TRIAL-A' is not closed" in said("reopen", "TRIAL-A", code=1)


english = translatorFor("en-US")
retentionPage, prunePage = "/administration/retention", "/administration/retention/prune"


def shown(written: str) -> str:
  return str(escape(written))


def pageOf(response) -> str:
  return response.get_data(as_text=True)


def card(page: str, key: str) -> str:
  start = page.index(f'dir="ltr">{key}</h2>')
  return page[start:page.index("</article>", start)]


@pytest.fixture
def aged(location, validPackageDict):
  data = imported(populated(location, validPackageDict, Clock(datetime.datetime.now(datetime.UTC) - days(40))), "TRIAL-A")
  return Workspace.open(location), data


def testTheRetentionPageShowsAreasHoldsAPreviewAndPrunesOnlyOnConfirmation(aged, location):
  operator, data = aged
  operator.setSetting("server", "retention.receivedFiles", "keepFor:P30D")
  operator.setSetting("trial:TRIAL-B", "retention.receivedFiles", "keepUntilClosed:P5Y")
  operator.holdTrial("TRIAL-B", "Dispute over plot 7")
  client = createApp(location).test_client()
  home = pageOf(client.get("/"))
  assert 'href="/administration"' in home and f'href="{retentionPage}"' not in home
  assert f'href="{retentionPage}"' in pageOf(client.get("/administration"))

  page = pageOf(client.get(retentionPage))
  for expected in ("Storage areas", "Trial records", "Files as received", "Audit log", "Sessions and tokens", "Task runs",
                   f"{len(data)} bytes", "Keep for 30 days", "Keep for 90 days", "The whole server", "the default",
                   "retention.receivedFiles = keepFor:P30D", "retention.sessionsAndTokens = keepFor:P30D",
                   "retention.taskRuns = keepFor:P90D", "retention.trialRecords = keep",
                   "Keep until the trial is closed, then for 5 years", "Trial TRIAL-B", "Dispute over plot 7",
                   'href="/trials/TRIAL-B#retention"', 'href="/tasks/retentionPrune"', 'href="/administration/settings"',
                   f'<a href="{retentionPage}" aria-current="page">'):
    assert expected in page, expected
  assert "Pruning now would remove exactly this:" not in page

  preview = pageOf(client.get(f"{retentionPage}?preview=yes"))
  assert "Pruning now would remove exactly this:" in preview and "yield.csv" in preview and sha256(data) in preview
  assert "Trial TRIAL-A" in preview
  confirm = pageOf(client.get(prunePage))
  assert "Prune now?" in confirm and "It cannot be undone." in confirm and sha256(data) in confirm
  assert len(operator.receivedFiles("TRIAL-A")) == 1

  done = client.post(prunePage)
  assert done.status_code == 302 and done.headers["Location"] == f"{retentionPage}?done=pruned"
  assert operator.receivedFiles("TRIAL-A") == []
  after = pageOf(client.get(done.headers["Location"]))
  assert english.text("web.administration.done.pruned") in after
  assert 'href="/administration/audit?action=retention.prune"' in after
  recorded = client.get("/administration/audit?action=retention.prune")
  assert recorded.status_code == 200 and sha256(data) in pageOf(recorded)

  again = client.post(prunePage)
  assert again.status_code == 302 and again.headers["Location"] == f"{retentionPage}?done=nothingPruned"
  assert english.text("web.administration.done.nothingPruned") in pageOf(client.get(again.headers["Location"]))
  assert "Nothing would be pruned now" in pageOf(client.get(f"{retentionPage}?preview=yes"))
  assert "Nothing would be pruned now" in pageOf(client.get(prunePage))


def testTheTrialPageClosesReopensHoldsAndReleases(aged, location):
  operator, _ = aged
  client = createApp(location).test_client()
  page = pageOf(client.get("/trials/TRIAL-A"))
  assert "This trial is open." in page and "This trial is under no hold." in page and "Keep (default)" in page

  def post(**fields):
    return client.post("/trials/TRIAL-A/retention", data=fields)

  bad = post(action="close", closedOn="yesterday")
  assert bad.status_code == 400 and "Not done: write the day as YYYY-MM-DD" in pageOf(bad)
  future = post(action="close", closedOn="2999-01-01")
  assert future.status_code == 400 and "a day that has not come" in pageOf(future)
  closed = post(action="close", closedOn="2026-01-05")
  assert closed.status_code == 302 and closed.headers["Location"].endswith("/trials/TRIAL-A?done=close")
  page = pageOf(client.get(closed.headers["Location"]))
  assert "The closed date is recorded." in page and "This trial was closed on 1/5/2026." in page
  assert operator.closedOn("TRIAL-A") == datetime.date(2026, 1, 5)

  unreasoned = post(action="hold", reason=" ")
  assert unreasoned.status_code == 400 and "Not done: a hold needs its reason" in pageOf(unreasoned)
  assert post(action="hold", reason="Dispute over plot 7").status_code == 302
  page = pageOf(client.get("/trials/TRIAL-A"))
  assert "This trial is under a hold" in page and "Dispute over plot 7" in page and "everyone (no sign-in)" in page
  assert client.post("/trials/TRIAL-A/delete").status_code == 400
  assert [code for code, _ in operator.listTrials()] == ["TRIAL-A", "TRIAL-B"]
  assert post(action="release", reason="Settled").status_code == 302 and operator.holdsOn("TRIAL-A") == []
  assert post(action="reopen").status_code == 302 and operator.closedOn("TRIAL-A") is None
  assert post(action="reopen").status_code == 400
  assert post(action="shred").status_code == 400


def testWhatWasDestroyedIsListedForTheRecordsOffice(aged, location):
  operator, _ = aged
  client = createApp(location).test_client()
  listing = f"{retentionPage}/destroyed"
  assert "Nothing was destroyed in this period." in pageOf(client.get(listing))
  operator.setSetting("server", "retention.trialRecords", "keepUntilClosed:P1Y")
  operator.closeTrial("TRIAL-A", datetime.date(2020, 1, 1))
  [gone] = [line for line in operator.prune().lines if line.area is StorageArea.trialRecords]
  assert gone.scope == "trial:TRIAL-A"

  page = pageOf(client.get(listing))
  for said in ("TRIAL-A", "Fungicide efficacy on winter wheat", "season 2025 Spring", "closed 1/1/2020",
               "Keep until the trial is closed, then for 1 year", "operator"):
    assert said in page, said
  assert gone.detail["contentHash"] in page
  assert "Nothing was destroyed" not in page

  today = datetime.datetime.now(datetime.UTC).date()
  before = (today - days(3)).isoformat()
  assert "Nothing was destroyed in this period." in pageOf(client.get(f"{listing}?from={(today - days(9)).isoformat()}&to={before}"))
  answered = client.get(f"{listing}.csv?from={(today - days(1)).isoformat()}&to={today.isoformat()}")
  assert answered.mimetype == "text/csv" and answered.headers["Content-Disposition"] == "attachment; filename=destroyedRecords.csv"
  rows = list(csv.reader(answered.get_data(as_text=True).lstrip("\ufeff").splitlines()))
  assert rows[0][:5] == ["destroyedAt", "area", "scope", "trialCode", "title"]
  [row] = [one for one in rows[1:] if one[3] == "TRIAL-A" and one[1] == "trialRecords"]
  assert row[4:8] == ["Fungicide efficacy on winter wheat", "2025 Spring", "2020-01-01", gone.detail["contentHash"]]
  assert row[8:] == ["1", str(gone.sizeBytes), "keepUntilClosed:P1Y", "server", "operator"]
  assert client.get(f"{listing}?from=the+first+of+May").status_code == 400


@pytest.mark.parametrize("locale", ["en-US", "en-GB", "es", "fr", "ar"])
def testEveryRetentionPageRendersInEveryLocale(aged, location, locale):
  operator, _ = aged
  operator.importWeatherFile("TRIAL-A", "weather.csv", b"date,rainfall [mm]\n2026-05-01,3\n")
  operator.setSetting("server", "retention.receivedFiles", "keepFor:P1D")
  operator.setSetting("server", "retention.trialRecords", "keepUntilClosed:P18M")
  operator.setSetting("server", "retention.auditLog", "keepUntilClosed:P1Y")
  operator.closeTrial("TRIAL-A", datetime.date(2020, 1, 1))
  operator.holdTrial("TRIAL-B", "Dispute")
  client = createApp(location).test_client()
  for address in (retentionPage, f"{retentionPage}?preview=yes", prunePage, f"{retentionPage}/destroyed", "/trials/TRIAL-A", "/trials/TRIAL-B",
                  f"/tasks/{retentionTaskName}", f"/administration/tasks/delete/{retentionTaskName}",
                  "/administration/settings", "/administration/settings?scope=trial:TRIAL-B"):
    separator = "&" if "?" in address else "?"
    answered = client.get(f"{address}{separator}locale={locale}")
    assert answered.status_code == 200, (address, pageOf(answered)[:400])
    assert ('dir="rtl"' in pageOf(answered)) == (locale == "ar")
  pruned = client.post(f"{prunePage}?locale={locale}")
  assert pruned.status_code == 302
  assert shown(translatorFor(locale).text("web.administration.done.pruned")) in pageOf(client.get(pruned.headers["Location"]))
  assert operator.listTrials() == [("TRIAL-B", "Fungicide efficacy on winter wheat")]


def testTheArabicRetentionPageIsWrittenRightToLeft(aged, location):
  arabic = translatorFor("ar")
  page = pageOf(createApp(location).test_client().get(f"{retentionPage}?locale=ar"))
  assert '<html lang="ar" dir="rtl">' in page
  assert arabic.text("web.retention.areas.heading") in page and arabic.text("web.administration.section.retention") in page
  assert '<span class="code" dir="ltr">retention.receivedFiles = keep</span>' in page


def signedIn(location, userName):
  client = createApp(location).test_client()
  assert client.post("/signin", data={"userName": userName, "password": password}, headers=origin).status_code == 302
  return client


def testRetentionOnTheWebTakesItsPermissions(people, location):
  viewer, manager, administrator = signedIn(location, "vic"), signedIn(location, "tia"), signedIn(location, "ada")
  trialRules = 'href="/administration/settings?scope=trial:TRIAL-A"'
  assert 'href="/administration"' not in pageOf(viewer.get("/"))
  for address in (retentionPage, prunePage):
    refused = viewer.get(address)
    assert refused.status_code == 403 and english.text("web.refused.heading") in pageOf(refused)
    assert '<span class="code">manageRetention</span>' in pageOf(refused)
  assert viewer.post(prunePage, headers=origin).status_code == 403
  assert viewer.post("/trials/TRIAL-A/retention", data={"action": "close", "closedOn": "2026-01-05"},
                     headers=origin).status_code == 403
  page = pageOf(viewer.get("/trials/TRIAL-A"))
  assert "This trial is open." in page and 'name="closedOn"' not in page and 'name="reason"' not in page
  assert trialRules not in page

  index = pageOf(manager.get("/administration"))
  assert 'href="/administration/settings"' in index and f'href="{retentionPage}"' not in index
  page = pageOf(manager.get("/trials/TRIAL-A"))
  assert 'name="closedOn"' in page and 'name="reason"' not in page
  assert trialRules in page and english.text("web.retention.changeRules") not in page
  assert manager.post("/trials/TRIAL-A/retention", data={"action": "hold", "reason": "Mine"},
                      headers=origin).status_code == 403
  assert manager.post("/trials/TRIAL-A/retention", data={"action": "close", "closedOn": "2026-01-05"},
                      headers=origin).status_code == 302
  assert manager.get(retentionPage).status_code == 403

  assert f'href="{retentionPage}"' in pageOf(administrator.get("/administration"))
  page = pageOf(administrator.get("/trials/TRIAL-A"))
  assert 'name="closedOn"' in page and 'name="reason"' in page and trialRules in page
  assert administrator.get("/administration/settings?scope=trial:TRIAL-A").status_code == 200
  assert administrator.get(retentionPage).status_code == 200
  assert administrator.post(prunePage, headers=origin).status_code == 302
  assert administrator.post(prunePage).status_code == 403


def testARetentionRuleIsSetOnTheSettingsPageByWhoeverManagesRetentionThere(people, location):
  trial = "trial:TRIAL-A"
  address = f"/administration/settings?scope={trial}"
  manager, officer, administrator = signedIn(location, "tia"), signedIn(location, "rex"), signedIn(location, "ada")
  needsRetention = shown(english.text("web.administration.settings.needsPermission",
                                      permission=english.text("web.administration.permission.manageRetention")))
  setForm = 'name="action" value="set"'

  page = pageOf(manager.get(address))
  assert setForm in card(page, "analysis.meanComparison")
  assert setForm not in card(page, "retention.auditLog") and needsRetention in card(page, "retention.auditLog")
  refused = manager.post(address, data={"action": "set", "key": "retention.auditLog", "value": "keepFor:P1D"}, headers=origin)
  assert refused.status_code == 403 and english.text("web.refused.heading") in pageOf(refused)
  assert '<span class="code">manageRetention</span>' in pageOf(refused)
  assert manager.post(address, data={"action": "clear", "key": "retention.auditLog"}, headers=origin).status_code == 403
  assert rules(people, trial)["retention.auditLog"] == ("keep", "default")

  index = pageOf(officer.get("/administration"))
  assert 'href="/administration/settings"' in index and f'href="{retentionPage}"' not in index
  page = pageOf(officer.get(address))
  assert setForm in card(page, "retention.receivedFiles") and setForm not in card(page, "analysis.meanComparison")
  assert english.text("web.administration.settings.notAtThisScope") in card(page, "retention.taskRuns")
  changed = officer.post(address, data={"action": "set", "key": "retention.receivedFiles", "value": "keepUntilClosed:P5Y"},
                         headers=origin)
  assert changed.status_code == 302 and rules(people, trial)["retention.receivedFiles"] == ("keepUntilClosed:P5Y", trial)
  bad = officer.post(address, data={"action": "set", "key": "retention.receivedFiles", "value": "forever"}, headers=origin)
  assert bad.status_code == 400 and shown("'forever' is not a retention rule") in pageOf(bad)
  assert 'value="forever"' in card(pageOf(bad), "retention.receivedFiles")
  assert officer.post(address, data={"action": "set", "key": "analysis.meanComparison", "value": "lsd"},
                      headers=origin).status_code == 403
  assert officer.post(address, data={"action": "clear", "key": "retention.receivedFiles"}, headers=origin).status_code == 302
  assert rules(people, trial)["retention.receivedFiles"] == ("keep", "default")
  atServer = pageOf(officer.get("/administration/settings?scope=server"))
  assert english.text("web.administration.settings.readOnly") in atServer and setForm not in atServer

  kept = administrator.post("/administration/settings?scope=server",
                            data={"action": "set", "key": "retention.taskRuns", "value": "keep"}, headers=origin)
  assert kept.status_code == 302 and rules(people, "server")["retention.taskRuns"] == ("keep", "server")
  [event] = [event for event in people.auditEvents() if event.action == "setting.set" and event.actorName == "ada"]
  assert event.detail == {"key": "retention.taskRuns", "before": {"value": "keepFor:P90D", "source": "default"},
                          "after": {"value": "keep", "source": "server"}}


def testTheStoresOwnPruningTaskIsDisabledNotDeleted(aged, location):
  operator, _ = aged
  with pytest.raises(TaskError, match="task 'retentionPrune' is kept for the store's own retention and is not deleted"):
    operator.deleteTask(retentionTaskName)
  client = createApp(location).test_client()
  kept = shown(english.text("web.administration.confirm.task.keptForFeature",
                            feature=english.text("web.task.feature.retention")))
  taskPage = pageOf(client.get(f"/tasks/{retentionTaskName}"))
  assert kept in taskPage and f"/administration/tasks/delete/{retentionTaskName}" not in taskPage
  confirm = pageOf(client.get(f"/administration/tasks/delete/{retentionTaskName}"))
  assert kept in confirm and 'class="button button-danger"' not in confirm
  refused = client.post(f"/administration/tasks/delete/{retentionTaskName}")
  assert refused.status_code == 400 and shown("is kept for the store's own retention") in pageOf(refused)
  assert [task.name for task in operator.tasks()] == [retentionTaskName]
  assert operator.setTaskEnabled(retentionTaskName, False).nextRunAt is None
