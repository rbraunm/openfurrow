# SPDX-License-Identifier: Apache-2.0
"""What may be edited, and until when."""

import datetime
import json

import pytest

from analysisDocuments import codes, documentOf
from openfurrow import ConfirmationNeeded, EditRefused, Observation, TrialDocument, TrialPackage, Workspace
from openfurrow.workspace import Actor, ReasonNeeded
from openfurrow.i18n import loadCatalog
from openfurrow.identity import RoleAssignment, RoleDefinition
from openfurrow.identity.model import Permission
from openfurrow.service import createApp
from openfurrow.settings import SettingError
from recordHelpers import RecordPages, disabledFields, text
from storeHelpers import standardPath, standardStudy

trialCode = "ESV-2025-01"
password = "correct horse battery"
origin = {"Origin": "http://localhost"}
defaults = {
  "editing.design": "untilFirstValue", "editing.treatments": "untilClosed", "editing.applications": "untilClosed",
  "editing.assessments": "untilFirstValue", "editing.contrasts": "untilFirstValue", "editing.siteAndConditions": "untilClosed", "editing.values": "untilClosed",
  "editing.samples": "always",
}


@pytest.fixture
def setup(newStore, validPackageDict):
  location = newStore("locks")
  workspace = Workspace.create(location)
  workspace.addPackage(TrialPackage.model_validate(validPackageDict), standardStudy(workspace))
  client = createApp(location).test_client()
  return workspace, client, RecordPages(client, trialCode)


def changed(workspace: Workspace, change, code: str = trialCode) -> TrialPackage:
  data = workspace.loadPackage(code).model_dump(mode="json")
  change(data)
  return TrialPackage.model_validate(data)


def enterYield(workspace: Workspace) -> None:
  plots = workspace.layoutFor(trialCode).plots
  workspace.recordValues(trialCode, "YIELD", [
    Observation(plotNumber=plot.plotNumber, assessmentCode="YIELD", value=5000.0 + plot.plotNumber) for plot in plots])


def rename(data: dict) -> None:
  data["treatments"][1]["name"] = "Program A, renamed"


def fewerBlocks(data: dict) -> None:
  data["design"]["replications"] = 3


def addChecks(data: dict) -> None:
  data["design"]["checkArrangement"] = "paired"


def refusal(workspace: Workspace, change, confirmed: frozenset[str] = frozenset()) -> str:
  with pytest.raises(EditRefused) as refused:
    workspace.editPackage(trialCode, changed(workspace, change), confirmed)
  return str(refused.value)


def edits(workspace: Workspace) -> list:
  return [event for event in workspace.auditEvents() if event.action == "record.edit"]


def testTheDefaultsProtectAResult(setup):
  workspace, _, pages = setup
  effective = {setting.key: (setting.value.value, setting.source) for setting in workspace.effectiveSettings(f"trial:{trialCode}")
               if setting.key.startswith("editing.") and setting.key != "editing.changeReason"}
  assert effective == {key: (rule, "default") for key, rule in defaults.items()}

  enterYield(workspace)
  said = refusal(workspace, addChecks, frozenset({"layoutRedrawn"}))
  assert said == ("This edit is held by the setting editing.design (default): the design may be edited until the first "
                  "value is entered, and the trial holds values.")
  page = pages.show("design")
  assert said in page and disabledFields(page) > 0 and 'name="save"' not in page
  sent = pages.client.post(pages.address("design"), data={
    "design.fieldMap.walking": "serpentine",
    "design.designType": "rcbd", "design.replications": "4", "design.randomizationMethod": "sha256FisherYates1",
    "design.randomizationSeed": "42", "design.checkArrangement": "paired", "confirm": "layoutRedrawn", "save": "yes"})
  assert sent.status_code == 409 and said in text(sent) and workspace.layoutFor(trialCode).checkPlots == []

  assert workspace.editPackage(trialCode, changed(workspace, rename)).areas == ["treatments"]
  pages.save("applications", {"applications.0.date": "2025-04-28"})
  pages.save("soil", {"soil.texture": "clay loam"})
  pages.save("assessments", {"assessments.1.timing": "GS 75", "assessments.2.assessmentCode": "SEV2", "assessments.2.ratingCode": "SEV"})
  pages.save("ratings", {"ratings.1.partRated": "flag leaf"})

  held = pages.send("assessments", {"assessments.0.timing": "Harvest"})
  assert held.status_code == 409 and "Saved." not in text(held)
  assert ("This edit is held by the setting editing.assessments (default): the assessment definitions may be edited "
          "until the first value is entered, and these assessments hold values: YIELD.") in text(held)
  assert 'name="assessments.0.timing" value="Harvest"' in text(held)
  assert "These assessments hold values, so they and the ratings they take can no longer be changed: YIELD." in pages.show("ratings")
  assert pages.send("ratings", {"ratings.0.maxValue": "20000"}).status_code == 409
  assert workspace.loadPackage(trialCode).assessments[0].timing is None

  workspace.closeTrial(trialCode, datetime.date(2025, 9, 1))
  for change in (lambda data: data["treatments"][2].update(name="Program B, renamed"),
                 lambda data: data["applications"][0].update(method="Spray"),
                 lambda data: data["trial"].update(title="Renamed"), lambda data: data["assessments"][1].update(notes="Late")):
    assert "and the trial was closed on 9/1/2025." in refusal(workspace, change)
  with pytest.raises(EditRefused, match=r"editing\.values \(default\): the values may be edited until the trial is closed"):
    enterYield(workspace)
  with pytest.raises(EditRefused, match=r"editing\.siteAndConditions \(default\)"):
    workspace.importWeatherFile(trialCode, "weather.csv", b"date,rainfall [mm]\n2025-06-01,2\n")
  workspace.reopenTrial(trialCode)
  assert workspace.editPackage(trialCode, changed(workspace, lambda data: data["trial"].update(title="Renamed"))).changed


def testAnEditRuleIsSetAtTheServerAPlaceOrATrialAndTheRefusalSaysWhere(setup):
  workspace, client, pages = setup
  enterYield(workspace)
  workspace.setSetting("server", "editing.design", "never")
  assert "the setting editing.design (set for the server): the design may be edited never after the trial is created." in (
    refusal(workspace, addChecks))
  workspace.setSetting(f"place:{standardPath}", "editing.design", "untilFirstValue")
  assert f"editing.design (set for {standardPath}): the design may be edited until the first value" in refusal(workspace, addChecks)
  workspace.setSetting(f"trial:{trialCode}", "editing.design", "always")
  workspace.setSetting(f"trial:{trialCode}", "editing.treatments", "untilFirstValue")
  said = refusal(workspace, rename)
  assert said == ("This edit is held by the setting editing.treatments (set for this trial): the treatments and products "
                  "may be edited until the first value is entered, and the trial holds values.")
  assert said in text(pages.send("treatments", {"treatments.1.name": "Program A, renamed"}))
  french = text(RecordPages(client, trialCode, "?locale=fr").send("treatments", {"treatments.1.name": "Programme A"}))
  assert f"editing.treatments ({loadCatalog('fr').text('report.settings.source.trial')})" in french
  assert "jusqu’à la saisie de la première valeur" in french

  workspace.setSetting(f"trial:{trialCode}", "editing.treatments", "always")
  workspace.closeTrial(trialCode, datetime.date(2025, 9, 1))
  assert workspace.editPackage(trialCode, changed(workspace, rename)).changed
  workspace.clearSetting(f"trial:{trialCode}", "editing.treatments")
  assert "editing.treatments (default)" in refusal(workspace, lambda data: data["treatments"][1].update(name="Again"))

  with pytest.raises(SettingError, match="values are not edited untilFirstValue"):
    workspace.setSetting("server", "editing.values", "untilFirstValue")
  with pytest.raises(SettingError, match="does not take 'whenever'"):
    workspace.setSetting("server", "editing.design", "whenever")
  setEvents = [event.detail for event in workspace.auditEvents() if event.action == "setting.set"]
  assert setEvents[-1] == {"key": "editing.design", "before": {"value": "untilFirstValue", "source": "default"},
                           "after": {"value": "never", "source": "server"}}


def testValuesAreHeldByTheirOwnRuleOnEverySurface(setup):
  workspace, client, _ = setup
  workspace.setSetting(f"trial:{trialCode}", "editing.values", "never")
  entry = client.post(f"/trials/{trialCode}/entry?assessment=YIELD", data={"value-101": "5000"})
  assert entry.status_code == 409
  assert "editing.values (set for this trial): the values may be edited never after the trial is created." in text(entry)
  assert "This cannot be changed now" in text(entry)
  imported = client.post(f"/api/v1/trials/{trialCode}/observations", data=b"plotNumber,assessmentCode,value\n101,YIELD,5000\n")
  assert imported.status_code == 409 and "editing.values (set for this trial)" in json.loads(text(imported))["error"]
  assert workspace.loadObservations(trialCode) == []
  workspace.setSetting(f"trial:{trialCode}", "editing.values", "always")
  workspace.closeTrial(trialCode, datetime.date(2025, 9, 1))
  enterYield(workspace)
  assert len(workspace.loadObservations(trialCode)) == 12


def testWhatWouldBreakRecordedDataIsRefusedWhateverTheSettingsSay(setup):
  workspace, _, pages = setup
  for area in ("design", "treatments", "assessments"):
    workspace.setSetting("server", f"editing.{area}", "always")
  workspace.recordValues(trialCode, "SEV", [Observation(plotNumber=plot.plotNumber, assessmentCode="SEV", value="low")
                                            for plot in workspace.layoutFor(trialCode).plots])

  said = refusal(workspace, lambda data: data["assessments"].pop())
  assert said == ("Assessment SEV holds 12 values and is not removed, whatever the edit settings say. Remove its values on "
                  "the entry page first.")
  assert said in text(pages.send("assessments", {"assessments.1.remove": "yes"}))
  said = refusal(workspace, lambda data: data["ratings"][1].update(dataType="categorical"))
  assert said == "Assessment SEV holds 12 values that are ordinal; they cannot become categorical, whatever the edit settings say."
  assert "they cannot become numeric" in refusal(workspace, lambda data: data["assessments"][1].update(ratingCode="YIELD"))
  with pytest.raises(ValueError, match="plot 101, assessment 'SEV': 'low' is not one of"):
    workspace.editPackage(trialCode, changed(workspace, lambda data: data["ratings"][1].update(allowedValues=["none", "high"])),
                          frozenset({"valuesRead:SEV"}))
  page = pages.send("ratings", {"ratings.1.allowedValues": "none\nhigh", "confirm": "valuesRead:SEV"})
  assert page.status_code == 400 and "is not one of [&#39;none&#39;, &#39;high&#39;]" in text(page)

  said = refusal(workspace, fewerBlocks, frozenset({"layoutRedrawn"}))
  assert said == ("This change draws the layout again, and plots 401, 402, 403 hold values. Values are kept by plot, so "
                  "the layout under them is not redrawn, whatever the edit settings say.")
  assert "hold values. Values are kept by plot" in refusal(
    workspace, lambda data: data["treatments"].pop(), frozenset({"layoutRedrawn"}))
  assert "A trial's code is never changed" in refusal(workspace, lambda data: data["trial"].update(trialCode="OTHER"))
  assert "A layout supplied as planted is not replaced" in refusal(
    workspace, lambda data: data["design"].update(randomizationMethod="imported", randomizationSeed=None))
  assert edits(workspace) == []


def testALayoutAsPlantedIsKeptExactly(setup):
  workspace, _, _ = setup
  package = workspace.loadPackage(trialCode).model_dump(mode="json")
  package["trial"]["trialCode"] = "PLANTED"
  package["design"] = {"designType": "rcbd", "replications": 2, "randomizationMethod": "imported"}
  plots = [{"plotNumber": 10 * block + position, "block": block, "positionInBlock": position, "treatmentCode": code}
           for block in (1, 2) for position, code in enumerate(("T1", "T2", "T3"), start=1)]
  workspace.addDocument(TrialDocument.model_validate({"package": package, "layout": plots}), standardPath)
  workspace.setSetting("trial:PLANTED", "editing.design", "always")

  def refusalFor(change) -> str:
    with pytest.raises(EditRefused) as refused:
      workspace.editPackage("PLANTED", changed(workspace, change, "PLANTED"))
    return str(refused.value)

  assert refusalFor(lambda data: data["treatments"].pop()) == (
    "Treatment T3 stands on plots 13, 23 of the layout as planted, which is kept exactly; it is not removed, whatever "
    "the edit settings say.")
  said = refusalFor(lambda data: data["design"].update(replications=3))
  assert said.startswith("The layout was supplied as planted and is kept exactly, whatever the edit settings say; this "
                         "change does not fit it: ") and "plot count 6 does not equal treatments 3 x replications 3" in said
  assert "A layout supplied as planted is not replaced by one drawn here" in refusalFor(
    lambda data: data["design"].update(randomizationMethod="sha256FisherYates1", randomizationSeed=1))
  workspace.editPackage("PLANTED", changed(workspace, lambda data: data["treatments"][0].update(name="Check"), "PLANTED"))
  assert [plot.model_dump(exclude_none=True) for plot in workspace.layoutFor("PLANTED").plots] == plots


def testWhatAnEditDoesBeyondItsPartIsConfirmedAndTheConfirmationRecorded(setup):
  workspace, _, pages = setup
  with pytest.raises(ConfirmationNeeded) as needed:
    workspace.editPackage(trialCode, changed(workspace, fewerBlocks))
  assert [consequence.token for consequence in needed.value.consequences] == ["layoutRedrawn"]
  assert ("The layout is drawn again: 3 plots change, are added or are removed, and the trial then has 9." in str(needed.value)
          and "Confirm by naming: layoutRedrawn." in str(needed.value))
  assert workspace.loadPackage(trialCode).design.replications == 4

  for area in ("design", "treatments", "assessments"):
    workspace.setSetting(f"trial:{trialCode}", f"editing.{area}", "untilClosed")
  enterYield(workspace)

  def readAnew(data: dict) -> None:
    data["ratings"][0].update(transform="log", maxValue=20000)
    data["assessments"][0].update(untreatedCheck="excluded", notes="Combine harvested")
    data["treatments"][2]["role"] = "test"

  with pytest.raises(ConfirmationNeeded) as needed:
    workspace.editPackage(trialCode, changed(workspace, readAnew))
  assert [consequence.token for consequence in needed.value.consequences] == ["valuesRead:YIELD", "roles"]
  assert ("Assessment YIELD holds 12 values, and this changes what they are read by: untreatedCheck, YIELD.maxValue, "
          "YIELD.transform.") in str(needed.value)
  assert "the role changes for: T3." in str(needed.value)
  with pytest.raises(ConfirmationNeeded):
    workspace.editPackage(trialCode, changed(workspace, readAnew), frozenset({"roles"}))
  assert edits(workspace) == []

  asked = pages.send("ratings", {"ratings.0.transform": "log"})
  assert asked.status_code == 200 and 'name="confirm" value="valuesRead:YIELD"' in text(asked)
  outcome = workspace.editPackage(trialCode, changed(workspace, readAnew), frozenset({"valuesRead:YIELD", "roles"}))
  assert outcome.areas == ["treatments", "assessments"] and not outcome.layoutRedrawn
  assert edits(workspace)[0].detail["confirmed"] == ["valuesRead:YIELD", "roles"]
  assert workspace.editPackage(trialCode, changed(workspace, lambda data: data["assessments"][0].update(notes="Dry"))).changed
  assert edits(workspace)[0].detail["confirmed"] == []

  factors = [{"factorCode": code, "name": code, "levels": [{"levelCode": f"{code}{n}", "name": f"{code}{n}"} for n in (1, 2)]}
             for code in ("A", "B")]

  def twoFactors(data: dict) -> None:
    data["factors"] = factors
    data["assessments"][0]["untreatedCheck"] = "included"
    data["treatments"].append({"treatmentCode": "T4", "name": "Fourth"})
    for treatment, levels in zip(data["treatments"], (("A1", "B1"), ("A1", "B2"), ("A2", "B1"), ("A2", "B2"))):
      treatment["factorLevels"] = {"A": levels[0], "B": levels[1]}

  assert "hold values" in refusal(workspace, twoFactors, frozenset({"layoutRedrawn", "factors", "valuesRead:YIELD"}))


def testAnEditIsAuditedWithWhoWhatBeforeAndAfterAndBothHashes(setup):
  workspace, client, pages = setup
  before = workspace.contentHashFor(trialCode)
  pages.save("applications", {"applications.0.method": "Broadcast spray", "applications.2.applicationCode": "GS59"})
  [event] = edits(workspace)
  assert (event.actorKind, event.surface, event.scope) == ("everyone", "web", f"trial:{trialCode}")
  assert event.detail == {
    "areas": ["applications"], "layoutRedrawn": False, "confirmed": [],
    "contentHash": {"before": before, "after": workspace.contentHashFor(trialCode)},
    "changes": {"applications": {
      "added": [workspace.loadPackage(trialCode).applications[2].model_dump(mode="json")],
      "changed": {"GS31": {"method": {"before": None, "after": "Broadcast spray"}}}}},
  }
  pages.send("applications", {"applications.1.remove": "yes"})
  pages.send("applications", {})
  assert len(edits(workspace)) == 1
  audit = text(client.get(f"/administration/audit?scope=trial:{trialCode}"))
  assert "record.edit" in audit and "Broadcast spray" in audit


def testEachAreaTakesItsPermissionAndTheRulesAreChangedByWhoeverChangesSettings(newStore, validPackageDict):
  location = newStore("accounts")
  operator = Workspace.create(location)
  operator.addPackage(TrialPackage.model_validate(validPackageDict), standardStudy(operator))
  operator.defineRole(RoleDefinition(roleCode="recordKeeper", name="Record keeper",
                                     permissions=frozenset({Permission.view, Permission.editRecord})))
  for userName, role in (("keeper", "recordKeeper"), ("viewer", "viewer"), ("manager", "trialManager"), ("admin", "administrator")):
    operator.createAccount(userName, userName.title(), None, password)
    operator.assignRole(RoleAssignment(roleCode=role, scope="server" if userName == "admin" else f"trial:{trialCode}",
                                       userName=userName))
  operator.setSetting("server", "identity.signInMode", "accounts")

  def signedIn(userName: str):
    client = createApp(location).test_client()
    assert client.post("/signin", data={"userName": userName, "password": password}, headers=origin).status_code == 302
    return client, RecordPages(client, trialCode)

  _, keeper = signedIn("keeper")
  assert "Saved." in text(keeper.client.post(keeper.address("soil"), data={"soil.pH": "6.5", "soil.layers.rows": "1", "save": "yes"}, headers=origin))
  design = keeper.show("design")
  assert "Changing it takes this permission on the trial: Edit the trial design." in design
  assert disabledFields(design) > 0 and 'name="save"' not in design and "Change these settings" not in design
  refused = keeper.client.post(keeper.address("design"), data={"design.fieldMap.walking": "serpentine", "design.replications": "3", "design.designType": "rcbd",
                               "design.randomizationMethod": "sha256FisherYates1", "design.randomizationSeed": "42",
                               "design.checkArrangement": "none", "confirm": "layoutRedrawn", "save": "yes"}, headers=origin)
  assert refused.status_code == 403 and "Edit the trial design" in text(refused)
  assert operator.loadPackage(trialCode).design.replications == 4
  treatments = keeper.show("treatments")
  assert disabledFields(treatments) == 0
  setting = keeper.client.post(f"/administration/settings?scope=trial:{trialCode}",
                               data={"action": "set", "key": "editing.design", "value": "always"}, headers=origin)
  assert setting.status_code == 403

  _, viewer = signedIn("viewer")
  soil = viewer.show("soil")
  assert disabledFields(soil) > 0 and "Changing it takes this permission on the trial: Edit the trial record." in soil
  assert viewer.client.post(viewer.address("soil"), data={"soil.pH": "7", "soil.layers.rows": "1", "save": "yes"}, headers=origin).status_code == 403
  assert operator.loadPackage(trialCode).soil.pH == 6.5

  managerClient, manager = signedIn("manager")
  assert "Change these settings" in manager.show("design")
  settings = text(managerClient.get(f"/administration/settings?scope=trial:{trialCode}"))
  assert "editing.assessments" in settings and "Until when ratings and assessments may be edited" in settings
  answer = managerClient.post(f"/administration/settings?scope=trial:{trialCode}",
                              data={"action": "set", "key": "editing.design", "value": "never"}, headers=origin)
  assert answer.status_code == 302
  held = managerClient.post(manager.address("design"), data={
    "design.fieldMap.walking": "serpentine", "design.replications": "3", "design.designType": "rcbd",
    "design.randomizationMethod": "sha256FisherYates1", "design.randomizationSeed": "42", "design.checkArrangement": "none", "confirm": "layoutRedrawn", "save": "yes"},
    headers=origin)
  assert held.status_code == 409 and "editing.design (set for this trial)" in text(held)
  atServer = managerClient.post("/administration/settings?scope=server",
                                data={"action": "set", "key": "editing.design", "value": "always"}, headers=origin)
  assert atServer.status_code == 403
  [event] = [event for event in operator.auditEvents() if event.action == "record.edit"]
  assert (event.actorKind, event.actorName, event.surface) == ("account", "keeper", "web")


def testUnderGLPAChangeAlwaysSaysWhy(newStore):
  """40 CFR 160.130(e): a change to a recorded value says why, whatever the server's own setting says."""
  location = newStore("underGLP")
  workspace = Workspace.create(location, Actor.operator("t"))
  code = workspace.addDocument(documentOf({"designType": "rcbd", "replications": 2}, treatments=codes), standardStudy(workspace))
  changed = [Observation(plotNumber=101, assessmentCode="YIELD", value=7.5)]
  assert workspace.recordValues(code, "YIELD", changed) == 1, "with no rule a change needs no reason"
  workspace.setSetting(f"trial:{code}", "records.underGLP", True)
  with pytest.raises(ReasonNeeded, match="the trial runs under GLP"):
    workspace.recordValues(code, "YIELD", [Observation(plotNumber=101, assessmentCode="YIELD", value=8.5)])
  assert workspace.recordValues(code, "YIELD", [Observation(plotNumber=101, assessmentCode="YIELD", value=8.5)], "weighed again") == 1
  assert [one.reason for one in workspace.valueHistory(code, "YIELD", 101)][-1] == "weighed again", "the reason is kept with the value's own history"
  page = createApp(location).test_client().get(f"/trials/{code}").text
  assert "this trial runs under it" in page and "identity.signInMode to accounts" in page
  workspace.close()
