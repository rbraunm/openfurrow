# SPDX-License-Identifier: Apache-2.0
"""The analysis-of-variance result, and the arithmetic of a complete table of blocks and treatments."""

from __future__ import annotations

import datetime
import math
from collections.abc import Sequence
from dataclasses import dataclass

import numpy
from pydantic import BaseModel, ConfigDict

from openfurrow.analysis.distributions import fDistributionSurvival
from openfurrow.i18n.phrase import Phrase
from openfurrow.analysis.missingPlots import (
  ExcludingDeviation,
  MissingCell,
  MissingPlotEstimation,
  MissingPlotPolicy,
  SumsOfSquares,
)
from openfurrow.analysis.transforms import TransformError, applyTransform, checkTransformKind
from openfurrow.schema.deviation import Deviation, DeviationError, excludedPlots
from openfurrow.schema.layout import TrialLayout
from openfurrow.schema.observation import Observation
from openfurrow.schema.assessment import AssessmentDataType, Transform
from openfurrow.schema.trialPackage import DesignType, TrialPackage


class AnalysisError(ValueError):
  """The requested analysis cannot be performed on the given inputs; `phrase` says why where a report carries it."""

  def __init__(self, message: str, phrase: Phrase | None = None) -> None:
    super().__init__(message)
    self.phrase = phrase


class AnovaSource(BaseModel):
  """One row of the ANOVA table (a source of variation)."""

  model_config = ConfigDict(extra="forbid")

  source: str
  degreesOfFreedom: int
  sumOfSquares: float
  meanSquare: float | None = None
  fStatistic: float | None = None
  pValue: float | None = None


class TreatmentMean(BaseModel):
  """A treatment's mean response and the number of observations behind it."""

  model_config = ConfigDict(extra="forbid")

  treatmentCode: str
  mean: float
  observationCount: int


class AnovaResult(BaseModel):
  """The AOV result for one assessment: the table plus summary statistics."""

  model_config = ConfigDict(extra="forbid")

  assessmentCode: str
  designType: DesignType
  transform: Transform
  transformOffset: float
  treatmentCount: int
  blockCount: int
  grandMean: float
  coefficientOfVariation: float | None
  errorMeanSquare: float
  errorDegreesOfFreedom: int
  sumsOfSquares: SumsOfSquares
  table: list[AnovaSource]
  treatmentMeans: list[TreatmentMean]
  meanCovariance: list[list[float]]
  missingPlotPolicy: MissingPlotPolicy
  missingCells: list[MissingCell]
  estimation: MissingPlotEstimation | None = None

  @property
  def meansAreAdjusted(self) -> bool:
    """Whether the means are those of the model and not simply of the plots."""
    return bool(self.missingCells) or self.designType in (DesignType.alphaLattice, DesignType.rowColumn, DesignType.augmentedBlocks)


def meanStandardError(result: AnovaResult, index: int) -> float:
  """The standard error of the treatment mean at `index` of the result's means."""
  return math.sqrt(result.errorMeanSquare * result.meanCovariance[index][index])


def differenceStandardError(result: AnovaResult, first: int, second: int) -> float:
  """The standard error of the difference between two of the result's treatment means."""
  covariance = result.meanCovariance
  return math.sqrt(
    result.errorMeanSquare * (covariance[first][first] + covariance[second][second] - 2.0 * covariance[first][second])
  )


@dataclass(frozen=True)
class BlockTreatmentCells:
  """One assessment's plot values as a block-by-treatment table on the analysed scale."""

  values: numpy.ndarray
  plotNumbers: numpy.ndarray
  treatmentCodes: list[str]
  blocks: list[int]
  transform: Transform
  transformOffset: float
  missing: list[tuple[int, str, int]]
  excludedBy: dict[int, list[ExcludingDeviation]]


def exclusionsFor(
  assessmentCode: str, package: TrialPackage, layout: TrialLayout, deviations: Sequence[Deviation],
) -> dict[int, list[ExcludingDeviation]]:
  """The plots whose values the deviations in force exclude from one assessment's analysis."""
  try:
    excluded = excludedPlots(assessmentCode, package, layout, deviations)
  except DeviationError as error:
    raise AnalysisError(str(error)) from error
  return {
    plotNumber: [
      ExcludingDeviation(number=deviation.number, kind=deviation.kind, description=deviation.description)
      for deviation in found
    ]
    for plotNumber, found in excluded.items()
  }


def withoutExcluded(
  assessmentCode: str, observations: list[Observation], excludedBy: dict[int, list[ExcludingDeviation]],
) -> list[Observation]:
  """The observations an assessment's analysis takes in."""
  return [
    observation for observation in observations
    if not (observation.assessmentCode == assessmentCode and observation.plotNumber in excludedBy)
  ]


def deviationsExplained(plotNumbers: list[int], excludedBy: dict[int, list[ExcludingDeviation]]) -> str:
  """For a refusal: each deviation that excludes one of the plots, once, with its kind and what happened."""
  found = {deviation.number: deviation for number in plotNumbers for deviation in excludedBy.get(number, [])}
  return "".join(
    f". Deviation {number} ({deviation.kind.value}): {deviation.description}" for number, deviation in sorted(found.items())
  )


def deviationsSaid(plotNumbers: list[int], excludedBy: dict[int, list[ExcludingDeviation]]) -> list[Phrase]:
  """The same, as phrases a report says in its own language."""
  found = {deviation.number: deviation for number in plotNumbers for deviation in excludedBy.get(number, [])}
  return [Phrase("analysis.deviationExplained", {"number": number, "kind": deviation.kind.value,
                                                 "description": deviation.description})
          for number, deviation in sorted(found.items())]


def missingPlotsSaid(missing: list[tuple[int, str, int | None]],
                     excludedBy: dict[int, list[ExcludingDeviation]]) -> list[Phrase]:
  """Each missing plot as a phrase: its treatment, its block where it has one, and the deviation that excluded it."""
  said = []
  for plotNumber, treatmentCode, block in missing:
    numbers = ", ".join(str(deviation.number) for deviation in excludedBy.get(plotNumber, []))
    excluded = Phrase("analysis.excludedByDeviation", {"numbers": numbers}) if numbers else ""
    values = {"plot": plotNumber, "treatment": treatmentCode, "excluded": excluded}
    said.append(Phrase("analysis.missingPlot", values) if block is None
                else Phrase("analysis.missingPlotInBlock", values | {"block": block}))
  return said


def plotsWithoutValues(message: str, key: str, values: dict, plotNumbers: list[int],
                       excludedBy: dict[int, list[ExcludingDeviation]]) -> AnalysisError:
  """A refusal naming the plots that have no value, with the deviations that explain them where there are any."""
  said = deviationsSaid(plotNumbers, excludedBy)
  return AnalysisError(message, Phrase(f"{key}Excluded" if said else key, values | ({"explained": said} if said else {})))


def missingValuesError(
  assessmentCode: str, missing: list[tuple[int, str, int | None]], why: str,
  excludedBy: dict[int, list[ExcludingDeviation]], whyKey: str = "",
) -> AnalysisError:
  """The refusal of a table with missing plots."""
  def excluding(plotNumber: int) -> str:
    numbers = ", ".join(str(deviation.number) for deviation in excludedBy.get(plotNumber, []))
    return f"; excluded by deviation {numbers}" if numbers else ""

  named = ", ".join(
    f"plot {plotNumber} (treatment {treatmentCode}" + ("" if block is None else f", block {block}")
    + excluding(plotNumber) + ")"
    for plotNumber, treatmentCode, block in missing
  )
  explained = deviationsExplained([plotNumber for plotNumber, _, _ in missing], excludedBy)
  said = deviationsSaid([plotNumber for plotNumber, _, _ in missing], excludedBy)
  values = {"assessment": assessmentCode, "why": Phrase(whyKey) if whyKey else why,
            "missing": missingPlotsSaid(missing, excludedBy)}
  return AnalysisError(f"assessment '{assessmentCode}' has missing values; {why}. Missing: {named}{explained}", Phrase(
    "analysis.missingValuesExcluded" if said else "analysis.missingValues",
    values | ({"explained": said} if said else {})))


def numericRating(assessmentCode: str, package: TrialPackage, analysis: str):
  """The rating of a numeric assessment; an unknown or non-numeric assessment is refused, naming the analysis."""
  try:
    rating = package.ratingFor(assessmentCode)
  except KeyError as error:
    raise AnalysisError(error.args[0]) from error
  if rating.dataType is not AssessmentDataType.numeric:
    raise AnalysisError(
      f"assessment '{assessmentCode}' is {rating.dataType.value}; {analysis} requires a numeric assessment"
    )
  return rating


def sowingDay(assessmentCode: str, package: TrialPackage, analysis: str) -> datetime.date:
  """The day the trial was sown, which a date is counted from; a trial that does not give it cannot have its dates analysed."""
  sown = None if package.planting is None else package.planting.sowingDate
  if sown is None:
    raise AnalysisError(f"assessment '{assessmentCode}' is a date; {analysis} counts it in days from the day the trial was sown, "
                        "which this trial does not record (planting.sowingDate)")
  return sown


def measuredRating(assessmentCode: str, package: TrialPackage, analysis: str):
  """The rating of an assessment this analysis can measure: a number, or a date counted in days from sowing."""
  try:
    rating = package.ratingFor(assessmentCode)
  except KeyError as error:
    raise AnalysisError(error.args[0]) from error
  if rating.dataType is AssessmentDataType.date:
    sowingDay(assessmentCode, package, analysis)
    return rating
  return numericRating(assessmentCode, package, analysis)


def onAnalysedScale(assessmentCode: str, rating, values: list[float]) -> list[float]:
  """Values on the scale the rating declares; a domain or kind violation names the assessment."""
  try:
    checkTransformKind(rating.transform, rating.measurementKind)
    if rating.transform is Transform.none:
      return values
    return applyTransform(rating.transform, values, rating.transformOffset)
  except TransformError as error:
    raise AnalysisError(f"assessment '{assessmentCode}': {error}") from error


def collectBlockTreatmentCells(
  assessmentCode: str,
  package: TrialPackage,
  layout: TrialLayout,
  observations: list[Observation],
  deviations: Sequence[Deviation] = (),
) -> BlockTreatmentCells:
  """Validate inputs and lay one assessment's plot values out by block and treatment."""
  rating = measuredRating(assessmentCode, package, "RCBD ANOVA")
  if layout.trialCode != package.trial.trialCode:
    raise AnalysisError(
      f"layout trialCode '{layout.trialCode}' does not match package trial '{package.trial.trialCode}'"
    )

  treatmentCodes = package.analysedTreatmentCodes(assessmentCode)
  blocks = list(range(1, layout.replications + 1))
  plotCellByNumber = {plot.plotNumber: (plot.treatmentCode, plot.block) for plot in layout.plots}
  plotNumberByCell = {cell: plotNumber for plotNumber, cell in plotCellByNumber.items()}

  from openfurrow.analysis.plotValues import analysedValues

  excludedBy = exclusionsFor(assessmentCode, package, layout, deviations)
  checkNumbers = {check.plotNumber for check in layout.checkPlots}
  cellValue: dict[tuple[str, int], float] = {}
  for plotNumber, value in analysedValues(assessmentCode, package, observations, excludedBy).items():
    if plotNumber in checkNumbers:
      continue
    cell = plotCellByNumber.get(plotNumber)
    if cell is None:
      raise AnalysisError(f"observation references plot {plotNumber} not in the layout")
    if value is not None:
      cellValue[cell] = float(value)

  cells = [(block, treatmentCode) for block in blocks for treatmentCode in treatmentCodes]
  present = [cell for cell in cells if (cell[1], cell[0]) in cellValue]
  scaled = onAnalysedScale(assessmentCode, rating, [cellValue[(treatmentCode, block)] for block, treatmentCode in present])
  values = numpy.full((len(blocks), len(treatmentCodes)), numpy.nan, dtype=float)
  for (block, treatmentCode), value in zip(present, scaled):
    values[block - 1, treatmentCodes.index(treatmentCode)] = value
  plotNumbers = numpy.array(
    [[plotNumberByCell[(treatmentCode, block)] for treatmentCode in treatmentCodes] for block in blocks], dtype=int,
  )
  return BlockTreatmentCells(
    values=values,
    plotNumbers=plotNumbers,
    treatmentCodes=treatmentCodes,
    blocks=blocks,
    transform=rating.transform,
    transformOffset=rating.transformOffset,
    missing=[
      (plotNumberByCell[(treatmentCode, block)], treatmentCode, block)
      for block, treatmentCode in cells if (treatmentCode, block) not in cellValue
    ],
    excludedBy=excludedBy,
  )


@dataclass(frozen=True)
class CompleteTableSums:
  """The classical sums of squares and means of a complete block-by-treatment matrix."""

  grandMean: float
  treatmentMeans: numpy.ndarray
  total: float
  block: float
  treatment: float
  error: float


def completeTableSums(matrix: numpy.ndarray) -> CompleteTableSums:
  """Total, block and treatment sums of squares of a complete matrix, and those of its residuals."""
  blockCount, treatmentCount = matrix.shape
  grandMean = float(matrix.mean())
  treatmentMeans = matrix.mean(axis=0)
  return CompleteTableSums(
    grandMean=grandMean, treatmentMeans=treatmentMeans,
    total=float(((matrix - grandMean) ** 2).sum()),
    block=float(treatmentCount * ((matrix.mean(axis=1) - grandMean) ** 2).sum()),
    treatment=float(blockCount * ((treatmentMeans - grandMean) ** 2).sum()),
    error=residualSumOfSquares(additiveResiduals(matrix), matrix),
  )


def additiveResiduals(matrix: numpy.ndarray) -> numpy.ndarray:
  """Each value of a complete block-by-treatment matrix less its treatment mean and block mean."""
  return matrix - matrix.mean(axis=0)[None, :] - matrix.mean(axis=1)[:, None] + float(matrix.mean())


def residualSumOfSquares(residuals: numpy.ndarray, values: numpy.ndarray) -> float:
  """The sum of squares of a model's residuals, or zero when they are no more than the arithmetic's own rounding."""
  # A model that reproduces the values exactly leaves residuals near 1e-16 of them, not zeros. Passed on, they would
  # give an F ratio of rounding errors where the analysis has to refuse for want of any error.
  sumOfSquares = float((residuals ** 2).sum())
  rounding = 64.0 * numpy.finfo(float).eps * float(numpy.abs(values).max())
  return 0.0 if sumOfSquares <= residuals.size * rounding ** 2 else sumOfSquares


def coefficientOfVariation(errorMeanSquare: float, grandMean: float) -> float | None:
  """100 times the error's standard deviation over the grand mean, or None where the mean is no divisor."""
  deviation = math.sqrt(errorMeanSquare)
  return None if abs(grandMean) <= 1.0e-9 * deviation else 100.0 * deviation / abs(grandMean)


def tested(source: str, degreesOfFreedom: int, sumOfSquares: float, errorMeanSquare: float, errorDegreesOfFreedom: int) -> AnovaSource:
  """A line of the table tested against the error."""
  meanSquare = sumOfSquares / degreesOfFreedom
  fStatistic = meanSquare / errorMeanSquare
  return AnovaSource(
    source=source, degreesOfFreedom=degreesOfFreedom, sumOfSquares=sumOfSquares, meanSquare=meanSquare,
    fStatistic=fStatistic, pValue=fDistributionSurvival(fStatistic, degreesOfFreedom, errorDegreesOfFreedom),
  )


def requireError(assessmentCode: str, errorMeanSquare: float) -> None:
  """An analysis needs residual variation to test against."""
  if errorMeanSquare == 0.0:
    raise AnalysisError(
      f"assessment '{assessmentCode}': error mean square is zero (no residual variation); "
      f"AOV cannot be computed"
    )


def anovaFromMatrix(
  assessmentCode: str, matrix: numpy.ndarray, treatmentCodes: list[str], transform: Transform, transformOffset: float,
  missingPlots: MissingPlotPolicy,
) -> AnovaResult:
  """The RCBD ANOVA of a complete block-by-treatment matrix of values on the analysed scale."""
  blockCount, treatmentCount = matrix.shape
  sums = completeTableSums(matrix)
  dfTreatment = treatmentCount - 1
  dfBlock = blockCount - 1
  dfError = dfTreatment * dfBlock
  meanSquareError = sums.error / dfError
  requireError(assessmentCode, meanSquareError)
  return AnovaResult(
    assessmentCode=assessmentCode,
    designType=DesignType.rcbd,
    transform=transform,
    transformOffset=transformOffset,
    treatmentCount=treatmentCount,
    blockCount=blockCount,
    grandMean=sums.grandMean,
    coefficientOfVariation=coefficientOfVariation(meanSquareError, sums.grandMean),
    errorMeanSquare=meanSquareError,
    errorDegreesOfFreedom=dfError,
    sumsOfSquares=SumsOfSquares.balanced,
    table=[
      tested("block", dfBlock, sums.block, meanSquareError, dfError),
      tested("treatment", dfTreatment, sums.treatment, meanSquareError, dfError),
      AnovaSource(source="error", degreesOfFreedom=dfError, sumOfSquares=sums.error, meanSquare=meanSquareError),
      AnovaSource(source="total", degreesOfFreedom=treatmentCount * blockCount - 1, sumOfSquares=sums.total),
    ],
    treatmentMeans=[
      TreatmentMean(treatmentCode=treatmentCode, mean=float(sums.treatmentMeans[index]), observationCount=blockCount)
      for index, treatmentCode in enumerate(treatmentCodes)
    ],
    meanCovariance=equalReplicationCovariance(treatmentCount, blockCount),
    missingPlotPolicy=missingPlots,
    missingCells=[],
  )


def equalReplicationCovariance(treatmentCount: int, replications: int) -> list[list[float]]:
  """Means of `replications` plots each, independent of one another: 1 / replications on the diagonal."""
  return [
    [1.0 / replications if row == column else 0.0 for column in range(treatmentCount)]
    for row in range(treatmentCount)
  ]
