# SPDX-License-Identifier: Apache-2.0
"""Dunnett's test for any pattern of missing plots: the multivariate t against the exact integral where there is one, scipy, and mvtnorm in R 4.6."""

import math

import numpy as np
import pytest
from scipy import stats

from openfurrow.analysis import analyzeRcbd, compareWithControl
from openfurrow.analysis.dunnett import dunnettQuantile, equalLoadings, productLoadings
from openfurrow.analysis.missingPlots import MissingPlotPolicy
from openfurrow.analysis.multivariateT import CubeProbability, _normalCdf, _normalQuantile, _spreads, cubeQuantile, factorsOf, generators
from openfurrow.schema import TrialLayout, TrialPackage
from openfurrow.validation.cases import _blocks
from testMissingInStrata import without


def testItsPartsAreScipys():
  x = np.linspace(-8, 8, 4001)
  assert np.abs(_normalCdf(x) - stats.norm.cdf(x)).max() < 1e-13
  p = np.linspace(1e-9, 1 - 1e-9, 4001)
  assert np.abs(_normalQuantile(p) - stats.norm.ppf(p)).max() < 1e-7
  u = np.linspace(0.001, 0.999, 999)
  for freedom in (2, 5, 15, 200):
    assert np.abs(_spreads(u, freedom) - np.sqrt(stats.chi2.ppf(u, freedom) / freedom)).max() < 1e-8


def testTheLatticesGeneratorsAreTheBestOneAfterTheOther():
  """Every coordinate's generator has the smallest worst-case error of all that could follow those before it."""
  size = 31
  kernel = lambda x: x * x - x + 1 / 6
  held = np.ones(size)
  for index, generator in enumerate(generators(size, 4)):
    points = lambda z: 1 + 2 * math.pi ** 2 / (index + 1) ** 2 * kernel(np.arange(size) * z % size / size)
    errors = {z: (held * points(z)).sum() for z in range(1, size)}
    assert errors[generator] == pytest.approx(min(errors.values()), rel=1e-12)
    held = held * points(generator)


@pytest.mark.parametrize(("comparisons", "freedom"), [(2, 6), (6, 15), (24, 69)])
def testWhereOneFactorIsSharedItIsTheExactIntegral(comparisons, freedom):
  for loadings in (equalLoadings(comparisons), list(np.random.default_rng(comparisons).uniform(0.4, 0.85, comparisons))):
    correlation = np.outer(loadings, loadings)
    np.fill_diagonal(correlation, 1.0)
    assert cubeQuantile(0.95, correlation.tolist(), [1 - one * one for one in loadings], freedom) == pytest.approx(dunnettQuantile(0.95, loadings, freedom), abs=1e-4)


def seeds(gone):
  document = _blocks("Rates", "gomezSeedRate.csv", lambda row: row["rate"], lambda row: int(row["rep"][1:]), "yield", "kg/ha")()
  package = document.package.model_dump(mode="json")
  package["treatments"][0]["role"] = "untreatedControl"
  document = without(document.model_copy(update={"package": TrialPackage.model_validate(package)}), *gone)
  layout = TrialLayout.forPackage(document.package, document.layout, [])
  result = analyzeRcbd(document.package.assessments[0].assessmentCode, document.package, layout, document.observations, MissingPlotPolicy.leastSquares)
  return result, compareWithControl(result, document.package)


# For these, pmvt(-d, d, df, corr) of mvtnorm gives 0.950001, 0.950004, 0.950000 and 0.950001, with an error of 1e-6 of its own.
@pytest.mark.parametrize(("gone", "freedom", "critical"), [
  ([("50", 1), ("75", 2)], 13, 2.881809), ([("25", 1), ("75", 2), ("100", 3)], 12, 2.876714), ([("50", 1), ("75", 2), ("100", 3), ("125", 4)], 11, 2.970937),
  ([("25", 1), ("50", 1), ("75", 2)], 12, 2.879256)])
def testWithPlotsMissingAnywhereMvtnormAgreesWithTheCriticalValue(gone, freedom, critical):
  result, told = seeds(gone)
  assert result.errorDegreesOfFreedom == freedom and told.criticalValue == pytest.approx(critical, abs=2e-5)
  covariance = np.array(result.meanCovariance)
  contrasts = np.hstack([-np.ones((5, 1)), np.eye(5)])
  differences = contrasts @ covariance @ contrasts.T
  errors = np.sqrt(np.diag(differences))
  correlation = differences / np.outer(errors, errors)
  # Four treatments that miss one plot each, in a block of their own, are alike again: one factor holds them.
  assert (productLoadings(correlation.tolist()) is None) == (len(gone) != 4)
  inside = stats.multivariate_t(loc=np.zeros(5), shape=correlation, df=freedom, seed=5).cdf(np.full(5, told.criticalValue), lower_limit=np.full(5, -told.criticalValue))
  assert inside == pytest.approx(0.95, abs=5e-4)
  for row, error in zip(told.comparisons, errors):
    assert row.criticalDifference == pytest.approx(told.criticalValue * error * math.sqrt(result.errorMeanSquare), rel=1e-9)


def testTheSameTrialGivesTheSameFigure():
  _, first = seeds([("25", 1), ("75", 2), ("100", 3)])
  generators.cache_clear()
  assert seeds([("25", 1), ("75", 2), ("100", 3)])[1].criticalValue == first.criticalValue


def testWhatIsNoCorrelationOfThisKindIsRefused():
  with pytest.raises(ValueError, match="own variances are not part"):
    factorsOf([[1.0, 0.1], [0.1, 1.0]], [0.99, 0.99])
  with pytest.raises(ValueError, match="at least 2 comparisons and 2 df"):
    cubeQuantile(0.95, [[1.0]], [0.5], 10)
  assert CubeProbability(factorsOf([[1.0, 0.5], [0.5, 1.0]], [0.5, 0.5]), [0.5, 0.5], 12, 2039)(1e9) == pytest.approx(1.0)
