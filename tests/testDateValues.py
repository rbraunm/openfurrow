# SPDX-License-Identifier: Apache-2.0
"""A date as a value: the day a plot flowered, headed or was harvested, recorded as the day of the calendar it was."""

import pytest
from pydantic import ValidationError

from analysisDocuments import codes, documentOf
from datetime import date

from openfurrow.analysis import AnalysisError, analyzeRandomBlocks, analyzeTreatments
from openfurrow.analysis.plotValues import analysedValues
from openfurrow.analysis.unusual import unusualValues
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
  assert told["assessments"][0]["day"] is True and told["assessments"][0]["counted"] is False and told["assessments"][0]["written"] is False and told["assessments"][0]["allowedValues"] is None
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


def sown(document, day="2026-04-01"):
  """The same trial, with the day it was sown."""
  given = document.package.model_dump(mode="json")
  given["planting"] = dict(given.get("planting") or {}, sowingDate=day)
  return document.model_copy(update={"package": TrialPackage.model_validate(given)})


def testTheAnalysisCountsTheDaysFromSowing():
  """Every value becomes the days from the day the trial was sown, and the analysis is that of those numbers."""
  document = sown(flowering())
  layout = TrialLayout.forPackage(document.package, document.layout, document.checkPlots)
  days = analysedValues("FLWR", document.package, document.observations)
  byPlot = {one.plotNumber: str(one.value) for one in document.observations}
  assert days == {plot: float((date.fromisoformat(byPlot[plot]) - date(2026, 4, 1)).days) for plot in byPlot}
  held = analyzeTreatments("FLWR", document.package, layout, document.observations)
  asNumbers = documentOf({"designType": "rcbd", "replications": 4}, treatments=codes,
                         ratings=[{"ratingCode": "FLWR", "name": "Days to flowering", "dataType": "numeric", "unit": "days"}],
                         assessments=[{"assessmentCode": "FLWR", "ratingCode": "FLWR"}])
  same = [Observation(plotNumber=plot, assessmentCode="FLWR", value=value) for plot, value in days.items()]
  numeric = analyzeTreatments("FLWR", asNumbers.package, TrialLayout.forPackage(asNumbers.package, asNumbers.layout, asNumbers.checkPlots), same)
  assert [(one.source, one.degreesOfFreedom, one.sumOfSquares) for one in held.table] == [(one.source, one.degreesOfFreedom, one.sumOfSquares) for one in numeric.table]
  assert [one.mean for one in held.treatmentMeans] == [one.mean for one in numeric.treatmentMeans]


def testWithoutTheDayItWasSownTheDaysAreNotAnalysed():
  document = flowering()
  layout = TrialLayout.forPackage(document.package, document.layout, document.checkPlots)
  with pytest.raises(AnalysisError, match="which this trial does not record"):
    analyzeTreatments("FLWR", document.package, layout, document.observations)
  with pytest.raises(AnalysisError, match="which this trial does not record"):
    analysedValues("FLWR", document.package, document.observations)
  report = buildReport(document.package, layout, document.observations)
  assert "The days are not analysed" in report and "Analysis of variance" not in report


def testTheReportCountsTheDaysAndSaysWhatFrom():
  document = sown(flowering())
  layout = TrialLayout.forPackage(document.package, document.layout, document.checkPlots)
  report = buildReport(document.package, layout, document.observations)
  held = analyzeTreatments("FLWR", document.package, layout, document.observations)
  assert "### The days recorded" in report and "### Analysis of variance" in report
  assert "counts each day as the days from sowing on 4/1/2026" in report
  assert f"- Grand mean: {held.grandMean:.3f} (days)" in report and "| Treatment | Name | Mean (days) | Group |" in report


def testTheMixedModelAndTheUnusualValuesCountDaysToo():
  document = sown(flowering())
  layout = TrialLayout.forPackage(document.package, document.layout, document.checkPlots)
  mixed = analyzeRandomBlocks("FLWR", document.package, layout, document.observations)
  held = analyzeTreatments("FLWR", document.package, layout, document.observations)
  assert mixed.components[-1].variance == pytest.approx(held.errorMeanSquare, rel=1e-9)
  first = document.observations[0]
  far = [one if one is not first else one.model_copy(update={"value": "2026-09-30"}) for one in document.observations]
  [found] = unusualValues("FLWR", document.package, layout, far)
  assert found.plotNumber == first.plotNumber and found.value == float((date(2026, 9, 30) - date(2026, 4, 1)).days)


def bagNumbers(**more):
  """A trial whose one assessment is the number written on each plot's bag."""
  return documentOf({"designType": "rcbd", "replications": 4}, treatments=codes,
                    ratings=[{"ratingCode": "BAG", "name": "Bag number", "dataType": "text"}],
                    assessments=[{"assessmentCode": "BAG", "ratingCode": "BAG"}], **more)


@pytest.mark.parametrize(("given", "message"), [
  ({"unit": "kg"}, "takes no unit"),
  ({"allowedValues": ["a", "b"]}, "takes no allowedValues"),
  ({"transform": "log10"}, "cannot declare a transform"),
])
def testTextTakesNoneOfWhatANumberOrACategoryTakes(given, message):
  with pytest.raises(ValidationError, match=message):
    Rating.model_validate({"ratingCode": "BAG", "name": "Bag number", "dataType": "text"} | given)


@pytest.mark.parametrize(("value", "refused"), [("A-1194/7", False), ("x" * 200, False), ("x" * 201, True), ("   ", True), (12.0, True)]) 
def testATextValueIsSomethingWrittenAndNotTooLong(value, refused):
  document = bagNumbers()
  given = {"package": document.package.model_dump(mode="json"), "layout": [one.model_dump(mode="json") for one in document.layout],
           "observations": [{"plotNumber": document.layout[0].plotNumber, "assessmentCode": "BAG", "value": value}]}
  if refused:
    with pytest.raises(ValidationError, match="is no text to record"):
      TrialDocument.model_validate(given)
  else:
    assert TrialDocument.model_validate(given).observations[0].value == value


def testTheEntryTableAndTheFileImporterTakeTheText(tmp_path):
  rating = Rating.model_validate({"ratingCode": "BAG", "name": "Bag number", "dataType": "text"})
  assert readEntry(" A-1194/7 ", rating, ".") == "A-1194/7"
  with pytest.raises(EntryRefused) as refusal:
    readEntry("x" * 201, rating, ".")
  assert refusal.value.reasonKey == "web.entry.refused.tooLong"
  document = bagNumbers()
  layout = TrialLayout.forPackage(document.package, document.layout, document.checkPlots)
  first = document.layout[0].plotNumber
  path = tmp_path / "bags.csv"
  path.write_text(f"plotNumber,assessmentCode,value\n{first},BAG,A-1194/7\n", encoding="utf-8")
  held = importObservations(str(path), document.package, layout, ImportProfile())
  assert [(one.plotNumber, one.value) for one in held.observations] == [(first, "A-1194/7")]


def testTheReportListsWhatWasWrittenAtEachPlot():
  document = bagNumbers()
  layout = TrialLayout.forPackage(document.package, document.layout, document.checkPlots)
  written = [Observation(plotNumber=plot.plotNumber, assessmentCode="BAG", value=f"BAG-{plot.plotNumber}") for plot in layout.plots[:3]]
  report = buildReport(document.package, layout, written)
  assert "### What was written at each plot" in report and "| Plot | Treatment | Written |" in report
  for plot in layout.plots[:3]:
    assert f"| {plot.plotNumber} | Treatment {plot.treatmentCode} | BAG-{plot.plotNumber} |" in report
  assert "Analysis of variance" not in report and "No value" not in report
  assert "Nothing is written for this assessment." in buildReport(document.package, layout, [])


def testTheFieldPageTakesTheTextAndOtherProgramsAreToldItIsText(newStore):
  location = newStore("bags")
  workspace = Workspace.create(location, Actor.operator("t"))
  document = bagNumbers()
  trialCode = workspace.addDocument(document, standardStudy(workspace))
  first = document.layout[0].plotNumber
  client = createApp(location).test_client()
  told = client.get(f"/trials/{trialCode}/collect/data?assessment=BAG").get_json()
  assert told["assessments"][0]["written"] is True and told["assessments"][0]["day"] is False
  held = next(str(one.value) for one in workspace.loadObservations(trialCode) if one.plotNumber == first)
  answer = client.post(f"/trials/{trialCode}/collect/values", json={"values": [{"plot": first, "assessment": "BAG", "value": "A-1194/7", "opened": held}]},
                       headers={"Origin": "http://localhost"})
  assert answer.status_code == 200 and [one["status"] for one in answer.get_json()["results"]] == ["saved"], answer.text[:300]
  assert [one.value for one in workspace.loadObservations(trialCode) if one.plotNumber == first] == ["A-1194/7"]
  trait = _traitRow("BAG", document.package.ratingFor("BAG"), 1)
  assert trait[1] == "text" and trait[6] == ""
  assert variable(document.package, document.package.assessmentFor("BAG"))["scale"]["dataType"] == "Text"
  workspace.close()
