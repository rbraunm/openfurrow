# SPDX-License-Identifier: Apache-2.0
"""An analysis kept as it was: its inputs, settings, software and results, and whether it still comes out the same."""

from __future__ import annotations

import hashlib
import json
import math
import platform
from collections.abc import Callable
from itertools import combinations
from typing import Any

import numpy
from pydantic import AwareDatetime, BaseModel, ConfigDict

from openfurrow.analysis import (
  AnalysisError,
  analyzeEfficacy,
  analyzeFactorial,
  analyzeSplitPlot,
  analyzeTreatments,
  analyzeHalves,
  BlockEffects,
  CorrelationTables,
  CountModel,
  DoseResponse,
  RankTests,
  analyzeDoseResponse,
  analyzeGeneralized,
  analyzeCorrelations,
  analyzeOverTime,
  analyzeRandomBlocks,
  analyzeRanks,
  areaCode,
  areaUnderCurve,
  assessAssumptions,
  checkPairs,
  compareWithChecks,
  compareWithControl,
  estimateContrasts,
  factorialInteractionComparisons,
  separateFactorialMeans,
  separateFactorMeans,
  separateMeans,
  seriesOf,
  splitPlotInteractionComparisons,
)
from openfurrow.analysis.homogeneity import EqualVarianceTest
from openfurrow.analysis.meanSeparation import MeanComparison
from openfurrow.analysis.missingPlots import MissingPlotPolicy
from openfurrow.analysis.splitPlot import SplitPlotResult
from openfurrow.schema.assessment import AssessmentDataType
from openfurrow.schema.document import TrialDocument
from openfurrow.schema.layout import TrialLayout
from openfurrow.schema.treatment import TreatmentRole
from openfurrow.schema.trialPackage import CheckArrangement, TrialPackage

relativeTolerance = 1.0e-9


class AnalysisRun(BaseModel):
  """What is listed of a kept run."""

  model_config = ConfigDict(extra="forbid")

  trialCode: str
  number: int
  keptAt: AwareDatetime
  actorKind: str
  actorName: str | None
  note: str
  published: bool
  contentHash: str
  runHash: str
  softwareVersion: str
  environment: dict[str, str]
  settings: list[dict[str, Any]]


class RunCheck(BaseModel):
  """A kept run computed again by this software, and where its figures differ."""

  model_config = ConfigDict(extra="forbid")

  number: int
  matches: bool
  differences: list[str]
  keptWith: str
  computedWith: str


class RunError(ValueError):
  """A run cannot be kept, or there is none of that number."""


def environment() -> dict[str, str]:
  return {"numpy": numpy.__version__, "python": platform.python_version()}


def _plain(found: Any) -> Any:
  if isinstance(found, BaseModel):
    return found.model_dump(mode="json")
  return [_plain(one) for one in found] if isinstance(found, list) else found


def _attempt(compute: Callable[[], Any]) -> Any:
  try:
    return _plain(compute())
  except AnalysisError as error:
    return {"notAnalysed": str(error)}


def _splitPlotMeans(result: SplitPlotResult, package: TrialPackage) -> dict[tuple[str, str], float]:
  levelsOf = {treatment.treatmentCode: treatment.factorLevels for treatment in package.treatments}
  return {(levelsOf[mean.treatmentCode][result.mainPlotFactor], levelsOf[mean.treatmentCode][result.subPlotFactor]): mean.mean
          for mean in result.treatmentMeans}


def computeResults(document: TrialDocument, settings: dict[str, Any]) -> dict[str, Any]:
  """Every number a report of the document under these settings is made of, by assessment."""
  package, deviations = document.package, document.deviations
  layout = TrialLayout.forPackage(package, document.layout, document.checkPlots)
  alpha = float(settings["analysis.significanceLevel"])
  comparison = MeanComparison(settings["analysis.meanComparison"])
  missing = MissingPlotPolicy(settings["analysis.missingPlots"])
  # A run kept before one of these settings came does not have it.
  randomBlocks = BlockEffects(settings.get("analysis.blocks", BlockEffects.fixed)).analysed(package.design.designType)
  ranked = RankTests(settings.get("analysis.rankTests", RankTests.ordinal))
  varianceTest = EqualVarianceTest(settings.get("analysis.equalVariance", EqualVarianceTest.levene))
  countModel = CountModel(settings.get("analysis.countModels", CountModel.none))
  curve = DoseResponse(settings.get("analysis.doseResponse", DoseResponse.none))
  held = (package, layout, document.observations)
  arrangement = package.design.checkArrangement
  factors = [factor.factorCode for factor in package.factors]

  def means(result) -> Any:
    if comparison is MeanComparison.dunnett:
      return compareWithControl(result, package, alpha, TreatmentRole(settings.get("analysis.dunnettCheck", TreatmentRole.untreatedControl)))
    return separateMeans(result, alpha, comparison)

  def splitPlot(code: str) -> dict[str, Any]:
    result = analyzeSplitPlot(code, *held, deviations, missing)
    return {"analysis": _plain(result)} | {
      f"means of {factor}": _attempt(lambda: separateFactorMeans(result, factor, alpha, comparison)) for factor in factors
    } | {"interaction": _attempt(lambda: splitPlotInteractionComparisons(result, _splitPlotMeans(result, package), alpha, comparison))}

  def factorial(code: str) -> dict[str, Any]:
    result = analyzeFactorial(code, *held, missing, deviations)
    return {"analysis": _plain(result)} | {
      f"means of {factor}": _attempt(lambda: separateFactorialMeans(result, factor, alpha, comparison)) for factor in factors
    } | {f"{first} by {second}": _attempt(lambda: factorialInteractionComparisons(result, first, second, alpha, comparison))
         for first, second in combinations(factors, 2)}

  results = {}
  for assessment in package.assessments:
    code = assessment.assessmentCode
    byRanks = {"ranks": _attempt(lambda: analyzeRanks(code, *held, missing, deviations, alpha))} if ranked.analysed(package.ratingFor(code).dataType) else {}
    if package.ratingFor(code).dataType is not AssessmentDataType.numeric:
      if byRanks:
        results[code] = byRanks
      continue
    if package.design.designType.hasStrata:
      own = {"split plot": _attempt(lambda: splitPlot(code))}
    else:
      own = {"analysis": _attempt(lambda: analyzeTreatments(code, *held, missing, deviations)),
             "means": _attempt(lambda: means(analyzeTreatments(code, *held, missing, deviations)))}
      if factors:
        own["factorial"] = _attempt(lambda: factorial(code))
    if arrangement is not CheckArrangement.none:
      own["checks"] = _attempt(lambda: checkPairs(code, *held, missing, deviations))
      if arrangement is CheckArrangement.adjacent:
        own["halves"] = _attempt(lambda: analyzeHalves(code, *held, deviations))
      if arrangement is CheckArrangement.paired:
        own["against the checks"] = _attempt(lambda: compareWithChecks(code, *held, missing, deviations))
    if assessment.efficacy is not None:
      own["percent control"] = _attempt(lambda: analyzeEfficacy(code, *held, missing, deviations))
      own["means of percent control"] = _attempt(lambda: means(analyzeEfficacy(code, *held, missing, deviations)))
    if package.contrasts:
      own["contrasts"] = _attempt(lambda: estimateContrasts(
        analyzeSplitPlot(code, *held, deviations, missing) if package.design.designType.hasStrata else analyzeTreatments(code, *held, missing, deviations),
        package, alpha))
    if randomBlocks:
      own["random blocks"] = _attempt(lambda: analyzeRandomBlocks(code, *held, missing, deviations, alpha, comparison))
    if countModel.analysed(assessment, package.ratingFor(code)):
      own["count model"] = _attempt(lambda: analyzeGeneralized(code, *held, countModel, missing, deviations))
    if curve is not DoseResponse.none:
      own["dose response"] = _attempt(lambda: analyzeDoseResponse(code, *held, curve, missing, deviations, alpha))
    own |= byRanks
    own["assumptions"] = _attempt(lambda: assessAssumptions(code, *held, alpha, missing, deviations, varianceTest))
    results[code] = own

  def area(ratingCode: str) -> Any:
    derived, areas = areaUnderCurve(ratingCode, package, layout, document.observations, deviations)
    if package.design.designType.hasStrata:
      return analyzeSplitPlot(areaCode(ratingCode), derived, layout, areas, (), missing)
    return analyzeTreatments(areaCode(ratingCode), derived, layout, areas, missing)

  for ratingCode in seriesOf(package, document.observations):
    results[f"{ratingCode} over time"] = {
      "analysis": _attempt(lambda: analyzeOverTime(ratingCode, *held, missing, deviations)), "area under the curve": _attempt(lambda: area(ratingCode))}
  if CorrelationTables(settings.get("analysis.correlations", CorrelationTables.none)) is CorrelationTables.numericRatings:
    results["correlations"] = _plain(analyzeCorrelations(*held, deviations))
  return results


def written(value: Any) -> str:
  """JSON with its keys in order, every number in full."""
  return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def hashOf(contentHash: str, settings: list[dict[str, Any]], softwareVersion: str, resultsJSON: str) -> str:
  """What identifies a run: its input, the settings' values, the software and the results."""
  values = {setting["key"]: setting["value"] for setting in settings}
  return hashlib.sha256(written([contentHash, values, softwareVersion, json.loads(resultsJSON)]).encode("utf-8")).hexdigest()


def differencesBetween(kept: Any, now: Any, path: str = "") -> list[str]:
  """Where two results differ by more than rounding, as `path: kept -> now`."""
  if isinstance(kept, dict) and isinstance(now, dict):
    found = []
    for key in sorted(set(kept) | set(now)):
      place = f"{path}/{key}" if path else str(key)
      if key not in kept or key not in now:
        found.append(f"{place}: {'only computed now' if key not in kept else 'no longer computed'}")
      else:
        found += differencesBetween(kept[key], now[key], place)
    return found
  if isinstance(kept, list) and isinstance(now, list) and len(kept) == len(now):
    return [difference for index, (one, other) in enumerate(zip(kept, now)) for difference in differencesBetween(one, other, f"{path}[{index}]")]
  numbers = all(isinstance(one, (int, float)) and not isinstance(one, bool) for one in (kept, now))
  if kept == now or (numbers and math.isclose(kept, now, rel_tol=relativeTolerance, abs_tol=1.0e-12)):
    return []
  return [f"{path}: {kept!r} -> {now!r}"]
