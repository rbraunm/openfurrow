# SPDX-License-Identifier: Apache-2.0
"""Planned contrasts, against statsmodels where a design has one error and lmerTest 3.1 with emmeans in R 4.6 where it has several.

lmerTest finds the errors by REML to about six digits; the balanced designs here have them exactly."""

import io
import subprocess
import zipfile

import pandas
import pytest
from pydantic import ValidationError
from statsmodels.formula.api import ols

from openfurrow import TrialPackage
from openfurrow.analysis import AnalysisError, analyzeSplitPlot, analyzeTreatments, estimateContrasts
from openfurrow.analysis.missingPlots import MissingPlotPolicy
from openfurrow.interop.analysisFiles import PlotTable, analysisFiles, sasProgram
from openfurrow.reports.report import buildReport, planMarkdown
from openfurrow.schema import Contrast, TrialLayout
from openfurrow.service import createApp
from openfurrow.validation.cases import _blocks, _field, _splitPlot, _strips
from openfurrow.validation.withR import findRscript
from openfurrow.workspace import EditRefused, Workspace
from storeHelpers import standardStudy
from testMissingInStrata import without

leastSquares = MissingPlotPolicy.leastSquares


def planning(document, contrasts):
  """The trial with these contrasts, each given as {treatment: coefficient}."""
  planned = [{"contrastCode": code, "name": f"Question {code}", "terms": [{"treatmentCode": one, "coefficient": weight} for one, weight in terms.items()]}
             for code, terms in contrasts.items()]
  package = TrialPackage.model_validate(document.package.model_dump(mode="json") | {"contrasts": planned})
  return document.model_copy(update={"package": package})


def estimated(document, alpha=0.05):
  package, layout = document.package, TrialLayout.forPackage(document.package, document.layout, [])
  code = package.assessments[0].assessmentCode
  held = (code, package, layout, document.observations)
  result = analyzeSplitPlot(*held, missingPlots=leastSquares) if package.design.designType.hasStrata else analyzeTreatments(*held, leastSquares)
  return {one.contrastCode: one for one in estimateContrasts(result, package, alpha).contrasts}


def frameOf(document):
  value = {one.plotNumber: one.value for one in document.observations}
  return pandas.DataFrame([{"y": value[plot.plotNumber], "b": plot.block, "t": plot.treatmentCode} for plot in document.layout if plot.plotNumber in value])


rates = {"three": {"25": 1, "50": 1, "75": 1, "100": -3}, "pair": {"150": 2, "25": -2}, "uneven": {"25": 1, "50": 3, "125": -2.5, "150": -1.5}}


@pytest.mark.parametrize("gone", [[], [("25", 2)], [("25", 1), ("25", 2), ("100", 4)]])
def testInBlocksTheyAreStatsmodelsWithAndWithoutMissingPlots(gone):
  document = planning(_blocks("Rates", "gomezSeedRate.csv", lambda row: row["rate"], lambda row: int(row["rep"][1:]), "yield", "kg/ha")(), rates)
  document = without(document, *gone) if gone else document
  fit = ols("y ~ C(b) + C(t)", frameOf(document)).fit()
  for code, terms in rates.items():
    side = sum(weight for weight in terms.values() if weight > 0)
    row = [sum(weight / side for one, weight in terms.items() if name == f"C(t)[T.{one}]") for name in fit.params.index]
    test, found = fit.t_test(row), estimated(document)[code]
    lower, upper = test.conf_int(0.05)[0]
    assert (found.estimate, found.standardError, found.tStatistic, found.pValue, found.lower, found.upper) == pytest.approx(
      (test.effect.item(), test.sd.item(), test.tvalue.item(), float(test.pvalue), lower, upper), rel=1e-7)
    assert found.degreesOfFreedom == fit.df_resid and found.notComputed is None
  narrow = estimated(document, 0.1)["pair"]
  assert (narrow.lower, narrow.upper) == pytest.approx(tuple(fit.t_test("C(t)[T.150] - C(t)[T.25] = 0").conf_int(0.1)[0]), rel=1e-7)


def testWithUnequalReplicationTheyAreStatsmodels():
  document = _field("Herbicides", "gomezHerbicide.csv", "kg/ha")()
  codes = [treatment.treatmentCode for treatment in document.package.treatments]
  terms = {codes[0]: 1, codes[1]: 1, codes[-1]: -2}
  found = estimated(planning(document, {"C": terms}))["C"]
  fit = ols("y ~ C(t) - 1", frameOf(document)).fit()
  test = fit.t_test([terms.get(name[5:-1], 0) / 2 for name in fit.params.index])
  assert (found.estimate, found.standardError, found.pValue, found.degreesOfFreedom) == pytest.approx((test.effect.item(), test.sd.item(), float(test.pvalue), fit.df_resid), rel=1e-7)


def everySub(main, weight):
  return {f"{main}V{index}": weight for index in range(1, 5)}


def testASplitPlotsContrastsAreHeldToTheErrorTheyCompareOver():
  """The published trial with 400 kg/ha times (7 x nitrogen x block mod 5) added to each main plot, so that main plots differ more than subplots."""
  document = _splitPlot()
  plot = {one.plotNumber: one for one in document.layout}
  add = lambda one: 400 * ((int(plot[one.plotNumber].treatmentCode[1]) + 1) * plot[one.plotNumber].block * 7 % 5)
  document = document.model_copy(update={"observations": [one.model_copy(update={"value": one.value + add(one)}) for one in document.observations]})
  others = {code: weight for level in range(1, 6) for code, weight in everySub(f"N{level}", 1).items()}
  found = estimated(planning(document, {
    "main": others | everySub("N0", -5), "sub": {f"N{level}V{index}": 3 if index == 1 else -1 for level in range(6) for index in range(1, 5)},
    "inside": {"N0V1": 1, "N0V2": -1}, "mixed": {"N0V1": 1, "N1V1": -1}, "mixed2": {"N0V1": 1, "N0V2": 1, "N1V1": -2}}))
  reference = {"main": (1574.35, 376.120039787, 10, 4.18576473854, 1.8702847499e-3), "sub": (1432.8703703704, 160.918624099, 36, 8.904316566198, 1.254356635e-10),
               "inside": (-53.3333333333, 482.755872296, 36, -0.110476819432, 0.912644842289),
               "mixed": (-1686.0, 640.755073898, 26.3077, -2.63127061912, 1.404199285e-2), "mixed2": (-1659.3333333333, 593.551814644, 20.9094, -2.795599798357, 1.086436046e-2)}
  for code, (estimate, standardError, freedom, statistic, p) in reference.items():
    one = found[code]
    assert (one.estimate, one.standardError, one.tStatistic) == pytest.approx((estimate, standardError, statistic), rel=1e-6)
    assert one.degreesOfFreedom == pytest.approx(freedom, rel=1e-4) and one.pValue == pytest.approx(p, rel=2e-3)


def testAStripPlotHasThreeErrors():
  levels = ["N0", "N60", "N120"]
  found = estimated(planning(_strips(), {
    "s1": {f"V1{one}": 1 for one in levels} | {f"V2{one}": -1 for one in levels},
    "s2": {f"V{index}N0": 1 for index in range(1, 7)} | {f"V{index}N120": -1 for index in range(1, 7)},
    "s3": {"V1N0": 1, "V1N60": -1, "V2N0": -1, "V2N60": 1}, "s4": {"V1N0": 1, "V2N0": -1}, "s5": {"V1N0": 1, "V2N60": -1}}))
  reference = {"s1": (-869.222222222, 575.860661556, 10, 0.162118833), "s2": (-2350.388888889, 287.468825654, 4, 0.0012186693),
               "s3": (109.5, 370.425078601, 20, 0.770577931), "s4": (-1362.666666667, 717.334292133, 20.89733, 0.071372115), "s5": (-3142.0, 742.609295731, 22.286724, 0.000335158527)}
  for code, (estimate, standardError, freedom, p) in reference.items():
    one = found[code]
    assert (one.estimate, one.standardError) == pytest.approx((estimate, standardError), rel=2e-5)
    assert one.degreesOfFreedom == pytest.approx(freedom, rel=1e-4) and one.pValue == pytest.approx(p, rel=2e-3)


def testWithPlotsMissingInStrataTheyFollowTheLeastSquaresMeans():
  contrasts = {"main": everySub("N1", 1) | everySub("N0", -1), "sub": {f"N{level}V{index}": 1 if index == 1 else -1 for level in range(6) for index in (1, 2)},
               "inside": {"N0V1": 1, "N0V2": -1}, "mixed": {"N0V2": 1, "N1V1": -1}}
  document = without(planning(_splitPlot(), contrasts), ("N0V2", 2), ("N3V2", 1))
  found = estimated(document)
  # Means and unscaled variances of differences by emmeans on the same linear model, as in testMissingInStrata.
  assert (found["main"].estimate, found["main"].standardError, found["main"].degreesOfFreedom) == pytest.approx(
    (5478.16666667 - 3929.27777778, (0.180555555556 * 1943479.46690306 / 10) ** 0.5, 10), rel=1e-9)
  assert (found["inside"].estimate, found["inside"].standardError, found["inside"].degreesOfFreedom) == pytest.approx(
    (4252.66666667 - 3799.77777778, (0.888888888889 * 10789476.7222222 / 34) ** 0.5, 34), rel=1e-9)
  assert found["sub"].estimate == pytest.approx(6553.55555556 - 6008.16666667, rel=1e-9) and found["sub"].degreesOfFreedom == 34
  assert "more than one error" in found["mixed"].notComputed and found["mixed"].estimate is None


@pytest.mark.parametrize(("terms", "said"), [
  ({"A": 1, "B": 1, "C": -1}, "add up to 0"), ({"A": 0.33, "B": 0.33, "C": 0.33, "D": -1}, "add up to 0"), ({"A": 1, "B": 0, "C": -1}, "coefficient of 0"),
  ({"A": 1}, "at least 2"), ({"A": 1, "Z": -1}, "not in the trial")])
def testAContrastThatIsNoneIsRefused(terms, said):
  from testWeb import _packageDict
  given = [{"contrastCode": "C1", "name": "A question", "terms": [{"treatmentCode": one, "coefficient": weight} for one, weight in terms.items()]}]
  with pytest.raises(ValidationError, match=said):
    TrialPackage.model_validate(_packageDict | {"contrasts": given})
  whole = {"contrastCode": "C1", "name": "A question", "terms": [{"treatmentCode": "A", "coefficient": 1}, {"treatmentCode": "B", "coefficient": -1}]}
  with pytest.raises(ValidationError, match="names each treatment once"):
    Contrast.model_validate(whole | {"terms": whole["terms"] + [{"treatmentCode": "A", "coefficient": 1}, {"treatmentCode": "C", "coefficient": -1}]})
  with pytest.raises(ValidationError, match="duplicate contrastCode"):
    TrialPackage.model_validate(_packageDict | {"contrasts": [whole, whole]})


@pytest.fixture
def seeds():
  return planning(_blocks("Rates", "gomezSeedRate.csv", lambda row: row["rate"], lambda row: int(row["rep"][1:]), "yield", "kg/ha")(), rates)


def testTheReportAndThePlanHaveThem(seeds):
  layout = TrialLayout.forPackage(seeds.package, seeds.layout, [])
  report = buildReport(seeds.package, layout, seeds.observations)
  assert "| three | Question three | 25 1; 50 1; 75 1; 100 -3 |" in report and "| uneven | Question uneven | 25 1; 50 3; 125 -2.5; 150 -1.5 |" in planMarkdown(seeds.package)
  one = estimated(seeds)["three"]
  assert f"| Question three | {one.estimate:.3f} | {one.standardError:.3f} | {one.lower:.3f} to {one.upper:.3f} | 15 | {one.tStatistic:.2f} | {one.pValue:.4f} |" in report
  assert "### Planned contrasts" not in buildReport(seeds.package.model_copy(update={"contrasts": []}), layout, seeds.observations)


def testATreatmentLeftOutOfTheAnalysisIsNamed(seeds):
  package = seeds.package.model_dump(mode="json")
  package["treatments"][0]["role"] = "untreatedControl"
  package["assessments"][0]["untreatedCheck"] = "excluded"
  code = package["treatments"][0]["treatmentCode"]
  found = estimated(seeds.model_copy(update={"package": TrialPackage.model_validate(package)}))
  assert [one for one, terms in rates.items() if code in terms] == [one for one, held in found.items() if held.notComputed]
  assert all(f"treatment {code} is left out" in held.notComputed for held in found.values() if held.notComputed)


def testTheScriptForRComputesThem(seeds, tmp_path):
  if findRscript() is None:
    pytest.skip("R is not installed")
  document = without(seeds, ("25", 2))
  with zipfile.ZipFile(io.BytesIO(analysisFiles(document, {
    "analysis.meanComparison": "protectedLSD", "analysis.significanceLevel": 0.05, "analysis.missingPlots": "leastSquares"}))) as archive:
    archive.extractall(tmp_path)
  done = subprocess.run([findRscript(), "analysis.R"], cwd=tmp_path, capture_output=True, text=True)
  assert done.returncode == 0, done.stderr[-2000:]
  told, found = pandas.read_csv(tmp_path / "r-contrasts.csv").set_index("contrast"), estimated(document)
  for code, one in found.items():
    assert tuple(told.loc[code, ["estimate", "standardError", "df", "t", "p", "lower", "upper"]]) == pytest.approx(
      (one.estimate, one.standardError, one.degreesOfFreedom, one.tStatistic, one.pValue, one.lower, one.upper), rel=1e-7)


def testTheyArePlannedBeforeTheFirstValueKeptAndServed(seeds, newStore):
  path = newStore("contrasts")
  workspace = Workspace.create(path)
  workspace.addDocument(seeds, standardStudy(workspace))
  trialCode, code = seeds.package.trial.trialCode, seeds.package.assessments[0].assessmentCode
  held = workspace.loadPackage(trialCode)
  assert held.contrasts == seeds.package.contrasts
  with pytest.raises(EditRefused, match="editing.contrasts"):
    workspace.editPackage(trialCode, held.model_copy(update={"contrasts": held.contrasts[:1]}))
  client = createApp(path).test_client()
  served = client.get(f"/api/v1/trials/{trialCode}/contrasts/{code}").get_json()
  assert [one["contrastCode"] for one in served["contrasts"]] == list(rates) and served["contrasts"][1]["estimate"] == pytest.approx(estimated(seeds)["pair"].estimate)
  page = client.get(f"/trials/{trialCode}/record/contrasts").get_data(as_text=True)
  assert "Question uneven" in page and "adding up to 0" in page
  run = workspace.keepAnalysis(trialCode, "")
  assert workspace.reproduceAnalysis(trialCode, run.number).matches


def testAnAnalysisThatFailsLeavesNoContrast(seeds):
  layout = TrialLayout.forPackage(seeds.package, seeds.layout, [])
  with pytest.raises(AnalysisError, match="missing"):
    analyzeTreatments(seeds.package.assessments[0].assessmentCode, seeds.package, layout, without(seeds, ("25", 1)).observations)


def testTheSASProgramEstimatesThem(seeds):
  """Every coefficient stands in the order the class levels are read, which is the trial's own, and the divisor makes the sides averages."""
  program = sasProgram(PlotTable(seeds), {"analysis.meanComparison": "protectedLSD", "analysis.significanceLevel": 0.05, "analysis.missingPlots": "refuse"})
  codes = [one.treatmentCode for one in seeds.package.treatments]
  for contrast in seeds.package.contrasts:
    weights = {term.treatmentCode: term.coefficient for term in contrast.terms}
    numbers = " ".join(f"{weights.get(code, 0.0):g}" for code in codes)
    divisor = sum(value for value in weights.values() if value > 0)
    assert f"  estimate '{contrast.name}' treatment {numbers} / divisor={divisor:g};" in program
  assert program.count("estimate ") == len(seeds.package.contrasts), "the contrasts go with the treatment means, not with the factors"


def testAContrastOfATreatmentLeftOutOfTheAnalysisIsSaidSo():
  document = planning(_blocks("Rates", "gomezSeedRate.csv", lambda row: row["rate"], lambda row: int(row["rep"][1:]), "yield", "kg/ha")(), {"pair": {"150": 1, "25": -1}})
  package = document.package.model_dump(mode="json")
  package["treatments"][0]["role"] = "untreatedControl"
  package["assessments"][0]["untreatedCheck"] = "excluded"
  left = document.model_copy(update={"package": TrialPackage.model_validate(package)})
  program = sasProgram(PlotTable(left), {"analysis.meanComparison": "protectedLSD", "analysis.significanceLevel": 0.05, "analysis.missingPlots": "refuse"})
  untreated = package["treatments"][0]["treatmentCode"]
  if untreated in ("150", "25"):
    assert "it names a treatment this assessment leaves out" in program
  else:
    assert "estimate 'Question pair' treatment" in program and f" {untreated} " not in program
