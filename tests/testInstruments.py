# SPDX-License-Identifier: Apache-2.0
"""Instruments and the records that say they were fit to measure with."""

import datetime

import pytest
from pydantic import ValidationError

from analysisDocuments import codes, documentOf
from openfurrow.identity import Actor
from openfurrow.reports import buildReport
from openfurrow.schema import TrialLayout, TrialPackage
from openfurrow.schema.instrument import Instrument, ServiceKind, ServiceRecord, lastServiced, nextDue
from openfurrow.service import createApp
from openfurrow.workspace import NotFoundError, StoreError, Workspace
from storeHelpers import standardStudy

march = datetime.date(2026, 3, 2)


def scale(**more):
  return Instrument.model_validate({"instrumentCode": "SCALE-1", "name": "Plot scale, 60 kg", "kind": "scale", "manufacturer": "Mettler", "serialNumber": "B824417",
                                    "responsible": "Field lead", "procedure": "SOP-12 Weighing"} | more)


def calibration(**more):
  return ServiceRecord.model_validate({"instrumentCode": "SCALE-1", "kind": "calibration", "servicedOn": march.isoformat(), "servicedBy": "Mettler service",
                                       "found": "20.000 kg read 20.001 kg", "done": "Adjusted and sealed", "dueAgainOn": "2027-03-02"} | more)


@pytest.fixture
def served(newStore):
  location = newStore("instruments")
  workspace = Workspace.create(location, Actor.operator("t"))
  yield workspace, createApp(location).test_client()
  workspace.close()


def testAnInstrumentIsKeptWithItsRecords(served):
  workspace, client = served
  workspace.saveInstrument(scale())
  assert [one.instrumentCode for one in workspace.instruments()] == ["SCALE-1"] and workspace.instrument("SCALE-1").serialNumber == "B824417"
  written = workspace.addServiceRecord(calibration())
  assert written.recordID > 0 and workspace.serviceRecords("SCALE-1")[0].found.startswith("20.000 kg")
  workspace.addServiceRecord(calibration(servicedOn="2025-03-04", dueAgainOn="2026-03-04"))
  records = workspace.serviceRecords("SCALE-1")
  assert [one.servicedOn for one in records] == [march, datetime.date(2025, 3, 4)], "the latest first"
  assert nextDue(records) == datetime.date(2027, 3, 2) and lastServiced(records, ServiceKind.calibration).servicedOn == march
  assert lastServiced(records, ServiceKind.repair) is None
  workspace.saveInstrument(scale(name="Plot scale, 60 kg, in the barn"))
  assert workspace.instrument("SCALE-1").name.endswith("in the barn") and len(workspace.serviceRecords()) == 2


def testOneWithRecordsIsNotDeleted(served):
  workspace, _ = served
  workspace.saveInstrument(scale())
  workspace.deleteInstrument("SCALE-1")
  workspace.saveInstrument(scale())
  workspace.addServiceRecord(calibration())
  with pytest.raises(StoreError, match="has service records"):
    workspace.deleteInstrument("SCALE-1")
  with pytest.raises(NotFoundError, match="there is no instrument 'NOPE'"):
    workspace.addServiceRecord(calibration(instrumentCode="NOPE"))


@pytest.mark.parametrize("more, reason", [
  ({"kind": "repair"}, "its routine is false"), ({"kind": "repair", "routine": False, "found": ""}, "says what the defect was"),
  ({"dueAgainOn": "2026-03-01"}, "due again after it was serviced"), ({"servicedBy": ""}, "at least 1 character")])
def testARecordThatSaysTooLittleIsRefused(more, reason):
  with pytest.raises(ValidationError, match=reason):
    calibration(**more)


def testTheTrialNamesWhatItWasMeasuredWith(served):
  workspace, client = served
  workspace.saveInstrument(scale())
  document = documentOf({"designType": "rcbd", "replications": 2}, treatments=codes)
  package = document.package.model_dump(mode="json")
  package["assessments"][0]["instrumentCode"] = "SCALE-1"
  package["applications"] = [{"applicationCode": "A", "timing": "BBCH 31", "instrumentCode": "SPRAYER-1"}]
  held = document.model_copy(update={"package": TrialPackage.model_validate(package)})
  code = workspace.addDocument(held, standardStudy(workspace))
  assert workspace.loadPackage(code).assessments[0].instrumentCode == "SCALE-1"
  report = buildReport(held.package, TrialLayout.forPackage(held.package, held.layout, []), held.observations)
  assert "| Measured with | SCALE-1 |" in report or "SCALE-1" in report
  assert "| Made with | SPRAYER-1 |" in report
  form = client.get(f"/trials/{code}/record/assessments").text
  assert 'name="assessments.0.instrumentCode"' in form and "SCALE-1" in form


def testThePagesListThemAndSayWhatIsOverdue(served):
  workspace, client = served
  workspace.saveInstrument(scale())
  workspace.saveInstrument(Instrument(instrumentCode="MOIST-1", name="Grain moisture meter", kind="moistureMeter"))
  workspace.addServiceRecord(calibration())
  workspace.addServiceRecord(calibration(instrumentCode="MOIST-1", servicedOn="2025-11-10", dueAgainOn="2025-12-10"))
  page = client.get("/instruments").text
  assert "SCALE-1" in page and "MOIST-1" in page and page.count("Past its day") == 1
  one = client.get("/instruments/SCALE-1").text
  assert "Mettler" in one and "Adjusted and sealed" in one and "SOP-12 Weighing" in one
  assert client.get("/instruments/NOPE").status_code == 404
  answer = client.post("/instruments/SCALE-1", data={"kind": "repair", "servicedOn": "2026-04-01", "servicedBy": "Station", "found": "", "done": "", "routine": "yes"})
  assert answer.status_code == 400 and "routine is false" in answer.text
  answer = client.post("/instruments/SCALE-1", data={"kind": "repair", "servicedOn": "2026-04-01", "servicedBy": "Station", "found": "Read 2 kg high", "done": "Sensor replaced"})
  assert answer.status_code == 302 and [one.kind for one in workspace.serviceRecords("SCALE-1")][0] is ServiceKind.repair
  assert client.get("/instruments?locale=ar").status_code == 200 and "web.instruments" not in client.get("/instruments?locale=fr").text


def testTheyAreMadeAndChangedOnThePages(served):
  workspace, client = served
  made = client.post("/instruments/edit", data={"instrumentCode": "SEED-1", "name": "Plot seeder", "kind": "seeder", "manufacturer": "", "model": "", "serialNumber": "",
                                                "place": "", "responsible": "", "procedure": "", "notes": "", "retiredOn": ""})
  assert made.status_code == 302 and workspace.instrument("SEED-1").kind.value == "seeder"
  refused = client.post("/instruments/edit", data={"instrumentCode": "SEED-2", "name": "Plot seeder", "kind": "seeder", "place": "nowhere", "manufacturer": "", "model": "",
                                                   "serialNumber": "", "responsible": "", "procedure": "", "notes": "", "retiredOn": ""})
  assert refused.status_code == 400 and "there is no place &#39;nowhere&#39;" in refused.text
  assert client.post("/instruments/edit?instrument=SEED-1", data={"delete": "yes"}).status_code == 302 and workspace.instruments() == []


def testTheAPIHandsThemOver(served):
  workspace, client = served
  workspace.saveInstrument(scale())
  workspace.addServiceRecord(calibration())
  assert [one["instrumentCode"] for one in client.get("/api/v1/instruments").get_json()] == ["SCALE-1"]
  told = client.get("/api/v1/service-records?instrument=SCALE-1").get_json()
  assert told[0]["kind"] == "calibration" and told[0]["dueAgainOn"] == "2027-03-02"
  assert client.get("/api/v1/service-records").get_json() == told
