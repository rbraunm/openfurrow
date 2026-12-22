# SPDX-License-Identifier: Apache-2.0
"""Make a store to show OpenFurrow with: a lettuce variety trial for Fusarium wilt, finished, and the next season's, ready to rate.

Every number in it is invented. Only the shape is that of real trials: twelve varieties in four replicates, fifty plants scored from 0 to 4
in each plot, and the share of marketable heads.
"""

from __future__ import annotations

import random
import statistics
import sys
from pathlib import Path

from openfurrow import Workspace, schemaVersion
from openfurrow.identity import Actor
from openfurrow.schema import Observation, TrialPackage
from openfurrow.schema.deviation import DeviationFacts
from openfurrow.schema.trialPackage import TrialMetadata

note = "A demonstration with invented numbers; no real variety or field is described."
plantsScored = 50
# How ill each variety is on average on the 0 to 4 scale, as invented.
severity = {
  "V01": 0.6, "V02": 0.8, "V03": 1.0, "V04": 1.1, "V05": 1.6, "V06": 1.8, "V07": 1.9, "V08": 2.3, "V09": 2.6, "V10": 2.9, "V11": 3.1, "V12": 3.4,
}
floodedPlot = 307


def varietyTrial() -> TrialPackage:
  return TrialPackage.model_validate({
    "schemaVersion": schemaVersion,
    "trial": {
      "trialCode": "LFW-2025", "title": "Fusarium wilt of lettuce: twelve varieties (demonstration, invented numbers)", "crop": "Lettuce, iceberg",
      "season": "Fall 2025", "year": 2025, "site": "Demonstration field", "investigator": "Demonstration", "organization": "Demonstration",
      "objective": "Compare varieties for Fusarium wilt and marketable heads in infested soil",
    },
    "targets": [{"targetCode": "FUS", "name": "Fusarium wilt of lettuce", "kind": "disease", "scientificName": "Fusarium oxysporum f. sp. lactucae"}],
    "treatments": [{"treatmentCode": code, "name": f"Variety {int(code[1:])}"} for code in severity],
    "design": {"designType": "rcbd", "replications": 4, "randomizationMethod": "sha256FisherYates1", "randomizationSeed": 2025,
               "fieldMap": {"plotsAcross": 12}, "plotDimensions": {"grossLength": {"value": 25, "unit": "ft"}, "grossWidth": {"value": 42, "unit": "in"}}},
    "planting": {"sowingDate": "2025-09-17", "plantDensity": {"value": 32000, "unit": "plants/acre"}, "notes": "The sowing date is the first irrigation."},
    "ratings": [
      {"ratingCode": "WILT", "name": "Disease severity", "ratingType": "disease severity", "partRated": "Whole plant", "targetCode": "FUS", "dataType": "numeric",
       "minValue": 0, "maxValue": 4, "scoreMeanings": [
         "No symptoms", "Outer leaves slightly yellow, a little small", "More leaves yellow, clearly small", "Very small and yellow, no head", "Dead or nearly"]},
      {"ratingCode": "HEADS", "name": "Marketable heads", "ratingType": "yield", "method": "Heads wider than 5 inches without ill leaves, of 50 plants",
       "dataType": "numeric", "unit": "%", "minValue": 0, "maxValue": 100, "measurementKind": "proportion"},
    ],
    "assessments": [
      {"assessmentCode": "WILT75", "ratingCode": "WILT", "timing": "75 days after the first irrigation", "date": "2025-12-01",
       "subsamples": {"count": plantsScored, "rule": "mean"}},
      {"assessmentCode": "HEADS75", "ratingCode": "HEADS", "timing": "At harvest", "date": "2025-12-08", "sampleSize": {"value": plantsScored, "unit": "plants"}},
    ],
  })


def inventedValues(plots: dict[int, tuple[int, str]]) -> list[Observation]:
  """Scores of plants and shares of heads; the same ones on every machine."""
  chance = random.Random("invented numbers")

  def drawn(mean: float, spread: float) -> float:
    return mean + spread * statistics.NormalDist().inv_cdf(chance.random())

  soil = {block: drawn(0, 0.15) for block in range(1, 5)}
  values = []
  for number, (block, code) in sorted(plots.items()):
    middle = severity[code] + soil[block] + drawn(0, 0.15)
    scores = [min(4, max(0, round(drawn(middle, 0.8)))) for _ in range(plantsScored)]
    heads = sum(1 for score in scores if score <= 1 and chance.random() < 0.55)
    if number == floodedPlot:
      continue
    values += [Observation(plotNumber=number, assessmentCode="WILT75", subsample=plant, value=float(score)) for plant, score in enumerate(scores, start=1)]
    values.append(Observation(plotNumber=number, assessmentCode="HEADS75", value=100.0 * heads / plantsScored))
  return values


def makeStore(location: str) -> None:
  workspace = Workspace.create(location, Actor.operator("example"))
  parent = None
  for code, name in (("demonstration", "Demonstration center"), ("lettuce", "Lettuce"), ("wilt", "Fusarium wilt trials")):
    parent = workspace.addPlace(parent, code, name).path
  package = varietyTrial()
  code = package.trial.trialCode
  workspace.addPackage(package, parent)
  workspace.setSetting(f"trial:{code}", "analysis.missingPlots", "leastSquares")
  plots = {plot.plotNumber: (plot.block, plot.treatmentCode) for plot in workspace.layoutFor(code).plots}
  observations = inventedValues(plots)
  for assessment in package.assessments:
    workspace.recordValues(code, assessment.assessmentCode, [one for one in observations if one.assessmentCode == assessment.assessmentCode])
  workspace.recordDeviation(code, DeviationFacts(
    kind="plotLostOrDamaged", noticedOn="2025-11-20", noticedBy="Demonstration", description="A broken pipe flooded the plot; its plants rotted.",
    extent="plots", plotNumbers=[floodedPlot], consequence="valuesExcluded", excludedFrom="2025-11-20"))
  workspace.keepAnalysis(code, "For the field day")
  workspace.protocolFromTrial(code, "LFW", note)
  workspace.addTrialFromProtocol("LFW", 1, TrialMetadata.model_validate({
    **package.trial.model_dump(exclude={"protocol"}), "trialCode": "LFW-2026", "season": "Fall 2026", "year": 2026}), parent, 2026)
  workspace.close()


if __name__ == "__main__":
  if len(sys.argv) != 2 or Path(sys.argv[1]).exists():
    sys.exit("usage: python examples/lettuceFusarium/makeStore.py <a file that does not exist yet>")
  makeStore(sys.argv[1])
  print(f"Made {sys.argv[1]}. {note}\nShow it with: openfurrow serve {sys.argv[1]}")
