# SPDX-License-Identifier: Apache-2.0
"""Split-plot analysis of variance."""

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
  buildBlockTreatmentMatrix,
  coefficientOfVariation,
  equalReplicationCovariance,
  residualSumOfSquares,
  tested,
)
from openfurrow.analysis.meanSeparation import MeanComparison, commonValue, criticalValue, lettersFor, methodKeyFor, ownTreatmentsOnly
from openfurrow.schema.assessment import Transform
from openfurrow.schema.deviation import Deviation
from openfurrow.schema.layout import TrialLayout
from openfurrow.schema.observation import Observation
from openfurrow.schema.trialPackage import DesignType, TrialPackage


class LevelMean(BaseModel):
  """The mean of one level of a factor, over the other factor and the blocks."""

  model_config = ConfigDict(extra="forbid")

  levelCode: str
  mean: float
  observationCount: int


class SplitPlotResult(BaseModel):
  """The ANOVA of a split plot or a strip plot, with its error strata: a split plot's interaction is tested on the subplot error."""

  model_config = ConfigDict(extra="forbid")

  assessmentCode: str
  designType: DesignType
  transform: Transform
  transformOffset: float
  mainPlotFactor: str
  subPlotFactor: str
  blockCount: int
  grandMean: float
  mainPlotErrorMeanSquare: float
  mainPlotErrorDegreesOfFreedom: int
  subPlotErrorMeanSquare: float
  subPlotErrorDegreesOfFreedom: int
  interactionErrorMeanSquare: float
  interactionErrorDegreesOfFreedom: int
  mainPlotCoefficientOfVariation: float | None
  subPlotCoefficientOfVariation: float | None
  interactionCoefficientOfVariation: float | None
  table: list[AnovaSource]
  mainPlotMeans: list[LevelMean]
  subPlotMeans: list[LevelMean]
  treatmentMeans: list[TreatmentMean]


class LevelGroup(BaseModel):
  """A level's mean, its standard error and its letter grouping."""

  model_config = ConfigDict(extra="forbid")

  levelCode: str
  mean: float
  standardError: float
  group: str


class FactorSeparation(BaseModel):
  """The level means of one factor separated by the chosen test."""

  model_config = ConfigDict(extra="forbid")

  factorCode: str
  methodKey: str
  significanceLevel: float
  criticalValue: float
  criticalDifference: float | None
  standardError: float | None
  factorSignificant: bool
  groups: list[LevelGroup]


def buildSplitPlotValues(
  assessmentCode: str,
  package: TrialPackage,
  layout: TrialLayout,
  observations: list[Observation],
  deviations: Sequence[Deviation] = (),
) -> tuple[numpy.ndarray, list[str], list[str], numpy.ndarray, list[str], Transform]:
  """The values indexed [block, main-plot level, subplot level]."""
  if not layout.designType.hasStrata:
    raise AnalysisError(f"analyzeSplitPlot requires a split-plot or strip-plot layout, got {layout.designType.value}")
  design = package.design
  matrix, treatmentCodes, blocks, transform = buildBlockTreatmentMatrix(
    assessmentCode, package, layout, observations, deviations,
  )
  factors = {factor.factorCode: factor for factor in package.factors}
  mainLevels = [level.levelCode for level in factors[design.mainPlotFactor].levels]
  subLevels = [level.levelCode for level in factors[design.subPlotFactor].levels]
  blockCount, mainCount, subCount = len(blocks), len(mainLevels), len(subLevels)

  values = numpy.empty((blockCount, mainCount, subCount), dtype=float)
  for treatmentIndex, treatmentCode in enumerate(treatmentCodes):
    levels = next(t for t in package.treatments if t.treatmentCode == treatmentCode).factorLevels
    values[:, mainLevels.index(levels[design.mainPlotFactor]), subLevels.index(levels[design.subPlotFactor])] = (
      matrix[:, treatmentIndex]
    )
  return values, mainLevels, subLevels, matrix, treatmentCodes, transform


def analyzeSplitPlot(
  assessmentCode: str,
  package: TrialPackage,
  layout: TrialLayout,
  observations: list[Observation],
  deviations: Sequence[Deviation] = (),
) -> SplitPlotResult:
  """Run the split-plot or strip-plot ANOVA for one numeric assessment; a plot a deviation excludes is missing, and refused."""
  design = package.design
  values, mainLevels, subLevels, matrix, treatmentCodes, transform = buildSplitPlotValues(
    assessmentCode, package, layout, observations, deviations,
  )
  blockCount = values.shape[0]
  treatmentMeans = [
    TreatmentMean(treatmentCode=code, mean=float(matrix[:, index].mean()), observationCount=blockCount)
    for index, code in enumerate(treatmentCodes)
  ]
  return twoStrataAnova(
    assessmentCode, values, mainLevels, subLevels, design.mainPlotFactor, design.subPlotFactor,
    transform, package.ratingFor(assessmentCode).transformOffset, treatmentMeans, layout.designType,
  )


def twoStrataAnova(
  assessmentCode: str,
  values: numpy.ndarray,
  mainLevels: list[str],
  subLevels: list[str],
  mainPlotFactor: str,
  subPlotFactor: str,
  transform: Transform,
  transformOffset: float,
  treatmentMeans: list[TreatmentMean],
  designType: DesignType,
) -> SplitPlotResult:
  """The ANOVA of values indexed [block, main-plot level, subplot level], a strip plot's with a third stratum for the interaction."""
  blockCount, mainCount, subCount = values.shape
  grandMean = float(values.mean())
  blockMeans = values.mean(axis=(1, 2))
  mainMeans = values.mean(axis=(0, 2))
  subMeans = values.mean(axis=(0, 1))
  mainPlotMeansByBlock = values.mean(axis=2)
  cellMeans = values.mean(axis=0)

  sumOfSquaresTotal = float(((values - grandMean) ** 2).sum())
  sumOfSquaresBlock = float(mainCount * subCount * ((blockMeans - grandMean) ** 2).sum())
  sumOfSquaresMain = float(blockCount * subCount * ((mainMeans - grandMean) ** 2).sum())
  sumOfSquaresMainError = subCount * residualSumOfSquares(
    mainPlotMeansByBlock - blockMeans[:, None] - mainMeans[None, :] + grandMean, values)
  sumOfSquaresSub = float(blockCount * mainCount * ((subMeans - grandMean) ** 2).sum())
  sumOfSquaresInteraction = float(blockCount * ((cellMeans - mainMeans[:, None] - subMeans[None, :] + grandMean) ** 2).sum())
  sumOfSquaresSubError = residualSumOfSquares(
    values - mainPlotMeansByBlock[:, :, None] - cellMeans[None, :, :] + mainMeans[None, :, None], values)

  dfBlock = blockCount - 1
  dfMain = mainCount - 1
  dfMainError = dfBlock * dfMain
  dfSub = subCount - 1
  dfInteraction = dfMain * dfSub
  dfSubError = mainCount * dfBlock * dfSub
  strips = designType is DesignType.stripPlot
  if strips:
    # In strips the second factor's plots run through every main plot of a block, so its error is block x factor.
    subMeansByBlock = values.mean(axis=1)
    dfPooled = dfSubError
    sumOfSquaresSubError = mainCount * residualSumOfSquares(subMeansByBlock - blockMeans[:, None] - subMeans[None, :] + grandMean, values)
    dfSubError = dfBlock * dfSub
    sumOfSquaresInteractionError = residualSumOfSquares(
      values - mainPlotMeansByBlock[:, :, None] - subMeansByBlock[:, None, :] - cellMeans[None, :, :] + blockMeans[:, None, None]
      + mainMeans[None, :, None] + subMeans[None, None, :] - grandMean, values)
    dfInteractionError = dfPooled - dfSubError
  else:
    sumOfSquaresInteractionError, dfInteractionError = sumOfSquaresSubError, dfSubError
  dfTotal = blockCount * mainCount * subCount - 1

  meanSquareMainError = sumOfSquaresMainError / dfMainError
  meanSquareSubError = sumOfSquaresSubError / dfSubError
  meanSquareInteractionError = sumOfSquaresInteractionError / dfInteractionError
  for name, meanSquare in (("Error(a)", meanSquareMainError), ("Error(b)", meanSquareSubError), ("Error(c)", meanSquareInteractionError)):
    if meanSquare == 0.0:
      raise AnalysisError(f"assessment '{assessmentCode}': {name} mean square is zero; AOV cannot be computed")

  table = [
    AnovaSource(source="block", degreesOfFreedom=dfBlock, sumOfSquares=sumOfSquaresBlock,
                meanSquare=sumOfSquaresBlock / dfBlock),
    tested("mainPlot", dfMain, sumOfSquaresMain, meanSquareMainError, dfMainError),
    AnovaSource(source="mainPlotError", degreesOfFreedom=dfMainError, sumOfSquares=sumOfSquaresMainError,
                meanSquare=meanSquareMainError),
    tested("subPlot", dfSub, sumOfSquaresSub, meanSquareSubError, dfSubError),
    *([AnovaSource(source="subPlotError", degreesOfFreedom=dfSubError, sumOfSquares=sumOfSquaresSubError, meanSquare=meanSquareSubError)]
      if strips else []),
    tested("interaction", dfInteraction, sumOfSquaresInteraction, meanSquareInteractionError, dfInteractionError),
    AnovaSource(source="interactionError" if strips else "subPlotError", degreesOfFreedom=dfInteractionError,
                sumOfSquares=sumOfSquaresInteractionError, meanSquare=meanSquareInteractionError),
    AnovaSource(source="total", degreesOfFreedom=dfTotal, sumOfSquares=sumOfSquaresTotal),
  ]
  return SplitPlotResult(
    assessmentCode=assessmentCode,
    designType=designType,
    transform=transform,
    transformOffset=transformOffset,
    mainPlotFactor=mainPlotFactor,
    subPlotFactor=subPlotFactor,
    blockCount=blockCount,
    grandMean=grandMean,
    mainPlotErrorMeanSquare=meanSquareMainError,
    mainPlotErrorDegreesOfFreedom=dfMainError,
    subPlotErrorMeanSquare=meanSquareSubError,
    subPlotErrorDegreesOfFreedom=dfSubError,
    interactionErrorMeanSquare=meanSquareInteractionError,
    interactionErrorDegreesOfFreedom=dfInteractionError,
    mainPlotCoefficientOfVariation=coefficientOfVariation(meanSquareMainError, grandMean),
    subPlotCoefficientOfVariation=coefficientOfVariation(meanSquareSubError, grandMean),
    interactionCoefficientOfVariation=coefficientOfVariation(meanSquareInteractionError, grandMean),
    table=table,
    mainPlotMeans=[
      LevelMean(levelCode=code, mean=float(mainMeans[index]), observationCount=blockCount * subCount)
      for index, code in enumerate(mainLevels)
    ],
    subPlotMeans=[
      LevelMean(levelCode=code, mean=float(subMeans[index]), observationCount=blockCount * mainCount)
      for index, code in enumerate(subLevels)
    ],
    treatmentMeans=treatmentMeans,
  )


def separateFactorMeans(
  result: SplitPlotResult,
  factor: str,
  significanceLevel: float = 0.05,
  meanComparison: MeanComparison = MeanComparison.protectedLSD,
) -> FactorSeparation:
  """Separate the level means of the main-plot or the subplot factor by the chosen test."""
  if factor == result.mainPlotFactor:
    means, source = result.mainPlotMeans, "mainPlot"
    errorMeanSquare, errorDf = result.mainPlotErrorMeanSquare, result.mainPlotErrorDegreesOfFreedom
  elif factor == result.subPlotFactor:
    means, source = result.subPlotMeans, "subPlot"
    errorMeanSquare, errorDf = result.subPlotErrorMeanSquare, result.subPlotErrorDegreesOfFreedom
  else:
    raise AnalysisError(
      f"'{factor}' is neither the main-plot factor '{result.mainPlotFactor}' "
      f"nor the subplot factor '{result.subPlotFactor}'"
    )
  row = next(row for row in result.table if row.source == source)
  covariance = equalReplicationCovariance(len(means), means[0].observationCount)
  return separateLevels(factor, means, covariance, errorMeanSquare, errorDf, row.pValue, significanceLevel, meanComparison)


def factorMethod(meanComparison: MeanComparison) -> MeanComparison:
  """The test factor levels are separated by: Dunnett's compares treatments with a check, and the multiple range tests have no one
  critical difference for a two-way table, so protected LSD takes over."""
  return MeanComparison.protectedLSD if meanComparison in ownTreatmentsOnly else meanComparison


def separateLevels(
  factor: str,
  means: list[LevelMean],
  covariance: list[list[float]],
  errorMeanSquare: float,
  errorDf: int,
  pValue: float | None,
  significanceLevel: float,
  meanComparison: MeanComparison,
) -> FactorSeparation:
  """The level means of one factor separated by the chosen test, on the error that factor is tested against."""
  if not 0.0 < significanceLevel < 1.0:
    raise AnalysisError(f"significance level must be in (0, 1), got {significanceLevel}")
  method = factorMethod(meanComparison)
  critical = criticalValue(method, significanceLevel, len(means), errorDf)
  significant = pValue is not None and pValue <= significanceLevel
  order = sorted(range(len(means)), key=lambda index: means[index].mean, reverse=True)

  def exceeded(first: int, second: int) -> float:
    variance = covariance[first][first] + covariance[second][second] - 2.0 * covariance[first][second]
    return critical * math.sqrt(errorMeanSquare * variance)

  separated = significant or method is not MeanComparison.protectedLSD
  letters = lettersFor(len(order), lambda higher, lower: (
    separated and means[order[higher]].mean - means[order[lower]].mean > exceeded(order[higher], order[lower])))
  common = commonValue([exceeded(first, second) for first, second in combinations(range(len(means)), 2)])
  standardErrors = [math.sqrt(errorMeanSquare * covariance[index][index]) for index in range(len(means))]
  return FactorSeparation(
    factorCode=factor,
    methodKey=methodKeyFor(method, unequalReplication=common is None),
    significanceLevel=significanceLevel,
    criticalValue=critical,
    criticalDifference=common,
    standardError=commonValue(standardErrors),
    factorSignificant=significant,
    groups=[
      LevelGroup(levelCode=means[index].levelCode, mean=means[index].mean, standardError=standardErrors[index], group=letters[position])
      for position, index in enumerate(order)
    ],
  )


class CriticalDifference(BaseModel):
  """The difference two means must exceed: its standard error, the value it is multiplied by, and their product."""

  model_config = ConfigDict(extra="forbid")

  standardError: float
  criticalValue: float
  difference: float


class InteractionComparisons(BaseModel):
  """Comparisons of combination means inside a two-factor interaction; a difference is None where pairs have their own."""

  model_config = ConfigDict(extra="forbid")

  methodKey: str
  significanceLevel: float
  interactionSignificant: bool
  secondWithinFirst: CriticalDifference | None
  firstWithinSecond: CriticalDifference | None
  letters: dict[str, dict[str, str]]


def weightedCriticalT(parts: list[tuple[float, float]]) -> float:
  """Gomez and Gomez Table 5.6: t values weighted by the error terms they belong to, as (weight, t)."""
  return sum(weight * t for weight, t in parts) / sum(weight for weight, _ in parts)


def splitPlotInteractionComparisons(
  result: SplitPlotResult, combinationMeans: dict[tuple[str, str], float], significanceLevel: float = 0.05,
  meanComparison: MeanComparison = MeanComparison.protectedLSD,
) -> InteractionComparisons:
  """Two subplot means at one main-plot level, and two main-plot means at one subplot level."""
  if not 0.0 < significanceLevel < 1.0:
    raise AnalysisError(f"significance level must be in (0, 1), got {significanceLevel}")
  method = factorMethod(meanComparison)
  blocks = result.blockCount
  mainLevels = [mean.levelCode for mean in result.mainPlotMeans]
  subLevels = [mean.levelCode for mean in result.subPlotMeans]
  errorC, dfC = result.interactionErrorMeanSquare, result.interactionErrorDegreesOfFreedom

  def between(compared: int, along: int, error: float, errorDf: int) -> CriticalDifference:
    """Two of `compared` levels at one level of the other factor, which has `along`: Gomez and Gomez Tables 3.10, 3.15 and 5.6."""
    weight = (along - 1) * errorC
    return critical(math.sqrt(2.0 * (weight + error) / (blocks * along)), weightedCriticalT(
      [(weight, criticalValue(method, significanceLevel, compared, dfC)), (error, criticalValue(method, significanceLevel, compared, errorDf))]))

  interaction = next(row for row in result.table if row.source == "interaction")
  significant = interaction.pValue is not None and interaction.pValue <= significanceLevel

  def critical(standardError: float, value: float) -> CriticalDifference:
    return CriticalDifference(standardError=standardError, criticalValue=value, difference=value * standardError)

  if result.designType is DesignType.stripPlot:
    within = between(len(subLevels), len(mainLevels), result.subPlotErrorMeanSquare, result.subPlotErrorDegreesOfFreedom)
  else:
    within = critical(math.sqrt(2.0 * errorC / blocks), criticalValue(method, significanceLevel, len(subLevels), dfC))
  letters: dict[str, dict[str, str]] = {}
  if significant or method is not MeanComparison.protectedLSD:
    for mainLevel in mainLevels:
      ordered = sorted(subLevels, key=lambda level: combinationMeans[(mainLevel, level)], reverse=True)
      held = [combinationMeans[(mainLevel, level)] for level in ordered]
      letters[mainLevel] = dict(zip(ordered, lettersFor(
        len(held), lambda higher, lower: held[higher] - held[lower] > within.difference)))
  return InteractionComparisons(
    methodKey=methodKeyFor(method), significanceLevel=significanceLevel, interactionSignificant=significant,
    secondWithinFirst=within,
    firstWithinSecond=between(len(mainLevels), len(subLevels), result.mainPlotErrorMeanSquare, result.mainPlotErrorDegreesOfFreedom),
    letters=letters,
  )
