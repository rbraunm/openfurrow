# SPDX-License-Identifier: Apache-2.0
"""One rating taken several times on the same plots: the analysis over time, and the area under the curve."""

from __future__ import annotations

import datetime
from collections.abc import Sequence

import numpy
from pydantic import BaseModel, ConfigDict

from openfurrow.analysis.alphaLattice import blockColumns
from openfurrow.analysis.rowColumn import placeColumns
from openfurrow.analysis.anova import AnalysisError, exclusionsFor, missingValuesError, onAnalysedScale
from openfurrow.analysis.distributions import fDistributionSurvival
from openfurrow.analysis.linearModel import codedColumns
from openfurrow.analysis.missingPlots import MissingPlotPolicy
from openfurrow.analysis.plotValues import plotValues
from openfurrow.schema.assessment import Assessment, AssessmentDataType, MeasurementKind, Transform
from openfurrow.schema.deviation import Deviation
from openfurrow.schema.layout import PlotAssignment, TrialLayout
from openfurrow.schema.observation import Observation
from openfurrow.schema.trialPackage import DesignType, TrialPackage


class TimeSource(BaseModel):
  """A line of the analysis over time; `adjustedPValue` allows for ratings of a plot that are not equally alike (Greenhouse and Geisser)."""

  model_config = ConfigDict(extra="forbid")

  source: str
  degreesOfFreedom: int
  sumOfSquares: float
  meanSquare: float
  fStatistic: float | None = None
  pValue: float | None = None
  adjustedPValue: float | None = None


class TreatmentOverTime(BaseModel):
  """A treatment's adjusted mean at each rating."""

  model_config = ConfigDict(extra="forbid")

  treatmentCode: str
  means: list[float]


class OverTimeResult(BaseModel):
  """The split plot in time of one rating: treatments on the plots' error, time and its interaction on the error within plots. A split or strip plot has these for each of its
  errors, with `epsilons` by the line of the error within plots, and its lines named by the design's two factors."""

  model_config = ConfigDict(extra="forbid")

  ratingCode: str
  assessmentCodes: list[str]
  transform: Transform
  transformOffset: float
  plotCount: int
  leftOutPlots: list[int]
  epsilons: dict[str, float]
  mainPlotFactor: str | None = None
  subPlotFactor: str | None = None
  table: list[TimeSource]
  treatments: list[TreatmentOverTime]


def seriesOf(package: TrialPackage, observations: list[Observation]) -> dict[str, list[Assessment]]:
  """The ratings taken more than once so far, each with its assessments in the order of time: by day where every one has it."""
  rated = {observation.assessmentCode for observation in observations if observation.value is not None}
  found: dict[str, list[Assessment]] = {}
  for assessment in package.assessments:
    if assessment.assessmentCode in rated and package.ratingFor(assessment.assessmentCode).dataType is AssessmentDataType.numeric:
      found.setdefault(assessment.ratingCode, []).append(assessment)
  return {code: sorted(taken, key=lambda one: one.date) if all(one.date for one in taken) else taken for code, taken in found.items() if len(taken) > 1}


def _series(ratingCode: str, package: TrialPackage, observations: list[Observation]) -> list[Assessment]:
  taken = seriesOf(package, observations).get(ratingCode)
  if taken is None:
    raise AnalysisError(f"rating '{ratingCode}' has not been taken twice or more")
  if len({(one.untreatedCheck, None if one.subsamples is None else (one.subsamples.count, one.subsamples.rule)) for one in taken}) > 1:
    raise AnalysisError(f"the assessments of rating '{ratingCode}' differ in their subsamples or in whether they take in the untreated check")
  return taken


def _values(taken: list[Assessment], package: TrialPackage, layout: TrialLayout, observations: list[Observation], deviations: Sequence[Deviation]) -> dict[int, list[float | None]]:
  """Each analysed plot's value at each rating, as recorded; None where there is none or a deviation excludes it."""
  codes = package.analysedTreatmentCodes(taken[0].assessmentCode)
  values: dict[int, list[float | None]] = {plot.plotNumber: [] for plot in layout.plots if plot.treatmentCode in codes}
  for assessment in taken:
    code = assessment.assessmentCode
    found = plotValues(code, package, observations, exclusionsFor(code, package, layout, deviations))
    for number, held in values.items():
      value = found.get(number)
      held.append(None if value is None else float(value))
  return values


def _timeContrasts(times: int) -> numpy.ndarray:
  """Orthonormal contrasts among the ratings."""
  level = numpy.ones(times) / numpy.sqrt(times)
  return numpy.linalg.svd(numpy.eye(times) - numpy.outer(level, level))[0][:, :times - 1]


def _strataOverTime(
  ratingCode: str, package: TrialPackage, layout: TrialLayout, taken: list[Assessment], plots: list[PlotAssignment], short: list[int], codes: list[str], table: numpy.ndarray,
) -> OverTimeResult:
  """Split and strip plots: each line of the design's analysis once over the ratings together and once by time, on the error the design has for it. Every plot is needed, since
  only then do the lines part the sums of squares without a remainder. Time itself is tested on the main plots' error by time; the strips' two errors leave it without a test."""
  if short:
    raise AnalysisError(f"a rating over time in a {layout.designType.value} design needs every plot with every rating; plots {short} lack some")
  design, strips = package.design, layout.designType is DesignType.stripPlot
  levelsOf = {treatment.treatmentCode: treatment.factorLevels for treatment in package.treatments}
  levels = {factor.factorCode: [level.levelCode for level in factor.levels] for factor in package.factors}
  indexOf = lambda factor: (len(levels[factor]), numpy.array([levels[factor].index(levelsOf[plot.treatmentCode][factor]) for plot in plots], dtype=int))
  block, main, sub = (layout.replications, numpy.array([plot.block - 1 for plot in plots], dtype=int)), indexOf(design.mainPlotFactor), indexOf(design.subPlotFactor)
  times, errorOfMain = len(taken), "mainPlotError"
  terms = {"block": [block], "mainPlot": [main], "mainPlotError": [block, main], "subPlot": [sub], **({"subPlotError": [block, sub]} if strips else {}), "interaction": [main, sub]}
  parts: dict[str, tuple[numpy.ndarray, int]] = {}
  rest = table - table.mean(axis=0)
  total, freedom = rest.T @ rest, len(plots) - 1
  for name, factors in terms.items():
    columns = codedColumns(factors)
    held = columns.T @ rest
    parts[name] = held.T @ numpy.linalg.solve(columns.T @ columns, held), columns.shape[1]
  last = "interactionError" if strips else "subPlotError"
  parts[last] = total - sum(squares for squares, _ in parts.values()), freedom - sum(count for _, count in parts.values())
  errors = {"mainPlot": errorOfMain, "subPlot": "subPlotError", "interaction": last}
  level, within = numpy.ones(times) / numpy.sqrt(times), _timeContrasts(times)
  smallest = 1.0e-12 * float(numpy.trace(table.T @ table))
  spreads = {name: within.T @ parts[name][0] @ within for name in dict.fromkeys(errors.values())}
  if any(numpy.trace(spread) <= smallest or level @ parts[name][0] @ level <= smallest for name, spread in spreads.items()):
    raise AnalysisError(f"rating '{ratingCode}' over time has no error to test on")
  epsilons = {name: float(numpy.trace(spread) ** 2 / ((times - 1) * numpy.trace(spread @ spread))) for name, spread in spreads.items()}

  def line(source: str, squares: float, count: int, error: str | None, byTime: bool) -> TimeSource:
    if error is None:
      return TimeSource(source=source, degreesOfFreedom=count, sumOfSquares=squares, meanSquare=squares / count)
    errorSquares, errorCount = parts[error][0], parts[error][1] * (times - 1 if byTime else 1)
    errorMean = float(numpy.trace(spreads[error]) if byTime else level @ errorSquares @ level) / errorCount
    statistic, epsilon = squares / count / errorMean, epsilons[error]
    return TimeSource(source=source, degreesOfFreedom=count, sumOfSquares=squares, meanSquare=squares / count, fStatistic=statistic, pValue=fDistributionSurvival(statistic, count, errorCount),
                      adjustedPValue=fDistributionSurvival(statistic, epsilon * count, epsilon * errorCount) if byTime else None)

  lines = [line(name, float(level @ squares @ level), count, errors.get(name), False) for name, (squares, count) in parts.items()]
  overall = len(plots) * float(((table.mean(axis=0) @ within) ** 2).sum())
  lines.append(line("time", overall, times - 1, None if strips else errorOfMain, True))
  lines += [line(f"{name}ByTime", float(numpy.trace(within.T @ squares @ within)), count * (times - 1), errors.get(name), True) for name, (squares, count) in parts.items()]
  rating = package.ratingFor(taken[0].assessmentCode)
  means = {code: table[[plot.treatmentCode == code for plot in plots]].mean(axis=0) for code in codes}
  return OverTimeResult(
    ratingCode=ratingCode, assessmentCodes=[one.assessmentCode for one in taken], transform=rating.transform, transformOffset=rating.transformOffset, plotCount=len(plots), leftOutPlots=[],
    epsilons={f"{name}ByTime": value for name, value in epsilons.items()}, mainPlotFactor=design.mainPlotFactor, subPlotFactor=design.subPlotFactor, table=lines,
    treatments=[TreatmentOverTime(treatmentCode=code, means=[float(value) for value in row]) for code, row in means.items()])


def analyzeOverTime(
  ratingCode: str, package: TrialPackage, layout: TrialLayout, observations: list[Observation],
  missingPlots: MissingPlotPolicy = MissingPlotPolicy.refuse, deviations: Sequence[Deviation] = (),
) -> OverTimeResult:
  """The analysis of a rating over time, as SAS's PROC GLM gives it for REPEATED: blocks and treatments between plots, their interactions with time within."""
  taken = _series(ratingCode, package, observations)
  plots = {plot.plotNumber: plot for plot in layout.plots}
  recorded = _values(taken, package, layout, observations, deviations)
  short = [number for number, values in sorted(recorded.items()) if None in values]
  if short and missingPlots is not MissingPlotPolicy.leastSquares:
    raise missingValuesError(ratingCode, [(number, plots[number].treatmentCode, plots[number].block) for number in short], (
      "a plot counts over time only with every rating, and the setting analysis.missingPlots is not 'leastSquares', which leaves out those without"), {},
      "analysis.why.everyRatingOverTime")
  kept = [plots[number] for number in sorted(recorded) if number not in short]
  codes = package.analysedTreatmentCodes(taken[0].assessmentCode)
  table = numpy.empty((len(kept), len(taken)))
  for column, assessment in enumerate(taken):
    table[:, column] = onAnalysedScale(assessment.assessmentCode, package.ratingFor(assessment.assessmentCode), [recorded[plot.plotNumber][column] for plot in kept])

  if layout.designType.hasStrata:
    return _strataOverTime(ratingCode, package, layout, taken, kept, short, codes, table)
  size = layout.replications
  terms = {"treatment": codedColumns([(len(codes), numpy.array([codes.index(plot.treatmentCode) for plot in kept], dtype=int))])}
  if layout.designType is not DesignType.crd:
    terms = {"block": codedColumns([(size, numpy.array([plot.block - 1 for plot in kept], dtype=int))])} | terms
  if layout.designType is DesignType.latinSquare:
    terms = {"block": terms["block"], "column": codedColumns([(size, numpy.array([plot.positionInBlock - 1 for plot in kept], dtype=int))]), "treatment": terms["treatment"]}
  if layout.designType is DesignType.alphaLattice:
    terms = blockColumns(kept, size, layout.incompleteBlocks) | {"treatment": terms["treatment"]}
  if layout.designType is DesignType.rowColumn:
    terms = placeColumns(kept, size) | {"treatment": terms["treatment"]}
  design, columns, at = numpy.ones((len(kept), 1)), {"time": slice(0, 1)}, 1
  for name, coded in terms.items():
    design, columns[name], at = numpy.hstack([design, coded]), slice(at, at + coded.shape[1]), at + coded.shape[1]
  if len(kept) <= at or numpy.linalg.matrix_rank(design) != at:
    raise AnalysisError(f"rating '{ratingCode}' over time is not estimable: {len(kept)} plots have every rating, and the model takes {at} of them")
  inverse = numpy.linalg.inv(design.T @ design)
  coefficients = inverse @ design.T @ table
  residuals = table - design @ coefficients
  between, freedom, times = residuals.T @ residuals, len(kept) - at, len(taken)

  def explained(name: str) -> numpy.ndarray:
    own = coefficients[columns[name]]
    return own.T @ numpy.linalg.solve(inverse[columns[name], columns[name]], own)

  level = numpy.ones(times) / numpy.sqrt(times)
  # Any orthonormal contrasts among the ratings give the same sums of squares and the same epsilon.
  within = _timeContrasts(times)
  spread = within.T @ between @ within
  if numpy.trace(spread) <= 1.0e-12 * numpy.trace(table.T @ table) or level @ between @ level <= 1.0e-12 * numpy.trace(table.T @ table):
    raise AnalysisError(f"rating '{ratingCode}' over time has no error to test on")
  epsilon = float(numpy.trace(spread) ** 2 / ((times - 1) * numpy.trace(spread @ spread)))
  plotError, timeError = float(level @ between @ level) / freedom, float(numpy.trace(spread)) / (freedom * (times - 1))

  def line(source: str, squares: float, count: int, error: tuple[float, int] | None, adjusted: bool = False) -> TimeSource:
    meanSquare = squares / count
    if error is None:
      return TimeSource(source=source, degreesOfFreedom=count, sumOfSquares=squares, meanSquare=meanSquare)
    statistic, (_, errorFreedom) = meanSquare / error[0], error
    return TimeSource(
      source=source, degreesOfFreedom=count, sumOfSquares=squares, meanSquare=meanSquare, fStatistic=statistic,
      pValue=fDistributionSurvival(statistic, count, errorFreedom),
      adjustedPValue=fDistributionSurvival(statistic, epsilon * count, epsilon * errorFreedom) if adjusted else None)

  lines = []
  for name in terms:
    count = columns[name].stop - columns[name].start
    lines.append(line(name, float(level @ explained(name) @ level), count, (plotError, freedom) if name == "treatment" else None))
  lines.append(line("plotError", plotError * freedom, freedom, None))
  inTime = (timeError, freedom * (times - 1))
  lines.append(line("time", float(numpy.trace(within.T @ explained("time") @ within)), times - 1, inTime, True))
  for name in terms:
    count = (columns[name].stop - columns[name].start) * (times - 1)
    lines.append(line(f"{name}ByTime", float(numpy.trace(within.T @ explained(name) @ within)), count, inTime if name == "treatment" else None, name == "treatment"))
  lines.append(line("timeError", timeError * inTime[1], inTime[1], None))
  means = coefficients[0] + codedColumns([(len(codes), numpy.arange(len(codes)))]) @ coefficients[columns["treatment"]]
  rating = package.ratingFor(taken[0].assessmentCode)
  return OverTimeResult(
    ratingCode=ratingCode, assessmentCodes=[one.assessmentCode for one in taken], transform=rating.transform, transformOffset=rating.transformOffset, plotCount=len(kept),
    leftOutPlots=short, epsilons={"timeError": epsilon}, table=lines, treatments=[TreatmentOverTime(treatmentCode=code, means=[float(value) for value in row]) for code, row in zip(codes, means)])


def areaCode(ratingCode: str) -> str:
  return f"{ratingCode}:area"


def areaUnderCurve(
  ratingCode: str, package: TrialPackage, layout: TrialLayout, observations: list[Observation], deviations: Sequence[Deviation] = (),
) -> tuple[TrialPackage, list[Observation]]:
  """The trial with one assessment, `areaCode`: each plot's area under its values over the days between them, by the trapezoidal rule. A plot without
  every rating has none."""
  taken = _series(ratingCode, package, observations)
  undated = [one.assessmentCode for one in taken if one.date is None]
  if undated:
    raise AnalysisError(f"the area under the curve needs the day of every rating; assessment(s) {', '.join(undated)} have none")
  days = [(one.date - taken[0].date) / datetime.timedelta(days=1) for one in taken]
  if len(set(days)) != len(days):
    raise AnalysisError(f"rating '{ratingCode}' was taken twice on one day, and an area lies between days")
  rating = package.ratingFor(taken[0].assessmentCode)
  derived = package.model_copy(update={
    "ratings": [rating.model_copy(update={
      "ratingCode": areaCode(ratingCode), "unit": f"{rating.unit or '1'} x d", "minValue": None, "maxValue": None, "scoreMeanings": None, "transform": Transform.none,
      "transformOffset": 0.0, "measurementKind": MeasurementKind.unspecified})],
    "assessments": [Assessment(assessmentCode=areaCode(ratingCode), ratingCode=areaCode(ratingCode), untreatedCheck=taken[0].untreatedCheck)]})
  areas = []
  for number, values in _values(taken, package, layout, observations, deviations).items():
    if None not in values:
      areas.append(Observation(plotNumber=number, assessmentCode=areaCode(ratingCode), value=sum(
        (values[index] + values[index + 1]) / 2 * (days[index + 1] - days[index]) for index in range(len(days) - 1))))
  return derived, areas
