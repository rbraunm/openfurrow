# SPDX-License-Identifier: Apache-2.0
"""Split-plot analysis of variance."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import combinations

import numpy
from pydantic import BaseModel, ConfigDict

from openfurrow.analysis.anova import (
  AnalysisError,
  AnovaSource,
  BlockTreatmentCells,
  TreatmentMean,
  coefficientOfVariation,
  collectBlockTreatmentCells,
  equalReplicationCovariance,
  missingValuesError,
  residualSumOfSquares,
  tested,
)
from openfurrow.analysis.linearModel import ModelFactor, ModelFit, codedColumns, fitModel
from openfurrow.analysis.meanSeparation import MeanComparison, commonValue, criticalValue, lettersFor, methodKeyFor, ownTreatmentsOnly
from openfurrow.analysis.missingPlots import MissingCell, MissingHandling, MissingPlotPolicy, SumsOfSquares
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
  sumsOfSquares: SumsOfSquares = SumsOfSquares.balanced
  missingPlotPolicy: MissingPlotPolicy = MissingPlotPolicy.refuse
  missingCells: list[MissingCell] = []
  mainPlotCovariance: list[list[float]] | None = None
  subPlotCovariance: list[list[float]] | None = None
  combinationCovariance: list[list[float]] | None = None


class LevelGroup(BaseModel):
  """A level's mean, its standard error and its letter grouping."""

  model_config = ConfigDict(extra="forbid")

  levelCode: str
  mean: float
  standardError: float
  group: str | None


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


def splitPlotValues(package: TrialPackage, cells: BlockTreatmentCells) -> tuple[numpy.ndarray, list[str], list[str]]:
  """The values of a complete table, indexed [block, main-plot level, subplot level], with the levels."""
  mainLevels, subLevels, mainOf, subOf = _levels(package, cells.treatmentCodes)
  values = numpy.empty((len(cells.blocks), len(mainLevels), len(subLevels)), dtype=float)
  values[:, mainOf, subOf] = cells.values
  return values, mainLevels, subLevels


def byTreatment(package: TrialPackage, cells: BlockTreatmentCells, table: numpy.ndarray) -> numpy.ndarray:
  """A table indexed [block, main-plot level, subplot level] as blocks by treatments."""
  _, _, mainOf, subOf = _levels(package, cells.treatmentCodes)
  return table[:, mainOf, subOf]


def strataColumns(package: TrialPackage, cells: BlockTreatmentCells, blockIndex: numpy.ndarray, treatmentIndex: numpy.ndarray, designType: DesignType) -> list[numpy.ndarray]:
  """The columns of the model `fitStrata` fits, for these plots."""
  mainLevels, subLevels, mainOf, subOf = _levels(package, cells.treatmentCodes)
  block, main, sub = (len(cells.blocks), blockIndex), (len(mainLevels), mainOf[treatmentIndex]), (len(subLevels), subOf[treatmentIndex])
  return [codedColumns(term) for term in ([block], [main], [block, main], [sub], *([[block, sub]] if designType is DesignType.stripPlot else []), [main, sub])]


def _levels(package: TrialPackage, treatmentCodes: list[str]) -> tuple[list[str], list[str], numpy.ndarray, numpy.ndarray]:
  """Both factors' levels, and which of them each treatment has."""
  design, factors = package.design, {factor.factorCode: factor for factor in package.factors}
  mainLevels = [level.levelCode for level in factors[design.mainPlotFactor].levels]
  subLevels = [level.levelCode for level in factors[design.subPlotFactor].levels]
  levelsOf = {treatment.treatmentCode: treatment.factorLevels for treatment in package.treatments}
  return (mainLevels, subLevels, numpy.array([mainLevels.index(levelsOf[code][design.mainPlotFactor]) for code in treatmentCodes]),
          numpy.array([subLevels.index(levelsOf[code][design.subPlotFactor]) for code in treatmentCodes]))


def analyzeSplitPlot(
  assessmentCode: str,
  package: TrialPackage,
  layout: TrialLayout,
  observations: list[Observation],
  deviations: Sequence[Deviation] = (),
  missingPlots: MissingPlotPolicy = MissingPlotPolicy.refuse,
) -> SplitPlotResult:
  """Run the split-plot or strip-plot ANOVA for one numeric assessment; a plot a deviation excludes is missing."""
  if not layout.designType.hasStrata:
    raise AnalysisError(f"analyzeSplitPlot requires a split-plot or strip-plot layout, got {layout.designType.value}")
  cells = collectBlockTreatmentCells(assessmentCode, package, layout, observations, deviations)
  if cells.missing:
    return _withPlotsMissing(assessmentCode, package, cells, missingPlots, layout.designType)
  values, mainLevels, subLevels = splitPlotValues(package, cells)
  treatmentMeans = [
    TreatmentMean(treatmentCode=code, mean=float(cells.values[:, index].mean()), observationCount=len(cells.blocks))
    for index, code in enumerate(cells.treatmentCodes)
  ]
  return twoStrataAnova(
    assessmentCode, values, mainLevels, subLevels, package.design.mainPlotFactor, package.design.subPlotFactor,
    cells.transform, cells.transformOffset, treatmentMeans, layout.designType,
  )


_refusals = {
  MissingPlotPolicy.refuse: "the ANOVA requires every plot while the setting analysis.missingPlots is 'refuse'",
  MissingPlotPolicy.estimate: "the setting analysis.missingPlots is 'estimate', and an estimate for one error does not fit the errors of "
                              "main plots and subplots; 'leastSquares' analyses the plots that have a value",
}
_refusalKeys = {MissingPlotPolicy.refuse: "analysis.why.everyPlot", MissingPlotPolicy.estimate: "analysis.why.noOneError"}


@dataclass(frozen=True)
class StrataFit:
  """A split or strip plot's linear model on the plots that have a value; `mainOf` and `subOf` give each treatment's levels."""

  model: ModelFit
  values: numpy.ndarray
  treatmentIndex: numpy.ndarray
  mainLevels: list[str]
  subLevels: list[str]
  mainOf: numpy.ndarray
  subOf: numpy.ndarray


def fitStrata(
  assessmentCode: str, package: TrialPackage, cells: BlockTreatmentCells, missingPlots: MissingPlotPolicy, designType: DesignType,
) -> StrataFit:
  """Fit blocks, both factors, the main plots and the interaction, and in a strip plot the strips across, to the plots present."""
  if missingPlots in _refusals:
    raise missingValuesError(assessmentCode, cells.missing, _refusals[missingPlots], cells.excludedBy,
                             _refusalKeys[missingPlots])
  mainLevels, subLevels, mainOf, subOf = _levels(package, cells.treatmentCodes)
  blockIndex, treatmentIndex = numpy.nonzero(~numpy.isnan(cells.values))
  values, blockCount = cells.values[blockIndex, treatmentIndex], len(cells.blocks)
  block, main, sub = "block", package.design.mainPlotFactor, package.design.subPlotFactor
  terms = [(block,), (main,), (block, main), (sub,), *([(block, sub)] if designType is DesignType.stripPlot else []), (main, sub)]
  try:
    fit = fitModel(values, [ModelFactor(block, blockCount, blockIndex), ModelFactor(main, len(mainLevels), mainOf[treatmentIndex]),
                            ModelFactor(sub, len(subLevels), subOf[treatmentIndex])], terms)
  except AnalysisError as error:
    raise AnalysisError(f"assessment '{assessmentCode}' is {error}") from error
  return StrataFit(fit, values, treatmentIndex, mainLevels, subLevels, mainOf, subOf)


def _withPlotsMissing(
  assessmentCode: str, package: TrialPackage, cells: BlockTreatmentCells, missingPlots: MissingPlotPolicy, designType: DesignType,
) -> SplitPlotResult:
  """The ANOVA of the plots that have a value, as SAS's PROC GLM gives it: each line's Type III sum of squares in the model with the main plots,
  the main-plot factor tested on the main plots' line, and least-squares means."""
  strips = designType is DesignType.stripPlot
  strata = fitStrata(assessmentCode, package, cells, missingPlots, designType)
  fit, mainLevels, subLevels = strata.model, strata.mainLevels, strata.subLevels
  block, main, sub = "block", package.design.mainPlotFactor, package.design.subPlotFactor
  squares, freedom = fit.sumsOfSquares, fit.degreesOfFreedom
  residual, dfResidual = fit.errorSumOfSquares / fit.errorDegreesOfFreedom, fit.errorDegreesOfFreedom
  mainError, dfMainError = squares[(block, main)] / freedom[(block, main)], freedom[(block, main)]
  subError, dfSubError = (squares[(block, sub)] / freedom[(block, sub)], freedom[(block, sub)]) if strips else (residual, dfResidual)
  for name, meanSquare in (("Error(a)", mainError), ("Error(b)", subError), ("Error(c)", residual)):
    if meanSquare <= 0.0:
      raise AnalysisError(f"assessment '{assessmentCode}': {name} mean square is zero; AOV cannot be computed")

  def untested(source: str, squaresOf: float, freedomOf: int) -> AnovaSource:
    return AnovaSource(source=source, degreesOfFreedom=freedomOf, sumOfSquares=squaresOf, meanSquare=squaresOf / freedomOf)

  table = [
    untested("block", squares[(block,)], freedom[(block,)]),
    tested("mainPlot", freedom[(main,)], squares[(main,)], mainError, dfMainError),
    untested("mainPlotError", squares[(block, main)], dfMainError),
    tested("subPlot", freedom[(sub,)], squares[(sub,)], subError, dfSubError),
    *([untested("subPlotError", squares[(block, sub)], dfSubError)] if strips else []),
    tested("interaction", freedom[(main, sub)], squares[(main, sub)], residual, dfResidual),
    untested("interactionError" if strips else "subPlotError", fit.errorSumOfSquares, dfResidual),
    AnovaSource(source="total", degreesOfFreedom=strata.values.size - 1, sumOfSquares=fit.totalSumOfSquares),
  ]

  def levelMeans(over: str, codes: list[str], index: numpy.ndarray) -> tuple[list[LevelMean], list[list[float]]]:
    _, means, covariance = fit.meansOf((over,))
    counts = numpy.bincount(index[strata.treatmentIndex], minlength=len(codes))
    return [LevelMean(levelCode=code, mean=float(mean), observationCount=int(count)) for code, mean, count in zip(codes, means, counts)], covariance.tolist()

  mainMeans, mainCovariance = levelMeans(main, mainLevels, strata.mainOf)
  subMeans, subCovariance = levelMeans(sub, subLevels, strata.subOf)
  held, combined, covariance = fit.meansOf((main, sub))
  meanAt = dict(zip(held, combined))
  grandMean = float(numpy.mean(combined))
  return SplitPlotResult(
    assessmentCode=assessmentCode, designType=designType, transform=cells.transform, transformOffset=cells.transformOffset, mainPlotFactor=main, subPlotFactor=sub,
    blockCount=len(cells.blocks), grandMean=grandMean, mainPlotErrorMeanSquare=mainError, mainPlotErrorDegreesOfFreedom=dfMainError, subPlotErrorMeanSquare=subError,
    subPlotErrorDegreesOfFreedom=dfSubError, interactionErrorMeanSquare=residual, interactionErrorDegreesOfFreedom=dfResidual,
    mainPlotCoefficientOfVariation=coefficientOfVariation(mainError, grandMean), subPlotCoefficientOfVariation=coefficientOfVariation(subError, grandMean),
    interactionCoefficientOfVariation=coefficientOfVariation(residual, grandMean), table=table, mainPlotMeans=mainMeans, subPlotMeans=subMeans,
    treatmentMeans=[TreatmentMean(treatmentCode=code, mean=float(meanAt[(int(strata.mainOf[index]), int(strata.subOf[index]))]),
                                  observationCount=int((strata.treatmentIndex == index).sum()))
                    for index, code in enumerate(cells.treatmentCodes)],
    sumsOfSquares=SumsOfSquares.typeIII, missingPlotPolicy=missingPlots, mainPlotCovariance=mainCovariance, subPlotCovariance=subCovariance,
    combinationCovariance=covariance.tolist(),
    missingCells=[MissingCell(plotNumber=number, treatmentCode=code, block=inBlock, handling=MissingHandling.leftOut, excludedBy=cells.excludedBy.get(number, []))
                  for number, code, inBlock in cells.missing])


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
    means, source, covariance = result.mainPlotMeans, "mainPlot", result.mainPlotCovariance
    errorMeanSquare, errorDf = result.mainPlotErrorMeanSquare, result.mainPlotErrorDegreesOfFreedom
  elif factor == result.subPlotFactor:
    means, source, covariance = result.subPlotMeans, "subPlot", result.subPlotCovariance
    errorMeanSquare, errorDf = result.subPlotErrorMeanSquare, result.subPlotErrorDegreesOfFreedom
  else:
    raise AnalysisError(
      f"'{factor}' is neither the main-plot factor '{result.mainPlotFactor}' "
      f"nor the subplot factor '{result.subPlotFactor}'"
    )
  row = next(row for row in result.table if row.source == source)
  if covariance is None:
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

  if result.combinationCovariance is not None:
    return _pairsOfTheirOwn(result, combinationMeans, method, significanceLevel, significant)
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


def _pairsOfTheirOwn(
  result: SplitPlotResult, combinationMeans: dict[tuple[str, str], float], method: MeanComparison, significanceLevel: float, significant: bool,
) -> InteractionComparisons:
  """With plots missing every pair of combinations has a standard error of its own. Two subplot means of one main plot are held to theirs;
  in strips, where two errors mix in it, no letters are given."""
  mainLevels, subLevels = ([mean.levelCode for mean in means] for means in (result.mainPlotMeans, result.subPlotMeans))
  covariance, letters = result.combinationCovariance, {}
  value = criticalValue(method, significanceLevel, len(subLevels), result.interactionErrorDegreesOfFreedom)
  if result.designType is DesignType.splitPlot and (significant or method is not MeanComparison.protectedLSD):
    for row, mainLevel in enumerate(mainLevels):
      order = sorted(range(len(subLevels)), key=lambda index: combinationMeans[(mainLevel, subLevels[index])], reverse=True)

      def differ(higher: int, lower: int) -> bool:
        first, second = (row * len(subLevels) + order[position] for position in (higher, lower))
        variance = covariance[first][first] + covariance[second][second] - 2.0 * covariance[first][second]
        apart = combinationMeans[(mainLevel, subLevels[order[higher]])] - combinationMeans[(mainLevel, subLevels[order[lower]])]
        return apart > value * math.sqrt(result.interactionErrorMeanSquare * variance)

      letters[mainLevel] = dict(zip((subLevels[index] for index in order), lettersFor(len(order), differ)))
  return InteractionComparisons(
    methodKey=methodKeyFor(method), significanceLevel=significanceLevel, interactionSignificant=significant, secondWithinFirst=None, firstWithinSecond=None,
    letters=letters)
