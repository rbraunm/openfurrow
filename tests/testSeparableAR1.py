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
from openfurrow.analysis.separable import analyzeSeparableAR1, correlationMatrix, mostPlots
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
  big = documentOf({"designType": "rcbd", "replications": 4, "fieldMap": {"plotsAcross": 20}},
                   treatments=[{"treatmentCode": f"V{number:03d}", "name": f"Variety {number}"} for number in range(1, 160)])
  layout = TrialLayout.forPackage(big.package, big.layout, big.checkPlots)
  assert len(layout.plots) > mostPlots
  with pytest.raises(AnalysisError, match=f"more than the {mostPlots} this analysis fits"):
    analyzeSeparableAR1("YIELD", big.package, layout, big.observations)


def testTheSettingAddsItToTheReportAndTheAPI(newStore):
  document, layout = nursery()
  plain = buildReport(document.package, layout, document.observations)
  report = buildReport(document.package, layout, document.observations, spatial=SpatialMethod.separableAR1)
  held = analyzeSeparableAR1("Y", document.package, layout, document.observations)
  assert "### The error of the field itself" not in plain and report.count("### The error of the field itself") == 1
  assert f"- Correlation along the rows: {held.rowCorrelation:.3f}" in report
  assert f"- Correlation across the rows: {held.columnCorrelation:.3f}" in report
  assert "The field is correlated" in report and f"F(55, 165) = {held.treatmentFStatistic:.2f}" in report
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
