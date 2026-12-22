# SPDX-License-Identifier: Apache-2.0
"""Planned contrasts among treatment means, each with its standard error, its interval and its test."""

from __future__ import annotations

import math

import numpy
from pydantic import BaseModel, ConfigDict

from openfurrow.analysis.anova import AnalysisError, AnovaResult
from openfurrow.analysis.distributions import fDistributionSurvival, tCriticalValue
from openfurrow.analysis.splitPlot import SplitPlotResult
from openfurrow.schema.assessment import Transform
from openfurrow.schema.contrast import Contrast
from openfurrow.schema.trialPackage import DesignType, TrialPackage


class ContrastEstimate(BaseModel):
  """The average of one side less the average of the other, on the scale the values are analysed on; `notComputed` says why there is none."""

  model_config = ConfigDict(extra="forbid")

  contrastCode: str
  estimate: float | None = None
  standardError: float | None = None
  degreesOfFreedom: float | None = None
  tStatistic: float | None = None
  pValue: float | None = None
  lower: float | None = None
  upper: float | None = None
  notComputed: str | None = None


class ContrastResult(BaseModel):
  """A trial's planned contrasts for one assessment, each at its own `alpha`."""

  model_config = ConfigDict(extra="forbid")

  assessmentCode: str
  alpha: float
  transform: Transform
  transformOffset: float
  contrasts: list[ContrastEstimate]


def contrastWeights(contrast: Contrast, treatmentCodes: list[str]) -> numpy.ndarray:
  """The coefficients in the order of the treatments, scaled so that each side adds up to 1."""
  absent = [term.treatmentCode for term in contrast.terms if term.treatmentCode not in treatmentCodes]
  if absent:
    raise AnalysisError(f"treatment {', '.join(absent)} is left out of this assessment's analysis")
  weights = numpy.zeros(len(treatmentCodes))
  for term in contrast.terms:
    weights[treatmentCodes.index(term.treatmentCode)] = term.coefficient
  return weights / weights[weights > 0].sum()


def _combined(parts: list[tuple[float, int]]) -> tuple[float, float]:
  """A variance summed over errors, and its degrees of freedom by Satterthwaite's approximation."""
  held = [(variance, freedom) for variance, freedom in parts if variance > 0.0]
  total = sum(variance for variance, _ in held)
  return total, total ** 2 / sum(variance ** 2 / freedom for variance, freedom in held)


def _onStrata(result: SplitPlotResult, package: TrialPackage, weights: numpy.ndarray) -> tuple[float, float]:
  """The variance of a contrast of a split or strip plot's combinations: what it compares between whole plots has their error, the rest the smaller one."""
  factors = {factor.factorCode: [level.levelCode for level in factor.levels] for factor in package.factors}
  mainLevels, subLevels = factors[result.mainPlotFactor], factors[result.subPlotFactor]
  levelsOf = {treatment.treatmentCode: treatment.factorLevels for treatment in package.treatments}
  table = numpy.zeros((len(mainLevels), len(subLevels)))
  for mean, weight in zip(result.treatmentMeans, weights):
    levels = levelsOf[mean.treatmentCode]
    table[mainLevels.index(levels[result.mainPlotFactor]), subLevels.index(levels[result.subPlotFactor])] = weight
  overMain, overSub = table.sum(axis=1), table.sum(axis=0)
  strips = result.designType is DesignType.stripPlot
  ofMain = float((overMain ** 2).sum()) / len(subLevels)
  ofSub = float((overSub ** 2).sum()) / len(mainLevels) if strips else 0.0
  tiny = 1.0e-12 * float((table ** 2).sum())
  ofRest = float((table ** 2).sum()) - ofMain - ofSub
  ofMain, ofSub, ofRest = (0.0 if part < tiny else part for part in (ofMain, ofSub, ofRest))
  errors = (result.mainPlotErrorMeanSquare, result.mainPlotErrorDegreesOfFreedom), (result.subPlotErrorMeanSquare, result.subPlotErrorDegreesOfFreedom), (
    result.interactionErrorMeanSquare, result.interactionErrorDegreesOfFreedom)
  if not result.missingCells:
    return _combined([(part * meanSquare / result.blockCount, freedom) for part, (meanSquare, freedom) in zip((ofMain, ofSub, ofRest), errors)])
  if sum(part > 0.0 for part in (ofMain, ofSub, ofRest)) > 1:
    raise AnalysisError("it compares over more than one error, which is not worked out while plots are missing")
  if ofMain:
    covariance, own, (meanSquare, freedom) = result.mainPlotCovariance, overMain, errors[0]
  elif ofSub:
    covariance, own, (meanSquare, freedom) = result.subPlotCovariance, overSub, errors[1]
  else:
    # The covariance runs over the combinations with the subplot factor fastest.
    covariance, own, (meanSquare, freedom) = result.combinationCovariance, table.ravel(), errors[2]
  return float(own @ numpy.array(covariance) @ own) * meanSquare, float(freedom)


def estimateContrasts(result: AnovaResult | SplitPlotResult, package: TrialPackage, significanceLevel: float = 0.05) -> ContrastResult:
  """The trial's planned contrasts on the means of one analysis, each tested on its own; nothing is adjusted for their number."""
  if not 0.0 < significanceLevel < 1.0:
    raise ValueError(f"significanceLevel must be in (0, 1), got {significanceLevel}")
  means = numpy.array([mean.mean for mean in result.treatmentMeans])
  codes = [mean.treatmentCode for mean in result.treatmentMeans]

  def estimated(contrast: Contrast) -> ContrastEstimate:
    try:
      weights = contrastWeights(contrast, codes)
      if isinstance(result, SplitPlotResult):
        variance, freedom = _onStrata(result, package, weights)
      else:
        variance, freedom = float(weights @ numpy.array(result.meanCovariance) @ weights) * result.errorMeanSquare, float(result.errorDegreesOfFreedom)
    except AnalysisError as error:
      return ContrastEstimate(contrastCode=contrast.contrastCode, notComputed=str(error))
    estimate, standardError = float(weights @ means), math.sqrt(variance)
    statistic, reach = estimate / standardError, tCriticalValue(significanceLevel / 2.0, freedom) * standardError
    return ContrastEstimate(
      contrastCode=contrast.contrastCode, estimate=estimate, standardError=standardError, degreesOfFreedom=freedom, tStatistic=statistic,
      pValue=fDistributionSurvival(statistic * statistic, 1, freedom), lower=estimate - reach, upper=estimate + reach)

  return ContrastResult(assessmentCode=result.assessmentCode, alpha=significanceLevel, transform=result.transform, transformOffset=result.transformOffset,
                        contrasts=[estimated(contrast) for contrast in package.contrasts])
