# SPDX-License-Identifier: Apache-2.0
"""A trial goes to a server and comes back whole, or not at all."""

import threading

import pytest

from analysisDocuments import codes, documentOf
from openfurrow.cli.main import main
from openfurrow.config import defaultConfig
from openfurrow.i18n import translatorFor
from openfurrow.identity import Actor, RoleAssignment
from openfurrow.schema import DeviationFacts, Observation
from openfurrow.schema.deviation import Withdrawal
from openfurrow.service import createApp
from openfurrow.service.runner import makeServer
from openfurrow.workspace import Workspace
from storeHelpers import standardPath, standardStudy

password = "a long enough password"
english = translatorFor("en-US")


@pytest.fixture
def laptop(newStore):
  workspace = Workspace.create(newStore("laptop"), Actor.operator("test"))
  workspace.addDocument(documentOf({"designType": "rcbd", "replications": 3}, treatments=codes), standardStudy(workspace))
  workspace.addAttachment("KIT-1", "leaf.txt", b"a leaf", "A leaf")
  workspace.keepAnalysis("KIT-1", "First")
  yield workspace
  workspace.close()


@pytest.fixture
def server(newStore, monkeypatch):
  location = newStore("server")
  workspace = Workspace.create(location, Actor.operator("test"))
  standardStudy(workspace)
  for name, role in (("mia", "trialManager"), ("vic", "viewer")):
    workspace.createAccount(name, name.title(), None, password)
    workspace.assignRole(RoleAssignment(roleCode=role, scope="server", userName=name))
  workspace.createAccount("ada", "Ada", None, password)
  workspace.assignRole(RoleAssignment(roleCode="administrator", scope="server", userName="ada"))
  workspace.setSetting("server", "identity.signInMode", "accounts")
  tokens = {name: workspace.actingAs(workspace.actorForSession(workspace.signIn(name, password, "web")[1], "web")).issueAPIToken("laptop", 7) for name in ("mia", "vic")}
  config = defaultConfig()
  running = makeServer(createApp(location), config.model_copy(update={"service": config.service.model_copy(update={"port": 0})}))
  threading.Thread(target=running.run, daemon=True).start()
  monkeypatch.setenv("OPENFURROW_TOKEN", tokens["mia"] if isinstance(tokens["mia"], str) else tokens["mia"][1])
  yield workspace, f"http://127.0.0.1:{running.port}", tokens
  running.stop()
  workspace.close()


def said(capsys, *arguments):
  code = main(list(arguments))
  shown = capsys.readouterr()
  return code, shown.out + shown.err


def testATrialArrivesWithItsHistoryFilesAndAnalysesAndIsNotSentTwice(laptop, server, newStore, capsys):
  there, address, _ = server
  code, told = said(capsys, "send", newStore("laptop"), "KIT-1", address, "--place", standardPath)
  assert code == 0 and "its content hash there is the one here" in told
  assert there.contentHashFor("KIT-1") == laptop.contentHashFor("KIT-1") and there.placeOf("KIT-1") == standardPath
  assert [run.note for run in there.analysisRuns("KIT-1")] == ["First"] and [one.caption for one in there.attachments("KIT-1")] == ["A leaf"]
  assert "has 'KIT-1' as it is here already" in said(capsys, "send", newStore("laptop"), "KIT-1", address)[1]
  there.recordValues("KIT-1", "YIELD", [Observation(plotNumber=101, assessmentCode="YIELD", value=99.0)])
  code, told = said(capsys, "send", newStore("laptop"), "KIT-1", address)
  assert code == 1 and "has another 'KIT-1'" in told and there.loadObservations("KIT-1") != laptop.loadObservations("KIT-1")


def testATrialIsFetchedWholeIntoAnotherStore(laptop, server, newStore, capsys):
  there, address, _ = server
  said(capsys, "send", newStore("laptop"), "KIT-1", address, "--place", standardPath)
  another = Workspace.create(newStore("another"), Actor.operator("test"))
  standardStudy(another)
  assert said(capsys, "fetch", newStore("another"), "KIT-1", address, "--place", standardPath)[0] == 0
  assert another.contentHashFor("KIT-1") == laptop.contentHashFor("KIT-1") and len(another.valueHistory("KIT-1")) == len(laptop.valueHistory("KIT-1"))
  code, told = said(capsys, "fetch", newStore("another"), "NOPE", address)
  assert code == 1 and "has no trial 'NOPE' that you may see" in told
  another.close()


def testWhatTheServerDoesNotAllowIsSaid(laptop, server, newStore, capsys, monkeypatch):
  _, address, tokens = server
  monkeypatch.setenv("OPENFURROW_TOKEN", tokens["vic"] if isinstance(tokens["vic"], str) else tokens["vic"][1])
  code, told = said(capsys, "send", newStore("laptop"), "KIT-1", address, "--place", standardPath)
  assert code == 1 and "refused:" in told and "manageTrials" in told
  monkeypatch.setenv("OPENFURROW_TOKEN", "wrong")
  assert "refused:" in said(capsys, "send", newStore("laptop"), "KIT-1", address)[1]
  assert "not sent over plain HTTP" in said(capsys, "send", newStore("laptop"), "KIT-1", "http://trials.example.edu")[1]
  assert "cannot be reached" in said(capsys, "send", newStore("laptop"), "KIT-1", "http://127.0.0.1:9")[1]
  assert "is not a server's address" in said(capsys, "send", newStore("laptop"), "KIT-1", "trials.example.edu")[1]


@pytest.fixture
def desk(newStore, server, capsys):
  """A store of someone's own with the trial of the server's store, neither holding a value yet."""
  there, address, _ = server
  workspace = Workspace.create(newStore("desk"), Actor.operator("test"))
  workspace.addDocument(documentOf({"designType": "rcbd", "replications": 3}, treatments=codes, without=range(10 ** 6)), standardStudy(workspace))
  assert said(capsys, "send", newStore("desk"), "KIT-1", address, "--place", standardPath)[0] == 0
  yield workspace, there, address, newStore("desk")
  workspace.close()


def valuesIn(workspace, plots, value=None):
  """A value on each of the plots named, so that two stores hold different parts of one trial."""
  workspace.recordValues("KIT-1", "YIELD", [Observation(plotNumber=number, assessmentCode="YIELD", value=float(number if value is None else value)) for number in plots])


def testTheValuesOfOneTrialInTwoStoresAreBroughtTogether(desk, capsys):
  here, there, address, path = desk
  valuesIn(here, [101, 102])
  valuesIn(there, [103, 201])
  code, told = said(capsys, "merge", path, "KIT-1", address)
  assert code == 0 and "2 values added, 0 already the same, 0 disagreed about" in told
  assert {one.plotNumber: one.value for one in here.loadObservations("KIT-1")} == {101: 101.0, 102: 102.0, 103: 103.0, 201: 201.0}
  told = {one.plotNumber: (one.source.value, one.reason) for one in here.valueHistory("KIT-1", "YIELD")}
  assert told[103] == ("merged", f"merged from {address}") and told[101] == ("entered", None), "a merged value says where it came from"
  code, told = said(capsys, "merge", path, "KIT-1", address)
  assert code == 0 and "0 values added, 2 already the same" in told


def testWhereTheTwoDisagreeNothingIsOverwritten(desk, capsys):
  here, there, address, path = desk
  valuesIn(here, [101, 102])
  valuesIn(there, [102, 103], value=7.5)
  code, told = said(capsys, "merge", path, "KIT-1", address)
  assert code == 1 and "1 values added, 0 already the same, 1 disagreed about" in told
  assert "plot 102 YIELD: here 102.0, there 7.5" in told
  assert {one.plotNumber: one.value for one in here.loadObservations("KIT-1")} == {101: 101.0, 102: 102.0, 103: 7.5}, "what is here stays, and what is only there comes in"


def deerInThePlot(number=101):
  return DeviationFacts(kind="plotLostOrDamaged", noticedOn="2026-06-09", noticedBy="Field lead", description=f"Deer in plot {number}", extent="plots",
                        plotNumbers=[number], consequence="valuesExcluded", excludedAssessmentCodes=["YIELD"])


def testADeviationOnlyOneStoreRecordsComesInWithTheValues(desk, capsys):
  here, there, address, path = desk
  valuesIn(there, [101])
  there.recordDeviation("KIT-1", deerInThePlot())
  here.recordDeviation("KIT-1", deerInThePlot(102))
  code, told = said(capsys, "merge", path, "KIT-1", address)
  assert code == 0 and "deviations: 1 brought in, 0 already the same" in told
  carried = [one for one in here.deviations("KIT-1") if one.description == "Deer in plot 101"]
  assert [one.number for one in here.deviations("KIT-1")] == [1, 2], "what comes in is numbered after what is here"
  assert len(carried) == 1 and carried[0].number == 2 and carried[0].plotNumbers == [101]
  assert [one.description for one in there.deviations("KIT-1")] == ["Deer in plot 101"], "nothing goes the other way"
  [event] = [one for one in here.auditEvents("trial:KIT-1") if one.action == "deviation.merge"]
  assert event.detail["deviation"]["description"] == "Deer in plot 101" and event.detail["from"] == address
  assert "deviations: 0 brought in, 1 already the same" in said(capsys, "merge", path, "KIT-1", address)[1]


def testADeviationWithdrawnInOneStoreOnlyIsLeftToAPerson(desk, capsys):
  here, there, address, path = desk
  there.recordDeviation("KIT-1", deerInThePlot())
  assert said(capsys, "merge", path, "KIT-1", address)[0] == 0
  there.withdrawDeviation("KIT-1", 1, Withdrawal(withdrawnOn="2026-06-10", withdrawnBy="Field lead", reason="It was a hare"))
  code, told = said(capsys, "merge", path, "KIT-1", address)
  assert code == 1 and "withdrawn there only" in told and "deviation 1 here, 1 there" in told
  assert here.deviations("KIT-1")[0].withdrawal is None, "a withdrawal is not carried over a person's head"


def testAnotherTrialOfTheSameCodeIsRefused(desk, newStore, capsys):
  here, there, address, path = desk
  valuesIn(here, [101])
  there.editPackage("KIT-1", there.loadPackage("KIT-1").model_copy(update={"trial": there.loadPackage("KIT-1").trial.model_copy(update={"title": "Another trial"})}))
  code, told = said(capsys, "merge", path, "KIT-1", address)
  assert code == 0, "a title is no part of what the two must share"
  bigger = Workspace.create(newStore("bigger"), Actor.operator("test"))
  bigger.addDocument(documentOf({"designType": "rcbd", "replications": 4}, treatments=codes, without=range(10 ** 6)), standardStudy(bigger))
  there.deleteTrial("KIT-1")
  assert said(capsys, "send", newStore("bigger"), "KIT-1", address, "--place", standardPath)[0] == 0
  code, told = said(capsys, "merge", path, "KIT-1", address)
  assert code == 1 and "is not the same trial in the two stores" in told and "nothing was merged" in told
  assert [one.plotNumber for one in here.loadObservations("KIT-1")] == [101]
  bigger.close()


def testAStoreWithNoNetworkMergesFromABundle(desk, tmp_path, capsys):
  here, there, address, path = desk
  valuesIn(here, [101])
  valuesIn(there, [102])
  bundle = tmp_path / "carried.openfurrow.zip"
  bundle.write_bytes(there.bundleFor("KIT-1"))
  code, told = said(capsys, "merge", path, "KIT-1", "--bundle", str(bundle))
  assert code == 0 and f"Merged 'KIT-1' from {bundle.name}: 1 values added" in told
  assert {one.plotNumber: one.value for one in here.loadObservations("KIT-1")} == {101: 101.0, 102: 102.0}
  assert [one.source.value for one in here.valueHistory("KIT-1", "YIELD") if one.plotNumber == 102] == ["merged"]
  code, told = said(capsys, "merge", path, "KIT-1", address, "--bundle", str(bundle))
  assert code == 1 and "a server's address or --bundle" in told
  assert said(capsys, "merge", path, "KIT-1")[0] == 1


def pageOf(response):
  return response.get_data(as_text=True)


def tokenOf(tokens, name):
  held = tokens[name]
  return held if isinstance(held, str) else held[1]


def testThePageSendsFetchesAndMergesOneTrial(desk, server, laptop, newStore, capsys):
  mine, there, address, location = desk
  token = tokenOf(server[2], "mia")
  client = createApp(location).test_client()
  origin = {"Origin": "http://localhost"}
  page = pageOf(client.get("/trials/KIT-1/transfer"))
  assert english.text("web.transfer.intro") in page and mine.contentHashFor("KIT-1") in page
  assert english.text("web.transfer.send") in page and english.text("web.transfer.merge") in page

  already = client.post("/trials/KIT-1/transfer", data={"asked": "send", "server": address, "token": token}, headers=origin)
  assert already.status_code == 200
  assert english.text("web.transfer.already", server=address, hash=mine.contentHashFor("KIT-1")[:12]) in pageOf(already)

  valuesIn(there, [101, 102])
  merged = client.post("/trials/KIT-1/transfer", data={"asked": "merge", "server": address, "token": token}, headers=origin)
  assert merged.status_code == 200
  assert english.text("web.transfer.merged", added=english.integer(2), same=english.integer(0), disagreed=english.integer(0)) in pageOf(merged)
  assert len(mine.loadObservations("KIT-1")) == 2

  valuesIn(there, [103], value=7)
  valuesIn(mine, [103], value=9)
  disagreed = pageOf(client.post("/trials/KIT-1/transfer", data={"asked": "merge", "server": address, "token": token}, headers=origin))
  assert english.text("web.transfer.disagreements") in disagreed and "plot 103" in disagreed

  refused = client.post("/trials/KIT-1/transfer", data={"asked": "nothing", "server": address, "token": token}, headers=origin)
  assert refused.status_code == 400 and "is not something this page does" in pageOf(refused)
  noServer = client.post("/trials/KIT-1/transfer", data={"asked": "send", "server": "", "token": token}, headers=origin)
  assert noServer.status_code == 400 and "named by its address" in pageOf(noServer)


def testThePageMergesABundleCarriedOnAStick(desk, tmp_path, capsys):
  mine, there, address, location = desk
  valuesIn(there, [101, 102, 103])
  bundle = tmp_path / "trial.zip"
  there.exportBundle("KIT-1", str(bundle))
  client = createApp(location).test_client()
  answer = client.post("/trials/KIT-1/transfer", data={
    "asked": "merge", "bundle": (bundle.open("rb"), "trial.zip")}, headers={"Origin": "http://localhost"})
  assert answer.status_code == 200
  assert english.text("web.transfer.merged", added=english.integer(3), same=english.integer(0), disagreed=english.integer(0)) in pageOf(answer)
  assert len(mine.loadObservations("KIT-1")) == 3
  assert [one.source.value for one in mine.valueHistory("KIT-1")] == ["merged"] * 3


def testThePageTakesTheRightToAddTrialsOrEnterValues(desk, newStore):
  mine, there, address, location = desk
  mine.createAccount("vic", "Vic", None, password)
  mine.assignRole(RoleAssignment(roleCode="viewer", scope="server", userName="vic"))
  mine.createAccount("ada", "Ada", None, password)
  mine.assignRole(RoleAssignment(roleCode="administrator", scope="server", userName="ada"))
  mine.setSetting("server", "identity.signInMode", "accounts")
  client = createApp(location).test_client()
  assert client.post("/signin", data={"userName": "vic", "password": password}, headers={"Origin": "http://localhost"}).status_code == 302
  page = pageOf(client.get("/trials/KIT-1/transfer"))
  assert english.text("web.transfer.notYours") in page and english.text("web.transfer.send") not in page
  refused = client.post("/trials/KIT-1/transfer", data={"asked": "send", "server": address}, headers={"Origin": "http://localhost"})
  assert refused.status_code == 403 and "manageTrials" in pageOf(refused)
