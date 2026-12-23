# SPDX-License-Identifier: Apache-2.0
"""A date as a value: the day a plot flowered, headed or was harvested, recorded as the day of the calendar it was."""

import pytest
from pydantic import ValidationError

from analysisDocuments import codes, documentOf
from openfurrow.config import ImportProfile
from openfurrow.identity import Actor
from openfurrow.importers import ObservationImportError, importObservations
from openfurrow.importers.entry import EntryRefused, readEntry
from openfurrow.interop.brapi import variable
from openfurrow.interop.fieldbook import _traitRow
from openfurrow.reports.report import buildReport
from openfurrow.schema import Observation, Rating, TrialDocument, TrialLayout, TrialPackage
from openfurrow.service import createApp
from openfurrow.workspace import Workspace
from storeHelpers import standardStudy


def flowering(**more):
  """A trial whose one assessment is the day each plot flowered."""
  return documentOf({"designType": "rcbd", "replications": 4} | more.pop("design", {}), treatments=codes,
                    ratings=[{"ratingCode": "FLWR", "name": "Date of flowering", "dataType": "date"}],
                    assessments=[{"assessmentCode": "FLWR", "ratingCode": "FLWR"}], **more)


@pytest.mark.parametrize(("given", "message"), [
  ({"unit": "days"}, "takes no unit"),
  ({"minValue": 1.0}, "takes no minValue"),
  ({"allowedValues": ["early", "late"]}, "takes no allowedValues"),
  ({"scoreMeanings": ["a", "b"]}, "takes no scoreMeanings"),
  ({"transform": "log10"}, "cannot declare a transform"),
  ({"measurementKind": "count"}, "cannot declare a measurementKind"),
])
def testADateTakesNoneOfWhatANumberOrACategoryTakes(given, message):
  with pytest.raises(ValidationError, match=message):
    Rating.model_validate({"ratingCode": "FLWR", "name": "Date of flowering", "dataType": "date"} | given)


@pytest.mark.parametrize(("value", "refused"), [
  ("2026-02-28", False), ("2024-02-29", False), ("2026-02-29", True), ("2026-13-01", True),
  ("2026-04-31", True), ("30 April 2026", True), ("2026-4-3", True), (12.0, True),
])
def testAValueIsADayOfTheCalendarOrNothing(value, refused):
  document = flowering()
  given = {"package": document.package.model_dump(mode="json"), "layout": [one.model_dump(mode="json") for one in document.layout],
           "observations": [{"plotNumber": document.layout[0].plotNumber, "assessmentCode": "FLWR", "value": value}]}
  if refused:
    with pytest.raises(ValidationError, match="is not a day of the calendar"):
      TrialDocument.model_validate(given)
  else:
    assert TrialDocument.model_validate(given).observations[0].value == value


def testTheEntryTableTakesADayAndRefusesAnythingElse():
  rating = Rating.model_validate({"ratingCode": "FLWR", "name": "Date of flowering", "dataType": "date"})
  assert readEntry(" 2026-05-01 ", rating, ".") == "2026-05-01"
  assert readEntry("", rating, ".") is None
  with pytest.raises(EntryRefused) as refusal:
    readEntry("1 May", rating, ".")
  assert refusal.value.reasonKey == "web.entry.refused.notADay"


def testTheFileImporterTakesADayAndRefusesAnythingElse(tmp_path):
  document = flowering()
  layout = TrialLayout.forPackage(document.package, document.layout, document.checkPlots)
  first = document.layout[0].plotNumber
  path = tmp_path / "days.csv"
  path.write_text(f"plotNumber,assessmentCode,value\n{first},FLWR,2026-05-04\n", encoding="utf-8")
  held = importObservations(str(path), document.package, layout, ImportProfile())
  assert [(one.plotNumber, one.value) for one in held.observations] == [(first, "2026-05-04")]
  path.write_text(f"plotNumber,assessmentCode,value\n{first},FLWR,May the fourth\n", encoding="utf-8")
  with pytest.raises(ObservationImportError, match="is not a day of the calendar"):
    importObservations(str(path), document.package, layout, ImportProfile())


def testTheReportShowsTheEarliestTheMiddleAndTheLatestDayOfEachTreatment():
  document = flowering()
  layout = TrialLayout.forPackage(document.package, document.layout, document.checkPlots)
  byTreatment: dict[str, list[str]] = {}
  for one in document.observations:
    byTreatment.setdefault(next(plot.treatmentCode for plot in layout.plots if plot.plotNumber == one.plotNumber), []).append(str(one.value))
  report = buildReport(document.package, layout, document.observations)
  assert "### The days recorded" in report and "| Treatment | Plots | Earliest | Middle | Latest |" in report
  for code, days in byTreatment.items():
    held = sorted(days)
    assert f"| Treatment {code} | 4 | {held[0]} | {held[1]} | {held[-1]} |" in report, code
  assert "Analysis of variance" not in report


def testTheFieldPageAndTheStoreCarryTheDay(newStore):
  location = newStore("days")
  workspace = Workspace.create(location, Actor.operator("t"))
  document = flowering()
  trialCode = workspace.addDocument(document, standardStudy(workspace))
  first = document.layout[0].plotNumber
  assert workspace.loadObservations(trialCode)[0].value in [str(one.value) for one in document.observations]
  client = createApp(location).test_client()
  told = client.get(f"/trials/{trialCode}/collect/data?assessment=FLWR").get_json()
  assert told["assessments"][0]["day"] is True and told["assessments"][0]["allowedValues"] is None
  held = next(str(one.value) for one in workspace.loadObservations(trialCode) if one.plotNumber == first)
  answer = client.post(f"/trials/{trialCode}/collect/values", json={"values": [{"plot": first, "assessment": "FLWR", "value": "2026-06-01", "opened": held}]},
                       headers={"Origin": "http://localhost"})
  assert answer.status_code == 200 and [one["status"] for one in answer.get_json()["results"]] == ["saved"], answer.text[:400]
  assert [one.value for one in workspace.loadObservations(trialCode) if one.plotNumber == first] == ["2026-06-01"]
  refused = client.post(f"/trials/{trialCode}/collect/values", json={"values": [{"plot": first, "assessment": "FLWR", "value": "June", "opened": "2026-06-01"}]},
                        headers={"Origin": "http://localhost"})
  assert refused.status_code != 200 or refused.get_json()["results"][0]["status"] == "refused"
  workspace.close()


def testOtherProgramsAreToldItIsADate():
  package = flowering().package
  trait = _traitRow("FLWR", package.ratingFor("FLWR"), 1)
  assert trait[1] == "date" and trait[3] == "" and trait[4] == "" and trait[6] == ""
  told = variable(package, package.assessmentFor("FLWR"))
  assert told["scale"]["dataType"] == "Date" and "validValues" not in told["scale"] and "units" not in told["scale"]
