# SPDX-License-Identifier: Apache-2.0
"""A trial run blind: whoever rates its plots is not told which treatment each has."""

import json
import pathlib

import pytest

from analysisDocuments import codes, documentOf
from openfurrow import TrialDocument, Workspace, contentHash
from openfurrow.i18n import translatorFor
from openfurrow.identity import Actor, RoleAssignment
from openfurrow.identity.model import ActorKind, Permission, builtInRoles
from openfurrow.schema.trialPackage import Knowledge
from openfurrow.service import createApp
from openfurrow.workspace import NotPermitted
from administrationHelpers import password, signedIn, text
from storeHelpers import standardStudy

english = translatorFor("en-US")
trialCode = "BLIND-1"


def blindDocument(knowledge=Knowledge.blind):
  plain = documentOf({"designType": "rcbd", "replications": 3, "fieldMap": {"plotsAcross": 4}}, treatments=codes)
  stated = plain.package.model_dump(mode="json")
  stated["trial"]["trialCode"] = trialCode
  stated["trial"]["assessmentKnowledge"] = knowledge.value
  return plain.model_copy(update={"package": plain.package.model_validate(stated)})


def served(newStore, knowledge=Knowledge.blind, name="blind"):
  """A trial in a store, with a signed-in data collector's client and the operator's workspace."""
  location = newStore(name)
  workspace = Workspace.create(location, Actor.operator("t"))
  workspace.addDocument(blindDocument(knowledge), standardStudy(workspace))
  account = workspace.createAccount("rater", "A rater", password="aLongEnoughPassword1")
  workspace.assignRole(RoleAssignment(userName="rater", roleCode="dataCollector", scope="server"))
  rater = Workspace.open(location).actingAs(
    Actor(kind=ActorKind.account, accountID=account.accountID, userName=account.userName, surface="web"))
  return workspace, rater


def testTheCollectorAloneLacksTheAllocationPermission():
  held = {code: Permission.seeAllocation in role.permissions for code, role in builtInRoles.items()}
  assert held == {"viewer": True, "dataCollector": False, "analyst": True, "trialManager": True,
                  "archivist": True, "qualityAssurance": True, "administrator": True}


def testATrialIsOpenUnlessItSaysOtherwise():
  document = documentOf({"designType": "rcbd", "replications": 3}, treatments=codes)
  assert document.package.trial.assessmentKnowledge is Knowledge.open
  blind = blindDocument()
  assert blind.package.trial.assessmentKnowledge is Knowledge.blind
  assert TrialDocument.model_validate(blind.model_dump(mode="json")).package.trial.assessmentKnowledge is Knowledge.blind
  assert contentHash(blind) != contentHash(blind.model_copy(update={"package": blindDocument(Knowledge.open).package}))


def testWhoeverRatesABlindTrialIsShownNoAllocation(newStore):
  workspace, rater = served(newStore)
  assert workspace.showsAllocation(trialCode) and not rater.showsAllocation(trialCode)
  assert rater.layoutFor(trialCode).plots[0].treatmentCode
  with pytest.raises(NotPermitted):
    rater.buildReport(trialCode)
  assert workspace.buildReport(trialCode)
  workspace.close()
  rater.close()


def testAnOpenTrialIsShownToEveryone(newStore):
  workspace, rater = served(newStore, Knowledge.open)
  assert workspace.showsAllocation(trialCode) and rater.showsAllocation(trialCode)
  assert rater.buildReport(trialCode)
  workspace.close()
  rater.close()


def testTheReportOfABlindTrialSaysSo(newStore):
  workspace, rater = served(newStore)
  assert english.text("report.blind.statement") in workspace.buildReport(trialCode)
  workspace.close()
  rater.close()
  elsewhere, _ = served(newStore, Knowledge.open, "blindOpen")
  assert english.text("report.blind.statement") not in elsewhere.buildReport(trialCode)
  elsewhere.close()


def pagesFor(newStore, knowledge=Knowledge.blind, name="blindPages"):
  """The store, the operator's workspace, and a signed-in rater and analyst."""
  location = newStore(name)
  operator = Workspace.create(location)
  standardStudy(operator)
  operator.addDocument(blindDocument(knowledge), "station/trials/study")
  for userName, roleCode in (("admin", "administrator"), ("rater", "dataCollector"), ("looker", "analyst")):
    operator.createAccount(userName, userName.title(), None, password)
    operator.assignRole(RoleAssignment(roleCode=roleCode, scope="server", userName=userName))
  operator.setSetting("server", "identity.signInMode", "accounts")
  return location, operator, signedIn(location, "rater"), signedIn(location, "looker")


def testTheCollectionPageCarriesNoAllocationToARaterOfABlindTrial(newStore):
  _, operator, rater, looker = pagesFor(newStore)
  page = text(rater.get(f"/trials/{trialCode}/collect"))
  assert english.text("web.collect.hidden") in page
  carried = json.loads(rater.get(f"/trials/{trialCode}/collect/data").get_data())
  assert carried["treatments"] == {} and "treatment" not in carried["facts"]
  assert {plot["treatment"] for plot in carried["plots"]} == {None}
  assert "block" in carried["facts"] and {plot["plot"] for plot in carried["plots"]}

  shown = json.loads(looker.get(f"/trials/{trialCode}/collect/data").get_data())
  assert shown["treatments"] and "treatment" in shown["facts"]
  assert {plot["treatment"] for plot in shown["plots"]} == {"UTC", "a-1", "a_1", chr(66) + chr(34) + chr(50)}
  operator.close()


def testTheEntryTableAndTheMapCarryNoAllocationToARater(newStore):
  _, operator, rater, looker = pagesFor(newStore)
  entry = text(rater.get(f"/trials/{trialCode}/entry?assessment=YIELD"))
  assert "UTC" not in entry and "101" in entry
  assert "UTC" in text(looker.get(f"/trials/{trialCode}/entry?assessment=YIELD"))
  for address in (f"/trials/{trialCode}", f"/trials/{trialCode}/map"):
    assert "UTC" not in text(rater.get(address)), address
    assert "UTC" in text(looker.get(address)), address
  assert english.text("web.trial.blind") in text(looker.get(f"/trials/{trialCode}"))
  operator.close()


def testTheLabelsSignsAndTourCarryNoAllocationToARater(newStore):
  _, operator, rater, looker = pagesFor(newStore)
  for address in (f"/trials/{trialCode}/labels?treatments=shown", f"/trials/{trialCode}/signs",
                  f"/trials/{trialCode}/tour"):
    page = text(rater.get(address))
    assert "UTC" not in page, address
    assert english.text("web.labels.withTreatments") not in page, address
  assert "UTC" in text(looker.get(f"/trials/{trialCode}/labels?treatments=shown"))
  assert english.text("web.labels.blind") in text(looker.get(f"/trials/{trialCode}/signs"))
  operator.close()


def bearerFor(operator, userName):
  _, session = operator.signIn(userName, password, "test")
  acting = operator.actingAs(operator.actorForSession(session, "test"))
  return {"Authorization": f"Bearer {acting.issueAPIToken('script', 1)}"}


def testTheWholeTrialIsRefusedToARaterOverTheAPI(newStore):
  location, operator, _, _ = pagesFor(newStore, name="blindApi")
  api = createApp(location).test_client()
  asRater, asLooker = bearerFor(operator, "rater"), bearerFor(operator, "looker")
  for address in (f"/api/v1/trials/{trialCode}/layout", f"/api/v1/trials/{trialCode}/document",
                  f"/api/v1/trials/{trialCode}/report", f"/api/v1/trials/{trialCode}/analysis/YIELD"):
    assert api.get(address, headers=asRater).status_code == 403, address
    assert api.get(address, headers=asLooker).status_code == 200, address
  assert api.get(f"/api/v1/trials/{trialCode}/observations", headers=asRater).status_code == 200
  operator.close()


def testAnOpenTrialShowsItsAllocationToARater(newStore):
  location, operator, rater, _ = pagesFor(newStore, Knowledge.open, "blindPagesOpen")
  carried = json.loads(rater.get(f"/trials/{trialCode}/collect/data").get_data())
  assert carried["treatments"] and "treatment" in carried["facts"]
  api = createApp(location).test_client()
  assert api.get(f"/api/v1/trials/{trialCode}/layout", headers=bearerFor(operator, "rater")).status_code == 200
  assert english.text("web.trial.blind") not in text(rater.get(f"/trials/{trialCode}"))
  operator.close()


def testARaterMayStillHideTheTreatmentsOfAnOpenTrial(newStore):
  _, operator, rater, looker = pagesFor(newStore, Knowledge.open, "blindPagesChosen")
  carried = json.loads(rater.get(f"/trials/{trialCode}/collect/data?blind=yes").get_data())
  assert carried["treatments"] == {} and "treatment" not in carried["facts"]
  assert "UTC" not in text(rater.get(f"/trials/{trialCode}/signs?blind=yes"))
  operator.close()


def testBrAPIGivesARaterThePlotsWithoutTheAllocation(newStore):
  location, operator, _, _ = pagesFor(newStore, name="blindBrapi")
  api = createApp(location).test_client()
  for userName, blinded in (("rater", True), ("looker", False)):
    told = api.get("/brapi/v2/observationunits", headers=bearerFor(operator, userName)).json["result"]["data"]
    assert {one["studyDbId"] for one in told} == {trialCode}
    assert all("treatments" not in one for one in told) is blinded
    assert all("germplasmName" not in one for one in told) is blinded
    assert ({one["observationUnitPosition"]["entryType"] for one in told} == {"TEST"}) is blinded
    assert {one["observationUnitName"] for one in told} == {str(number) for number in range(101, 105)} | {
      str(number) for number in range(201, 205)} | {str(number) for number in range(301, 305)}
  operator.close()


def testTheFieldBookFileOfABlindTrialCarriesNoTreatment(newStore, tmp_path):
  operator, rater = served(newStore, name="blindFieldBook")
  fieldPath, traitPath = str(tmp_path / "field.csv"), str(tmp_path / "traits.trt")
  operator.exportFieldBook(trialCode, fieldPath, traitPath)
  rows = pathlib.Path(fieldPath).read_text(encoding="utf-8").splitlines()
  assert rows[0].split(",")[:4] == ["plotNumber", "block", "positionInBlock", "treatment"]
  assert all(row.split(",")[3] == "" for row in rows[1:])
  assert all(row.split(",")[0] for row in rows[1:])
  operator.close()
  rater.close()
  open_, other = served(newStore, Knowledge.open, "blindFieldBookOpen")
  open_.exportFieldBook(trialCode, fieldPath, traitPath)
  shown = pathlib.Path(fieldPath).read_text(encoding="utf-8").splitlines()
  assert {row.split(",")[3] for row in shown[1:]} == {"UTC", "a-1", "a_1", chr(34) + chr(66) + chr(34) + chr(34) + chr(50) + chr(34)}
  open_.close()
  other.close()


def testTheNewTrialFormDeclaresABlindTrial(newStore):
  from testTrialForm import filled
  location = newStore("blindForm")
  operator = Workspace.create(location)
  standardStudy(operator)
  client = createApp(location).test_client()
  assert english.text("web.record.choice.Knowledge.blind") in text(client.get("/trials/form"))
  made = client.post("/trials/form", data=filled(assessmentKnowledge="blind"))
  assert made.status_code == 302, text(made)
  assert operator.loadPackage("FORM-1").trial.assessmentKnowledge is Knowledge.blind
  operator.close()


def testTheDatasetSaysTheAssessmentsWereMadeBlind(newStore):
  """A published dataset must say what a reader needs to judge it, and blinding is one of those things."""
  from openfurrow.interop.miappe import miappeOf
  location = newStore("blindMiappe")
  workspace = Workspace.create(location, Actor.operator("t"))
  workspace.addDocument(blindDocument(), standardStudy(workspace))
  [study] = miappeOf(workspace._documentFor(trialCode)).rows["Study"]
  assert "the assessments were made blind" in study["expeDesignDesc"]
  workspace.close()
  open_ = Workspace.create(newStore("openMiappe"), Actor.operator("t"))
  open_.addDocument(blindDocument(Knowledge.open), standardStudy(open_))
  [plain] = miappeOf(open_._documentFor(trialCode)).rows["Study"]
  assert "blind" not in plain["expeDesignDesc"]
  open_.close()
