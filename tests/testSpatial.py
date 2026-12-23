# SPDX-License-Identifier: Apache-2.0
"""Spatial adjustment: the nearest-neighbour covariate and the trend across the field, on the wheat nursery the literature works on, against the same models in R."""

import subprocess
import tempfile
from pathlib import Path

import numpy
import pytest

from analysisDocuments import documentOf, codes, varieties
from openfurrow.analysis import AnalysisError, analyzeTreatments
from openfurrow.analysis.missingPlots import MissingPlotPolicy
from openfurrow.analysis.spatial import SpatialMethod, analyzeSpatially, neighbourCovariate
from openfurrow.identity import Actor
from openfurrow.reports.report import buildReport
from openfurrow.service import createApp
from openfurrow.schema import TrialLayout
from openfurrow.validation.cases import _nebraskaNursery
from openfurrow.validation.withR import findRscript
from openfurrow.workspace import Workspace
from storeHelpers import standardStudy


NEIGHBOUR = """d <- read.csv("plots.csv", colClasses = c("factor", "factor", "integer", "integer", "numeric"))
base <- lm(y ~ block + treatment, data = d)
cat("plain:", format(deviance(base), digits = 15), ",", df.residual(base), "\n")
key <- paste(d$fieldRow, d$fieldColumn)
held <- resid(base)
names(held) <- key
beside <- function(index) {
  places <- paste(c(d$fieldRow[index] - 1, d$fieldRow[index] + 1, d$fieldRow[index], d$fieldRow[index]),
                  c(d$fieldColumn[index], d$fieldColumn[index], d$fieldColumn[index] - 1, d$fieldColumn[index] + 1))
  mean(held[places[places %in% key]])
}
d$nb <- sapply(seq_len(nrow(d)), beside)
d$nb <- d$nb - mean(d$nb)
fit <- lm(y ~ block + nb + treatment, data = d)
without <- lm(y ~ block + nb, data = d)
cat("error:", format(deviance(fit), digits = 15), ",", df.residual(fit), "\n")
cat("treatment:", format(deviance(without) - deviance(fit), digits = 15), ",", df.residual(without) - df.residual(fit), "\n")
cat("neighbour:", format(coef(summary(fit))["nb", 1], digits = 15), ",", format(coef(summary(fit))["nb", 2], digits = 15), ",",
    format(coef(summary(fit))["nb", 3], digits = 15), "\n")
noCovariate <- lm(y ~ block + treatment, data = d)
cat("covariateSS:", format(deviance(noCovariate) - deviance(fit), digits = 15), ",", df.residual(noCovariate) - df.residual(fit), "\n")
means <- as.data.frame(emmeans::emmeans(fit, ~ treatment))
cat("means:", paste(format(means$emmean[order(as.character(means$treatment))], digits = 15), collapse = ","), "\n")
"""

TREND = """d <- read.csv("plots.csv", colClasses = c("factor", "factor", "integer", "integer", "numeric"))
scaled <- function(place) (place - (min(place) + max(place)) / 2) / ((max(place) - min(place)) / 2)
d$rowLinear <- scaled(d$fieldRow)
d$rowQuadratic <- d$rowLinear ^ 2
d$columnLinear <- scaled(d$fieldColumn)
d$columnQuadratic <- d$columnLinear ^ 2
for (name in c("rowLinear", "rowQuadratic", "columnLinear", "columnQuadratic")) d[[name]] <- d[[name]] - mean(d[[name]])
fit <- lm(y ~ block + rowLinear + rowQuadratic + columnLinear + columnQuadratic + treatment, data = d)
without <- lm(y ~ block + rowLinear + rowQuadratic + columnLinear + columnQuadratic, data = d)
plain <- lm(y ~ block + treatment, data = d)
cat("error:", format(deviance(fit), digits = 15), ",", df.residual(fit), "\n")
cat("plain:", format(deviance(plain), digits = 15), ",", df.residual(plain), "\n")
cat("treatment:", format(deviance(without) - deviance(fit), digits = 15), ",", df.residual(without) - df.residual(fit), "\n")
cat("trendSS:", format(deviance(plain) - deviance(fit), digits = 15), ",", df.residual(plain) - df.residual(fit), "\n")
for (name in c("rowLinear", "rowQuadratic", "columnLinear", "columnQuadratic")) {
  cat(name, ":", format(coef(summary(fit))[name, 1], digits = 15), ",", format(coef(summary(fit))[name, 2], digits = 15), ",",
      format(coef(summary(fit))[name, 3], digits = 15), "\n")
}
"""


def nursery():
  document = _nebraskaNursery()
  return document, TrialLayout.forPackage(document.package, document.layout, document.checkPlots)


def plotLines(document, layout):
  """The plots as R reads them: the block, the treatment, where the plot stood and its value."""
  byPlot = {one.plotNumber: one.value for one in document.observations}
  lines = ["block,treatment,fieldRow,fieldColumn,y"]
  for plot in sorted(layout.plots, key=lambda plot: plot.plotNumber):
    lines.append(f"{plot.block},{plot.treatmentCode},{plot.row},{plot.column},{byPlot[plot.plotNumber]}")
  return "\n".join(lines) + "\n"


def inR(document, layout, program):
  rscript = findRscript()
  if rscript is None:
    pytest.skip("R is not on this machine")
  folder = Path(tempfile.mkdtemp())
  (folder / "plots.csv").write_text(plotLines(document, layout), encoding="utf-8")
  (folder / "fit.R").write_text(program, encoding="utf-8")
  done = subprocess.run([rscript, "fit.R"], cwd=folder, capture_output=True, text=True)
  if "there is no package called" in done.stderr:
    pytest.skip("emmeans is not installed in this R")
  assert done.returncode == 0, done.stderr
  return {name.strip(): [float(one) for one in values.replace(" ", "").split(",")] for name, _, values in
          (line.partition(":") for line in done.stdout.strip().splitlines() if ":" in line)}


def testTheNearestNeighbourAdjustmentIsWhatRFits():
  """R's lm, with the covariate built in R from its own residuals, gives the same error, treatment term, slope and adjusted means."""
  document, layout = nursery()
  told = inR(document, layout, NEIGHBOUR)
  held = analyzeSpatially("Y", document.package, layout, document.observations, SpatialMethod.nearestNeighbour)
  rows = {one.source: one for one in held.analysis.table}
  assert rows["error"].sumOfSquares == pytest.approx(told["error"][0], rel=1e-10) and rows["error"].degreesOfFreedom == told["error"][1] == 164
  assert rows["treatment"].sumOfSquares == pytest.approx(told["treatment"][0], rel=1e-9) and rows["treatment"].degreesOfFreedom == told["treatment"][1] == 55
  assert rows["nearestNeighbour"].sumOfSquares == pytest.approx(told["covariateSS"][0], rel=1e-9) and rows["nearestNeighbour"].degreesOfFreedom == 1
  [term] = held.terms
  assert term.coefficient == pytest.approx(told["neighbour"][0], rel=1e-10)
  assert term.standardError == pytest.approx(told["neighbour"][1], rel=1e-10)
  assert term.tStatistic == pytest.approx(told["neighbour"][2], rel=1e-10)
  assert held.errorMeanSquareUnadjusted == pytest.approx(told["plain"][0] / told["plain"][1], rel=1e-10)
  means = [one.mean for one in sorted(held.analysis.treatmentMeans, key=lambda one: one.treatmentCode)]
  assert means == pytest.approx(told["means"], rel=1e-9)


def testTheTrendAcrossTheFieldIsWhatRFits():
  """The same four covariates fitted in R: the error, the treatment term, the trend as a whole and every slope."""
  document, layout = nursery()
  told = inR(document, layout, TREND)
  held = analyzeSpatially("Y", document.package, layout, document.observations, SpatialMethod.rowAndColumnTrend)
  rows = {one.source: one for one in held.analysis.table}
  assert rows["error"].sumOfSquares == pytest.approx(told["error"][0], rel=1e-10) and rows["error"].degreesOfFreedom == told["error"][1] == 161
  assert rows["treatment"].sumOfSquares == pytest.approx(told["treatment"][0], rel=1e-9) and rows["treatment"].degreesOfFreedom == 55
  assert rows["rowAndColumnTrend"].degreesOfFreedom == 4
  for term in held.terms:
    assert term.coefficient == pytest.approx(told[term.name][0], rel=1e-9), term.name
    assert term.standardError == pytest.approx(told[term.name][1], rel=1e-9), term.name
    assert term.tStatistic == pytest.approx(told[term.name][2], rel=1e-9), term.name
  assert [term.name for term in held.terms] == ["rowLinear", "rowQuadratic", "columnLinear", "columnQuadratic"]


def testTheAdjustmentHalvesTheErrorOfTheNurseryAndSaysBySoMuch():
  """The published trial is the one spatial methods are shown on: both adjustments take out much of its error."""
  document, layout = nursery()
  plain = analyzeTreatments("Y", document.package, layout, document.observations)
  assert (plain.errorDegreesOfFreedom, round(plain.errorMeanSquare, 4)) == (165, 49.5824)
  for method, efficiency in ((SpatialMethod.nearestNeighbour, 1.8497), (SpatialMethod.rowAndColumnTrend, 1.7634)):
    held = analyzeSpatially("Y", document.package, layout, document.observations, method)
    assert held.errorMeanSquareUnadjusted == pytest.approx(plain.errorMeanSquare, rel=1e-12), "the model without the covariates is the design's own"
    assert held.relativeEfficiency == pytest.approx(held.errorMeanSquareUnadjusted / held.analysis.errorMeanSquare, rel=1e-12)
    assert round(held.relativeEfficiency, 4) == efficiency
    assert held.plotCount == 224 and held.analysis.treatmentCount == 56


@pytest.mark.parametrize(("design", "treatments", "across"), [
  ({"designType": "rcbd", "replications": 4}, codes, 2),
  ({"designType": "latinSquare", "replications": 5}, [*codes, {"treatmentCode": "E", "name": "E"}], 5),
  ({"designType": "alphaLattice", "replications": 3, "incompleteBlocks": 4, "randomizationMethod": "sha256AlphaLattice1"}, varieties[:12], 4),
  ({"designType": "partiallyReplicated", "replications": 2, "replicatedEntries": 10, "randomizationMethod": "sha256PartialReplication1"}, varieties[:24], 17),
])
def testTheModelWithoutTheCovariatesIsTheDesignsOwnAnalysis(design, treatments, across):
  """Whatever the design, the error before the adjustment is the error of its own analysis of variance."""
  document = documentOf(design | ({} if design["designType"] == "latinSquare" else {"fieldMap": {"plotsAcross": across}}), treatments=treatments)
  layout = TrialLayout.forPackage(document.package, document.layout, document.checkPlots)
  plain = analyzeTreatments("YIELD", document.package, layout, document.observations)
  held = analyzeSpatially("YIELD", document.package, layout, document.observations, SpatialMethod.nearestNeighbour)
  assert held.errorMeanSquareUnadjusted == pytest.approx(plain.errorMeanSquare, rel=1e-10)
  assert held.errorDegreesOfFreedomUnadjusted == plain.errorDegreesOfFreedom
  assert held.analysis.errorDegreesOfFreedom == plain.errorDegreesOfFreedom - 1


def testWhatCannotBeAdjustedIsSaid():
  document, layout = nursery()
  with pytest.raises(AnalysisError, match="adjusts nothing"):
    analyzeSpatially("Y", document.package, layout, document.observations, SpatialMethod.none)
  split = documentOf({"designType": "splitPlot", "replications": 3, "mainPlotFactor": "N", "subPlotFactor": "V", "fieldMap": {"plotsAcross": 6}},
                     {"N": ["0", "60", "120"], "V": ["early", "late"]})
  strata = TrialLayout.forPackage(split.package, split.layout, split.checkPlots)
  with pytest.raises(AnalysisError, match="by its strata"):
    analyzeSpatially("YIELD", split.package, strata, split.observations, SpatialMethod.nearestNeighbour)
  placeless = documentOf({"designType": "rcbd", "replications": 4}, treatments=codes)
  nowhere = TrialLayout.forPackage(placeless.package, placeless.layout, placeless.checkPlots)
  with pytest.raises(AnalysisError, match="no row and column"):
    analyzeSpatially("YIELD", placeless.package, nowhere, placeless.observations, SpatialMethod.nearestNeighbour)


def testAPlotWithNothingBesideItIsRefused():
  document, layout = nursery()
  apart = [plot.model_copy(update={"row": 40, "column": 40}) if plot.plotNumber == layout.plots[0].plotNumber else plot for plot in layout.plots]
  with pytest.raises(AnalysisError, match="has no plot with a value beside it"):
    neighbourCovariate(sorted(apart, key=lambda plot: plot.plotNumber), numpy.zeros(len(apart)))


def testAMissingPlotIsLeftOutOrRefused():
  document, layout = nursery()
  fewer = [one for one in document.observations if one.plotNumber != layout.plots[20].plotNumber]
  with pytest.raises(AnalysisError, match="has missing values"):
    analyzeSpatially("Y", document.package, layout, fewer, SpatialMethod.nearestNeighbour)
  held = analyzeSpatially("Y", document.package, layout, fewer, SpatialMethod.nearestNeighbour, MissingPlotPolicy.leastSquares)
  assert held.plotCount == 223 and len(held.analysis.missingCells) == 1 and held.analysis.errorDegreesOfFreedom == 163


def testTheSettingAddsItToTheReportTheAPIAndTheKeptAnalysis(newStore):
  document, layout = nursery()
  code, package = document.package.assessments[0].assessmentCode, document.package
  plain = buildReport(package, layout, document.observations)
  report = buildReport(package, layout, document.observations, spatial=SpatialMethod.nearestNeighbour)
  assert "Adjusted for where the plots stood" not in plain and report.count("### Adjusted for where the plots stood") == 1
  held = analyzeSpatially(code, package, layout, document.observations, SpatialMethod.nearestNeighbour)
  assert f"| Mean of the neighbours' residuals | {held.terms[0].coefficient:.4f} |" in report.replace(f" {held.terms[0].standardError:.4f} |", " |", 1)
  assert f"as closely as an unadjusted one of {held.relativeEfficiency:.2f} times the plots" in report

  path = newStore("spatial")
  workspace = Workspace.create(path)
  trialCode = workspace.addDocument(document, standardStudy(workspace))
  workspace.setSetting(f"trial:{trialCode}", "analysis.spatial", "rowAndColumnTrend")
  assert "Where the plots stood (trend)" in workspace.buildReport(trialCode)
  run = workspace.keepAnalysis(trialCode, "")
  assert workspace.reproduceAnalysis(trialCode, run.number).matches
  client = createApp(path).test_client()
  served = client.get(f"/api/v1/trials/{trialCode}/spatial/{code}").get_json()
  assert [one["name"] for one in served["terms"]] == ["rowLinear", "rowQuadratic", "columnLinear", "columnQuadratic"]
  assert served["method"] == "rowAndColumnTrend" and served["analysis"]["errorDegreesOfFreedom"] == 161
  neighbours = client.get(f"/api/v1/trials/{trialCode}/spatial/{code}?method=nearestNeighbour").get_json()
  assert neighbours["relativeEfficiency"] == pytest.approx(held.relativeEfficiency, rel=1e-12)
  refused = client.get(f"/api/v1/trials/{trialCode}/spatial/{code}?method=kriging")
  assert refused.status_code == 400 and "nearestNeighbour" in refused.get_data(as_text=True)
  workspace.close()
