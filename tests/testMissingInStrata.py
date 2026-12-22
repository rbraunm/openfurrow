# SPDX-License-Identifier: Apache-2.0
"""Split and strip plots with plots missing, against R 4.6 (car 3.1's Type III table and emmeans on the same linear model) and statsmodels."""

import io
import math
import subprocess
import zipfile

import pandas
import pytest
from statsmodels.formula.api import ols
from statsmodels.stats.anova import anova_lm

from openfurrow.analysis import AnalysisError, MeanComparison, assessAssumptions
from openfurrow.analysis.anova import collectBlockTreatmentCells
from openfurrow.analysis.distributions import tCriticalValue
from openfurrow.analysis.missingPlots import MissingPlotPolicy
from openfurrow.analysis.splitPlot import _withPlotsMissing, analyzeSplitPlot, separateFactorMeans, splitPlotInteractionComparisons
from openfurrow.interop.analysisFiles import analysisFiles
from openfurrow.reports.report import buildReport
from openfurrow.schema import TrialLayout
from openfurrow.validation.cases import _splitPlot, _strips
from openfurrow.validation.withR import findRscript

leastSquares = MissingPlotPolicy.leastSquares


def without(document, *gone):
  """The published trial without the plots of these treatments in these blocks."""
  plots = {plot.plotNumber for plot in document.layout if (plot.treatmentCode, plot.block) in gone}
  assert len(plots) == len(gone)
  return document.model_copy(update={"observations": [one for one in document.observations if one.plotNumber not in plots]})


def analysed(document, policy=leastSquares):
  code = document.package.assessments[0].assessmentCode
  return analyzeSplitPlot(code, document.package, TrialLayout.forPackage(document.package, document.layout, []), document.observations, missingPlots=policy)


@pytest.fixture(scope="module")
def rice():
  return without(_splitPlot(), ("N0V2", 2), ("N3V2", 1))


@pytest.fixture(scope="module")
def strips():
  return without(_strips(), ("V1N120", 1))


def rows(result):
  return {row.source: (row.degreesOfFreedom, row.sumOfSquares) for row in result.table}


def testTheSplitPlotsTableIsRs(rice):
  result = analysed(rice)
  assert rows(result) == {
    "block": (2, pytest.approx(796682.1, abs=0.06)), "mainPlot": (5, pytest.approx(29911555.8, abs=0.06)), "mainPlotError": (10, pytest.approx(1943479.5, abs=0.06)),
    "subPlot": (3, pytest.approx(85493734.7, abs=0.06)), "interaction": (15, pytest.approx(69730032.2, abs=0.06)), "subPlotError": (34, pytest.approx(10789476.7, abs=0.06)),
    "total": (69, pytest.approx(rows(result)["total"][1]))}
  tested = {row.source: row.fStatistic for row in result.table if row.fStatistic is not None}
  assert tested["subPlot"] == pytest.approx(89.80315, abs=1e-5) and tested["interaction"] == pytest.approx(14.64897, abs=1e-5)
  assert tested["mainPlot"] == pytest.approx((29911555.8 / 5) / (1943479.5 / 10), rel=1e-7)
  assert [mean.mean for mean in result.mainPlotMeans] == pytest.approx([3929.27777778, 5478.16666667, 5866.25, 5769.97222222, 5812.0, 5796.75], rel=1e-10)
  assert [mean.mean for mean in result.subPlotMeans] == pytest.approx([6553.55555556, 6008.16666667, 5564.44444444, 3642.11111111], rel=1e-10)
  means = {mean.treatmentCode: (mean.mean, mean.observationCount) for mean in result.treatmentMeans}
  assert means["N0V2"] == (pytest.approx(3799.77777778, rel=1e-10), 2) and means["N3V2"] == (pytest.approx(6517.22222222, rel=1e-10), 2) and means["N5V4"] == (pytest.approx(1880.66666667), 3)
  assert sorted((cell.treatmentCode, cell.block) for cell in result.missingCells) == [("N0V2", 2), ("N3V2", 1)]


def testTheStripPlotsTableIsRs(strips):
  result = analysed(strips)
  assert {source: (freedom, round(squares, 1)) for source, (freedom, squares) in rows(result).items() if source != "total"} == {
    "block": (2, 8751497.0), "mainPlot": (5, 57004021.3), "mainPlotError": (10, 14932002.7), "subPlot": (2, 47136576.4), "subPlotError": (4, 2324126.1),
    "interaction": (10, 21428520.7), "interactionError": (19, 8189254.5)}
  tested = {row.source: row.fStatistic for row in result.table if row.fStatistic is not None}
  assert tested["subPlot"] == pytest.approx((47136576.4 / 2) / (2324126.1 / 4), rel=1e-7) and tested["interaction"] == pytest.approx(4.97166, abs=1e-5)
  assert [mean.mean for mean in result.subPlotMeans] == pytest.approx([4020.61111111, 5478.22222222, 6351.925], rel=1e-10)


def testEachPairIsHeldToItsOwnStandardError(rice):
  """emmeans' variances of the differences, unscaled: 13/72 with one of the plots' levels, 14/72 between both, 1/6 for the others."""
  result = analysed(rice)
  main = separateFactorMeans(result, "N", meanComparison=MeanComparison.lsd)
  assert main.criticalDifference is None and result.mainPlotErrorDegreesOfFreedom == 10
  covariance = result.mainPlotCovariance
  between = lambda first, second: covariance[first][first] + covariance[second][second] - 2 * covariance[first][second]
  assert [between(0, 1), between(0, 3), between(1, 2)] == pytest.approx([0.180555555556, 0.194444444444, 0.166666666667], rel=1e-10)
  assert {group.levelCode: group.standardError for group in main.groups}["N1"] == pytest.approx(math.sqrt(result.mainPlotErrorMeanSquare / 12), rel=1e-10)
  cells = result.combinationCovariance
  assert cells[0][0] + cells[1][1] - 2 * cells[0][1] == pytest.approx(0.888888888889, rel=1e-10)
  means = {(mean.treatmentCode[:2], mean.treatmentCode[2:]): mean.mean for mean in result.treatmentMeans}
  comparisons = splitPlotInteractionComparisons(result, means, meanComparison=MeanComparison.lsd)
  needed = tCriticalValue(0.025, 34) * math.sqrt(result.subPlotErrorMeanSquare * 0.888888888889)
  letters = comparisons.letters["N0"]
  assert (set(letters["V4"]) & set(letters["V2"]) == set()) == (means["N0", "V4"] - means["N0", "V2"] > needed) and comparisons.secondWithinFirst is None


@pytest.mark.parametrize("gone", [[("N1V1", 1)], [("N0V1", 1), ("N0V2", 1), ("N2V4", 3), ("N5V3", 2)]])
def testTheTableIsStatsmodelsToo(gone):
  document = without(_splitPlot(), *gone)
  value = {one.plotNumber: one.value for one in document.observations}
  data = pandas.DataFrame([{"y": value[plot.plotNumber], "b": plot.block, "n": plot.treatmentCode[:2], "v": plot.treatmentCode[2:]} for plot in document.layout if plot.plotNumber in value])
  table = anova_lm(ols("y ~ C(b, Sum) * C(n, Sum) + C(v, Sum) + C(n, Sum):C(v, Sum)", data).fit(), typ=3)["sum_sq"]
  told = rows(analysed(document))
  names = {"block": "C(b, Sum)", "mainPlot": "C(n, Sum)", "mainPlotError": "C(b, Sum):C(n, Sum)", "subPlot": "C(v, Sum)", "interaction": "C(n, Sum):C(v, Sum)", "subPlotError": "Residual"}
  assert {source: told[source][1] for source in names} == pytest.approx({source: table[name] for source, name in names.items()}, rel=1e-8)


def testTheAssumptionsAreTestedOnRsResiduals(rice, strips):
  """shapiro.test on lm's residuals and on the additive residuals of emmeans' main plots; the variances by an anova of the absolute deviations from the medians."""
  def told(document):
    layout = TrialLayout.forPackage(document.package, document.layout, [])
    of = assessAssumptions("Y", document.package, layout, document.observations, missingPlots=leastSquares)
    return [round(value, 7) for test in (of.mainPlotNormality, of.normality) for value in (test.statistic, test.pValue)] + [round(of.equalVariance.statistic, 5)]
  assert told(rice) == pytest.approx([0.98293095, 0.9751281, 0.9778944, 0.251527, 0.44512], abs=2e-6)
  assert told(strips) == pytest.approx([0.97393803, 0.8675879, 0.97424868, 0.3056328, 0.25768], abs=2e-6)


def testWithEveryPlotTheWayOfMissingPlotsGivesTheClassicalTable():
  document = _splitPlot()
  complete = analysed(document)
  assert complete.missingCells == [] and complete.mainPlotCovariance is None
  code = document.package.assessments[0].assessmentCode
  layout = TrialLayout.forPackage(document.package, document.layout, [])
  forced = _withPlotsMissing(code, document.package, collectBlockTreatmentCells(code, document.package, layout, document.observations), leastSquares, layout.designType)
  assert {source: squares for source, (_, squares) in rows(forced).items()} == pytest.approx({source: squares for source, (_, squares) in rows(complete).items()}, rel=1e-9)
  assert forced.mainPlotCovariance[0][0] + forced.mainPlotCovariance[1][1] - 2 * forced.mainPlotCovariance[0][1] == pytest.approx(2 / 12)


def testWhatCannotBeAnalysedIsSaid(rice):
  with pytest.raises(AnalysisError, match="while the setting analysis.missingPlots is 'refuse'. Missing: plot"):
    analysed(rice, MissingPlotPolicy.refuse)
  with pytest.raises(AnalysisError, match="'leastSquares' analyses the plots that have a value"):
    analysed(rice, MissingPlotPolicy.estimate)
  with pytest.raises(AnalysisError, match="no value at all for block 2 x N 1"):
    analysed(without(_splitPlot(), *((f"N0V{index}", 2) for index in range(1, 5))))


def testTheReportSaysWhatIsMissingAndTheScriptForRAgrees(rice, tmp_path):
  layout = TrialLayout.forPackage(rice.package, rice.layout, [])
  report = buildReport(rice.package, layout, rice.observations, missingPlots=leastSquares)
  assert "Sums of squares are Type III: each line is adjusted for all the others" in report and "(treatment N0V2, block 2)" in report.split("## Reproducibility")[1]
  assert "| 5 | 29911555.8" in report.replace(",", "")
  if findRscript() is None:
    return
  settings = {"analysis.meanComparison": "protectedLSD", "analysis.significanceLevel": 0.05, "analysis.missingPlots": "leastSquares"}
  with zipfile.ZipFile(io.BytesIO(analysisFiles(rice, settings))) as archive:
    archive.extractall(tmp_path)
  done = subprocess.run([findRscript(), "analysis.R"], cwd=tmp_path, capture_output=True, text=True)
  assert done.returncode == 0, done.stderr[-2000:]
  told = pandas.read_csv(tmp_path / "r-results.csv").set_index("source")
  result = {row.source: row for row in analysed(rice).table}
  for source, name in (("mainPlot", "N"), ("subPlot", "V"), ("interaction", "N:V"), ("mainPlotError", "block:N")):
    assert told.loc[name, "sumOfSquares"] == pytest.approx(result[source].sumOfSquares, rel=1e-9)
  assert told.loc["N", "f"] == pytest.approx(result["mainPlot"].fStatistic, rel=1e-9) and told.loc["N", "p"] == pytest.approx(result["mainPlot"].pValue, rel=1e-7)
