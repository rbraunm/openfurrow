# SPDX-License-Identifier: Apache-2.0
"""Partially replicated designs: the layouts made, against what the design must hold, and the analysis against the same model in R."""

import subprocess
import tempfile
from collections import Counter
from pathlib import Path

import pytest
from pydantic import ValidationError

from analysisDocuments import documentOf, partlyReplicated, varieties
from openfurrow.analysis import AnalysisError, analyzeTreatments
from openfurrow.analysis.missingPlots import MissingPlotPolicy
from openfurrow.design import generateLayout
from openfurrow.design.partialReplication import _pairedBlocks
from openfurrow.identity import Actor
from openfurrow.schema import Observation, TrialLayout, TrialPackage
from openfurrow.service import createApp
from openfurrow.validation.withR import findRscript
from openfurrow.version import schemaVersion
from openfurrow.workspace import Workspace
from storeHelpers import standardStudy


PROGRAM = """d <- read.csv("plots.csv", colClasses = c("factor", "factor", "numeric"))
full <- lm(y ~ block + treatment, data = d)
cat("error:", format(deviance(full), digits = 15), ",", df.residual(full), "\n")
without <- lm(y ~ block, data = d)
cat("treatment:", format(deviance(without) - deviance(full), digits = 15), ",", df.residual(without) - df.residual(full), "\n")
"""


def packageOf(treatments=24, blocks=2, replicated=10, seed=4):
  return TrialPackage.model_validate({
    "schemaVersion": schemaVersion,
    "trial": {"trialCode": "PREP-1", "title": "Lines", "crop": "Wheat", "season": "2026", "site": "North", "objective": "Screen"},
    "treatments": [{"treatmentCode": f"L{number:03d}", "name": f"Line {number}"} for number in range(1, treatments + 1)],
    "design": {"designType": "partiallyReplicated", "replications": blocks, "replicatedEntries": replicated,
               "randomizationMethod": "sha256PartialReplication1", "randomizationSeed": seed},
    "ratings": [{"ratingCode": "YIELD", "name": "Grain yield", "dataType": "numeric", "unit": "t/ha"}],
    "assessments": [{"assessmentCode": "YIELD", "ratingCode": "YIELD"}]})


def valuesFor(layout, chance=None):
  """A yield for every plot: the treatment and the block each shift it, and then chance."""
  import numpy
  chance = chance or numpy.random.default_rng(29)
  effect = {code: 4.0 + index * 0.11 for index, code in enumerate(sorted({plot.treatmentCode for plot in layout.plots}))}
  return [Observation(plotNumber=plot.plotNumber, assessmentCode="YIELD",
                      value=round(effect[plot.treatmentCode] + 0.6 * plot.block + float(chance.normal(0, 0.3)), 4))
          for plot in layout.plots]


def testEveryTreatmentStandsOnceOrTwiceAndATwiceInTwoBlocks():
  layout = generateLayout(packageOf())
  counted = Counter(plot.treatmentCode for plot in layout.plots)
  assert len(layout.plots) == 34 and sorted(Counter(counted.values()).items()) == [(1, 14), (2, 10)]
  assert sorted(Counter(plot.block for plot in layout.plots).values()) == [17, 17], "the blocks are of one size"
  for code, count in counted.items():
    blocks = {plot.block for plot in layout.plots if plot.treatmentCode == code}
    assert len(blocks) == count, f"the {count} plots of {code} stand in {count} blocks"


@pytest.mark.parametrize(("blocks", "replicated"), [(2, 10), (2, 11), (3, 12), (4, 6), (4, 8), (6, 9)])
def testEveryBlockHoldsAsManyPlotsOfReplicatedTreatmentsAndAllBlocksAreJoined(blocks, replicated):
  pairs = _pairedBlocks(blocks, replicated)
  assert len(pairs) == replicated and all(first != second for first, second in pairs)
  counted = Counter(block for pair in pairs for block in pair)
  assert set(counted) == set(range(blocks)) and set(counted.values()) == {2 * replicated // blocks}
  joined = {0}
  while True:
    grown = {block for pair in pairs if joined & set(pair) for block in pair} | joined
    if grown == joined:
      break
    joined = grown
  assert joined == set(range(blocks)), "the replicated treatments chain every block to every other"


def testTheSameSeedGivesTheSameLayoutAndAnotherGivesAnother():
  first = [(plot.plotNumber, plot.treatmentCode) for plot in generateLayout(packageOf()).plots]
  again = [(plot.plotNumber, plot.treatmentCode) for plot in generateLayout(packageOf()).plots]
  other = [(plot.plotNumber, plot.treatmentCode) for plot in generateLayout(packageOf(seed=5)).plots]
  assert first == again and first != other


@pytest.mark.parametrize(("given", "message"), [
  ({"replicated": 1}, "greater than or equal to 2"),
  ({"replicated": 2, "blocks": 3}, "at least as many replicated entries as blocks"),
  ({"replicated": 24}, "leaves some treatments on one plot"),
  ({"replicated": 11, "blocks": 3}, "do not divide into 3 blocks of one size"),
  ({"treatments": 25, "replicated": 11, "blocks": 4}, "do not spread evenly over 4 blocks"),
])
def testTheShapesThatAreNoDesignAreRefused(given, message):
  with pytest.raises(ValidationError, match=message):
    packageOf(**given)


def testTheAnalysisIsWhatRFits():
  """R's lm on the blocks and the treatments gives the same error and the same treatment term as ours."""
  rscript = findRscript()
  if rscript is None:
    pytest.skip("R is not on this machine")
  package = packageOf()
  layout = generateLayout(package)
  observations = valuesFor(layout)
  held = analyzeTreatments("YIELD", package, layout, observations)
  rows = {one.source: one for one in held.table}
  byPlot = {one.plotNumber: one.value for one in observations}
  lines = ["block,treatment,y"] + [f"{plot.block},{plot.treatmentCode},{byPlot[plot.plotNumber]}" for plot in layout.plots]
  folder = Path(tempfile.mkdtemp())
  (folder / "plots.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")
  (folder / "fit.R").write_text(PROGRAM, encoding="utf-8")
  done = subprocess.run([rscript, "fit.R"], cwd=folder, capture_output=True, text=True)
  assert done.returncode == 0, done.stderr
  told = {name: [float(one) for one in values.replace(" ", "").split(",")] for name, _, values in
          (line.partition(":") for line in done.stdout.strip().splitlines())}
  assert rows["error"].sumOfSquares == pytest.approx(told["error"][0], rel=1e-10)
  assert rows["error"].degreesOfFreedom == told["error"][1] == 9
  assert rows["treatment"].sumOfSquares == pytest.approx(told["treatment"][0], rel=1e-10)
  assert rows["treatment"].degreesOfFreedom == told["treatment"][1] == 23


def testAMissingPlotIsLeftOutOrRefused():
  document = documentOf(partlyReplicated, treatments=varieties[:24], without=(1,))
  layout = TrialLayout.forPackage(document.package, document.layout, document.checkPlots)
  with pytest.raises(AnalysisError, match="has missing values"):
    analyzeTreatments("YIELD", document.package, layout, document.observations)
  held = analyzeTreatments("YIELD", document.package, layout, document.observations, MissingPlotPolicy.leastSquares)
  counted = Counter(plot.treatmentCode for plot in layout.plots)
  stillThere = sum(1 for code, count in counted.items() if count == 2 or code != document.layout[1].treatmentCode)
  assert held.treatmentCount == stillThere and {one.source for one in held.table} == {"block", "treatment", "error", "total"}


def testTheFormSetsOneUpAndLeavesAThirdOnTwoPlots(newStore):
  location = newStore("prep")
  workspace = Workspace.create(location, Actor.operator("t"))
  place = standardStudy(workspace)
  form = {"trialCode": "PREP", "title": "Lines", "crop": "Oats", "season": "1", "site": "S", "objective": "Screen", "place": place, "create": "yes",
          "designType": "partiallyReplicated", "replications": "2", "treatmentsRows": "24", "assessmentsRows": "1", "assessments-0-code": "Y",
          "assessments-0-name": "Yield", "assessments-0-dataType": "numeric", "layoutSource": "generate", "seed": "5"}
  form |= {f"treatments-{row}-{field}": f"L{row + 1}" for row in range(24) for field in ("code", "name")}
  client = createApp(location).test_client()
  answer = client.post("/trials/form", data=form, headers={"Origin": "http://localhost"})
  assert answer.status_code == 302, answer.text[-3000:]
  design = workspace.loadPackage("PREP").design
  assert (design.replicatedEntries, design.randomizationMethod.value, design.randomizationSeed) == (8, "sha256PartialReplication1", 5)
  assert len(workspace.layoutFor("PREP").plots) == 32
  refused = client.post("/trials/form", data=form | {"trialCode": "B", "replicatedEntries": "a few"}, headers={"Origin": "http://localhost"})
  assert refused.status_code == 400 and "a whole number from 2" in refused.text
  workspace.close()
