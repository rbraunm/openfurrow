# SPDX-License-Identifier: Apache-2.0
"""Values keep what they were, who changed them and why; nobody writes over a change they have not seen."""

import csv
import re

import pytest

from openfurrow import Observation, ObservationImportError, ReasonNeeded, TrialPackage, ValueConflict, Workspace
from openfurrow.config import ImportProfile
from openfurrow.identity import RoleAssignment
from openfurrow.schema.valueRecord import HeldValue
from openfurrow.service import createApp
from openfurrow.workspace import NotFoundError, NotPermitted
from storeHelpers import standardPath, standardStudy

trialCode = "ESV-2025-01"
origin = {"Origin": "http://localhost"}
password = "correct horse battery"


@pytest.fixture
def held(newStore, validPackageDict):
  location = newStore("values")
  workspace = Workspace.create(location)
  workspace.addPackage(TrialPackage.model_validate(validPackageDict), standardStudy(workspace))
  return workspace, createApp(location).test_client(), [plot.plotNumber for plot in workspace.layoutFor(trialCode).plots]


def yielding(plot, value, **more) -> Observation:
  return Observation(plotNumber=plot, assessmentCode="YIELD", value=value, **more)


def testEveryStateOfAValueIsKeptWithItsReason(held):
  workspace, _, plots = held
  workspace.recordValues(trialCode, "YIELD", [yielding(plots[0], 5000.0), yielding(plots[1], 5100.0)], reason="first weighing")
  workspace.recordValues(trialCode, "YIELD", [yielding(plots[0], 5050.0), yielding(plots[1], 5100.0)], reason="scale read again")
  workspace.recordValues(trialCode, "YIELD", [yielding(plots[0], None)], reason="bag was mixed up")
  history = workspace.valueHistory(trialCode, "YIELD", plots[0])
  assert [(one.revision, one.value, one.removed, one.reason) for one in history] == [
    (1, 5000.0, False, None), (2, 5050.0, False, "scale read again"), (3, None, True, "bag was mixed up")]
  assert [one.revision for one in workspace.valueHistory(trialCode, "YIELD", plots[1])] == [1]
  [first, *_] = workspace.auditEvents()
  assert first.detail["reason"] == "bag was mixed up" and first.detail["changes"] == [
    {"plot": plots[0], "subsample": None, "before": 5050.0, "after": None}]


def testAReasonIsAskedForWhereTheSettingSaysSo(held):
  workspace, _, plots = held
  workspace.setSetting(f"trial:{trialCode}", "editing.changeReason", "required")
  workspace.recordValues(trialCode, "YIELD", [yielding(plots[0], 5000.0)])
  for change in (4000.0, None):
    with pytest.raises(ReasonNeeded, match="needs a reason"):
      workspace.recordValues(trialCode, "YIELD", [yielding(plots[0], change)], reason="  ")
  assert workspace.recordValues(trialCode, "YIELD", [yielding(plots[0], 4000.0)], reason="typing error") == 1


def testAValueChangedMeanwhileIsNotWrittenOver(held):
  workspace, _, plots = held
  workspace.recordValues(trialCode, "YIELD", [yielding(plots[0], 5000.0)])
  opened = {(plots[0], None): HeldValue(value=5000.0), (plots[1], None): HeldValue(value=None)}
  workspace.recordValues(trialCode, "YIELD", [yielding(plots[0], 5555.0)])
  with pytest.raises(ValueConflict) as conflict:
    workspace.recordValues(trialCode, "YIELD", [yielding(plots[0], 4444.0), yielding(plots[1], 5100.0)], opened=opened)
  [one] = conflict.value.conflicts
  assert (one.plotNumber, one.opened, one.stored, one.given, one.changedBy) == (plots[0], 5000.0, 5555.0, 4444.0, "operator")
  assert {o.plotNumber: o.value for o in workspace.loadObservations(trialCode)} == {plots[0]: 5555.0}
  assert workspace.recordValues(trialCode, "YIELD", [yielding(plots[0], 5555.0)], opened=opened) == 0


def testValuesOfAnotherAssessmentAndTwoValuesForOnePlotAreRefused(held):
  workspace, _, plots = held
  with pytest.raises(ObservationImportError, match=r"values of \['YIELD'\] were given for assessment 'SEV'"):
    workspace.recordValues(trialCode, "SEV", [yielding(plots[0], 5000.0)])
  with pytest.raises(ObservationImportError, match="two values at once"):
    workspace.recordValues(trialCode, "YIELD", [yielding(plots[0], 1.0), yielding(plots[0], 2.0)])


def testTheEntryPageSavesOnlyWhatWasChangedAndShowsAConflict(held):
  workspace, client, plots = held
  workspace.recordValues(trialCode, "YIELD", [yielding(plots[0], 5000.0), yielding(plots[1], 5100.0)])
  address = f"/trials/{trialCode}/entry?assessment=YIELD"
  page = client.get(address).get_data(as_text=True)
  form = dict(re.findall(r'name="((?:opened|value)-\d+)"[^>]*? value="([^"]*)"', page))
  assert form[f"opened-{plots[0]}"] == form[f"value-{plots[0]}"] == "5000"
  workspace.recordValues(trialCode, "YIELD", [yielding(plots[0], 5555.0)])

  kept = client.post(address, data=form | {f"value-{plots[1]}": "5200"}, headers=origin)
  assert kept.status_code == 302 and "saved=1" in kept.location
  assert {o.plotNumber: o.value for o in workspace.loadObservations(trialCode)} == {plots[0]: 5555.0, plots[1]: 5200.0}

  refused = client.post(address, data=form | {f"value-{plots[0]}": "4444"}, headers=origin)
  page = refused.get_data(as_text=True)
  assert refused.status_code == 409 and "Now 5555, changed by operator" in page
  assert re.search(rf'name="opened-{plots[0]}" value="5555"', page) and re.search(rf'name="value-{plots[0]}"[^>]* value="4444"', page)
  again = client.post(address, data=form | {f"opened-{plots[0]}": "5555", f"value-{plots[0]}": "4444", "reason": "scale was right"}, headers=origin)
  assert again.status_code == 302
  assert [one.reason for one in workspace.valueHistory(trialCode, "YIELD", plots[0])] == [None, None, "scale was right"]
  page = client.get(f"/trials/{trialCode}/history?assessment=YIELD&plot={plots[0]}").get_data(as_text=True)
  assert page.count("<tr>") == 4 and "scale was right" in page and "5555" in page


def testTheApiRecordsPartOfAnAssessmentAndNamesConflicts(held):
  workspace, client, plots = held
  address = f"/api/v1/trials/{trialCode}/values/YIELD"
  given = client.patch(address, json={"values": [
    {"plotNumber": plots[0], "value": 5000.0, "opened": None, "observedBy": "Ana", "observedAt": "2026-07-01T09:30"}]}, headers=origin)
  assert given.status_code == 200 and given.get_json()["changed"] == 1
  stale = client.patch(address, json={"values": [{"plotNumber": plots[0], "value": 1.0, "opened": None}]}, headers=origin)
  assert stale.status_code == 409 and stale.get_json()["conflicts"][0]["stored"] == 5000.0
  assert client.patch(address, json={"values": [{"plotNumber": plots[0], "value": 1.0, "unit": "kg"}]}, headers=origin).status_code == 400
  [one] = client.get(f"{address}/history?plot={plots[0]}").get_json()
  assert (one["observedBy"], one["observedAt"], one["surface"]) == ("Ana", "2026-07-01T09:30", "api")


def testAMalformedImportProfileIsABadRequest(held):
  _, client, _ = held
  for profile in ("{", '{"format": "sideways"}'):
    answer = client.post(f"/api/v1/trials/{trialCode}/observations", query_string={"profile": profile}, data=b"a,b\n", headers=origin)
    assert answer.status_code == 400 and "the import profile is not one" in answer.get_json()["error"]


def testAFieldBookExportKeepsWhoTookEachValueWhen(held, tmp_path):
  workspace, _, plots = held
  path = tmp_path / "database.csv"
  with path.open("w", newline="", encoding="utf-8") as handle:
    writer = csv.writer(handle)
    writer.writerow(["plotNumber", "trait", "value", "timestamp", "person", "location", "number", "device_name"])
    writer.writerow([plots[0], "YIELD", "5000", "2026-07-01 09:30:12-0700", "Ana Ruiz", "32.69;-114.63", "1", "tablet"])
    writer.writerow([plots[1], "YIELD", "5100", "", "", "", "1", "tablet"])
  workspace.importFieldBook(trialCode, str(path))
  first, second = (workspace.valueHistory(trialCode, "YIELD", plot)[0] for plot in plots[:2])
  assert (first.source.value, first.observedAt, first.observedBy, first.observedWhere) == (
    "imported", "2026-07-01 09:30:12-0700", "Ana Ruiz", "32.69;-114.63")
  assert (second.observedAt, second.observedBy, second.observedWhere) == (None, None, None)


def testFurtherSubsamplesOfAPlotAreImportedLater(newStore, tmp_path):
  from testSubsamples import trial
  package, layout, _ = trial()
  workspace = Workspace.create(newStore("subsamples"))
  workspace.addPackage(package, standardStudy(workspace))
  code, plot = package.trial.trialCode, layout.plots[0].plotNumber
  profile = ImportProfile().withOverrides(long={"subsample": "subsample"})
  for subsample in (1, 2):
    path = tmp_path / f"{subsample}.csv"
    path.write_text(f"plotNumber,assessmentCode,value,subsample\n{plot},SEV,{10 * subsample},{subsample}\n", encoding="utf-8")
    workspace.importObservations(code, str(path), profile)
  assert [(o.subsample, o.value) for o in workspace.loadObservations(code)] == [(1, 10.0), (2, 20.0)]
  with pytest.raises(ObservationImportError, match="already holds 1 of these values"):
    workspace.importObservations(code, str(path), profile)


def testAConfirmationTakenBackIsRecordedAsAChange(newStore):
  from testEntry import packageDict
  package = TrialPackage.model_validate(packageDict())
  workspace = Workspace.create(newStore("confirmed"))
  workspace.addPackage(package, standardStudy(workspace))
  plot = workspace.layoutFor("ENT-1").plots[0].plotNumber
  outside = Observation(plotNumber=plot, assessmentCode="SEV", value=120.0, outOfRangeConfirmed=True)
  workspace.recordValues("ENT-1", "SEV", [outside])
  workspace.recordValues("ENT-1", "SEV", [Observation(plotNumber=plot, assessmentCode="SEV", value=50.0)])
  [event] = [event for event in workspace.auditEvents() if event.action == "values.record"][:1]
  assert event.detail["changes"] == [
    {"plot": plot, "subsample": None, "before": 120.0, "after": 50.0, "outOfRangeConfirmed": False}]


def testAViewerReadsTheHistoryAndSomeoneWithoutTheTrialDoesNot(held):
  workspace, _, plots = held
  workspace.recordValues(trialCode, "YIELD", [yielding(plots[0], 5000.0)])
  workspace.createAccount("root", "Root", password=password)
  workspace.assignRole(RoleAssignment(roleCode="administrator", scope="server", userName="root"))
  workspace.createAccount("ana", "Ana", password=password)
  workspace.setSetting("server", "identity.signInMode", "accounts")
  ana = workspace.actingAs(workspace.actorForSession(workspace.signIn("ana", password, "web")[1], "web"))
  with pytest.raises(NotFoundError):
    ana.valueHistory(trialCode)
  workspace.assignRole(RoleAssignment(roleCode="viewer", scope=f"place:{standardPath}", userName="ana"))
  assert len(ana.valueHistory(trialCode)) == 1
  with pytest.raises(NotPermitted):
    ana.recordValues(trialCode, "YIELD", [yielding(plots[0], 1.0)])
