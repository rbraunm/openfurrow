# SPDX-License-Identifier: Apache-2.0
"""How a treatment answers the environment: the partition and the components against agricolae, the slopes against statsmodels."""

import csv
import subprocess

import numpy
import pytest
import pandas
from statsmodels.formula.api import ols

from openfurrow.analysis import AnalysisError, Environments, analyzeAcrossTrials
from openfurrow.analysis.stability import analyzeStability, meanMatrix
from openfurrow.validation.withR import findRscript
from openfurrow.identity import Actor
from openfurrow.schema import TrialDocument
from openfurrow.service import createApp
from openfurrow.workspace import Workspace
from storeHelpers import standardStudy
from testAcrossTrials import trial


PROGRAM = """library(agricolae)
plots <- read.csv("plots.csv", colClasses = c("character", "character", "integer", "numeric"))
fit <- AMMI(plots$environment, plots$treatment, plots$rep, plots$y, console = FALSE)
cat("componentSums:", paste(format(fit$analysis$Sum.Sq, digits = 15), collapse = ","), "\n")
cat("componentFreedom:", paste(fit$analysis$Df, collapse = ","), "\n")
cat("componentF:", paste(format(fit$analysis$F.value, digits = 15), collapse = ","), "\n")
means <- tapply(plots$y, list(plots$treatment, plots$environment), mean)
error <- anova(aov(y ~ environment + environment:factor(rep) + treatment + environment:treatment, data = plots))
pooled <- error["Residuals", "Mean Sq"]
stab <- stability.par(means, rep = length(unique(plots$rep)), MSerror = pooled, alpha = 0.05)
held <- stab$analysis
own <- stab$stability
for (row in rownames(own))
  cat("shukla", row, paste(format(as.numeric(own[row, c("Stab.var", "Rank")]), digits = 15), collapse = ","), "
")
cat("heterogeneity:", format(held["Heterogeneity", "Sum Sq"], digits = 15), ",", format(held["Heterogeneity", "F value"], digits = 15), "\n")
cat("residual:", format(held["Residual", "Sum Sq"], digits = 15), ",", format(held["Residual", "F value"], digits = 15), "\n")
scores <- fit$biplot
for (row in rownames(scores))
  cat("score", as.character(scores[row, "type"]), row, paste(format(as.numeric(scores[row, c("PC1", "PC2")]), digits = 15), collapse = ","), "\n")
"""


def combined(codes=("N", "S", "W", "E"), replications=4):
  """Trials of the same treatments at several places, each its own environment."""
  trials = [trial(code, seed, replications=replications) for seed, code in enumerate(codes, start=1)]
  return trials, analyzeAcrossTrials("YIELD", trials, Environments.random)


def stabilityOf(result, trials, **more):
  error = {row.source: row for row in result.anova.table}["error"]
  interaction = {row.source: row for row in result.anova.table}["treatmentByEnvironment"]
  return analyzeStability(
    "YIELD", sorted(result.trials[0].means), [one.trialCode for one in result.trials], [one.means for one in result.trials],
    [one.replications for one in result.trials], error.meanSquare, error.degreesOfFreedom, interaction.sumOfSquares, **more)


def testTheSlopesAverageToOneAndThePartitionAddsUpToTheInteraction():
  trials, result = combined()
  held = stabilityOf(result, trials)
  assert len(held.lines) == len(held.treatments) >= 4 and held.environments == ["N", "S", "W", "E"]
  assert numpy.mean([one.slope for one in held.lines]) == pytest.approx(1.0, abs=1e-12), "the average treatment answers the environment one for one"
  partition = {one.source: one for one in held.partition}
  assert partition["regressions"].degreesOfFreedom == len(held.treatments) - 1
  assert partition["deviations"].degreesOfFreedom == (len(held.treatments) - 1) * (len(held.environments) - 2)
  assert (partition["regressions"].sumOfSquares + partition["deviations"].sumOfSquares) == pytest.approx(held.interactionSumOfSquares, rel=1e-9), \
    "the interaction is what the regressions differ by, and what they leave"
  assert sum(one.sumOfSquares for one in held.components) == pytest.approx(held.interactionSumOfSquares, rel=1e-9)
  assert [one.degreesOfFreedom for one in held.components] == [
    len(held.treatments) + len(held.environments) - 1 - 2 * number for number in range(1, len(held.components) + 1)], "Gollob's degrees of freedom"
  assert held.components[-1].cumulativePercent == pytest.approx(100.0, abs=1e-9)
  assert [one.sharePercent for one in held.components] == sorted((one.sharePercent for one in held.components), reverse=True)


def testEachSlopeIsTheRegressionStatsmodelsFits():
  trials, result = combined()
  held = stabilityOf(result, trials)
  index = numpy.array(held.environmentMeans) - held.grandMean
  for line in held.lines:
    own = numpy.array([one.means[line.treatmentCode] for one in result.trials])
    fitted = ols("y ~ x", pandas.DataFrame({"y": own, "x": index})).fit()
    assert line.slope == pytest.approx(fitted.params["x"], rel=1e-10), line.treatmentCode
    residual = own - own.mean() - line.slope * index
    assert line.deviationMeanSquare == pytest.approx(float(residual @ residual) / (len(index) - 2), rel=1e-10)


def testTheScoresRebuildTheInteraction():
  trials, result = combined(codes=("N", "S", "W", "E", "C"))
  held = stabilityOf(result, trials)
  table = meanMatrix([one.means for one in result.trials], held.treatments)
  interaction = table - table.mean(axis=1)[:, None] - table.mean(axis=0)[None, :] + table.mean()
  rebuilt = numpy.zeros_like(interaction)
  for number in range(len(held.components)):
    left = numpy.array([held.treatmentScores[code][number] for code in held.treatments])
    right = numpy.array([held.environmentScores[code][number] for code in held.environments])
    rebuilt += numpy.outer(left, right)
  assert rebuilt == pytest.approx(interaction, abs=1e-9), "every component together is the interaction itself"


def testWhatCannotBeAnsweredIsRefused():
  trials, result = combined(codes=("N", "S"))
  with pytest.raises(AnalysisError, match="told from 3 environments or more"):
    stabilityOf(result, trials)
  trials, result = combined()
  with pytest.raises(AnalysisError, match="treatment 'NONE' has no mean in environment 1"):
    analyzeStability("YIELD", [*result.trials[0].means, "NONE"], [one.trialCode for one in result.trials], [one.means for one in result.trials],
                     [4, 4, 4, 4], 1.0, 10, 1.0)
  with pytest.raises(AnalysisError, match="takes the same number in every environment"):
    analyzeStability("YIELD", sorted(result.trials[0].means), [one.trialCode for one in result.trials], [one.means for one in result.trials],
                     [4, 4, 3, 4], 1.0, 10, 1.0)
  flat = [{code: 5.0 for code in result.trials[0].means} for _ in result.trials]
  with pytest.raises(AnalysisError, match="one mean between them"):
    analyzeStability("YIELD", sorted(result.trials[0].means), [one.trialCode for one in result.trials], flat, [4, 4, 4, 4], 1.0, 10, 1.0)


def withAgricolae(rscript) -> bool:
  done = subprocess.run([rscript, "-e", 'cat(requireNamespace("agricolae", quietly = TRUE))'], capture_output=True, text=True)
  return done.stdout.strip() == "TRUE"


def testTheComponentsAndThePartitionAreAgricolaesOwn(tmp_path):
  """R's agricolae: AMMI for the components and their tests, stability.par for the interaction's partition."""
  rscript = findRscript()
  if rscript is None or not withAgricolae(rscript):
    pytest.skip("R with agricolae is not on this machine")
  trials, result = combined(codes=("N", "S", "W", "E", "C"), replications=3)
  held = stabilityOf(result, trials)
  rows = [("environment", "treatment", "rep", "y")]
  for one in trials:
    where = {plot.plotNumber: plot for plot in one.layout.plots}
    rows += [(one.package.trial.trialCode, where[value.plotNumber].treatmentCode, where[value.plotNumber].block, value.value)
             for value in one.observations if where[value.plotNumber].treatmentCode in held.treatments]
  with open(tmp_path / "plots.csv", "w", encoding="utf-8", newline="") as handle:
    csv.writer(handle).writerows(rows)
  script = tmp_path / "ammi.R"
  script.write_text(PROGRAM, encoding="utf-8")
  done = subprocess.run([rscript, str(script)], cwd=tmp_path, capture_output=True, text=True)
  assert done.returncode == 0, done.stderr
  lines = done.stdout.strip().splitlines()
  numbers = lambda text: [float(one) for one in text.replace(" ", "").split(",")]
  told = {name: numbers(values) for name, _, values in (line.partition(":") for line in lines if not line.startswith(("score ", "shukla ")))}
  scores = {label: numbers(rest) for _, kind, label, rest in (line.split(None, 3) for line in lines if line.startswith("score "))}
    # agricolae rounds its own tables: AMMI's sums of squares to six decimals and its F values to two, stability.par's to four.
  assert [one.sumOfSquares for one in held.components] == pytest.approx(told["componentSums"], abs=5e-7)
  assert [float(one.degreesOfFreedom) for one in held.components] == told["componentFreedom"]
  assert [one.fStatistic for one in held.components] == pytest.approx(told["componentF"], abs=5e-3)
  partition = {one.source: one for one in held.partition}
  assert partition["regressions"].sumOfSquares == pytest.approx(told["heterogeneity"][0], abs=5e-5)
  assert partition["deviations"].sumOfSquares == pytest.approx(told["residual"][0], abs=5e-5)
  assert partition["regressions"].fStatistic == pytest.approx(told["heterogeneity"][1], abs=5e-3)
  assert partition["deviations"].fStatistic == pytest.approx(told["residual"][1], abs=5e-3)
  shukla = {label: numbers(rest) for _, label, rest in (line.split(None, 2) for line in lines if line.startswith("shukla "))}
  ours = {one.treatmentCode: one for one in held.lines}
  assert set(shukla) == set(ours)
  assert [ours[code].stabilityVariance for code in shukla] == pytest.approx([values[0] for values in shukla.values()], abs=5e-5)
  assert all(ours[code].stabilityRank >= 1 and ours[code].yieldRank >= 1 for code in ours)
  byVariance = sorted(ours, key=lambda code: ours[code].stabilityVariance)
  assert [ours[code].stabilityRank for code in byVariance] == sorted(ours[code].stabilityRank for code in ours)
  byMean = sorted(ours, key=lambda code: -ours[code].mean)
  assert [ours[code].yieldRank for code in byMean] == sorted(ours[code].yieldRank for code in ours)
  assert all(ours[code].rankSum == ours[code].yieldRank + ours[code].stabilityRank for code in ours)
  # A component's sign is arbitrary in both: what matters is that the treatments and the environments carry the same one.
  for number in (0, 1):
    ours = {code: held.treatmentScores[code][number] for code in held.treatments} | {code: held.environmentScores[code][number] for code in held.environments}
    theirs = {label: values[number] for label, values in scores.items()}
    assert set(ours) == set(theirs)
    sign = 1.0 if ours[held.treatments[0]] * theirs[held.treatments[0]] > 0.0 else -1.0
    assert [ours[label] for label in ours] == pytest.approx([sign * theirs[label] for label in ours], rel=1e-8), number



def testTheReportAndTheAPIHaveIt(newStore):
  location = newStore("stability")
  workspace = Workspace.create(location, Actor.operator("t"))
  place = standardStudy(workspace)
  trials, _ = combined(codes=("N", "S", "W"), replications=3)
  for one in trials:
    workspace.addDocument(TrialDocument(package=one.package, layout=one.layout.plots, observations=one.observations), place)
  codes = [one.package.trial.trialCode for one in trials]
  report = workspace.reportAcrossTrials(codes, "YIELD").markdown
  assert "## How each treatment answers the environment" in report
  assert "### The interaction's principal components (AMMI)" in report and "| PC1 |" in report
  assert "### Which environments agree" in report and "Behaves" in report
  assert "### Each treatment's own share of the interaction" in report and "| Stability variance | F | P | Rank by mean |" in report.replace("\n", " ")
  assert "### The treatments and the environments on the first two components" in report
  workspace.setSetting("server", "analysis.stability", "none")
  assert "answers the environment" not in workspace.reportAcrossTrials(codes, "YIELD").markdown
  workspace.setSetting("server", "analysis.stability", "stability")

  client = createApp(location).test_client()
  query = "&".join([*(f"trial={code}" for code in codes), "assessment=YIELD"])
  answer = client.get(f"/api/v1/across-trials/stability?{query}").json
  assert answer["environments"] == codes and len(answer["lines"]) == len(answer["treatments"])
  assert [one["number"] for one in answer["components"]] == [1, 2]
  assert all(one["stabilityVariance"] is not None and one["rankSum"] == one["yieldRank"] + one["stabilityRank"] for one in answer["lines"])
  assert client.get(f"/api/v1/across-trials/stability?{query}&environments=sometimes").status_code == 400
  two = "&".join([f"trial={codes[0]}", f"trial={codes[1]}", "assessment=YIELD"])
  assert client.get(f"/api/v1/across-trials/stability?{two}").status_code == 400, "two environments tell no answer to the environment"
  workspace.close()
