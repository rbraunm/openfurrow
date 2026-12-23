# SPDX-License-Identifier: Apache-2.0
"""An error correlated along the rows and across them, fitted by residual maximum likelihood, against the same criterion written again in R."""

import subprocess
import tempfile
from pathlib import Path

import numpy
import pytest

from analysisDocuments import documentOf, varieties
from openfurrow.analysis import AnalysisError, analyzeTreatments
from openfurrow.analysis.missingPlots import MissingPlotPolicy
from openfurrow.analysis.linearModel import codedColumns
from openfurrow.analysis.plotsPresent import plotsPresent
from openfurrow.analysis.separable import (DegreesOfFreedom, kenwardRoger, _at, analyzeSeparableAR1, correlationMatrix, contrastGradient, errorDerivatives, gridOf,
                                           inverseAR1, mostPlots, satterthwaiteDegreesOfFreedom)
from openfurrow.analysis.spatial import designColumns
from openfurrow.analysis.spatial import SpatialMethod
from openfurrow.reports.report import buildReport
from openfurrow.service import createApp
from openfurrow.schema import TrialLayout
from openfurrow.validation.cases import _nebraskaNursery
from openfurrow.validation.withR import findRscript
from openfurrow.workspace import Workspace
from storeHelpers import standardStudy
from testSpatial import plotLines

PROGRAM = """d <- read.csv("plots.csv", colClasses = c("factor", "factor", "integer", "integer", "numeric"))
X <- qr.Q(qr(model.matrix(~ block + treatment, data = d)))
y <- d$y
n <- nrow(X); k <- qr(X)$rank
down <- abs(outer(d$fieldRow, d$fieldRow, "-"))
across <- abs(outer(d$fieldColumn, d$fieldColumn, "-"))
criterion <- function(pair) {
  R <- pair[1] ^ down * pair[2] ^ across
  L <- tryCatch(chol(R), error = function(e) NULL)
  if (is.null(L)) return(1e9)
  WX <- backsolve(L, X, transpose = TRUE)
  wy <- backsolve(L, y, transpose = TRUE)
  information <- crossprod(WX)
  beta <- solve(information, crossprod(WX, wy))
  residual <- wy - WX %*% beta
  variance <- sum(residual ^ 2) / (n - k)
  0.5 * ((n - k) * (log(2 * pi * variance) + 1) + 2 * sum(log(diag(L))) + determinant(information, logarithm = TRUE)$modulus[1])
}
best <- optim(c(0.3, 0.3), criterion, method = "L-BFGS-B", lower = c(-0.95, -0.95), upper = c(0.95, 0.95), control = list(factr = 1e2, pgtol = 1e-10))
R <- best$par[1] ^ down * best$par[2] ^ across
L <- chol(R)
WX <- backsolve(L, X, transpose = TRUE)
wy <- backsolve(L, y, transpose = TRUE)
beta <- solve(crossprod(WX), crossprod(WX, wy))
residual <- wy - WX %*% beta
cat("correlations:", format(best$par, digits = 15), "\n")
cat("variance:", format(sum(residual ^ 2) / (n - k), digits = 15), "\n")
cat("logLikelihood:", format(-best$value, digits = 15), "\n")
cat("independent:", format(-criterion(c(0, 0)), digits = 15), "\n")
"""


def nursery():
  document = _nebraskaNursery()
  return document, TrialLayout.forPackage(document.package, document.layout, document.checkPlots)


def testTheCorrelationsAndTheLikelihoodAreWhatRFits():
  """The same profiled criterion written again in R, searched by its own optimizer: the correlations, the error variance and the likelihood agree."""
  rscript = findRscript()
  if rscript is None:
    pytest.skip("R is not on this machine")
  document, layout = nursery()
  folder = Path(tempfile.mkdtemp())
  (folder / "plots.csv").write_text(plotLines(document, layout), encoding="utf-8")
  (folder / "fit.R").write_text(PROGRAM, encoding="utf-8")
  done = subprocess.run([rscript, "fit.R"], cwd=folder, capture_output=True, text=True)
  assert done.returncode == 0, done.stderr
  told = {name: [float(one) for one in values.split()] for name, _, values in (line.partition(":") for line in done.stdout.strip().splitlines())}
  held = analyzeSeparableAR1("Y", document.package, layout, document.observations)
  assert [held.rowCorrelation, held.columnCorrelation] == pytest.approx(told["correlations"], abs=5e-4)
  assert held.errorVariance == pytest.approx(told["variance"][0], rel=1e-5)
  assert held.logLikelihood == pytest.approx(told["logLikelihood"][0], rel=1e-7)
  assert held.logLikelihoodIndependent == pytest.approx(told["independent"][0], rel=1e-9)
  assert held.likelihoodRatio == pytest.approx(2.0 * (told["logLikelihood"][0] - told["independent"][0]), rel=1e-4)


def testTheNurserysFieldIsCorrelatedAndItsVarietiesShowUnderIt():
  """The trial the spatial literature works on: its field is strongly correlated, and the varieties differ under the fitted error where they did not before."""
  document, layout = nursery()
  plain = analyzeTreatments("Y", document.package, layout, document.observations)
  held = analyzeSeparableAR1("Y", document.package, layout, document.observations)
  assert 0.3 < held.rowCorrelation < 0.6 and 0.5 < held.columnCorrelation < 0.8
  assert held.likelihoodRatio > 50.0 and held.likelihoodRatioPValue < 1e-10
  assert plain.table[1].pValue > 0.1 and held.treatmentPValue < 0.01, "the varieties are told apart only once the field is taken out"
  assert held.averageStandardErrorOfDifference < 0.7 * held.averageStandardErrorOfDifferenceIndependent
  assert held.plotCount == 224 and len(held.means) == 56 and held.treatmentNumeratorDegreesOfFreedom == 55


def testAFieldWhoseValuesOweNothingToTheirNeighboursComesBackUncorrelated():
  document = documentOf({"designType": "rcbd", "replications": 3, "fieldMap": {"plotsAcross": 12}}, treatments=varieties[:24])
  layout = TrialLayout.forPackage(document.package, document.layout, document.checkPlots)
  held = analyzeSeparableAR1("YIELD", document.package, layout, document.observations)
  assert abs(held.rowCorrelation) < 0.5 and abs(held.columnCorrelation) < 0.5
  assert held.likelihoodRatioPValue > 0.05, "chance alone is no reason to call a field correlated"


def testTheCorrelationFallsWithEveryPlotApart():
  rows = numpy.array([1.0, 1.0, 2.0, 4.0])
  columns = numpy.array([1.0, 3.0, 1.0, 1.0])
  held = correlationMatrix(rows, columns, 0.5, 0.25)
  assert held[0, 0] == 1.0 and held[0, 1] == pytest.approx(0.25 ** 2), "two plots in one row are as far apart as their columns"
  assert held[0, 2] == pytest.approx(0.5), "and two in one column as far as their rows"
  assert held[0, 3] == pytest.approx(0.5 ** 3) and held[1, 2] == pytest.approx(0.5 * 0.25 ** 2)
  assert (held == held.T).all() and (numpy.diagonal(held) == 1.0).all()
  negative = correlationMatrix(rows, columns, -0.5, 0.25)
  assert negative[0, 2] == pytest.approx(-0.5) and negative[0, 3] == pytest.approx(-0.125)


def modelOf(document, layout, assessmentCode):
  """The values, the model and the places, as the fit builds them."""
  held = plotsPresent(assessmentCode, document.package, layout, document.observations, MissingPlotPolicy.refuse, (), "a test")
  places = designColumns(document.package, layout, held)
  treatments = codedColumns([(len(held.treatmentCodes), held.treatmentIndex)])
  model = numpy.hstack([numpy.ones((held.values.size, 1)), *places.values(), treatments])
  rows = numpy.array([plot.row for plot in held.plots], dtype=float)
  columns = numpy.array([plot.column for plot in held.plots], dtype=float)
  return held.values, model, rows, columns


@pytest.mark.parametrize("kind", ["with gaps", "without gaps"])
def testTheTwoWaysOfHoldingTheErrorAgreeToTheLastDigit(kind):
  """The grid's two small inverses and the whole matrix of every pair are the same arithmetic: on the same field they give the same fit."""
  if kind == "with gaps":
    document, layout = nursery()
    values, model, rows, columns = modelOf(document, layout, "Y")
  else:
    document = documentOf({"designType": "rcbd", "replications": 3, "fieldMap": {"plotsAcross": 8}}, treatments=varieties[:8])
    layout = TrialLayout.forPackage(document.package, document.layout, document.checkPlots)
    values, model, rows, columns = modelOf(document, layout, "YIELD")
  grid = gridOf(rows, columns)
  assert grid is not None and (grid.empty.size > 0) == (kind == "with gaps")
  down, across = numpy.abs(rows[:, None] - rows[None, :]), numpy.abs(columns[:, None] - columns[None, :])
  for pair in ((0.4, 0.6), (-0.3, 0.75), (0.0, 0.0)):
    overGrid = _at(values, model, down, across, *pair, 0.0, grid)
    overPairs = _at(values, model, down, across, *pair, 0.0, None)
    assert overGrid.logLikelihood == pytest.approx(overPairs.logLikelihood, rel=1e-10), pair
    assert overGrid.variance == pytest.approx(overPairs.variance, rel=1e-10), pair
    assert overGrid.coefficients == pytest.approx(overPairs.coefficients, rel=1e-8, abs=1e-10), pair
    assert overGrid.covariance == pytest.approx(overPairs.covariance, rel=1e-7, abs=1e-12), pair


def testTheInverseOfAnAR1IsItsOwn():
  for size, correlation in ((1, 0.5), (2, 0.5), (5, -0.4), (7, 0.9)):
    whole = numpy.power(correlation, numpy.abs(numpy.arange(size)[:, None] - numpy.arange(size)[None, :]))
    inverse, logDeterminant = inverseAR1(size, correlation)
    assert inverse @ whole == pytest.approx(numpy.eye(size), abs=1e-12), (size, correlation)
    assert logDeterminant == pytest.approx(numpy.linalg.slogdet(whole)[1], abs=1e-12), (size, correlation)


def testWhatCannotBeFittedIsSaid():
  placeless = documentOf({"designType": "rcbd", "replications": 4}, treatments=varieties[:6])
  nowhere = TrialLayout.forPackage(placeless.package, placeless.layout, placeless.checkPlots)
  with pytest.raises(AnalysisError, match="no row and column"):
    analyzeSeparableAR1("YIELD", placeless.package, nowhere, placeless.observations)
  split = documentOf({"designType": "splitPlot", "replications": 3, "mainPlotFactor": "N", "subPlotFactor": "V", "fieldMap": {"plotsAcross": 6}},
                     {"N": ["0", "60", "120"], "V": ["early", "late"]})
  strata = TrialLayout.forPackage(split.package, split.layout, split.checkPlots)
  with pytest.raises(AnalysisError, match="by its strata"):
    analyzeSeparableAR1("YIELD", split.package, strata, split.observations)
  document, layout = nursery()
  fewer = [one for one in document.observations if one.plotNumber != layout.plots[30].plotNumber]
  with pytest.raises(AnalysisError, match="has missing values"):
    analyzeSeparableAR1("Y", document.package, layout, fewer)
  held = analyzeSeparableAR1("Y", document.package, layout, fewer, MissingPlotPolicy.leastSquares)
  assert held.plotCount == 223 and len(held.means) == 56


def testATrialTooBigForTheWholeMatrixIsTold():
  """A field whose plots fill a rectangle is fitted whatever its size; one whose plots do not is held pair by pair, and that has a limit."""
  big = documentOf({"designType": "rcbd", "replications": 4, "fieldMap": {"plotsAcross": 20}},
                   treatments=[{"treatmentCode": f"V{number:03d}", "name": f"Variety {number}"} for number in range(1, 160)])
  layout = TrialLayout.forPackage(big.package, big.layout, big.checkPlots)
  assert len(layout.plots) > mostPlots and gridOf(numpy.array([float(plot.row) for plot in layout.plots]),
                                                  numpy.array([float(plot.column) for plot in layout.plots])) is not None
  spread = layout.model_copy(update={"plots": [plot.model_copy(update={"column": plot.column * 2}) for plot in layout.plots]})
  assert gridOf(numpy.array([float(plot.row) for plot in spread.plots]), numpy.array([float(plot.column) for plot in spread.plots])) is None
  with pytest.raises(AnalysisError, match=f"more than the {mostPlots} that fits"):
    analyzeSeparableAR1("YIELD", big.package, spread, big.observations)


def testTheSettingAddsItToTheReportAndTheAPI(newStore):
  document, layout = nursery()
  plain = buildReport(document.package, layout, document.observations)
  report = buildReport(document.package, layout, document.observations, spatial=SpatialMethod.separableAR1)
  held = analyzeSeparableAR1("Y", document.package, layout, document.observations)
  assert "### The error of the field itself" not in plain and report.count("### The error of the field itself") == 1
  assert f"- Correlation along the rows: {held.rowCorrelation:.3f}" in report
  assert f"- Correlation across the rows: {held.columnCorrelation:.3f}" in report
  assert "The field is correlated" in report and f"F(55, {held.treatmentDenominatorDegreesOfFreedom:.1f}) = {held.treatmentFStatistic:.2f}" in report
  assert "as Kenward and Roger (1997) correct it" in report and "the residual would have left 165" in report
  assert f"| Buckskin | {max(one.mean for one in held.means):.3f} | 4 |" in report

  location = newStore("fieldError")
  workspace = Workspace.create(location)
  trialCode = workspace.addDocument(document, standardStudy(workspace))
  workspace.setSetting(f"trial:{trialCode}", "analysis.spatial", "separableAR1")
  assert "### The error of the field itself" in workspace.buildReport(trialCode)
  served = createApp(location).test_client().get(f"/api/v1/trials/{trialCode}/field-error/Y").get_json()
  assert served["rowCorrelation"] == pytest.approx(held.rowCorrelation, rel=1e-9) and len(served["means"]) == 56
  assert served["likelihoodRatioPValue"] < 1e-10 and served["designType"] == "rcbd"
  workspace.close()


def testWhereTheErrorHasOneVarianceTheDegreesOfFreedomAreTheResidualsExactly():
  """A variance the whole error is proportional to is the one case with a known answer: Satterthwaite's method must give n - k."""
  document, layout = nursery()
  values, model, rows, columns = modelOf(document, layout, "Y")
  down, across = numpy.abs(rows[:, None] - rows[None, :]), numpy.abs(columns[:, None] - columns[None, :])
  whole = 3.5 * numpy.power(0.4, down) * numpy.power(0.6, across)
  error = numpy.linalg.inv(whole)
  count = model.shape[1]
  apart = numpy.zeros((4, count))
  apart[:, 0], apart[numpy.arange(4), numpy.arange(count - 4, count)] = 1.0, -1.0
  held = satterthwaiteDegreesOfFreedom(model, apart, error, [whole / 3.5])
  assert held == pytest.approx(float(values.size - count), rel=1e-8)


def testTheVarianceOfAContrastMovesWithTheErrorAsTheGradientSays():
  """The gradient inside the method, against the same derivative taken by differences of the variance itself."""
  document, layout = nursery()
  values, model, rows, columns = modelOf(document, layout, "Y")
  down, across = numpy.abs(rows[:, None] - rows[None, :]), numpy.abs(columns[:, None] - columns[None, :])
  variance, pair = 46.5, (0.42, 0.64)
  row = numpy.zeros(model.shape[1])
  row[0], row[-1] = 1.0, -1.0

  def varianceOfContrast(variance: float, rowCorrelation: float, columnCorrelation: float) -> float:
    whole = variance * numpy.power(rowCorrelation, down) * numpy.power(columnCorrelation, across)
    covariance = numpy.linalg.inv(model.T @ numpy.linalg.solve(whole, model))
    return float(row @ covariance @ row)

  changes = errorDerivatives(down, across, *pair, variance)
  error = numpy.linalg.inv(variance * numpy.power(pair[0], down) * numpy.power(pair[1], across))
  weighted = error @ model
  covariance = numpy.linalg.inv(model.T @ weighted)
  analytic = list(contrastGradient(row, covariance, weighted, changes))
  step = 1.0e-5
  byDifference = [
    (varianceOfContrast(variance * (1.0 + step), *pair) - varianceOfContrast(variance * (1.0 - step), *pair)) / (2.0 * step * variance),
    (varianceOfContrast(variance, pair[0] + step, pair[1]) - varianceOfContrast(variance, pair[0] - step, pair[1])) / (2.0 * step),
    (varianceOfContrast(variance, pair[0], pair[1] + step) - varianceOfContrast(variance, pair[0], pair[1] - step)) / (2.0 * step)]
  assert analytic == pytest.approx(byDifference, rel=1e-4), (analytic, byDifference)


def testSatterthwaitesOwnFreedomIsFewerThanTheResiduals():
  document, layout = nursery()
  values, model, rows, columns = modelOf(document, layout, "Y")
  down, across = numpy.abs(rows[:, None] - rows[None, :]), numpy.abs(columns[:, None] - columns[None, :])
  held = analyzeSeparableAR1("Y", document.package, layout, document.observations)
  whole = held.errorVariance * numpy.power(held.rowCorrelation, down) * numpy.power(held.columnCorrelation, across)
  count = len(held.means)
  apart = numpy.zeros((count - 1, model.shape[1]))
  apart[:, model.shape[1] - count + 1 - 1] = 0.0
  contrasts = numpy.zeros((count, model.shape[1]))
  contrasts[:, 0] = 1.0
  contrasts[:, model.shape[1] - count + 1:] = codedColumns([(count, numpy.arange(count))])
  apart = numpy.zeros((count - 1, count))
  apart[:, 0], apart[numpy.arange(count - 1), numpy.arange(1, count)] = 1.0, -1.0
  freedom = satterthwaiteDegreesOfFreedom(model, apart @ contrasts, numpy.linalg.inv(whole),
                                          errorDerivatives(down, across, held.rowCorrelation, held.columnCorrelation, held.errorVariance))
  assert 60.0 < freedom < float(values.size - model.shape[1]), "estimating the error costs the test some of the residual's degrees of freedom"


KENWARD = """library(lme4)
library(pbkrtest)
d <- read.csv("plots.csv", colClasses = c("factor", "factor", "numeric"))
full <- lmer(y ~ treatment + (1 | block), data = d, REML = TRUE)
held <- KRmodcomp(full, lmer(y ~ 1 + (1 | block), data = d, REML = TRUE))
cat("statistic:", format(held$test["Ftest", "stat"], digits = 15), "\n")
cat("denominator:", format(held$test["Ftest", "ddf"], digits = 15), "\n")
cat("scaling:", format(held$aux["F.scaling"], digits = 15), "\n")
held2 <- as.data.frame(lme4::VarCorr(full))
cat("blockVariance:", format(held2$vcov[1], digits = 15), "\n")
cat("residualVariance:", format(held2$vcov[2], digits = 15), "\n")
"""


def randomIntercept(members, seed):
  """A trial of blocks and treatments with the blocks random: the one shape pbkrtest fits, so the correction can be held against it."""
  chance = numpy.random.default_rng(seed)
  blockEffect = chance.normal(0.0, 2.0, max(members) + 1)
  rows = [(block, treatment, round(10.0 + 0.9 * treatment + float(blockEffect[block]) + float(chance.normal(0.0, 1.0)), 5))
          for block, treatments in members.items() for treatment in treatments]
  return rows


def correctionOf(rows, blockVariance, residualVariance):
  """The same correction this package makes, on the error R fitted."""
  block = numpy.array([one[0] for one in rows])
  treatment = numpy.array([one[1] for one in rows])
  values = numpy.array([one[2] for one in rows])
  treatments = int(treatment.max())
  model = numpy.zeros((values.size, treatments))
  model[:, 0] = 1.0
  for index in range(1, treatments):
    model[:, index] = (treatment == index + 1).astype(float)
  membership = numpy.zeros((values.size, int(block.max()) + 1))
  membership[numpy.arange(values.size), block] = 1.0
  together = membership @ membership.T
  whole = residualVariance * numpy.eye(values.size) + blockVariance * together
  error = numpy.linalg.inv(whole)
  covariance = numpy.linalg.inv(model.T @ error @ model)
  coefficients = covariance @ model.T @ error @ values
  contrasts = numpy.zeros((treatments - 1, treatments))
  contrasts[numpy.arange(treatments - 1), numpy.arange(1, treatments)] = 1.0
  nothing = [[numpy.zeros_like(whole)] * 2 for _ in range(2)]
  return kenwardRoger(model, contrasts, coefficients, error, [numpy.eye(values.size), together], nothing)


@pytest.mark.parametrize(("members", "seed"), [
  ({block: [1, 2, 3, 4, 5] for block in range(6)}, 12),
  ({0: [1, 2, 3], 1: [1, 2, 4], 2: [2, 3, 4], 3: [1, 3, 4], 4: [1, 2, 3, 4], 5: [2, 4], 6: [1, 3]}, 5),
])
def testTheCorrectionIsWhatPbkrtestMakesOfTheSameError(members, seed, tmp_path):
  """Kenward and Roger's own arithmetic, held against pbkrtest 0.5 on the one error shape both can hold: blocks as a random effect, balanced and not."""
  rscript = findRscript()
  if rscript is None:
    pytest.skip("R is not on this machine")
  rows = randomIntercept(members, seed)
  (tmp_path / "plots.csv").write_text("block,treatment,y\n" + "\n".join(f"{block},{treatment},{value}" for block, treatment, value in rows) + "\n",
                                      encoding="utf-8")
  (tmp_path / "fit.R").write_text(KENWARD, encoding="utf-8")
  done = subprocess.run([rscript, "fit.R"], cwd=tmp_path, capture_output=True, text=True)
  if "there is no package called" in done.stderr:
    pytest.skip("pbkrtest is not installed in this R")
  assert done.returncode == 0, done.stderr
  told = {name: float(value) for name, _, value in (line.partition(":") for line in done.stdout.strip().splitlines() if ":" in line)}
  held = correctionOf(rows, told["blockVariance"], told["residualVariance"])
  assert held is not None
  assert held.statistic == pytest.approx(told["statistic"], rel=1e-9)
  assert held.degreesOfFreedom == pytest.approx(told["denominator"], rel=1e-9)
  assert held.scale == pytest.approx(told["scaling"], rel=1e-9)


def testTheNurserysTestIsCorrectedAndItsMeansCarryTheInflatedError():
  document, layout = nursery()
  held = analyzeSeparableAR1("Y", document.package, layout, document.observations)
  assert held.degreesOfFreedom is DegreesOfFreedom.kenwardRoger and held.scale > 0.0
  assert 60.0 < held.treatmentDenominatorDegreesOfFreedom < 165.0
  assert 0.0005 < held.treatmentPValue < 0.01, "the correction costs the test some of its certainty, and the varieties still differ"
  assert held.averageStandardErrorOfDifference > 2.95, "a difference is worth less than the naive error says"
