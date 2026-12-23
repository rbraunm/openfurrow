# SPDX-License-Identifier: Apache-2.0
"""The lattice square: the design it lays out, and its analysis against the same model in statsmodels."""

import subprocess
import tempfile
from pathlib import Path

import numpy
import pytest

from openfurrow.analysis import AnalysisError, analyzeRandomBlocks, analyzeTreatments
from openfurrow.analysis.missingPlots import MissingPlotPolicy
from openfurrow.analysis.rowColumn import placesInReplicate
from openfurrow.design import generateLayout
from openfurrow.design.rowColumn import replicationsAvailable
from openfurrow.identity import Actor
from openfurrow.schema import Observation, TrialPackage
from openfurrow.service import createApp
from openfurrow.validation.withR import findRscript
from openfurrow.version import schemaVersion
from openfurrow.workspace import Workspace
from storeHelpers import standardStudy


MIXED = """library(lmerTest)
d <- read.csv("plots.csv", colClasses = c("factor", "factor", "factor", "factor", "numeric"))
fit <- lmer(y ~ treatment + (1 | replication) + (1 | row) + (1 | column), data = d,
            control = lmerControl(optimizer = "bobyqa", optCtrl = list(maxfun = 2e5, rhobeg = 2e-1, rhoend = 1e-10)))
held <- as.data.frame(VarCorr(fit))
cat("variances:", paste(format(held$vcov[match(c("replication", "row", "column", "Residual"), held$grp)], digits = 15), collapse = ","), "\n")
tested <- anova(fit, type = 3, ddf = "Satterthwaite")
cat("treatment:", format(tested[1, "NumDF"], digits = 15), ",", format(tested[1, "DenDF"], digits = 15), ",", format(tested[1, "F value"], digits = 15), "\n")
"""

PROGRAM = """d <- read.csv("plots.csv", colClasses = c("factor", "factor", "factor", "factor", "numeric"))
full <- lm(y ~ replication + row + column + treatment, data = d)
cat("error:", format(deviance(full), digits = 15), ",", df.residual(full), "\n")
without <- lm(y ~ replication + row + column, data = d)
cat("treatment:", format(deviance(without) - deviance(full), digits = 15), ",", df.residual(without) - df.residual(full), "\n")
"""


def packageOf(side=5, replications=3, seed=7):
  treatments = [{"treatmentCode": f"T{number:02d}", "name": f"Entry {number}"} for number in range(1, side * side + 1)]
  return TrialPackage.model_validate({
    "schemaVersion": schemaVersion,
    "trial": {"trialCode": "RC-1", "title": "Varieties", "crop": "Wheat", "season": "2026", "site": "North", "objective": "Compare"},
    "treatments": treatments,
    "design": {"designType": "rowColumn", "replications": replications, "rowsInReplicate": side,
               "randomizationMethod": "sha256LatticeSquare1", "randomizationSeed": seed},
    "ratings": [{"ratingCode": "YIELD", "name": "Grain yield", "dataType": "numeric", "unit": "t/ha"}],
    "assessments": [{"assessmentCode": "YIELD", "ratingCode": "YIELD"}]})


def valuesFor(layout, chance=None):
  """A yield for every plot: the treatment, the replication, its row and its column each shift it, and then chance."""
  chance = chance or numpy.random.default_rng(11)
  rows, columns = placesInReplicate(layout.plots)
  effect = {code: 4.0 + index * 0.17 for index, code in enumerate(sorted({plot.treatmentCode for plot in layout.plots}))}
  return [Observation(plotNumber=plot.plotNumber, assessmentCode="YIELD",
                      value=round(effect[plot.treatmentCode] + 0.4 * plot.block + 0.3 * row - 0.2 * column + float(chance.normal(0, 0.25)), 4))
          for plot, row, column in zip(layout.plots, rows, columns)]


def testEveryTreatmentStandsOnceInEachReplicationAndMeetsEachOtherOnceInRowsAndColumns():
  layout = generateLayout(packageOf())
  assert len(layout.plots) == 75 and {plot.block for plot in layout.plots} == {1, 2, 3}
  for replication in (1, 2, 3):
    own = [plot for plot in layout.plots if plot.block == replication]
    assert len({plot.treatmentCode for plot in own}) == 25, "every treatment once a replication"
    assert len({(plot.row, plot.column) for plot in own}) == 25, "and one plot a cell"
  together = {}
  for name in ("row", "column"):
    pairs = {}
    places = {}
    for plot in layout.plots:
      places.setdefault((plot.block, getattr(plot, name)), []).append(plot.treatmentCode)
    for codes in places.values():
      for one in codes:
        for other in codes:
          if one < other:
            pairs[(one, other)] = pairs.get((one, other), 0) + 1
    together[name] = sorted(set(pairs.values())), len(pairs)
  assert together["row"] == ([1], 150), "every pair of treatments shares a row exactly once"
  assert together["column"] == ([1], 150), "and a column exactly once"


def testTheSameSeedLaysOutTheSameSquareAndAnotherDoesNot():
  first = generateLayout(packageOf(seed=7))
  assert [plot.treatmentCode for plot in first.plots] == [plot.treatmentCode for plot in generateLayout(packageOf(seed=7)).plots]
  assert [plot.treatmentCode for plot in first.plots] != [plot.treatmentCode for plot in generateLayout(packageOf(seed=8)).plots]


def packageWith(count, rows, replications=3):
  data = packageOf().model_dump(mode="json")
  data["treatments"] = [{"treatmentCode": f"T{number}", "name": f"Entry {number}"} for number in range(1, count + 1)]
  data["design"] |= {"rowsInReplicate": rows, "replications": replications}
  return TrialPackage.model_validate(data)


def testWhatTheConstructionCannotLayOutIsRefused():
  with pytest.raises(ValueError, match="do not divide into 4 rows"):
    packageWith(25, 4)
  with pytest.raises(ValueError, match="fewer than two columns"):
    packageWith(9, 9)
  with pytest.raises(ValueError, match="not a square of a prime"):
    generateLayout(packageWith(36, 6))
  with pytest.raises(ValueError, match="replications in the construction"):
    generateLayout(packageWith(25, 5, replications=4))
  assert replicationsAvailable(5) == 3 and replicationsAvailable(7) == 4


def oneHot(keys):
  levels = {key: index for index, key in enumerate(dict.fromkeys(keys))}
  held = numpy.zeros((len(keys), len(levels)))
  for place, key in enumerate(keys):
    held[place, levels[key]] = 1.0
  return held


def spanOf(plots, values):
  """The model as plain dummies of what each plot shares: the replication, its row, its column and its treatment."""
  rows, columns = placesInReplicate(plots)
  return numpy.hstack([numpy.ones((len(plots), 1)), oneHot([plot.block for plot in plots]),
                       oneHot([(plot.block, row) for plot, row in zip(plots, rows)]),
                       oneHot([(plot.block, column) for plot, column in zip(plots, columns)]),
                       oneHot([plot.treatmentCode for plot in plots])]), values


def residualOf(design, values):
  fitted, *_ = numpy.linalg.lstsq(design, values, rcond=None)
  left = values - design @ fitted
  return float(left @ left), len(values) - numpy.linalg.matrix_rank(design)


def testTheErrorIsTheModelsOwnHoweverItIsWritten():
  """Our coding coded the places to sum to zero within each replication; plain dummies of the same places must leave the same error."""
  package = packageOf()
  layout = generateLayout(package)
  observations = valuesFor(layout)
  held = analyzeTreatments("YIELD", package, layout, observations)
  rows = {one.source: one for one in held.table}
  byPlot = {one.plotNumber: one.value for one in observations}
  plots = sorted(layout.plots, key=lambda one: one.plotNumber)
  design, values = spanOf(plots, numpy.array([byPlot[plot.plotNumber] for plot in plots]))
  errorSum, errorDf = residualOf(design, values)
  assert rows["error"].sumOfSquares == pytest.approx(errorSum, rel=1e-12)
  assert rows["error"].degreesOfFreedom == errorDf == 24
  assert [rows[name].degreesOfFreedom for name in ("block", "rowInReplicate", "columnInReplicate", "treatment")] == [2, 12, 12, 24]
  assert sum(rows[name].degreesOfFreedom for name in ("block", "rowInReplicate", "columnInReplicate", "treatment", "error")) == rows["total"].degreesOfFreedom == 74
  # A lattice square compares its treatments within rows and columns, so the treatments are not orthogonal to them and the parts do not add up.
  assert sum(rows[name].sumOfSquares for name in ("block", "rowInReplicate", "columnInReplicate", "treatment", "error")) < rows["total"].sumOfSquares
  without = numpy.hstack([design[:, :1 + 3 + 15 + 15]])
  treatmentSum, treatmentDf = residualOf(without, values)
  assert rows["treatment"].sumOfSquares == pytest.approx(treatmentSum - errorSum, rel=1e-10), "the treatments are what they add to the places"
  assert rows["treatment"].degreesOfFreedom == treatmentDf - errorDf


def _plotLines(layout, observations):
  """The plots as R reads them, with the row and the column labelled inside their own replication."""
  byPlot = {one.plotNumber: one.value for one in observations}
  places = dict(zip([plot.plotNumber for plot in layout.plots], zip(*placesInReplicate(layout.plots))))
  lines = ["replication,row,column,treatment,y"]
  for plot in layout.plots:
    row, column = places[plot.plotNumber]
    lines.append(f"{plot.block},{plot.block}-{row},{plot.block}-{column},{plot.treatmentCode},{byPlot[plot.plotNumber]}")
  return "\n".join(lines) + "\n"


def testTheAnalysisIsWhatRFits():
  """R's lm drops the columns a nested labelling makes redundant, so its error and its treatment term are the same as ours."""
  rscript = findRscript()
  if rscript is None:
    pytest.skip("R is not on this machine")
  package = packageOf()
  layout = generateLayout(package)
  observations = valuesFor(layout)
  held = analyzeTreatments("YIELD", package, layout, observations)
  rows = {one.source: one for one in held.table}
  byPlot = {one.plotNumber: one.value for one in observations}
  places = dict(zip([plot.plotNumber for plot in layout.plots], zip(*placesInReplicate(layout.plots))))
  lines = ["replication,row,column,treatment,y"]
  for plot in layout.plots:
    row, column = places[plot.plotNumber]
    lines.append(f"{plot.block},{plot.block}-{row},{plot.block}-{column},{plot.treatmentCode},{byPlot[plot.plotNumber]}")
  folder = Path(tempfile.mkdtemp())
  (folder / "plots.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")
  (folder / "fit.R").write_text(PROGRAM, encoding="utf-8")
  done = subprocess.run([rscript, "fit.R"], cwd=folder, capture_output=True, text=True)
  assert done.returncode == 0, done.stderr
  told = {name: [float(one) for one in values.replace(" ", "").split(",")] for name, _, values in
          (line.partition(":") for line in done.stdout.strip().splitlines())}
  assert rows["error"].sumOfSquares == pytest.approx(told["error"][0], rel=1e-10)
  assert rows["error"].degreesOfFreedom == told["error"][1]
  assert rows["treatment"].sumOfSquares == pytest.approx(told["treatment"][0], rel=1e-10)
  assert rows["treatment"].degreesOfFreedom == told["treatment"][1]


def testRowsAndColumnsAreRandomAsInLmerTest():
  """lmerTest 3.1 fits the same REML variances for the replications, the rows and the columns, and tests the treatments on the same denominator.

  Its own optimizer is stopped tighter than by default: where it stops by default the REML criterion is still 3e-9 above the one it reaches here, and ours reaches.
  """
  rscript = findRscript()
  if rscript is None:
    pytest.skip("R is not on this machine")
  package = packageOf()
  layout = generateLayout(package)
  observations = valuesFor(layout)
  held = analyzeRandomBlocks("YIELD", package, layout, observations)
  folder = Path(tempfile.mkdtemp())
  (folder / "plots.csv").write_text(_plotLines(layout, observations), encoding="utf-8")
  (folder / "mixed.R").write_text(MIXED, encoding="utf-8")
  done = subprocess.run([rscript, "mixed.R"], cwd=folder, capture_output=True, text=True)
  if "there is no package called" in done.stderr:
    pytest.skip("lmerTest is not installed in this R")
  assert done.returncode == 0, done.stderr
  told = {name: [float(one) for one in values.replace(" ", "").split(",")] for name, _, values in
          (line.partition(":") for line in done.stdout.strip().splitlines() if ":" in line)}
  assert [one.variance for one in held.components] == pytest.approx(told["variances"], rel=1e-5, abs=1e-9)
  assert [one.source for one in held.components] == ["block", "rowInReplicate", "columnInReplicate", "error"]
  [test] = held.tests
  assert test.numeratorDegreesOfFreedom == told["treatment"][0]
  assert test.denominatorDegreesOfFreedom == pytest.approx(told["treatment"][1], rel=2e-3)
  assert test.fStatistic == pytest.approx(told["treatment"][2], rel=1e-5)


def testAMissingPlotIsLeftOutOrRefused():
  package = packageOf()
  layout = generateLayout(package)
  observations = [one for one in valuesFor(layout) if one.plotNumber != layout.plots[3].plotNumber]
  with pytest.raises(AnalysisError, match="missing"):
    analyzeTreatments("YIELD", package, layout, observations)
  held = analyzeTreatments("YIELD", package, layout, observations, MissingPlotPolicy.leastSquares)
  assert [one.plotNumber for one in held.missingCells] == [layout.plots[3].plotNumber]
  assert held.errorDegreesOfFreedom == 74 - 1 - 2 - 12 - 12 - 24, "a plot fewer takes a degree of freedom from error"


def testTheFormSetsOneUpAndThePlotsStandInRowsAndColumns(newStore):
  location = newStore("lattice")
  workspace = Workspace.create(location, Actor.operator("t"))
  place = standardStudy(workspace)
  form = {"trialCode": "SQUARE", "title": "Varieties", "crop": "Oats", "season": "1", "site": "S", "objective": "Compare", "place": place, "create": "yes",
          "designType": "rowColumn", "replications": "3", "treatmentsRows": "25", "assessmentsRows": "1", "assessments-0-code": "Y", "assessments-0-name": "Yield",
          "assessments-0-dataType": "numeric", "layoutSource": "generate", "seed": "5"}
  form |= {f"treatments-{row}-{field}": f"V{row + 1}" for row in range(25) for field in ("code", "name")}
  client = createApp(location).test_client()
  answer = client.post("/trials/form", data=form, headers={"Origin": "http://localhost"})
  assert answer.status_code == 302, answer.text[-3000:]
  design = workspace.loadPackage("SQUARE").design
  assert (design.rowsInReplicate, design.randomizationMethod.value, design.randomizationSeed) == (5, "sha256LatticeSquare1", 5)
  plots = workspace.layoutFor("SQUARE").plots
  assert len(plots) == 75 and {plot.column for plot in plots} == {1, 2, 3, 4, 5} and {plot.row for plot in plots} == set(range(1, 16))
  refused = client.post("/trials/form", data=form | {"trialCode": "B", "rowsInReplicate": "many"}, headers={"Origin": "http://localhost"})
  assert refused.status_code == 400 and "a whole number from 2" in refused.text
  workspace.close()
