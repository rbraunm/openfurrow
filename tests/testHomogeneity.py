# SPDX-License-Identifier: Apache-2.0
"""Levene's test on designs with blocks: against ExpDes 1.2.2 in R 4.6, dense projections, the covariance's integral, and its own rejection rate."""

import csv
import math

import numpy as np
import pytest
from scipy import integrate, stats

from openfurrow.analysis import assessAssumptions
from openfurrow.analysis.anova import additiveResiduals
from openfurrow.analysis.homogeneity import Mirrored, _covariance, leveneOfModel, leveneOfTable
from openfurrow.analysis.linearModel import codedColumns
from openfurrow.analysis.missingPlots import MissingPlotPolicy
from openfurrow.schema import TrialLayout
from openfurrow.validation import dataFolder
from openfurrow.validation.cases import _latinSquare, _splitPlot, _strips
from testMissingInStrata import without


def dummies(index):
  return (np.asarray(index)[:, None] == np.unique(index)[None, :]).astype(float)


def projection(*parts):
  design = np.hstack([np.ones((len(parts[0]), 1)), *parts])
  return design @ np.linalg.pinv(design, rcond=1e-10)


def dense(model, base, treatment, y):
  """F, its degrees of freedom and P from whole projection matrices."""
  left = np.eye(len(y)) - projection(*model)
  spread = np.sqrt(np.diag(left))
  rho = np.clip(left / np.outer(spread, spread), -1, 1)
  covariance = 2 / np.pi * (np.sqrt(1 - rho ** 2) + rho * np.arcsin(rho) - 1)
  z = np.abs(left @ y) / spread
  start, whole = projection(*base), projection(*base, dummies(treatment))
  between, within = whole - start, np.eye(len(y)) - whole
  degrees = round(np.trace(between)), round(np.trace(within))
  mean = lambda matrix, freedom: (z @ matrix @ z / freedom) / (np.trace(matrix @ covariance) / freedom)
  statistic = mean(between, degrees[0]) / mean(within, degrees[1])
  return statistic, *degrees, stats.f.sf(statistic, *degrees)


def testTheCovarianceOfAbsoluteNormalsIsItsIntegral():
  for rho in (-0.5, -1 / 3, 0.0, 0.2, 0.9):
    density = stats.multivariate_normal([0, 0], [[1, rho], [rho, 1]]).pdf
    product, _ = integrate.dblquad(lambda y, x: abs(x * y) * density([x, y]), -8, 8, -8, 8, epsabs=1e-7)
    assert _covariance(rho) == pytest.approx(product - 2 / math.pi, abs=1e-6)
  assert _covariance(1.0) == pytest.approx(1 - 2 / math.pi) and _covariance(-1.0) == pytest.approx(1 - 2 / math.pi)


@pytest.mark.parametrize(("name", "block", "treatment", "p"), [
  ("gomezSeedRate.csv", "rep", "rate", 0.40996494885), ("yatesOatsVariety.csv", "block", "treatment", 0.311217120914)])
def testCompleteBlocksGiveWhatExpDesGives(name, block, treatment, p):
  """oneilldbc(yield, treatment, block) of the R package ExpDes prints P."""
  with (dataFolder / name).open(encoding="utf-8", newline="") as handle:
    rows = list(csv.DictReader(handle))
  blocks, treatments = (sorted({row[key] for row in rows}) for key in (block, treatment))
  table = np.zeros((len(blocks), len(treatments)))
  for row in rows:
    table[blocks.index(row[block]), treatments.index(row[treatment])] = float(row["yield"])
  residuals = additiveResiduals(table)
  found = leveneOfTable(residuals)
  assert found.pValue == pytest.approx(p, abs=1e-11)
  assert (found.numeratorDegreesOfFreedom, found.denominatorDegreesOfFreedom) == (len(treatments) - 1, (len(treatments) - 1) * (len(blocks) - 1))
  blockIndex, treatmentIndex = np.indices(table.shape).reshape(2, -1)
  byBlock, byTreatment = codedColumns([(len(blocks), blockIndex)]), codedColumns([(len(treatments), treatmentIndex)])
  assert leveneOfModel(residuals.ravel(), [byBlock, byTreatment], [byBlock], treatmentIndex).pValue == pytest.approx(found.pValue, rel=1e-9)


def testEachDesignIsTestedOnItsOwnResiduals():
  def told(document):
    layout = TrialLayout.forPackage(document.package, document.layout, [])
    code = document.package.assessments[0].assessmentCode
    outcome = assessAssumptions(code, document.package, layout, document.observations, missingPlots=MissingPlotPolicy.leastSquares).equalVariance
    assert outcome.nameKey == "diagnostic.blockedVariance.name"
    value = {one.plotNumber: one.value for one in document.observations}
    plots = [plot for plot in document.layout if plot.plotNumber in value]
    return outcome, plots, np.array([value[plot.plotNumber] for plot in plots])

  for document in (_splitPlot(), without(_splitPlot(), ("N0V2", 2), ("N3V2", 1), ("N3V1", 1)), _strips(), without(_strips(), ("V1N120", 1))):
    outcome, plots, y = told(document)
    levels = {one.treatmentCode: one.factorLevels for one in document.package.treatments}
    design = document.package.design
    blocks, codes = [plot.block for plot in plots], [plot.treatmentCode for plot in plots]
    along = [f"{plot.block} {levels[plot.treatmentCode][design.mainPlotFactor]}" for plot in plots]
    across = [f"{plot.block} {levels[plot.treatmentCode][design.subPlotFactor]}" for plot in plots]
    model = [dummies(along), dummies(codes)] + ([dummies(across)] if design.designType.value == "stripPlot" else [])
    reference = dense(model, [dummies(blocks)], codes, y)
    assert (outcome.statistic, outcome.numeratorDegreesOfFreedom, outcome.denominatorDegreesOfFreedom, outcome.pValue) == pytest.approx(reference, rel=1e-7)
  outcome, plots, y = told(_latinSquare())
  square = [dummies([plot.block for plot in plots]), dummies([plot.positionInBlock for plot in plots])]
  codes = [plot.treatmentCode for plot in plots]
  assert (outcome.statistic, 3, 6, outcome.pValue) == pytest.approx(dense([*square, dummies(codes)], square, codes, y), rel=1e-7)


def testDifferencesBetweenBlocksHideNothing():
  """The treatments of a table vary alike or not, whatever the blocks add."""
  random = np.random.default_rng(5)
  table = random.normal(size=(6, 5)) * np.array([6, 1, 1, 1, 1])
  plain, shifted = leveneOfTable(additiveResiduals(table)), leveneOfTable(additiveResiduals(table + 100 * np.arange(6)[:, None]))
  assert shifted.statistic == pytest.approx(plain.statistic, rel=1e-8) and plain.pValue < 0.01


@pytest.mark.parametrize("blocks", [4, 6])
def testItRejectsAsOftenAsItSays(blocks):
  """With equal variances, at 5 %, in 4,000 trials of 6 treatments: a standard error is 0.35 %."""
  random = np.random.default_rng(blocks)
  rejected = [leveneOfTable(additiveResiduals(random.normal(size=(blocks, 6)))).pValue < 0.05 for _ in range(4000)]
  assert 0.035 < np.mean(rejected) < 0.06


def testMirroredResidualsAndAnExactTableAreNotTested():
  for shape in ((2, 5), (5, 2)):
    residuals = additiveResiduals(np.random.default_rng(1).normal(size=shape))
    with pytest.raises(Mirrored):
      leveneOfTable(residuals)
    block, treatment = np.indices(shape).reshape(2, -1)
    columns = codedColumns([(shape[0], block)]), codedColumns([(shape[1], treatment)])
    with pytest.raises(Mirrored):
      leveneOfModel(residuals.ravel(), columns, columns[:1], treatment)
  assert leveneOfTable(np.zeros((4, 4))) is None
