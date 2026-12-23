# SPDX-License-Identifier: Apache-2.0
"""Dunnett's test: every treatment against the check, which is the untreated control unless a setting names another."""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Sequence

from pydantic import BaseModel, ConfigDict

from openfurrow.analysis.anova import AnalysisError, AnovaResult, differenceStandardError, meanStandardError
from openfurrow.analysis.distributions import normalCdf
from openfurrow.analysis.meanSeparation import commonValue
from openfurrow.analysis.multivariateT import cubeQuantile
from openfurrow.analysis.studentizedRange import overErrorDegreesOfFreedom, quantileOf
from openfurrow.schema.treatment import TreatmentRole
from openfurrow.schema.trialPackage import TrialPackage

sharedLimit = 8.5
largestStep = 0.5
stepPerFeature = 0.6
productTolerance = 1.0e-9


def equalLoadings(comparisons: int) -> list[float]:
  """The loadings of `comparisons` treatments against one check when all are equally replicated."""
  return [math.sqrt(0.5)] * comparisons


def sharedGrid(loadings: Sequence[float]) -> list[tuple[float, float]]:
  """Values of the shared factor V and their weights: the trapezoid rule on the standard normal density."""
  steepest = max(abs(loading) / math.sqrt(1.0 - loading * loading) for loading in loadings)
  step = largestStep
  if steepest > 0.0:
    step = min(largestStep, stepPerFeature / (steepest * math.sqrt(len(loadings))))
  intervals = math.ceil(2.0 * sharedLimit / step)
  step = 2.0 * sharedLimit / intervals
  grid = []
  for index in range(intervals + 1):
    value = -sharedLimit + index * step
    weight = step * math.exp(-0.5 * value * value) / math.sqrt(2.0 * math.pi)
    grid.append((value, 0.5 * weight if index in (0, intervals) else weight))
  return grid


def _knownSigmaProbability(d: float, loadings: Counter, grid: list[tuple[float, float]]) -> float:
  total = 0.0
  for shared, weight in grid:
    inside = 1.0
    for loading, count in loadings.items():
      spread = math.sqrt(1.0 - loading * loading)
      inside *= (normalCdf((d - loading * shared) / spread) - normalCdf((-d - loading * shared) / spread)) ** count
    total += weight * inside
  return min(total, 1.0)


def dunnettCdf(d: float, loadings: Sequence[float], degreesOfFreedom: float) -> float:
  """P(max |T_i| < d) for comparisons with one check whose correlations are the products of `loadings`."""
  if len(loadings) < 1 or degreesOfFreedom < 2:
    raise ValueError(f"Dunnett's test needs at least 1 comparison and 2 df, got {len(loadings)} and {degreesOfFreedom}")
  if any(not -1.0 < loading < 1.0 for loading in loadings):
    raise ValueError(f"Dunnett's loadings must be inside (-1, 1), got {list(loadings)}")
  if d <= 0.0:
    return 0.0
  counted = Counter(loadings)
  grid = sharedGrid(loadings)
  return overErrorDegreesOfFreedom(lambda value: _knownSigmaProbability(value, counted, grid), d, degreesOfFreedom)


def dunnettQuantile(probability: float, loadings: Sequence[float], degreesOfFreedom: float) -> float:
  """The two-sided critical value d with P(max |T_i| < d) = probability."""
  return quantileOf(lambda d: dunnettCdf(d, loadings, degreesOfFreedom), probability)


def productLoadings(correlation: list[list[float]]) -> list[float] | None:
  """One loading per comparison whose products are the correlations, or None when they have no such form."""
  count = len(correlation)
  if count == 1:
    return [0.0]
  if count == 2:
    size = math.sqrt(abs(correlation[0][1]))
    return [size, math.copysign(size, correlation[0][1])]
  loadings = []
  for index in range(count):
    one, two = (index + 1) % count, (index + 2) % count
    if correlation[one][two] == 0.0:
      return None
    squared = correlation[index][one] * correlation[index][two] / correlation[one][two]
    if squared < 0.0:
      return None
    loadings.append(math.sqrt(squared) if index == 0 else math.copysign(math.sqrt(squared), correlation[0][index]))
  if any(abs(loading) >= 1.0 for loading in loadings):
    return None
  for first in range(count):
    for second in range(first + 1, count):
      if abs(correlation[first][second] - loadings[first] * loadings[second]) > productTolerance:
        return None
  return loadings


class CheckComparison(BaseModel):
  """One treatment's mean against the check's."""

  model_config = ConfigDict(extra="forbid")

  treatmentCode: str
  mean: float
  meanStandardError: float
  difference: float
  differenceStandardError: float
  criticalDifference: float
  significant: bool


class DunnettResult(BaseModel):
  """Every treatment against the check, by Dunnett's two-sided test."""

  model_config = ConfigDict(extra="forbid")

  checkCode: str
  checkRole: TreatmentRole
  checkMean: float
  checkStandardError: float
  significanceLevel: float
  criticalValue: float
  criticalDifference: float | None
  standardError: float | None
  comparisons: list[CheckComparison]


def theCheck(package: TrialPackage, role: TreatmentRole = TreatmentRole.untreatedControl) -> str:
  """The one treatment carrying `role`; Dunnett's test compares every other treatment against it."""
  if role is TreatmentRole.test:
    raise AnalysisError("Dunnett's test compares test treatments with a check; a test treatment is not a check")
  checks = [t.treatmentCode for t in package.treatments if t.role is role]
  if len(checks) != 1:
    raise AnalysisError(
      f"Dunnett's test compares against the one treatment whose role is {role.value}; "
      f"trial '{package.trial.trialCode}' has {len(checks)}: {checks}"
    )
  return checks[0]


def compareWithControl(
  anovaResult: AnovaResult, package: TrialPackage, significanceLevel: float = 0.05,
  checkRole: TreatmentRole = TreatmentRole.untreatedControl,
) -> DunnettResult:
  """Dunnett's two-sided test of every treatment mean against the check's, the check being the treatment in `checkRole`."""
  if not 0.0 < significanceLevel < 1.0:
    raise AnalysisError(f"significance level must be in (0, 1), got {significanceLevel}")
  checkCode = theCheck(package, checkRole)
  means = anovaResult.treatmentMeans
  codes = [mean.treatmentCode for mean in means]
  if checkCode not in codes:
    raise AnalysisError(
      f"the check '{checkCode}' is left out of this assessment's analysis, so Dunnett's test has "
      f"nothing to compare with"
    )
  check = codes.index(checkCode)
  others = [index for index in range(len(means)) if index != check]
  covariance = anovaResult.meanCovariance

  def shared(first: int, second: int) -> float:
    return covariance[first][second] - covariance[first][check] - covariance[second][check] + covariance[check][check]

  correlation = [
    [shared(first, second) / math.sqrt(shared(first, first) * shared(second, second)) for second in others]
    for first in others
  ]
  loadings = productLoadings(correlation)
  if loadings is not None:
    critical = dunnettQuantile(1.0 - significanceLevel, loadings, anovaResult.errorDegreesOfFreedom)
  else:
    # Each mean's own error is that of its plots; the rest of a difference's variance is shared through the check and the blocks.
    own = [1.0 / means[index].observationCount / shared(index, index) for index in others]
    critical = cubeQuantile(1.0 - significanceLevel, correlation, own, anovaResult.errorDegreesOfFreedom)
  comparisons = []
  for index in others:
    difference = means[index].mean - means[check].mean
    standardError = differenceStandardError(anovaResult, index, check)
    comparisons.append(CheckComparison(
      treatmentCode=codes[index], mean=means[index].mean, meanStandardError=meanStandardError(anovaResult, index),
      difference=difference, differenceStandardError=standardError, criticalDifference=critical * standardError,
      significant=abs(difference) > critical * standardError,
    ))
  checkStandardError = meanStandardError(anovaResult, check)
  return DunnettResult(
    checkCode=checkCode,
    checkRole=checkRole,
    checkMean=means[check].mean,
    checkStandardError=checkStandardError,
    significanceLevel=significanceLevel,
    criticalValue=critical,
    criticalDifference=commonValue([comparison.criticalDifference for comparison in comparisons]),
    standardError=commonValue([checkStandardError] + [comparison.meanStandardError for comparison in comparisons]),
    comparisons=comparisons,
  )
