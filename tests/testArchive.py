# SPDX-License-Identifier: Apache-2.0
"""The archive: a closed trial taken in, what leaves it, the index of it, and who may do any of that."""

import copy
import csv
import datetime
import io

import pytest

from openfurrow import EditRefused, Observation, TrialPackage, Workspace
from openfurrow.cli.main import main
from openfurrow.i18n import translatorFor
from openfurrow.identity import Permission, RoleAssignment
from openfurrow.schema.deviation import AnalysisConsequence, DeviationExtent, DeviationFacts, DeviationKind
from openfurrow.service import createApp
from openfurrow.store.archive import ArchiveError
from openfurrow.workspace import NotPermitted

from storeHelpers import standardPath, standardStudy

english = translatorFor("en-US")
password = "correct horse battery"
origin = {"Origin": "http://localhost"}
start = datetime.datetime(2026, 6, 1, 9, 0, tzinfo=datetime.UTC)
closedDay = datetime.date(2026, 5, 20)


class Clock:
  def __init__(self, moment):
    self.moment = moment

  def __call__(self):
    return self.moment


@pytest.fixture
def clock():
  return Clock(start)


@pytest.fixture
def location(newStore):
  return newStore("archive")


def withDays(validPackageDict):
  package = copy.deepcopy(validPackageDict)
  package["applications"][0]["date"] = "2026-03-02"
  package["applications"][1]["date"] = "2026-04-06"
  package["assessments"][0]["date"] = "2026-05-11"
  package["assessments"][1]["date"] = "2026-04-20"
  return package


@pytest.fixture
def store(location, validPackageDict, clock):
  operator = Workspace.create(location, clock=clock)
  standardStudy(operator)
  operator.addPackage(TrialPackage.model_validate(withDays(validPackageDict)), standardPath)
  return operator


code = "ESV-2025-01"


def plots(workspace):
  return sorted(plot.plotNumber for plot in workspace.layoutFor(code).plots)


def yields(workspace):
  return [Observation(plotNumber=plot, assessmentCode="YIELD", value=5000 + plot) for plot in plots(workspace)]


def archived(store):
  store.recordValues(code, "YIELD", yields(store))
  store.closeTrial(code, closedDay)
  return store.archiveTrial(code, "Cabinet 3, shelf B", "Cabinet 3, folder 11", "Two grain samples")


def testATrialGoesIntoTheArchiveOnlyOnceItIsClosed(store):
  with pytest.raises(ArchiveError, match="is not closed, so it is not archived"):
    store.archiveTrial(code, "Cabinet 3, shelf B")
  store.closeTrial(code, closedDay)
  with pytest.raises(ArchiveError, match="archived with the place its raw data is held"):
    store.archiveTrial(code, "   ")
  held = store.archiveTrial(code, " Cabinet 3, shelf B ", "Cabinet 3, folder 11", "Two grain samples")
  assert (held.trialCode, held.rawDataAt, held.reportAt, held.alsoHeld) == (code, "Cabinet 3, shelf B", "Cabinet 3, folder 11", "Two grain samples")
  assert held.archivedAt == start and (held.archivedByKind, held.archivedByName) == ("operator", None)
  assert store.archiveOf(code) == held
  with pytest.raises(ArchiveError, match="is in the archive already"):
    store.archiveTrial(code, "Cabinet 4")
  [event] = [one for one in store.auditEvents(limit=200) if one.action == "archive.put"]
  assert event.scope == f"trial:{code}" and event.detail["rawDataAt"] == "Cabinet 3, shelf B"


def testAnArchivedTrialsRecordDoesNotChangeEvenWhereTheRuleAllowsIt(store):
  store.setSetting(f"trial:{code}", "editing.values", "always")
  store.setSetting(f"trial:{code}", "editing.siteAndConditions", "always")
  archived(store)
  with pytest.raises(EditRefused) as refused:
    store.recordValues(code, "YIELD", [Observation(plotNumber=plots(store)[0], assessmentCode="YIELD", value=1.0)])
  assert refused.value.phrase.key == "editing.refused.archived"
  assert refused.value.phrase.values == {"archivedOn": datetime.date(2026, 6, 1)}
  assert "was put in the archive on" in str(refused.value) and "until the archivist takes it out" in str(refused.value)
  with pytest.raises(EditRefused, match="archive"):
    store.recordDeviation(code, DeviationFacts(kind=DeviationKind.other, noticedOn="2026-05-02", noticedBy="Lee",
                                               description="A sprayer nozzle was blocked", extent=DeviationExtent.trial,
                                               consequence=AnalysisConsequence.none))
  package = store.loadPackage(code).model_copy(deep=True)
  package.trial.objective = "Something else"
  with pytest.raises(EditRefused, match="archive"):
    store.editPackage(code, package)
  editing = store.editing(code)
  assert editing.state.archivedOn == datetime.date(2026, 6, 1)
  assert [area for area, shown in editing.areas.items() if shown.lock is None] == []
  assert {shown.lock.key for shown in editing.areas.values()} == {"editing.refused.archived"}


def testTheArchiveIsTheArchivistsAndNotTheTrialManagers(store):
  archived(store)
  for userName, roleCode in (("tia", "trialManager"), ("ari", "archivist"), ("ada", "administrator")):
    store.createAccount(userName, userName.title(), None, password)
    store.assignRole(RoleAssignment(roleCode=roleCode, scope="server" if roleCode == "administrator" else f"place:{standardPath}", userName=userName))
  store.setSetting("server", "identity.signInMode", "accounts")

  def acting(userName):
    _, token = store.signIn(userName, password, "web")
    return store.actingAs(store.actorForSession(token, "web"))

  tia, ari = acting("tia"), acting("ari")
  assert Permission.manageArchive not in tia.permissionsAt(f"trial:{code}")
  with pytest.raises(NotPermitted, match="tia may not manageArchive"):
    tia.takeOutOfArchive(code, "I want to fix a value")
  with pytest.raises(NotPermitted, match="ari may not enterValues"):
    ari.recordValues(code, "YIELD", yields(store))
  assert ari.archiveOf(code).rawDataAt == "Cabinet 3, shelf B"
  ari.takeOutOfArchive(code, "The study director asked for a correction")
  assert ari.archiveOf(code) is None


def testTakingATrialOutOfTheArchiveNeedsAReasonAndFreesTheRecord(store):
  store.setSetting(f"trial:{code}", "editing.values", "always")
  archived(store)
  with pytest.raises(ArchiveError, match="recorded with the reason for it"):
    store.takeOutOfArchive(code, " ")
  was = store.takeOutOfArchive(code, "A transcription error in plot 4")
  assert was.rawDataAt == "Cabinet 3, shelf B" and store.archiveOf(code) is None
  [event] = [one for one in store.auditEvents(limit=200) if one.action == "archive.take"]
  assert event.detail["reason"] == "A transcription error in plot 4" and event.detail["rawDataAt"] == "Cabinet 3, shelf B"
  changed = store.recordValues(code, "YIELD", [Observation(plotNumber=plots(store)[0], assessmentCode="YIELD", value=4321.0)])
  assert changed == 1
  with pytest.raises(ArchiveError, match="is not in the archive"):
    store.takeOutOfArchive(code, "again")


def testWhatLeavesTheArchiveIsRecordedUntilItComesBack(store, clock):
  with pytest.raises(ArchiveError, match="is not in the archive, so nothing is taken out of it"):
    store.recordRemoval(code, "The yield sheets", "An audit", "Dana Okafor")
  archived(store)
  for item, reason, who in (("", "An audit", "Dana"), ("The yield sheets", "", "Dana"), ("The yield sheets", "An audit", " ")):
    with pytest.raises(ArchiveError, match="what leaves the archive is recorded with"):
      store.recordRemoval(code, item, reason, who)
  removal = store.recordRemoval(code, "The yield sheets", "An audit of the study", "Dana Okafor")
  assert (removal.item, removal.reason, removal.takenBy) == ("The yield sheets", "An audit of the study", "Dana Okafor")
  assert removal.takenAt == start and removal.returnedAt is None and removal.out
  assert [one.removalID for one in store.archiveRemovals(code, outOnly=True)] == [removal.removalID]
  assert [entry.out for entry in store.archiveIndex()] == [1]
  clock.moment = start + datetime.timedelta(days=3)
  back = store.returnToArchive(code, removal.removalID)
  assert back.returnedAt == clock.moment and not back.out
  assert store.archiveRemovals(code, outOnly=True) == [] and [entry.out for entry in store.archiveIndex()] == [0]
  with pytest.raises(ArchiveError, match="came back on 2026-06-04 already"):
    store.returnToArchive(code, removal.removalID)
  with pytest.raises(ArchiveError, match=f"trial '{code}' has no removal 9999"):
    store.returnToArchive(code, 9999)


def testTheIndexNamesTheStudyDirectorTheDaysAndWhatIsHeld(store):
  store.createAccount("dee", "Dee", None, password)
  store.assignRole(RoleAssignment(roleCode="trialManager", scope=f"place:{standardPath}", userName="dee"))
  store.handOver(code, "dee")
  store.recordValues(code, "YIELD", yields(store))
  store.recordDeviation(code, DeviationFacts(kind=DeviationKind.other, noticedOn="2026-05-02", noticedBy="Lee",
                                             description="A sprayer nozzle was blocked", extent=DeviationExtent.trial,
                                             consequence=AnalysisConsequence.none))
  store.signOff(code, "YIELD", "Looked over")
  store.keepAnalysis(code, "For the report")
  store.closeTrial(code, closedDay)
  store.archiveTrial(code, "Cabinet 3, shelf B", "Cabinet 3, folder 11", "Two grain samples")
  [entry] = store.archiveIndex()
  assert (entry.trialCode, entry.title, entry.studyDirector) == (code, "Fungicide efficacy on winter wheat", "dee")
  assert (entry.site, entry.crop, entry.season) == ("North Field", "Wheat", "2025 Spring")
  assert (entry.firstWorkOn, entry.lastWorkOn) == (datetime.date(2026, 3, 2), datetime.date(2026, 5, 11))
  assert (entry.closedOn, entry.archivedAt) == (closedDay, start)
  assert (entry.rawDataAt, entry.reportAt, entry.alsoHeld) == ("Cabinet 3, shelf B", "Cabinet 3, folder 11", "Two grain samples")
  assert entry.values == len(plots(store)) and entry.deviations == 1 and entry.signOffs == 1 and entry.analyses == 1
  assert (entry.attachments, entry.receivedFiles, entry.out) == (0, 0, 0)


def testAnArchivedTrialIsNeitherPrunedNorDeletedNorReopened(store, clock):
  store.setSetting("server", "retention.trialRecords", "keepUntilClosed:P1D")
  archived(store)
  clock.moment = start + datetime.timedelta(days=400)
  assert store.previewPruning().lines == []
  with pytest.raises(ArchiveError, match="is in the archive and is not deleted"):
    store.deleteTrial(code)
  with pytest.raises(ArchiveError, match="is in the archive and stays closed"):
    store.reopenTrial(code)
  store.takeOutOfArchive(code, "The retention period is over")
  assert [line.scope for line in store.previewPruning().lines] == [f"trial:{code}"]


def testAClosedTrialThatIsNotArchivedIsStillPruned(store, clock):
  store.setSetting("server", "retention.trialRecords", "keepUntilClosed:P1D")
  store.closeTrial(code, closedDay)
  clock.moment = start + datetime.timedelta(days=400)
  assert [line.scope for line in store.previewPruning().lines] == [f"trial:{code}"]


def pageOf(response):
  return response.get_data(as_text=True)


def testTheArchivePageAndItsIndexFileShowWhatIsHeld(store, location):
  archived(store)
  store.recordRemoval(code, "The yield sheets", "An audit of the study", "Dana Okafor")
  client = createApp(location).test_client()
  page = pageOf(client.get("/archive"))
  assert english.text("web.archive.intro") in page and english.text("web.archive.nothing") not in page
  for shown in (code, "Fungicide efficacy on winter wheat", "Cabinet 3, shelf B", "Cabinet 3, folder 11", "Two grain samples"):
    assert shown in page
  answer = client.get("/archive.csv")
  assert answer.headers["Content-Disposition"] == "attachment; filename=archiveIndex.csv"
  rows = list(csv.reader(io.StringIO(answer.get_data(as_text=True).lstrip("﻿"))))
  assert rows[0][:3] == [english.text("web.archive.column.code"), english.text("web.archive.column.title"), english.text("web.archive.column.studyDirector")]
  assert rows[1][0] == code and rows[1][10] == "Cabinet 3, shelf B" and rows[1][-1] == "1"
  assert len(rows) == 2

  trialPage = pageOf(client.get(f"/trials/{code}/archive"))
  assert english.text("web.archive.trial.inArchive") in trialPage and "Dana Okafor" in trialPage
  assert english.text("web.archive.trial.markReturned") in trialPage


def testTheTrialArchivePageTakesItsPermissions(store, location):
  store.closeTrial(code, closedDay)
  for userName, roleCode in (("tia", "trialManager"), ("ari", "archivist"), ("ada", "administrator")):
    store.createAccount(userName, userName.title(), None, password)
    store.assignRole(RoleAssignment(roleCode=roleCode, scope="server" if roleCode == "administrator" else f"place:{standardPath}", userName=userName))
  store.setSetting("server", "identity.signInMode", "accounts")

  def signedIn(userName):
    client = createApp(location).test_client()
    assert client.post("/signin", data={"userName": userName, "password": password}, headers=origin).status_code == 302
    return client

  tia, ari = signedIn("tia"), signedIn("ari")
  address = f"/trials/{code}/archive"
  assert english.text("web.archive.trial.put") not in pageOf(tia.get(address))
  refused = tia.post(address, data={"asked": "put", "rawDataAt": "Cabinet 3"}, headers=origin)
  assert refused.status_code == 403 and '<span class="code">manageArchive</span>' in pageOf(refused)
  assert store.archiveOf(code) is None
  assert english.text("web.archive.trial.put") in pageOf(ari.get(address))
  assert ari.post(address, data={"asked": "put", "rawDataAt": "Cabinet 3", "reportAt": "Folder 11"}, headers=origin).status_code == 302
  assert store.archiveOf(code).rawDataAt == "Cabinet 3"
  assert ari.post(address, data={"asked": "removal", "item": "The sheets", "reason": "An audit", "takenBy": "Dana"},
                  headers=origin).status_code == 302
  [removal] = store.archiveRemovals(code)
  assert ari.post(address, data={"asked": "return", "removalID": removal.removalID}, headers=origin).status_code == 302
  assert store.archiveRemovals(code, outOnly=True) == []
  problem = ari.post(address, data={"asked": "take", "reason": ""}, headers=origin)
  assert problem.status_code == 400 and "recorded with the reason for it" in pageOf(problem)
  assert ari.post(address, data={"asked": "take", "reason": "A correction"}, headers=origin).status_code == 302
  assert store.archiveOf(code) is None


def testTheIndexShowsOnlyTheTrialsSomeoneMaySee(store, location, validPackageDict):
  other = copy.deepcopy(withDays(validPackageDict))
  other["trial"]["trialCode"] = "OTHER-1"
  store.addPlace("station/trials", "other", "Other study")
  store.addPackage(TrialPackage.model_validate(other), "station/trials/other")
  archived(store)
  store.closeTrial("OTHER-1", closedDay)
  store.archiveTrial("OTHER-1", "Cabinet 9")
  store.createAccount("vic", "Vic", None, password)
  store.assignRole(RoleAssignment(roleCode="viewer", scope=f"place:{standardPath}", userName="vic"))
  store.createAccount("ada", "Ada", None, password)
  store.assignRole(RoleAssignment(roleCode="administrator", scope="server", userName="ada"))
  store.setSetting("server", "identity.signInMode", "accounts")
  _, token = store.signIn("vic", password, "web")
  vic = store.actingAs(store.actorForSession(token, "web"))
  assert [entry.trialCode for entry in vic.archiveIndex()] == [code]
  assert [entry.trialCode for entry in store.archiveIndex()] == [code, "OTHER-1"]


def testTheArchiveCommandsRecordAndListAndRelease(store, location, capsys):
  store.closeTrial(code, closedDay)
  assert main(["archive", location, code, "Cabinet 3, shelf B", "--report", "Folder 11", "--also-held", "Two grain samples"]) == 0
  assert "is in the archive; its raw data is held at Cabinet 3, shelf B" in capsys.readouterr().out
  assert main(["archive-index", location]) == 0
  line = capsys.readouterr().out.strip()
  assert line.split("\t")[:3] == [code, "Fungicide efficacy on winter wheat", "-"]
  assert "Cabinet 3, shelf B" in line and "Folder 11" in line
  assert main(["unarchive", location, code, "A correction"]) == 0
  assert "is out of the archive" in capsys.readouterr().out
  assert main(["archive-index", location]) == 0
  assert capsys.readouterr().out.strip() == "(the archive is empty)"


def testTheAPIAnswersTheIndexAndOneTrial(store, location):
  archived(store)
  store.recordRemoval(code, "The yield sheets", "An audit of the study", "Dana Okafor")
  client = createApp(location).test_client()
  [entry] = client.get("/api/v1/archive").get_json()
  assert entry["trialCode"] == code and entry["rawDataAt"] == "Cabinet 3, shelf B" and entry["out"] == 1
  one = client.get(f"/api/v1/trials/{code}/archive").get_json()
  assert one["archived"]["reportAt"] == "Cabinet 3, folder 11"
  assert [removal["item"] for removal in one["removals"]] == ["The yield sheets"]
  document = client.get("/api/v1/openapi.json").get_json()
  assert "/archive" in document["paths"] and "/trials/{trialCode}/archive" in document["paths"]


def testClosingAndHoldingStillWorkBesideTheArchive(store):
  store.closeTrial(code, closedDay)
  hold = store.holdTrial(code, "A question from the auditor")
  store.archiveTrial(code, "Cabinet 3, shelf B")
  assert [one.reason for one in store.holdsOn(code)] == ["A question from the auditor"]
  store.releaseHold(code, "The question is answered", hold.holdID)
  assert store.holdsOn(code) == [] and store.archiveOf(code) is not None
  store.takeOutOfArchive(code, "A correction")
  store.reopenTrial(code)
  with pytest.raises(ArchiveError, match="is not closed, so it is not archived"):
    store.archiveTrial(code, "Cabinet 3, shelf B")


def testTheAPIClosesArchivesAndTakesOutOneTrial(store, location):
  """What the command line does at the end of a trial's life, an institution's own system does too."""
  client = createApp(location).test_client()
  closed = client.post(f"/api/v1/trials/{code}/closed", json={"closedOn": closedDay.isoformat()})
  assert closed.status_code == 200 and closed.get_json() == {"trialCode": code, "closedOn": closedDay.isoformat()}
  assert store.closedOn(code) == closedDay
  put = client.post(f"/api/v1/trials/{code}/archive", json={"rawDataAt": "Cabinet 3, shelf B", "reportAt": "Folder 11"})
  assert put.status_code == 201 and put.get_json()["rawDataAt"] == "Cabinet 3, shelf B"
  assert client.delete(f"/api/v1/trials/{code}/closed").status_code == 400, "an archived trial stays closed"
  out = client.delete(f"/api/v1/trials/{code}/archive", json={"reason": "A correction"})
  assert out.status_code == 200 and out.get_json()["rawDataAt"] == "Cabinet 3, shelf B"
  assert client.get(f"/api/v1/trials/{code}/archive").get_json()["archived"] is None
  assert [one.detail["reason"] for one in store.auditEvents(limit=50) if one.action == "archive.take"] == ["A correction"]
  reopened = client.delete(f"/api/v1/trials/{code}/closed")
  assert reopened.status_code == 200 and store.closedOn(code) is None
  document = client.get("/api/v1/openapi.json").get_json()
  assert "/trials/{trialCode}/closed" in document["paths"]


def testTheAPISaysWhatToConfirmWhenALaboratoryHasNotReported(store, location):
  from testSamples import sampleOf, submissionOf
  store.takeSamples(code, [sampleOf(plotNumber=plots(store)[0], assessmentCodes=["YIELD"])])
  store.submitSamples(code, submissionOf())
  client = createApp(location).test_client()
  asked = client.post(f"/api/v1/trials/{code}/closed", json={"closedOn": closedDay.isoformat()})
  assert asked.status_code == 409 and asked.get_json()["confirm"] == ["samplesAwaited"]
  assert "has not reported on L-1" in asked.get_json()["error"]
  assert store.closedOn(code) is None
  again = client.post(f"/api/v1/trials/{code}/closed",
                      json={"closedOn": closedDay.isoformat(), "confirm": ["samplesAwaited"]})
  assert again.status_code == 200 and store.closedOn(code) == closedDay
