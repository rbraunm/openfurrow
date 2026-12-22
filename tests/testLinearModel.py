# SPDX-License-Identifier: Apache-2.0
"""Factorials of several factors, complete or with missing plots, against statsmodels' Type III analysis."""

import itertools
import math
import random

import numpy
import pytest

from openfurrow import schemaVersion
from openfurrow.analysis import AnalysisError, MeanComparison, analyzeFactorial, factorialInteractionComparisons, separateFactorialMeans
from openfurrow.analysis.linearModel import ModelFactor, fitModel
from openfurrow.analysis.missingPlots import MissingPlotPolicy, SumsOfSquares
from openfurrow.design import generateLayout
from openfurrow.reports import buildReport
from openfurrow.schema import TrialPackage
from openfurrow.schema.observation import Observation

pandas = pytest.importorskip("pandas")
formula = pytest.importorskip("statsmodels.formula.api")
anova = pytest.importorskip("statsmodels.stats.anova")

levels = {"A": ["a1", "a2", "a3"], "B": ["b1", "b2"], "S": ["c1", "c2"]}


def trial(designType="rcbd", codes=("A", "B", "S"), replications=3):
  package = TrialPackage.model_validate({
    "schemaVersion": schemaVersion,
    "trial": {"trialCode": "FACT", "title": "f", "crop": "x", "season": "x", "site": "x", "objective": "x"},
    "factors": [{"factorCode": code, "name": f"Factor {code}", "levels": [{"levelCode": level, "name": level} for level in levels[code]]}
                for code in codes],
    "treatments": [{"treatmentCode": "".join(one), "name": "".join(one), "factorLevels": dict(zip(codes, one))}
                   for one in itertools.product(*(levels[code] for code in codes))],
    "design": {"designType": designType, "replications": replications, "randomizationMethod": "sha256FisherYates1", "randomizationSeed": 5},
    "ratings": [{"ratingCode": "Y", "name": "y", "dataType": "numeric", "unit": "kg/ha"}],
    "assessments": [{"assessmentCode": "Y", "ratingCode": "Y"}],
  })
  layout = generateLayout(package)
  draw = random.Random(11)
  effect = {"a1": 0.0, "a2": 4.0, "a3": 7.0, "b1": 0.0, "b2": 3.0, "c1": 0.0, "c2": -2.0}
  held = {treatment.treatmentCode: treatment.factorLevels for treatment in package.treatments}
  observations = []
  for plot in layout.plots:
    own = held[plot.treatmentCode]
    value = 50.0 + sum(effect[level] for level in own.values()) + plot.block + draw.gauss(0.0, 1.0)
    value += 3.0 if own.get("A") == "a3" and own.get("B") == "b2" else 0.0
    observations.append(Observation(plotNumber=plot.plotNumber, assessmentCode="Y", value=round(value, 3)))
  return package, layout, observations


def without(observations, plots):
  return [observation if observation.plotNumber not in plots else observation.model_copy(update={"value": None})
          for observation in observations]


def frameOf(package, layout, observations):
  held = {treatment.treatmentCode: treatment.factorLevels for treatment in package.treatments}
  where = {plot.plotNumber: plot for plot in layout.plots}
  return pandas.DataFrame([
    {"block": where[o.plotNumber].block, "y": o.value} | held[where[o.plotNumber].treatmentCode]
    for o in observations if o.value is not None])


def reference(package, layout, observations):
  codes = [factor.factorCode for factor in package.factors]
  model = "y ~ " + ("C(block, Sum) + " if package.design.designType.value == "rcbd" else "") + " * ".join(f"C({code}, Sum)" for code in codes)
  fit = formula.ols(model, data=frameOf(package, layout, observations)).fit()
  table = anova.anova_lm(fit, typ=3)
  return fit, {tuple(part[2] for part in term.split(":")): table.loc[term] for term in table.index if term.startswith("C(") and "block" not in term}, table


@pytest.mark.parametrize("designType", ["rcbd", "crd"])
@pytest.mark.parametrize("lost", [0, 1, 4])
def testEveryEffectAgreesWithStatsmodelsTypeIII(designType, lost):
  package, layout, observations = trial(designType)
  observations = without(observations, [plot.plotNumber for plot in layout.plots[2::7][:lost]])
  policy = MissingPlotPolicy.leastSquares if lost else MissingPlotPolicy.refuse
  result = analyzeFactorial("Y", package, layout, observations, policy)
  fit, effects, table = reference(package, layout, observations)
  assert len(effects) == 7 and [tuple(row.factors) for row in result.table if row.factors] == [
    ("A",), ("B",), ("S",), ("A", "B"), ("A", "S"), ("B", "S"), ("A", "B", "S")]
  for row in result.table:
    if row.factors:
      term = effects[tuple(row.factors)]
      assert row.degreesOfFreedom == term["df"]
      assert row.sumOfSquares == pytest.approx(term["sum_sq"], rel=1e-9)
      assert row.pValue == pytest.approx(term["PR(>F)"], rel=1e-6)
  assert result.errorDegreesOfFreedom == fit.df_resid and result.errorMeanSquare == pytest.approx(fit.mse_resid, rel=1e-9)
  assert result.sumsOfSquares is (SumsOfSquares.typeIII if lost else SumsOfSquares.balanced)
  assert len(result.missingCells) == lost


def _designOf(fit, grid):
  patsy = pytest.importorskip("patsy")
  data = fit.model.data
  return numpy.asarray(patsy.dmatrix(data.model_spec if hasattr(data, "model_spec") else data.design_info, grid))


def testLeastSquaresMeansAndTheirErrorsAgreeWithStatsmodels():
  package, layout, observations = trial()
  observations = without(observations, [layout.plots[0].plotNumber, layout.plots[13].plotNumber, layout.plots[14].plotNumber])
  result = analyzeFactorial("Y", package, layout, observations, MissingPlotPolicy.leastSquares)
  fit, _, _ = reference(package, layout, observations)
  grid = pandas.DataFrame([dict(zip(("block", "A", "B", "S"), one)) for one in itertools.product((1, 2, 3), *levels.values())])
  design = _designOf(fit, grid)
  effect = result.meansOf("A", "B")
  for index, mean in enumerate(effect.means):
    row = design[((grid["A"] == mean.levelCodes[0]) & (grid["B"] == mean.levelCodes[1])).to_numpy()].mean(axis=0)
    assert mean.mean == pytest.approx(float(row @ fit.params.to_numpy()), rel=1e-10)
    assert math.sqrt(result.errorMeanSquare * effect.covariance[index][index]) == pytest.approx(
      math.sqrt(float(row @ fit.cov_params().to_numpy() @ row)), rel=1e-9)


def testComparisonsInsideAnInteractionUseTheChosenTest():
  scipyStats = pytest.importorskip("scipy.stats")
  package, layout, observations = trial()
  result = analyzeFactorial("Y", package, layout, observations)
  comparisons = factorialInteractionComparisons(result, "B", "A", 0.05, MeanComparison.tukeyHSD)
  error = math.sqrt(2.0 * result.errorMeanSquare / 6)
  assert comparisons.secondWithinFirst.difference == pytest.approx(
    scipyStats.studentized_range.ppf(0.95, 3, result.errorDegreesOfFreedom) / math.sqrt(2.0) * error, rel=1e-5)
  assert comparisons.firstWithinSecond.difference == pytest.approx(
    scipyStats.studentized_range.ppf(0.95, 2, result.errorDegreesOfFreedom) / math.sqrt(2.0) * error, rel=1e-5)
  assert set(comparisons.letters) == {"b1", "b2"} and comparisons.letters["b2"] == {"a3": "a", "a2": "b", "a1": "c"}


def testUnequalReplicationGivesEachPairItsOwnDifference():
  package, layout, observations = trial(codes=("A", "B"))
  lost = next(plot.plotNumber for plot in layout.plots if plot.treatmentCode == "a1b1")
  result = analyzeFactorial("Y", package, layout, without(observations, [lost]), MissingPlotPolicy.leastSquares)
  separation = separateFactorialMeans(result, "A", meanComparison=MeanComparison.tukeyHSD)
  assert separation.criticalDifference is None and separation.methodKey == "report.method.tukeyKramer"
  assert len({round(group.standardError, 9) for group in separation.groups}) == 2
  report = buildReport(package, layout, without(observations, [lost]), missingPlots=MissingPlotPolicy.leastSquares)
  assert "Sums of squares are Type III: each line is adjusted for every other" in report
  assert "which differs by pair" in report


def testACombinationWithoutAnyValueIsNamed():
  package, layout, observations = trial(codes=("A", "B"))
  lost = [plot.plotNumber for plot in layout.plots if plot.treatmentCode == "a2b1"]
  with pytest.raises(AnalysisError, match="treatment 'a2b1' has no value in any block"):
    analyzeFactorial("Y", package, layout, without(observations, lost), MissingPlotPolicy.leastSquares)


def testYatesEstimatesDoNotSplitIntoFactors():
  package, layout, observations = trial(codes=("A", "B"))
  with pytest.raises(AnalysisError, match="'leastSquares' analyses those"):
    analyzeFactorial("Y", package, layout, without(observations, [layout.plots[0].plotNumber]), MissingPlotPolicy.estimate)


def testTheReportShowsTheInteractionsThatMatter():
  report = buildReport(*trial())
  assert "| Factor A × Factor B × Factor S | 2 |" in report
  assert "### Treatment means (Factor A × Factor B)" in report
  assert "### Treatment means (Factor B × Factor S)" not in report


def testAddingAConstantChangesNoSumOfSquares():
  package, layout, observations = trial(codes=("A", "B"))
  lost = [layout.plots[3].plotNumber]
  shifted = [o.model_copy(update={"value": o.value + 1.0e6}) for o in observations]
  plain = analyzeFactorial("Y", package, layout, without(observations, lost), MissingPlotPolicy.leastSquares)
  moved = analyzeFactorial("Y", package, layout, without(shifted, lost), MissingPlotPolicy.leastSquares)
  for one, other in zip(plain.table, moved.table):
    assert other.sumOfSquares == pytest.approx(one.sumOfSquares, rel=1e-6)


def testAModelWithoutRoomForErrorIsRefused():
  index = numpy.array([0, 1, 2])
  with pytest.raises(AnalysisError, match="no degrees of freedom are left for error"):
    fitModel(numpy.array([1.0, 2.0, 4.0]), [ModelFactor("A", 3, index)], [("A",)])
