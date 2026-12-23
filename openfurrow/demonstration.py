# SPDX-License-Identifier: Apache-2.0
"""Trials to look around in: a lettuce variety trial for Fusarium wilt, finished, and the next season's, ready to rate.

Every number is invented. Only the shape is that of real trials: twelve varieties in four replicates, fifty plants scored from 0 to 4 in
each plot, the share of marketable heads, and a soil sample of every plot sent to a laboratory before sowing to count the pathogen in it.
"""

from __future__ import annotations

import datetime
import random
import statistics

from openfurrow.schema import Observation, TrialPackage
from openfurrow.schema.deviation import DeviationFacts
from openfurrow.schema.sample import Sample, Submission
from openfurrow.schema.trialPackage import TrialMetadata
from openfurrow.version import schemaVersion
from openfurrow.workspace import Workspace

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
      {"ratingCode": "INOCULUM", "name": "Fusarium in the soil", "ratingType": "pathogen population", "partRated": "Soil, 0 to 12 inches",
       "targetCode": "FUS", "method": "Colony-forming units on a selective medium, by a laboratory", "dataType": "numeric",
       "unit": "cfu/g", "minValue": 0, "measurementKind": "count"},
    ],
    "assessments": [
      {"assessmentCode": "WILT75", "ratingCode": "WILT", "timing": "75 days after the first irrigation", "date": "2025-12-01",
       "subsamples": {"count": plantsScored, "rule": "mean"}},
      {"assessmentCode": "HEADS75", "ratingCode": "HEADS", "timing": "At harvest", "date": "2025-12-08", "sampleSize": {"value": plantsScored, "unit": "plants"}},
      {"assessmentCode": "SOIL0", "ratingCode": "INOCULUM", "timing": "Before the first irrigation", "date": "2025-09-15"},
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


placeNames = (("demonstration", "Demonstration"), ("lettuce", "Lettuce"), ("wilt", "Fusarium wilt trials"))


def _sampledSoil(workspace: Workspace, code: str, plots: list[int]) -> None:
  """A soil sample of every plot, sent to a laboratory, reported, and its counts written onto the plots."""
  workspace.takeSamples(code, [Sample(
    sampleCode=f"S{number}", plotNumber=number, material="Soil, 0 to 12 inches, five cores bulked", takenOn="2025-09-15",
    takenBy="Demonstration", amount={"value": 500, "unit": "g"}, storage="Chilled at 4 C", assessmentCodes=["SOIL0"],
  ) for number in plots])
  workspace.submitSamples(code, Submission(
    submissionCode="SOIL-2025", laboratory="Demonstration plant pathology laboratory", sentOn="2025-09-16",
    sentBy="Demonstration", sampleCodes=[f"S{number}" for number in plots]))
  workspace.recordLaboratoryReceipt(code, "SOIL-2025", datetime.date(2025, 9, 18))
  workspace.recordLaboratoryReport(code, "SOIL-2025", datetime.date(2025, 9, 29), "DPPL-2025-0917")
  chance = random.Random("invented inoculum")
  workspace.recordLaboratoryResults(code, "SOIL-2025", {
    f"S{number}": {"SOIL0": float(round(chance.uniform(120, 480)))} for number in plots})


def addDemonstration(workspace: Workspace) -> str:
  """Add both trials in a place of their own, one below the other to the hierarchy's last level; the finished one's code."""
  parent, held = None, {place.path for place in workspace.places()}
  levels = workspace.hierarchyLevels()
  for index in range(len(levels)):
    code, name = placeNames[index] if index < len(placeNames) else (f"demonstration{index + 1}", "Demonstration")
    path = code if parent is None else f"{parent}/{code}"
    if path not in held:
      workspace.addPlace(parent, code, name)
    parent = path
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
  _sampledSoil(workspace, code, sorted(plots))
  workspace.keepAnalysis(code, "For the field day")
  workspace.protocolFromTrial(code, "LFW", note)
  workspace.addTrialFromProtocol("LFW", 1, TrialMetadata.model_validate({
    **package.trial.model_dump(exclude={"protocol"}), "trialCode": "LFW-2026", "season": "Fall 2026", "year": 2026}), parent, 2026)
  return code
