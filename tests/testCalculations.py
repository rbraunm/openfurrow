# SPDX-License-Identifier: Apache-2.0
"""Values worked out from others: the worked examples of extension publications, formulas, and what is recorded staying what is recorded."""

import csv
import io
import zipfile

import pytest
from pydantic import ValidationError

from analysisDocuments import codes, documentOf
from openfurrow.analysis import AnalysisError, analyzeTreatments, summarizeValues
from openfurrow.analysis.plotValues import plotValues
from openfurrow.config.profile import ImportProfile
from openfurrow.exchange import exportJson, importJson
from openfurrow.identity import Actor
from openfurrow.importers import ObservationImportError
from openfurrow.interop.analysisFiles import analysisFiles
from openfurrow.interop.fieldbook import writeTraitFile
from openfurrow.reports import buildReport
from openfurrow.schema import Observation, TrialDocument, TrialLayout, TrialPackage, contentHash
from openfurrow.schema.calculation import kilogramsPer, squareMetersPer, yieldUnit
from openfurrow.schema.formula import Formula, FormulaError
from openfurrow.service import createApp
from openfurrow.workspace import StoreError, Workspace
from storeHelpers import standardStudy
from testDeviations import excluding

corn = {"yieldFromPlot": {"weightAssessmentCode": "WEIGHT", "harvestedArea": {"value": 400, "unit": "ft2"}, "moistureAssessmentCode": "MOISTURE", "standardMoisture": 15.5,
                          "bushelWeight": {"value": 56, "unit": "lb"}}}


def trialOf(calculation, unit="bu/ac", weightUnit="lb", **more):
  """A trial that weighs each plot, takes the moisture and works a third assessment out."""
  numeric = {"dataType": "numeric"}
  return documentOf(
    {"designType": "rcbd", "replications": 4}, treatments=codes,
    ratings=[{"ratingCode": "WEIGHT", "name": "Plot weight", "unit": weightUnit} | numeric, {"ratingCode": "MOISTURE", "name": "Moisture", "unit": "%"} | numeric,
             {"ratingCode": "YIELD", "name": "Yield", "unit": unit} | numeric],
    assessments=[{"assessmentCode": "WEIGHT", "ratingCode": "WEIGHT"}, {"assessmentCode": "MOISTURE", "ratingCode": "MOISTURE"},
                 {"assessmentCode": "YIELD", "ratingCode": "YIELD", "calculation": calculation}], **more)


def withValues(document, **values):
  """The trial with one plot's values, the others left out."""
  number = document.layout[0].plotNumber
  return document.model_copy(update={"observations": [Observation(plotNumber=number, assessmentCode=code, value=value) for code, value in values.items()]})


def valueOf(document, code="YIELD"):
  [value] = plotValues(code, document.package, document.observations).values()
  return value


def testTheCornOfOhioStateGivesTheBushelsItsProtocolPrints():
  """Ohio State University Soil Fertility Lab, Procedure for Calculating Grain Yields of Agronomic Crops (2021): 93.1 lb at 17.4 % on 10 by 40 feet. The protocol cuts the
  ratio of dry matter to 0.98 and the area to 0.00918 acres on the way, so it prints 9,906.69 lb/ac, 176.9 bu/ac and 11.10 Mg/ha where the full figures give 9,910.62."""
  measured = {"WEIGHT": 93.1, "MOISTURE": 17.4}
  assert valueOf(withValues(trialOf(corn), **measured)) == pytest.approx(176.9, abs=0.1)
  plain = {"yieldFromPlot": {name: value for name, value in corn["yieldFromPlot"].items() if name != "bushelWeight"}}
  assert valueOf(withValues(trialOf(plain, "lb/ac"), **measured)) == pytest.approx(9906.69, rel=5e-4)
  assert valueOf(withValues(trialOf(plain, "Mg/ha"), **measured)) == pytest.approx(11.10, abs=0.01)


def testTheMoistureOfFloridaAndTheSoybeanOfMississippi():
  """UF/IFAS SS-AGR-443: 10,000 lb/ac at 20 % are 9,467 lb/ac at 15.5 %. Mississippi Soybean Promotion Board, Conversion Factors (2025): 3000 g at 15 % are 2931 g at 13 %."""
  acre = {"yieldFromPlot": {"weightAssessmentCode": "WEIGHT", "harvestedArea": {"value": 1, "unit": "ac"}, "moistureAssessmentCode": "MOISTURE", "standardMoisture": 15.5}}
  assert round(valueOf(withValues(trialOf(acre, "lb/ac"), WEIGHT=10_000.0, MOISTURE=20.0))) == 9467
  assert round(valueOf(withValues(trialOf({"formula": "[WEIGHT] * (100 - [MOISTURE]) / (100 - 13)"}, "g", "g"), WEIGHT=3000.0, MOISTURE=15.0))) == 2931


@pytest.mark.parametrize("weight, area, unit, expected", [
  ("kg", {"value": 12, "unit": "m2"}, "kg/ha", 10_000 / 12), ("g", {"value": 12, "unit": "m2"}, "t/ha", 0.01 / 12), ("kg", {"value": 1, "unit": "ha"}, "kg/ha", 1.0),
  ("lb", {"value": 43_560, "unit": "ft2"}, "lb/ac", 1.0), ("lb", {"value": 1, "unit": "ac"}, "kg/ha", 1.12085), ("t", {"value": 1, "unit": "ha"}, "lb/ac", 892.18), ("kg", {"value": 3, "unit": "yd2"}, "g/m2", 1000 / 2.50838208)])
def testUnitsOfWeightAndAreaMeetInTheYield(weight, area, unit, expected):
  """The factors between lb/ac and kg/ha are those of the Ohio State protocol."""
  document = trialOf({"yieldFromPlot": {"weightAssessmentCode": "WEIGHT", "harvestedArea": area}}, unit, weight)
  assert valueOf(withValues(document, WEIGHT=1.0)) == pytest.approx(expected, rel=5e-6)


def testAMegagramIsNoMilligram():
  assert (kilogramsPer("Mg"), kilogramsPer("mg"), kilogramsPer("KG"), squareMetersPer("Ha")) == (1000.0, 1e-6, 1.0, 10_000.0)
  for unit in ("MG", "stone", None):
    with pytest.raises(ValueError, match="no unit of weight"):
      kilogramsPer(unit)
  for unit in ("kg", "", "kg/plot", "plants/ha"):
    with pytest.raises(ValueError):
      yieldUnit(unit)


@pytest.mark.parametrize("text, expected", [
  ("2 + 3 * [A]", 14), ("(2 + 3) * [A]", 20), ("-[A] ^ 2", -16), ("[A] ^ 0.5 ^ 2", 4 ** 0.25), ("[A] - 1 - 1", 2), ("[A] / 2 / 2", 1), ("2 ^ -[A]", 1 / 16), ("--[A]", 4),
  ("100 * [B 2-x] / ([A] + [B 2-x])", 100 * 9 / 13), ("mean([A], [B 2-x], 2)", 5), ("max([A], [B 2-x]) - min([A], [B 2-x])", 5), ("sqrt([B 2-x]) + abs(-[A]) + sum([A], 1)", 12),
  ("ln(exp([A])) + log10(100 * [A] / [A])", 6), ("1.5e2 * [A]", 600), ("[ A ]", 4)])
def testAFormulaIsWorkedOutAsWritten(text, expected):
  assert Formula(text).valueFor({"A": 4.0, "B 2-x": 9.0}) == pytest.approx(expected)


@pytest.mark.parametrize("text, reason", [
  ("", "needs a number"), ("3 + 4", "names at least one assessment"), ("[A] +", "at its end"), ("[A] [B]", "lacks an operation before 'B'"), ("[A", "cannot be read"), ("round([A])", "is no function"),
  ("sqrt([A], 2)", "takes one value"), ("([A]", r"needs '\)' at its end"), ("A * 2", "square brackets"), ("(" * 60 + "[A]" + ")" * 60, "nested"), ("^".join(["[A]"] * 60), "nested"),
  ("__import__('os')", "cannot be read"), ("[A] * " * 100 + "1", "at most 500")])
def testAFormulaThatCannotBeReadIsRefusedWithItsPlace(text, reason):
  with pytest.raises(FormulaError, match=reason):
    Formula(text)


@pytest.mark.parametrize("calculation, unit, reason", [
  ({"formula": "[NOPE] * 2"}, "g", "'NOPE', which is not declared"), ({"formula": "[YIELD] * 2"}, "g", "worked out from itself"), (corn, "kg/ha", "a yield in bushels needs the bushelWeight, and no other"),
  ({"yieldFromPlot": {name: value for name, value in corn["yieldFromPlot"].items() if name != "bushelWeight"}}, "bu/ac", "a yield in bushels needs"), (corn, "bushels", "no unit of yield"),
  ({"yieldFromPlot": corn["yieldFromPlot"] | {"weightAssessmentCode": "MOISTURE"}}, "bu/ac", "no unit of weight"), ({"yieldFromPlot": corn["yieldFromPlot"] | {"moistureAssessmentCode": "WEIGHT"}}, "bu/ac", "is in % of the wet weight"),
  ({"yieldFromPlot": corn["yieldFromPlot"] | {"standardMoisture": None}}, "bu/ac", "go together"), ({}, "g", "either a yield from the plot or a formula"), (corn | {"formula": "[WEIGHT]"}, "bu/ac", "either a yield"),
  ({"yieldFromPlot": corn["yieldFromPlot"] | {"harvestedArea": {"value": 0, "unit": "ft2"}}}, "bu/ac", "greater than zero")])
def testACalculationThatDoesNotFitTheTrialIsRefused(calculation, unit, reason):
  with pytest.raises(ValidationError, match=reason):
    trialOf(calculation, unit)


def testAssessmentsWorkedOutFromEachOtherAreRefused():
  document = trialOf({"formula": "[WEIGHT] * 2"}, "g")
  package = document.package.model_dump(mode="json")
  package["assessments"][0]["calculation"] = {"formula": "[YIELD] / 2"}
  with pytest.raises(ValidationError, match="worked out from itself"):
    TrialPackage.model_validate(package)


def testAPlotWithoutOneOfTheValuesHasNoneAndOneOutOfReasonStopsTheAnalysis():
  document = trialOf(corn, without=(2,))
  gone, other = document.layout[2].plotNumber, document.layout[5].plotNumber
  observations = [one for one in document.observations if (one.plotNumber, one.assessmentCode) != (other, "MOISTURE")]
  values = plotValues("YIELD", document.package, observations)
  assert gone not in values and values[other] is None and sum(value is not None for value in values.values()) == 14
  wet = [one.model_copy(update={"value": 100.0}) if (one.plotNumber, one.assessmentCode) == (other, "MOISTURE") else one for one in document.observations]
  with pytest.raises(AnalysisError, match=f"on plot {other}: a moisture is from 0 to less than 100"):
    plotValues("YIELD", document.package, wet)
  ratio = trialOf({"formula": "[WEIGHT] / ([MOISTURE] - [MOISTURE])"}, "g")
  with pytest.raises(AnalysisError, match="divides by zero"):
    plotValues("YIELD", ratio.package, ratio.observations)


def testTheAnalysisIsTheOneOfTheSameValuesRecorded():
  document = trialOf(corn)
  layout = TrialLayout.forPackage(document.package, document.layout, [])
  package = document.package.model_dump(mode="json")
  package["assessments"][2]["calculation"] = None
  recorded = TrialPackage.model_validate(package)
  values = [Observation(plotNumber=number, assessmentCode="YIELD", value=value) for number, value in plotValues("YIELD", document.package, document.observations).items()]
  assert analyzeTreatments("YIELD", document.package, layout, document.observations) == analyzeTreatments("YIELD", recorded, layout, values)


def testWhatIsExcludedFromASourceIsExcludedFromWhatIsWorkedOut():
  document = trialOf(corn)
  layout = TrialLayout.forPackage(document.package, document.layout, [])
  deviations = [excluding(layout, {("a-1", 1)}, excludedAssessmentCodes=["MOISTURE"]), excluding(layout, {("a_1", 2)}, number=2, excludedAssessmentCodes=["YIELD"])]
  held = (document.package, layout, document.observations, deviations)
  assert [sum(plot.excluded for plot in summarizeValues(code, *held).plots) for code in ("WEIGHT", "MOISTURE", "YIELD")] == [0, 1, 2]


def testTheTrialKeepsItThroughTheStoreAndAFile(newStore, tmp_path):
  document = trialOf(corn)
  workspace = Workspace.create(newStore("calculated"), Actor.operator("t"))
  code = workspace.addDocument(document, standardStudy(workspace))
  assert workspace.loadPackage(code) == document.package
  exportJson(document, str(tmp_path / "trial.json"))
  assert contentHash(importJson(str(tmp_path / "trial.json"))) == contentHash(document) == workspace.contentHashFor(code)
  assert TrialDocument.model_validate_json(document.model_dump_json()).package.assessments[2].calculation.told() == "[WEIGHT] * (100 - [MOISTURE]) / (100 - 15.5) / (400 ft2) / (56 lb/bu)"
  workspace.close()


@pytest.fixture
def served(newStore):
  location = newStore("calculations")
  workspace = Workspace.create(location, Actor.operator("t"))
  code = workspace.addDocument(trialOf(corn), standardStudy(workspace))
  yield workspace, createApp(location).test_client(), code
  workspace.close()


def testNothingIsRecordedForIt(served, tmp_path):
  workspace, client, code = served
  with pytest.raises((StoreError, ObservationImportError, ValueError), match="worked out from other"):
    workspace.recordValues(code, "YIELD", [Observation(plotNumber=101, assessmentCode="YIELD", value=3.0)])
  with pytest.raises(ObservationImportError, match="worked out from others"):
    workspace.importObservationFile(code, "wide.csv", b"plotNumber,WEIGHT,YIELD\n101,90,170\n", ImportProfile(format="wide"))
  assert client.get(f"/trials/{code}/entry?assessment=YIELD").status_code == 404 and client.get(f"/trials/{code}/collect?assessment=YIELD").status_code == 404
  for page in ("entry", "collect", "field-sheet"):
    assert 'value="YIELD"' not in client.get(f"/trials/{code}/{page}").text and "assessment=YIELD" not in client.get(f"/trials/{code}/{page}").text
  writeTraitFile(workspace.loadPackage(code), tmp_path / "traits.trt")
  assert "YIELD" not in (tmp_path / "traits.trt").read_text(encoding="utf-8")


def testThePagesTellHowItIsWorkedOut(served):
  workspace, client, code = served
  told = "[WEIGHT] * (100 - [MOISTURE]) / (100 - 15.5) / (400 ft2) / (56 lb/bu)"
  report = buildReport(*(lambda document: (document.package, TrialLayout.forPackage(document.package, document.layout, []), document.observations))(workspace._documentFor(code)))
  assert report.count(f"YIELD is worked out on every plot: `{told}`") == 2 and "### Analysis of variance" in report[report.index("## Assessment: Yield (YIELD)"):]
  assert told in client.get(f"/trials/{code}/report").text and "<svg" in client.get(f"/trials/{code}/values?assessment=YIELD").text
  quality = client.get(f"/api/v1/trials/{code}/quality").json
  assert [(one["assessmentCode"], one["complete"], one["missing"]) for one in quality] == [("WEIGHT", 16, []), ("MOISTURE", 16, []), ("YIELD", 16, [])]
  form = client.get(f"/trials/{code}/record/assessments").text
  assert 'name="assessments.2.calculation.yieldFromPlot.harvestedArea.value"' in form and "Or a formula" in form


def testTheFilesForOtherProgramsHoldTheValues(served):
  workspace, _, code = served
  with zipfile.ZipFile(io.BytesIO(analysisFiles(workspace._documentFor(code), {"analysis.significanceLevel": 0.05, "analysis.meanComparison": "protectedLSD", "analysis.missingPlots": "refuse"}))) as archive:
    rows = list(csv.DictReader(io.StringIO(archive.read("plots.csv").decode())))
  document = workspace._documentFor(code)
  values = plotValues("YIELD", document.package, document.observations)
  assert {int(row["plot"]): float(row["YIELD"]) for row in rows} == pytest.approx(values)
