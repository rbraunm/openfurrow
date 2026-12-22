# SPDX-License-Identifier: Apache-2.0
"""Duncan's new multiple range test and the Student-Newman-Keuls test, against R's agricolae 1.3 and SciPy."""

import csv
import io
import math
import random
import zipfile
from pathlib import Path

import pytest
import scipy.stats

import openfurrow.validation
from analysisDocuments import codes, documentOf, kinds
from openfurrow.analysis import MeanComparison, separateMeans
from openfurrow.analysis.meanSeparation import criticalValue, rangeValue
from openfurrow.analysis.anova import AnalysisError
from openfurrow.analysis.missingPlots import MissingPlotPolicy
from openfurrow.analysis.oneFactor import analyzeTreatments
from openfurrow.interop.analysisFiles import analysisFiles
from openfurrow.reports.report import buildReport
from openfurrow.schema import Observation, TrialLayout

duncan, keuls = MeanComparison.duncan, MeanComparison.studentNewmanKeuls


def insecticides(leftOut=()):
  """Gomez and Gomez (1984), table 2.1: seven insecticide treatments, four plots each, completely randomized."""
  with (Path(openfurrow.validation.__file__).parent / "data" / "gomezInsecticide.csv").open(encoding="utf-8") as handle:
    rows = list(csv.DictReader(handle))
  given = {}
  for number, row in enumerate(rows, start=1):
    if number not in leftOut:
      given.setdefault(row["treatment"], []).append(float(row["yield"]))
  return resultOf(given)


def resultOf(given):
  names = list(given)
  document = documentOf({"designType": "crd", "replications": 4}, treatments=[{"treatmentCode": name, "name": name} for name in names], without=range(10 ** 6))
  layout = TrialLayout.forPackage(document.package, document.layout, [])
  left = {name: list(values) for name, values in given.items()}
  observations = [Observation(plotNumber=plot.plotNumber, assessmentCode="YIELD", value=left[plot.treatmentCode].pop(0)) for plot in layout.plots if left[plot.treatmentCode]]
  return analyzeTreatments("YIELD", document.package, layout, observations, missingPlots=MissingPlotPolicy.leastSquares)


# agricolae's duncan.test and SNK.test on the same data: the critical range for two means spanned, for three, and so on; and the letters.
# For the Student-Newman-Keuls test agricolae gives a, ab, bc, bc, cd, cd, d: it tells DolMix2 from Azodrin (550 apart, 549 needed for three
# means) though both lie in the range from DolMix2 to DolMix1, which holds together (551 apart, 607 needed for four). The test's own rule,
# and SAS's MEANS / SNK, does not look inside such a range.
@pytest.mark.parametrize("test, ranges, letters", [
  (duncan, [452.6999865, 475.2670859, 489.6517936, 499.7317640, 507.1912226, 512.9072255], ["a", "ab", "bc", "bc", "c", "cd", "d"]),
  (keuls, [452.6999865, 548.6894533, 606.7586350, 648.4907031, 681.0242936, 707.6456099], ["a", "a", "ab", "ab", "bc", "bc", "c"])])
def testTheRangesAndLettersAreThoseOfAgricolae(test, ranges, letters):
  separation = separateMeans(insecticides(), meanComparison=test)
  assert separation.criticalRanges == pytest.approx(ranges, rel=1e-6)
  assert [group.treatmentCode for group in separation.groups] == ["DolMix2", "DDT", "Azodrin", "DolMix1", "DimecronBoom", "DimecronKnap", "Control"]
  assert [group.group for group in separation.groups] == letters
  assert (separation.criticalValue, separation.criticalDifference) == (None, None)


@pytest.mark.parametrize("spanned", [2, 5, 12])
@pytest.mark.parametrize("freedom", [6, 33])
def testTheRangeValuesAreSciPys(spanned, freedom):
  for test, confidence in ((duncan, 0.99 ** (spanned - 1)), (keuls, 0.99)):
    assert rangeValue(test, 0.01, spanned, freedom) == pytest.approx(scipy.stats.studentized_range.ppf(confidence, spanned, freedom) / math.sqrt(2), rel=1e-6)
  assert rangeValue(duncan, 0.05, 2, freedom) == pytest.approx(criticalValue(MeanComparison.lsd, 0.05, 9, freedom), rel=1e-8)


def testNoTwoMeansWithinARangeThatHoldsTogetherAreToldApart():
  spread = [-300, -100, 100, 300]
  result = resultOf({"A": [2000 + one for one in spread], "B": [1585 + one for one in spread], "C": [1575 + one for one in spread]})
  separation = separateMeans(result, meanComparison=duncan)
  inner, outer = separation.comparisons[:2]
  assert (inner.firstTreatmentCode, inner.secondTreatmentCode, outer.secondTreatmentCode) == ("A", "B", "C")
  assert inner.difference > inner.criticalDifference and outer.difference < outer.criticalDifference
  assert not outer.significant and not inner.significant and [group.group for group in separation.groups] == ["a", "a", "a"]


def testTheRuleIsTheStepwiseOneWorkedFromTheWidestRangeInwards():
  chance = random.Random(20261222)
  told = 0
  for _ in range(60):
    given = {name: [chance.gauss(middle, 1.0) for _ in range(4)] for name, middle in zip("ABCDEF", (chance.uniform(0, 3.2) for _ in range(6)))}
    result = resultOf(given)
    for test in (duncan, keuls):
      separation = separateMeans(result, meanComparison=test)
      means = [group.mean for group in separation.groups]
      differing = set()

      def look(first, last):
        if last > first and means[first] - means[last] > separation.criticalRanges[last - first - 1]:
          differing.add((first, last))
          look(first, last - 1)
          look(first + 1, last)

      look(0, 5)
      order = [group.treatmentCode for group in separation.groups]
      assert {(order.index(pair.firstTreatmentCode), order.index(pair.secondTreatmentCode)) for pair in separation.comparisons if pair.significant} == {
        (first, last) for first, last in differing if all((up, down) in differing for up in range(first + 1) for down in range(last, 6))}
      told += len(differing)
  assert told > 200


def testUnequalReplicationHoldsEachPairToItsOwnStandardError():
  result = insecticides(leftOut=(3, 10))
  separation = separateMeans(result, meanComparison=duncan)
  counts = {mean.treatmentCode: mean.observationCount for mean in result.treatmentMeans}
  assert separation.criticalRanges is None and sorted(counts.values()) == [3, 3, 4, 4, 4, 4, 4]
  order = [group.treatmentCode for group in separation.groups]
  for pair in separation.comparisons:
    spanned = order.index(pair.secondTreatmentCode) - order.index(pair.firstTreatmentCode) + 1
    quantile = scipy.stats.studentized_range.ppf(0.95 ** (spanned - 1), spanned, 19)
    own = math.sqrt(result.errorMeanSquare / 2 * (1 / counts[pair.firstTreatmentCode] + 1 / counts[pair.secondTreatmentCode]))
    assert pair.criticalDifference == pytest.approx(quantile * own, rel=1e-6)


def testTheReportShowsTheRangesAndTheScriptsNameTheTest():
  document = documentOf({"designType": "rcbd", "replications": 4}, treatments=codes)
  layout = TrialLayout.forPackage(document.package, document.layout, [])
  report = buildReport(document.package, layout, document.observations, meanComparison=duncan)
  separation = separateMeans(analyzeTreatments("YIELD", document.package, layout, document.observations), meanComparison=duncan)
  assert "Mean separation: Duncan's new multiple range test" in report and "| Means spanned | 2 | 3 | 4 |" in report
  assert f"| Critical range (alpha = 0.05) | {' | '.join(f'{value:.3f}' for value in separation.criticalRanges)} |" in report
  settings = {"analysis.meanComparison": "studentNewmanKeuls", "analysis.significanceLevel": 0.05, "analysis.missingPlots": "refuse"}
  with zipfile.ZipFile(io.BytesIO(analysisFiles(document, settings))) as archive:
    assert b"means treatment / snk lines alpha=0.05;" in archive.read("analysis.sas") and b'SNK.test(fit, "treatment")' in archive.read("analysis.R")


def testFactorsAreSeparatedByTheLSDAndTheReportSaysSo():
  document = kinds["split plot"]()
  report = buildReport(document.package, TrialLayout.forPackage(document.package, document.layout, []), document.observations, meanComparison=duncan)
  assert "Fisher's Protected LSD" in report and "Duncan" not in report
  with pytest.raises(AnalysisError, match="for each number of means spanned"):
    criticalValue(duncan, 0.05, 4, 12)
