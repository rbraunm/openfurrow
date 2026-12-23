# SPDX-License-Identifier: Apache-2.0
"""The commands for instruments, batches of a substance, and the quality assurance unit."""

import copy
import json

import pytest

import datetime

from openfurrow import Sample, Submission, TrialPackage, Workspace
from openfurrow.cli.main import main
from openfurrow.schema.product import Product
from openfurrow.workspace import PlotNoteError

from storeHelpers import standardPath, standardStudy

code = "ESV-2025-01"


@pytest.fixture
def store(newStore, validPackageDict):
  location = newStore("records")
  workspace = Workspace.create(location)
  standardStudy(workspace)
  workspace.saveProduct(Product(name="Fungicide A", formulationType="SC"))
  package = copy.deepcopy(validPackageDict)
  package["applications"][0]["date"] = "2026-03-02"
  package["assessments"][0]["date"] = "2026-05-11"
  workspace.addPackage(TrialPackage.model_validate(package), standardPath)
  yield workspace, location
  workspace.close()


def ran(capsys, *arguments):
  held = main(list(arguments))
  shown = capsys.readouterr()
  return held, shown.out + shown.err


def wrote(tmp_path, name, content) -> str:
  path = tmp_path / name
  path.write_text(json.dumps(content), encoding="utf-8")
  return str(path)


def testAnInstrumentAndItsServiceRecordsGoThroughTheCommandLine(store, tmp_path, capsys):
  workspace, location = store
  assert ran(capsys, "instrument", "list", location) == (0, "(no instruments)\n")
  file = wrote(tmp_path, "scale.json", {"instrumentCode": "SCALE-1", "name": "Bench scale", "kind": "scale", "manufacturer": "Sartorius"})
  assert ran(capsys, "instrument", "add", location, file)[1] == "Saved instrument 'SCALE-1'\n"
  code, told = ran(capsys, "instrument", "list", location)
  assert code == 0 and "SCALE-1" in told and "never calibrated" in told and "no day set" in told
  assert json.loads(ran(capsys, "instrument", "show", location, "SCALE-1")[1])["name"] == "Bench scale"

  service = wrote(tmp_path, "service.json", {
    "instrumentCode": "SCALE-1", "kind": "calibration", "servicedOn": "2026-02-01", "servicedBy": "Metrology Ltd",
    "found": "Within 0.01 g", "dueAgainOn": "2027-02-01"})
  assert "Recorded calibration" in ran(capsys, "instrument", "service", location, service)[1]
  told = ran(capsys, "instrument", "list", location)[1]
  assert "calibrated 2026-02-01" in told and "due 2027-02-01" in told
  assert "Metrology Ltd" in ran(capsys, "instrument", "services", location, "--instrument", "SCALE-1")[1]
  held, said = ran(capsys, "instrument", "services", location, "--instrument", "SCALE-2")
  assert held == 1 and "there is no instrument 'SCALE-2'" in said

  code, told = ran(capsys, "instrument", "delete", location, "SCALE-1")
  assert code == 1 and "service records" in told, "what says it was fit to measure with keeps it"


def testABatchItsAmountsAndItsMixturesGoThroughTheCommandLine(store, tmp_path, capsys):
  workspace, location = store
  assert ran(capsys, "batch", "list", location) == (0, "(no batches)\n")
  file = wrote(tmp_path, "batch.json", {
    "batchCode": "L-2026-03", "product": "Fungicide A", "stableUntil": "2027-02-10", "storedAt": "Cool and dry",
    "characterization": {"determinedOn": "2026-02-10", "determinedBy": "Station laboratory", "strength": {"value": 480.0, "unit": "g/L"},
                         "purity": 98.4, "documentReference": "Binder 7, page 12"}})
  assert ran(capsys, "batch", "add", location, file)[1] == "Saved batch 'L-2026-03' of 'Fungicide A'\n"
  code, told = ran(capsys, "batch", "list", location)
  assert code == 0 and "L-2026-03" in told and "480 g/L" in told and "98.4 %" in told and "2027-02-10" in told
  assert json.loads(ran(capsys, "batch", "show", location, "Fungicide A", "L-2026-03")[1])["characterization"]["purity"] == 98.4

  wrong = wrote(tmp_path, "wrong.json", {"batchCode": "L-1", "product": "Fungicide C"})
  code, told = ran(capsys, "batch", "add", location, wrong)
  assert code == 1 and "no product 'Fungicide C'" in told

  movement = wrote(tmp_path, "movement.json", {
    "batchCode": "L-2026-03", "product": "Fungicide A", "kind": "received", "happenedOn": "2026-02-20",
    "amount": {"value": 5.0, "unit": "L"}, "party": "Agri Supplies"})
  assert "Recorded received" in ran(capsys, "batch", "movement", location, movement)[1]
  reserve = wrote(tmp_path, "reserve.json", {
    "batchCode": "L-2026-03", "product": "Fungicide A", "kind": "reserved", "happenedOn": "2026-03-02",
    "amount": {"value": 0.1, "unit": "L"}, "party": "Cabinet 2", "trialCode": "ESV-2025-01"})
  assert "Recorded reserved" in ran(capsys, "batch", "movement", location, reserve)[1]
  told = ran(capsys, "batch", "movements", location, "--product", "Fungicide A", "--batch", "L-2026-03")[1]
  assert told.count("\n") == 2 and "Agri Supplies" in told and "Cabinet 2" in told
  assert ran(capsys, "batch", "movements", location, "--trial", "NOPE")[1] == "(nothing recorded)\n"

  analysis = wrote(tmp_path, "analysis.json", {
    "batchCode": "L-2026-03", "product": "Fungicide A", "trialCode": "ESV-2025-01", "applicationCode": "GS31",
    "sampledOn": "2026-03-02", "determinedBy": "Station laboratory", "expected": {"value": 2.4, "unit": "g/L"},
    "found": {"value": 2.28, "unit": "g/L"}, "uniformityPercent": 3.1, "stableForHours": 24.0})
  assert "Recorded analysis" in ran(capsys, "batch", "analysis", location, analysis)[1]
  told = ran(capsys, "batch", "analyses", location, "--trial", "ESV-2025-01")[1]
  assert "95.0 %" in told and "3.1 %" in told and "24 h" in told

  held, said = ran(capsys, "batch", "delete", location, "Fungicide A", "L-2026-03")
  assert held == 1 and "a record of where it went" in said


def testTheInspectionsAndTheMasterScheduleGoThroughTheCommandLine(store, tmp_path, capsys):
  workspace, location = store
  assert ran(capsys, "inspection", "list", location, "ESV-2025-01") == (0, "(no inspections)\n")
  file = wrote(tmp_path, "inspection.json", {
    "trialCode": "ESV-2025-01", "kind": "studyPhase", "phase": "The first application", "inspectedOn": "2026-03-02",
    "inspectedBy": "Quality assurance unit", "reportedToManagementOn": "2026-03-04", "reportedToDirectorOn": "2026-03-03"})
  assert "Recorded inspection" in ran(capsys, "inspection", "add", location, file)[1]
  held, told = ran(capsys, "inspection", "list", location, "ESV-2025-01")
  assert held == 0 and "The first application" in told and "2026-03-04" in told

  held, told = ran(capsys, "inspection", "schedule", location)
  assert held == 0 and "ESV-2025-01" in told and "Wheat" in told and "running" in told
  assert "1 inspections" in told and "0 not reported" in told
  assert "Fungicide A" in told, "the schedule is indexed by the test substance"


def testNotesAboutPlotsAreWrittenAndListedOnTheCommandLine(store, capsys):
  workspace, location = store
  plot = workspace.layoutFor(code).plots[0].plotNumber
  rated = workspace.loadPackage(code).assessments[0].assessmentCode
  assert ran(capsys, "note", "list", location, code) == (0, "(no notes)\n")
  held, shown = ran(capsys, "note", "write", location, code, "--plot", str(plot), "--text", "Flooded; half the plot stood in water",
                    "--on", "2026-05-11", "--by", "R. Ortiz", "--assessment", rated)
  assert held == 0 and f"Wrote note 1 about plot {plot}" in shown
  held, shown = ran(capsys, "note", "write", location, code, "--plot", str(plot), "--text", "Still bare a week later",
                    "--on", "2026-05-18", "--by", "R. Ortiz")
  assert held == 0 and "note 2" in shown
  held, listed = ran(capsys, "note", "list", location, code)
  assert held == 0 and listed.count("\n") == 2
  assert f"1\tplot {plot} ({rated})\t2026-05-11\tR. Ortiz\tFlooded" in listed
  assert f"2\tplot {plot}\t2026-05-18\tR. Ortiz\tStill bare a week later" in listed
  held, told = ran(capsys, "info", location, code)
  assert held == 0 and "Notes from the field:" in told and "Still bare a week later" in told
  with pytest.raises(PlotNoteError, match="which this trial does not have"):
    main(["note", "write", location, code, "--plot", "1000000", "--text", "Nowhere", "--on", "2026-05-18", "--by", "R. Ortiz"])
  assert len(workspace.plotNotes(code)) == 2


def testClosingATrialWithALaboratoryOutstandingNeedsTheAnywayFlag(store, capsys):
  workspace, location = store
  plot = workspace.layoutFor(code).plots[0].plotNumber
  workspace.takeSamples(code, [Sample(sampleCode="S-001", plotNumber=plot, material="grain", takenOn="2026-09-14",
                                      takenBy="R. Ortiz", assessmentCodes=["YIELD"])])
  workspace.submitSamples(code, Submission(submissionCode="L-1", laboratory="State Seed Laboratory",
                                           sentOn="2026-09-16", sentBy="R. Ortiz", sampleCodes=["S-001"]))
  held, said = ran(capsys, "close", location, code, "2026-09-30")
  assert held == 1 and "has not reported on L-1" in said and "samplesAwaited" in said
  assert workspace.trialList()[0].closedOn is None
  held, _ = ran(capsys, "close", location, code, "2026-09-30", "--anyway")
  assert held == 0 and workspace.trialList()[0].closedOn == datetime.date(2026, 9, 30)
