# SPDX-License-Identifier: Apache-2.0
"""Factorial treatments in randomized complete blocks or a completely randomized design."""

from __future__ import annotations

import math
from collections.abc import Sequence
from itertools import combinations

import numpy
from pydantic import BaseModel, ConfigDict

from openfurrow.analysis.anova import (
  AnalysisError,
  AnovaSource,
  TreatmentMean,
  coefficientOfVariation,
  requireError,
  tested,
)
from openfurrow.analysis.crd import collectCRDGroups
from openfurrow.analysis.linearModel import ModelFactor, fitModel
from openfurrow.analysis.meanSeparation import MeanComparison
from openfurrow.analysis.missingPlots import MissingCell, MissingHandling, MissingPlotPolicy, SumsOfSquares
from openfurrow.analysis.rcbd import collectRCBDCells
from openfurrow.analysis.splitPlot import (
  CriticalDifference,
  FactorSeparation,
  InteractionComparisons,
  LevelMean,
  factorMethod,
  separateLevels,
)
from openfurrow.analysis.meanSeparation import commonValue, criticalValue, lettersFor, methodKeyFor
from openfurrow.schema.assessment import Transform
from openfurrow.schema.deviation import Deviation
from openfurrow.schema.layout import TrialLayout
from openfurrow.schema.observation import Observation
from openfurrow.schema.trialPackage import DesignType, TrialPackage

blockFactor = "block"


class EffectSource(AnovaSource):
  """A row of a factorial table; an effect names its factors, one for a main effect."""

  factors: list[str] = []


class EffectMean(BaseModel):
  """The mean of one combination of levels, over the other factors and the blocks."""

  model_config = ConfigDict(extra="forbid")

  levelCodes: list[str]
  mean: float
  observationCount: int


class EffectMeans(BaseModel):
  """The means of a factor's levels, or of the combinations of two factors."""

  model_config = ConfigDict(extra="forbid")

  factors: list[str]
  means: list[EffectMean]
  covariance: list[list[float]]


class FactorialResult(BaseModel):
  """The factorial ANOVA of one numeric assessment: every main effect and interaction on the one error."""

  model_config = ConfigDict(extra="forbid")

  assessmentCode: str
  designType: DesignType
  transform: Transform
  transformOffset: float
  factors: list[str]
  blockCount: int
  grandMean: float
  errorMeanSquare: float
  errorDegreesOfFreedom: int
  coefficientOfVariation: float | None
  sumsOfSquares: SumsOfSquares
  table: list[EffectSource]
  effects: list[EffectMeans]
  treatmentMeans: list[TreatmentMean]
  missingPlotPolicy: MissingPlotPolicy
  missingCells: list[MissingCell]

  def rowOf(self, *factors: str) -> EffectSource:
    """The table's row of an effect, its factors in any order."""
    return next(row for row in self.table if row.factors and set(row.factors) == set(factors))

  def meansOf(self, *factors: str) -> EffectMeans:
    """The means of a factor or of two factors' combinations, the factors in the trial's order."""
    return next(effect for effect in self.effects if set(effect.factors) == set(factors))


def _factorialValues(
  assessmentCode: str, package: TrialPackage, layout: TrialLayout, observations: list[Observation],
  missingPlots: MissingPlotPolicy, deviations: Sequence[Deviation],
) -> tuple[numpy.ndarray, numpy.ndarray, numpy.ndarray | None, list[MissingCell]]:
  """The values present with the treatment and block each stands on, and the plots without one."""
  if layout.designType is DesignType.crd:
    groups = collectCRDGroups(assessmentCode, package, layout, observations, missingPlots, deviations)
    values = numpy.concatenate(groups.values)
    treatmentIndex = numpy.concatenate([numpy.full(own.size, index) for index, own in enumerate(groups.values)])
    blockIndex, missing, excludedBy = None, groups.missing, groups.excludedBy
  else:
    cells = collectRCBDCells(assessmentCode, package, layout, observations, missingPlots, deviations)
    blockIndex, treatmentIndex = numpy.nonzero(~numpy.isnan(cells.values))
    values = cells.values[blockIndex, treatmentIndex]
    missing, excludedBy = cells.missing, cells.excludedBy
  if missing and missingPlots is MissingPlotPolicy.estimate:
    raise AnalysisError(
      f"assessment '{assessmentCode}' has missing plots, and the setting analysis.missingPlots is 'estimate': Yates' "
      "estimates complete the table of treatments, not the lines of its factors; 'leastSquares' analyses those"
    )
  return values, treatmentIndex, blockIndex, [
    MissingCell(plotNumber=plotNumber, treatmentCode=code, block=block or 1, handling=MissingHandling.leftOut,
                excludedBy=excludedBy.get(plotNumber, []))
    for plotNumber, code, block in missing
  ]


def analyzeFactorial(
  assessmentCode: str,
  package: TrialPackage,
  layout: TrialLayout,
  observations: list[Observation],
  missingPlots: MissingPlotPolicy = MissingPlotPolicy.refuse,
  deviations: Sequence[Deviation] = (),
) -> FactorialResult:
  """Run the factorial ANOVA of a trial whose treatments are every combination of its factors."""
  if not package.factors:
    raise AnalysisError(f"trial '{package.trial.trialCode}' has no factors")
  if layout.designType not in (DesignType.rcbd, DesignType.crd):
    raise AnalysisError(f"analyzeFactorial takes complete blocks or a completely randomized design, not {layout.designType.value}")
  values, treatmentIndex, blockIndex, missingCells = _factorialValues(
    assessmentCode, package, layout, observations, missingPlots, deviations)
  codes = [factor.factorCode for factor in package.factors]
  levels = {factor.factorCode: [level.levelCode for level in factor.levels] for factor in package.factors}
  levelsOfTreatment = numpy.array([
    [levels[code].index(treatment.factorLevels[code]) for code in codes] for treatment in package.treatments])
  factors = [
    ModelFactor(code, len(levels[code]), levelsOfTreatment[treatmentIndex, position]) for position, code in enumerate(codes)]
  terms = [term for size in range(1, len(codes) + 1) for term in combinations(codes, size)]
  blockCount = layout.replications
  if blockIndex is not None:
    factors.insert(0, ModelFactor(blockFactor, blockCount, blockIndex))
    terms.insert(0, (blockFactor,))
  try:
    fit = fitModel(values, factors, terms)
  except AnalysisError as error:
    raise AnalysisError(f"assessment '{assessmentCode}' is {error}") from error

  errorDf = fit.errorDegreesOfFreedom
  errorMeanSquare = fit.errorSumOfSquares / errorDf
  requireError(assessmentCode, errorMeanSquare)
  table = []
  for term in fit.terms:
    row = tested("block" if term == (blockFactor,) else "effect", fit.degreesOfFreedom[term], fit.sumsOfSquares[term],
                 errorMeanSquare, errorDf)
    table.append(EffectSource(**row.model_dump(), factors=[] if term == (blockFactor,) else list(term)))
  table += [
    EffectSource(source="error", degreesOfFreedom=errorDf, sumOfSquares=fit.errorSumOfSquares, meanSquare=errorMeanSquare),
    EffectSource(source="total", degreesOfFreedom=values.size - 1, sumOfSquares=fit.totalSumOfSquares),
  ]

  def effectMeans(over: tuple[str, ...]) -> EffectMeans:
    held, means, covariance = fit.meansOf(over)
    positions = [codes.index(code) for code in over]
    behind = [(levelsOfTreatment[treatmentIndex][:, positions] == numpy.array(one)).all(axis=1) for one in held]
    counts = [int(rows.sum()) for rows in behind]
    if not missingCells:
      means = [values[rows].mean() for rows in behind]
    return EffectMeans(
      factors=list(over), covariance=covariance.tolist(),
      means=[EffectMean(levelCodes=[levels[code][level] for code, level in zip(over, one)], mean=float(mean), observationCount=count)
             for one, mean, count in zip(held, means, counts)],
    )

  held, allMeans, _ = fit.meansOf(tuple(codes))
  if not missingCells:
    allMeans = [values[(levelsOfTreatment[treatmentIndex] == numpy.array(one)).all(axis=1)].mean() for one in held]
  meanAt = dict(zip(held, allMeans))
  rating = package.ratingFor(assessmentCode)
  grandMean = float(numpy.mean(allMeans))
  return FactorialResult(
    assessmentCode=assessmentCode,
    designType=layout.designType,
    transform=rating.transform,
    transformOffset=rating.transformOffset,
    factors=codes,
    blockCount=blockCount,
    grandMean=grandMean,
    errorMeanSquare=errorMeanSquare,
    errorDegreesOfFreedom=errorDf,
    coefficientOfVariation=coefficientOfVariation(errorMeanSquare, grandMean),
    sumsOfSquares=SumsOfSquares.typeIII if missingCells else SumsOfSquares.balanced,
    table=table,
    effects=[effectMeans(over) for size in (1, 2) for over in combinations(codes, size)],
    treatmentMeans=[
      TreatmentMean(treatmentCode=treatment.treatmentCode, mean=float(meanAt[tuple(levelsOfTreatment[index].tolist())]),
                    observationCount=int((treatmentIndex == index).sum()))
      for index, treatment in enumerate(package.treatments)
    ],
    missingPlotPolicy=missingPlots,
    missingCells=missingCells,
  )


def separateFactorialMeans(
  result: FactorialResult, factor: str, significanceLevel: float = 0.05,
  meanComparison: MeanComparison = MeanComparison.protectedLSD,
) -> FactorSeparation:
  """Separate the level means of one factor, over the levels of the others, by the chosen test."""
  if factor not in result.factors:
    raise AnalysisError(f"'{factor}' is not a factor of this trial ({', '.join(result.factors)})")
  effect = result.meansOf(factor)
  means = [LevelMean(levelCode=mean.levelCodes[0], mean=mean.mean, observationCount=mean.observationCount) for mean in effect.means]
  return separateLevels(
    factor, means, effect.covariance, result.errorMeanSquare, result.errorDegreesOfFreedom, result.rowOf(factor).pValue,
    significanceLevel, meanComparison,
  )


def factorialInteractionComparisons(
  result: FactorialResult, first: str, second: str, significanceLevel: float = 0.05,
  meanComparison: MeanComparison = MeanComparison.protectedLSD,
) -> InteractionComparisons:
  """The levels of `second` compared within each level of `first`, and the other way round."""
  if not 0.0 < significanceLevel < 1.0:
    raise AnalysisError(f"significance level must be in (0, 1), got {significanceLevel}")
  method = factorMethod(meanComparison)
  effect = result.meansOf(first, second)
  covariance = numpy.array(effect.covariance)
  place = {tuple(mean.levelCodes[effect.factors.index(code)] for code in (first, second)): index
           for index, mean in enumerate(effect.means)}
  firstLevels = list(dict.fromkeys(pair[0] for pair in place))
  secondLevels = list(dict.fromkeys(pair[1] for pair in place))

  def standardError(one: int, other: int) -> float:
    return math.sqrt(result.errorMeanSquare * (covariance[one, one] + covariance[other, other] - 2.0 * covariance[one, other]))

  def common(pairs: list[tuple[int, int]], levelCount: int) -> CriticalDifference | None:
    shared = commonValue([standardError(*pair) for pair in pairs])
    if shared is None:
      return None
    critical = criticalValue(method, significanceLevel, levelCount, result.errorDegreesOfFreedom)
    return CriticalDifference(standardError=shared, criticalValue=critical, difference=critical * shared)

  interaction = result.rowOf(first, second)
  significant = interaction.pValue is not None and interaction.pValue <= significanceLevel
  critical = criticalValue(method, significanceLevel, len(secondLevels), result.errorDegreesOfFreedom)
  letters: dict[str, dict[str, str]] = {}
  if significant or method is not MeanComparison.protectedLSD:
    for row in firstLevels:
      ordered = sorted(secondLevels, key=lambda level: effect.means[place[(row, level)]].mean, reverse=True)
      found = [place[(row, level)] for level in ordered]
      groups = lettersFor(len(found), lambda higher, lower: (
        effect.means[found[higher]].mean - effect.means[found[lower]].mean > critical * standardError(found[higher], found[lower])))
      letters[row] = dict(zip(ordered, groups))
  return InteractionComparisons(
    methodKey=methodKeyFor(method), significanceLevel=significanceLevel, interactionSignificant=significant,
    secondWithinFirst=common([(place[(row, one)], place[(row, other)]) for row in firstLevels
                              for one, other in combinations(secondLevels, 2)], len(secondLevels)),
    firstWithinSecond=common([(place[(one, column)], place[(other, column)]) for column in secondLevels
                              for one, other in combinations(firstLevels, 2)], len(firstLevels)),
    letters=letters,
  )
