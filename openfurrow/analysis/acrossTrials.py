# SPDX-License-Identifier: Apache-2.0
"""One assessment of several trials analysed together: trials at different sites or in different years are its environments."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum

import numpy
from pydantic import BaseModel, ConfigDict

from openfurrow.analysis.anova import AnalysisError, AnovaResult, AnovaSource, TreatmentMean, coefficientOfVariation, requireError, tested
from openfurrow.analysis.crd import collectCRDGroups
from openfurrow.analysis.distributions import chiSquareSurvival
from openfurrow.analysis.linearModel import codedColumns, fitColumns
from openfurrow.analysis.meanSeparation import MeanComparison, commonValue, criticalValue
from openfurrow.analysis.missingPlots import MissingPlotPolicy, SumsOfSquares
from openfurrow.analysis.oneFactor import analyzeTreatments
from openfurrow.analysis.rcbd import collectRCBDCells
from openfurrow.schema.deviation import Deviation
from openfurrow.schema.layout import TrialLayout
from openfurrow.schema.observation import Observation
from openfurrow.schema.trialPackage import DesignType, TrialPackage

combinedDesigns = (DesignType.rcbd, DesignType.crd)


class Environments(str, Enum):
  """What the trials' sites and years stand for: a sample of those the conclusion is meant for, or themselves alone."""

  random = "random"
  fixed = "fixed"


@dataclass(frozen=True)
class TrialInputs:
  """A trial as its own analysis takes it in."""

  package: TrialPackage
  layout: TrialLayout
  observations: list[Observation]
  deviations: Sequence[Deviation] = ()


class EnvironmentSummary(BaseModel):
  """One trial of a combined analysis, by its own analysis."""

  model_config = ConfigDict(extra="forbid")

  trialCode: str
  designType: DesignType
  replications: int
  means: dict[str, float]
  grandMean: float
  errorMeanSquare: float
  errorDegreesOfFreedom: int
  coefficientOfVariation: float | None
  treatmentPValue: float | None
  leastSignificantDifference: float | None


class Homogeneity(BaseModel):
  """Bartlett's test that the trials' error variances are one."""

  model_config = ConfigDict(extra="forbid")

  statistic: float
  degreesOfFreedom: int
  pValue: float


class CombinedResult(BaseModel):
  """The trials one by one, Bartlett's test of pooling their errors, and the analysis of variance over all of them."""

  model_config = ConfigDict(extra="forbid")

  assessmentCode: str
  environments: Environments
  trials: list[EnvironmentSummary]
  leftOut: list[str]
  homogeneity: Homogeneity
  anova: AnovaResult
  pooledErrorMeanSquare: float
  pooledErrorDegreesOfFreedom: int


def bartlett(variances: Sequence[float], degreesOfFreedom: Sequence[int]) -> Homogeneity:
  """Bartlett's chi-square for variances with their degrees of freedom, with his correction."""
  total = sum(degreesOfFreedom)
  pooled = sum(variance * df for variance, df in zip(variances, degreesOfFreedom)) / total
  statistic = total * math.log(pooled) - sum(df * math.log(variance) for variance, df in zip(variances, degreesOfFreedom))
  correction = 1.0 + (sum(1.0 / df for df in degreesOfFreedom) - 1.0 / total) / (3.0 * (len(variances) - 1))
  corrected = max(0.0, statistic / correction)
  return Homogeneity(statistic=corrected, degreesOfFreedom=len(variances) - 1, pValue=chiSquareSurvival(corrected, len(variances) - 1))


def _valuesOf(code: str, trial: TrialInputs, treatmentCodes: list[str], missingPlots: MissingPlotPolicy) -> tuple[numpy.ndarray, ...]:
  """A trial's values on the analysed scale with the treatment and the block of each; a completely randomized trial has one block."""
  held = (code, trial.package, trial.layout, trial.observations, missingPlots, trial.deviations)
  if trial.layout.designType is DesignType.crd:
    groups = collectCRDGroups(*held)
    parts = [(groups.values[groups.treatmentCodes.index(treatment)], index) for index, treatment in enumerate(treatmentCodes)]
    values = numpy.concatenate([part for part, _ in parts])
    treatments = numpy.concatenate([numpy.full(part.size, index) for part, index in parts])
    return values, treatments, numpy.zeros(values.size, dtype=int)
  cells = collectRCBDCells(*held)
  matrix = cells.values[:, [cells.treatmentCodes.index(treatment) for treatment in treatmentCodes]]
  blocks, treatments = numpy.nonzero(~numpy.isnan(matrix))
  return matrix[blocks, treatments], treatments, blocks


def analyzeAcrossTrials(
  assessmentCode: str, trials: Sequence[TrialInputs], environments: Environments = Environments.random,
  missingPlots: MissingPlotPolicy = MissingPlotPolicy.refuse, significanceLevel: float = 0.05,
) -> CombinedResult:
  """The combined ANOVA: environment, blocks within environment, treatment, and treatment by environment on the pooled error."""
  codes = [trial.package.trial.trialCode for trial in trials]
  if len(trials) < 2 or len(set(codes)) != len(codes):
    raise AnalysisError("a combined analysis takes two or more different trials")
  if missingPlots is MissingPlotPolicy.estimate:
    raise AnalysisError("the setting analysis.missingPlots is 'estimate', which completes one trial's table; a combined analysis takes 'leastSquares'")
  for trial in trials:
    if trial.layout.designType not in combinedDesigns:
      raise AnalysisError(f"trial '{trial.package.trial.trialCode}' is a {trial.layout.designType.value} design; trials in complete blocks or completely "
                          "randomized ones are combined")
  ratings = []
  for trial in trials:
    try:
      ratings.append(trial.package.ratingFor(assessmentCode))
    except KeyError as error:
      raise AnalysisError(f"trial '{trial.package.trial.trialCode}': {error.args[0]}") from error
  first = ratings[0]
  for code, rating in zip(codes, ratings):
    if (rating.unit, rating.transform, rating.transformOffset) != (first.unit, first.transform, first.transformOffset):
      raise AnalysisError(f"trial '{code}' rates '{assessmentCode}' in {rating.unit or 'no unit'} on scale {rating.transform.value}, trial '{codes[0]}' in "
                          f"{first.unit or 'no unit'} on scale {first.transform.value}; they are not combined")
  analysed = [trial.package.analysedTreatmentCodes(assessmentCode) for trial in trials]
  common = [code for code in analysed[0] if all(code in own for own in analysed)]
  leftOut = sorted({code for own in analysed for code in own if code not in common})
  if len(common) < 2:
    raise AnalysisError("the trials have fewer than two treatments in common")

  own = [analyzeTreatments(assessmentCode, trial.package, trial.layout, trial.observations, missingPlots, trial.deviations) for trial in trials]
  parts = [_valuesOf(assessmentCode, trial, common, missingPlots) for trial in trials]
  values = numpy.concatenate([part[0] for part in parts])
  treatment = numpy.concatenate([part[1] for part in parts])
  environment = numpy.concatenate([numpy.full(part[0].size, index) for index, part in enumerate(parts)])
  columns = {"environment": codedColumns([(len(trials), environment)])}
  blocked = [index for index, trial in enumerate(trials) if trial.layout.designType is DesignType.rcbd]
  if blocked:
    within = []
    for index in blocked:
      held = numpy.zeros((values.size, trials[index].layout.replications - 1))
      held[environment == index] = codedColumns([(trials[index].layout.replications, parts[index][2])])
      within.append(held)
    columns["blockInEnvironment"] = numpy.hstack(within)
  columns["treatment"] = codedColumns([(len(common), treatment)])
  columns["treatmentByEnvironment"] = codedColumns([(len(common), treatment), (len(trials), environment)])
  try:
    fit = fitColumns(values, columns)
  except AnalysisError as error:
    raise AnalysisError(f"assessment '{assessmentCode}' over these trials is {error}") from error
  errorDf = fit.errorDegreesOfFreedom
  errorMeanSquare = fit.errorSumOfSquares / errorDf
  requireError(assessmentCode, errorMeanSquare)

  def meanSquare(term: str) -> tuple[float, int]:
    return fit.sumsOfSquares[term] / fit.degreesOfFreedom[term], fit.degreesOfFreedom[term]

  pooled = (errorMeanSquare, errorDf)
  against = {
    "environment": meanSquare("blockInEnvironment") if len(blocked) == len(trials) else pooled,
    "treatment": meanSquare("treatmentByEnvironment") if environments is Environments.random else pooled,
    "treatmentByEnvironment": pooled,
  }
  table = []
  for term in columns:
    if term == "blockInEnvironment":
      own_, df = meanSquare(term)
      table.append(AnovaSource(source=term, degreesOfFreedom=df, sumOfSquares=fit.sumsOfSquares[term], meanSquare=own_))
      continue
    error, df = against[term]
    requireError(assessmentCode, error)
    table.append(tested(term, fit.degreesOfFreedom[term], fit.sumsOfSquares[term], error, df))
  table += [AnovaSource(source="error", degreesOfFreedom=errorDf, sumOfSquares=fit.errorSumOfSquares, meanSquare=errorMeanSquare),
            AnovaSource(source="total", degreesOfFreedom=values.size - 1, sumOfSquares=fit.totalSumOfSquares)]

  contrasts = numpy.zeros((len(common), fit.coefficients.size))
  contrasts[:, 0] = 1.0
  contrasts[:, fit.columns["treatment"]] = codedColumns([(len(common), numpy.arange(len(common)))])
  means = fit.level + contrasts @ fit.coefficients
  scaled = numpy.linalg.solve(fit.triangle.T, contrasts.T)
  balanced = len({(trial.layout.designType, trial.layout.replications) for trial in trials}) == 1 and values.size == sum(
    len(common) * trial.layout.replications for trial in trials)
  grandMean = float(means.mean())
  testMeanSquare, testDf = against["treatment"]
  return CombinedResult(
    assessmentCode=assessmentCode, environments=environments, leftOut=leftOut,
    trials=[_summary(code, trial, result, common, significanceLevel) for code, trial, result in zip(codes, trials, own)],
    homogeneity=bartlett([result.errorMeanSquare for result in own], [result.errorDegreesOfFreedom for result in own]),
    pooledErrorMeanSquare=errorMeanSquare, pooledErrorDegreesOfFreedom=errorDf,
    anova=AnovaResult(
      assessmentCode=assessmentCode, designType=DesignType.rcbd, transform=first.transform, transformOffset=first.transformOffset,
      treatmentCount=len(common), blockCount=sum(trial.layout.replications for trial in trials), grandMean=grandMean,
      coefficientOfVariation=coefficientOfVariation(errorMeanSquare, grandMean), errorMeanSquare=testMeanSquare, errorDegreesOfFreedom=testDf,
      sumsOfSquares=SumsOfSquares.balanced if balanced else SumsOfSquares.typeIII, table=table,
      treatmentMeans=[TreatmentMean(treatmentCode=code, mean=float(means[index]), observationCount=int((treatment == index).sum()))
                      for index, code in enumerate(common)],
      meanCovariance=(scaled.T @ scaled).tolist(), missingPlotPolicy=missingPlots, missingCells=[]),
  )


def _summary(code: str, trial: TrialInputs, result: AnovaResult, common: list[str], significanceLevel: float) -> EnvironmentSummary:
  critical = criticalValue(MeanComparison.lsd, significanceLevel, result.treatmentCount, result.errorDegreesOfFreedom)
  covariance = result.meanCovariance
  differences = [critical * math.sqrt(result.errorMeanSquare * (covariance[a][a] + covariance[b][b] - 2.0 * covariance[a][b]))
                 for a in range(len(covariance)) for b in range(a)]
  return EnvironmentSummary(
    trialCode=code, designType=trial.layout.designType, replications=trial.layout.replications,
    means={mean.treatmentCode: mean.mean for mean in result.treatmentMeans if mean.treatmentCode in common}, grandMean=result.grandMean,
    errorMeanSquare=result.errorMeanSquare, errorDegreesOfFreedom=result.errorDegreesOfFreedom, coefficientOfVariation=result.coefficientOfVariation,
    treatmentPValue=next(row.pValue for row in result.table if row.source == "treatment"), leastSignificantDifference=commonValue(differences))
