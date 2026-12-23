# SPDX-License-Identifier: Apache-2.0
"""Dose-response curves: the log-logistic curve of an assessment over the rates of one product, by nonlinear least squares, with the design's blocks taken out."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum

import numpy
from pydantic import BaseModel, ConfigDict

from openfurrow.analysis.anova import plotsWithoutValues, AnalysisError, deviationsExplained, exclusionsFor, numericRating
from openfurrow.analysis.distributions import fDistributionSurvival, tCriticalValue
from openfurrow.analysis.linearModel import codedColumns
from openfurrow.analysis.missingPlots import MissingPlotPolicy
from openfurrow.analysis.plotValues import plotValues
from openfurrow.schema.deviation import Deviation
from openfurrow.schema.layout import PlotAssignment, TrialLayout
from openfurrow.schema.observation import Observation
from openfurrow.schema.treatment import TreatmentLine, TreatmentRole
from openfurrow.schema.trialPackage import DesignType, TrialPackage

fewestRates = 3
effects = (10, 50, 90)
_steepest = 60.0
# An ED50 known to no better than a hundredfold either way is not known.
_widest = math.log(100.0)
_untold = "the values do not tell the curve's parameters apart; the trial needs more rates where the values change"


class DoseResponse(str, Enum):
  """Whether curves are fitted, and with which limits: both free, or the lower one at 0."""

  none = "none"
  fourParameters = "fourParameters"
  threeParameters = "threeParameters"


@dataclass(frozen=True)
class DoseSeries:
  """Treatments that differ in nothing but the rate of one product, with the untreated at 0."""

  product: str
  unit: str
  doses: dict[str, float]


class Estimate(BaseModel):
  """A parameter with its standard error and its interval."""

  model_config = ConfigDict(extra="forbid")

  value: float
  standardError: float
  low: float
  high: float


class EffectiveDose(BaseModel):
  """The rate with a share of the whole effect, its interval found on the logarithmic scale; `withinRates` says whether the trial had lower and higher rates."""

  model_config = ConfigDict(extra="forbid")

  effectPercent: int
  dose: float
  standardError: float
  low: float
  high: float
  withinRates: bool


class DoseCurve(BaseModel):
  """y = lower + (upper - lower) / (1 + exp(slope (ln rate - ln ED50))): a falling curve has a positive slope, a rising one a negative slope."""

  model_config = ConfigDict(extra="forbid")

  product: str
  unit: str
  treatmentCodes: list[str]
  doses: list[float]
  means: list[float]
  plotCount: int
  slope: Estimate
  lowerLimit: Estimate | None
  upperLimit: Estimate
  effectiveDoses: list[EffectiveDose]
  errorSumOfSquares: float
  errorDegreesOfFreedom: int
  effectFStatistic: float
  effectPValue: float
  lackOfFitFStatistic: float | None
  lackOfFitPValue: float | None


class DoseResponseResult(BaseModel):
  """The curves of one assessment, a product each, and why a product has none."""

  model_config = ConfigDict(extra="forbid")

  assessmentCode: str
  model: DoseResponse
  significanceLevel: float
  curves: list[DoseCurve]
  leftOut: dict[str, str]


def doseSeriesOf(package: TrialPackage) -> list[DoseSeries]:
  """Every product given at three rates or more to treatments that are alike in all else."""
  same = lambda line: (line.product, line.rate.unit, line.rateBasis, tuple(sorted(line.applicationCodes)))
  whole = lambda line: (*same(line), line.rate.value)
  groups: dict[tuple, dict[str, TreatmentLine]] = {}
  for treatment in package.treatments:
    for place, line in enumerate(treatment.lines):
      others = tuple(sorted(whole(other) for number, other in enumerate(treatment.lines) if number != place))
      groups.setdefault((same(line), others), {})[treatment.treatmentCode] = line
  untreated = {treatment.treatmentCode: 0.0 for treatment in package.treatments if treatment.role is TreatmentRole.untreatedControl and not treatment.lines}
  return [DoseSeries(product=key[0][0], unit=key[0][1], doses=untreated | {code: line.rate.value for code, line in lines.items()})
          for key, lines in groups.items() if len({line.rate.value for line in lines.values()}) >= fewestRates]


def _share(slope: float, center: float, logDoses: numpy.ndarray) -> numpy.ndarray:
  """How much of the way from the lower limit to the upper one the curve is at each dose; the logarithm of dose 0 is minus infinity."""
  with numpy.errstate(invalid="ignore"):
    exponent = numpy.clip(slope * (logDoses - center), -700.0, 700.0)
  return 1.0 / (1.0 + numpy.exp(exponent))


@dataclass(frozen=True)
class _Fit:
  slope: float
  center: float
  linear: numpy.ndarray
  errorSumOfSquares: float


class _Curve:
  """The values of one series, and the curve through them."""

  def __init__(self, logDoses: numpy.ndarray, values: numpy.ndarray, blocks: numpy.ndarray, free: bool) -> None:
    self.logDoses, self.values, self.blocks, self.free = logDoses, values, blocks, free
    self.parameters = (4 if free else 3) + blocks.shape[1]

  def _columns(self, slope: float, center: float) -> numpy.ndarray:
    share = _share(slope, center, self.logDoses)
    return numpy.column_stack([*([1.0 - share] if self.free else []), share, self.blocks])

  def at(self, slope: float, center: float) -> _Fit:
    """The best limits and block effects for a slope and an ED50."""
    columns = self._columns(slope, center)
    linear, *_ = numpy.linalg.lstsq(columns, self.values, rcond=None)
    residuals = self.values - columns @ linear
    return _Fit(slope, center, linear, float(residuals @ residuals))

  def jacobian(self, fit: _Fit) -> numpy.ndarray:
    """The derivatives of the fitted values by slope, ln ED50, the limits and the block effects."""
    share = _share(fit.slope, fit.center, self.logDoses)
    height = fit.linear[1] - fit.linear[0] if self.free else fit.linear[0]
    between = share * (1.0 - share)
    distance = numpy.where(numpy.isfinite(self.logDoses), self.logDoses - fit.center, 0.0)
    return numpy.column_stack([-height * between * distance, height * between * fit.slope, self._columns(fit.slope, fit.center)])

  def _improved(self, fit: _Fit) -> _Fit:
    """Levenberg and Marquardt's steps from a start, the limits solved anew at each."""
    damping = 1.0e-3
    for _ in range(500):
      jacobian = self.jacobian(fit)
      residuals = self.values - self._columns(fit.slope, fit.center) @ fit.linear
      gradient, curvature = jacobian.T @ residuals, jacobian.T @ jacobian
      step = numpy.linalg.lstsq(curvature + damping * numpy.diag(numpy.maximum(numpy.diag(curvature), 1.0e-12)), gradient, rcond=None)[0][:2]
      tried = self.at(fit.slope + step[0], fit.center + step[1]) if abs(fit.slope + step[0]) < 2.0 * _steepest else None
      if tried is not None and tried.errorSumOfSquares <= fit.errorSumOfSquares:
        gained = fit.errorSumOfSquares - tried.errorSumOfSquares
        fit, damping = tried, max(damping / 10.0, 1.0e-12)
        if gained <= 1.0e-15 * fit.errorSumOfSquares and max(abs(step)) <= 1.0e-10:
          return fit
      else:
        damping *= 10.0
        if damping > 1.0e12:
          return fit
    return fit

  def fitted(self) -> _Fit:
    """The least squares over a grid of starts, the best of them improved; a curve the values do not draw is refused."""
    given = self.logDoses[numpy.isfinite(self.logDoses)]
    centers = numpy.linspace(given.min() - 1.0, given.max() + 1.0, 21)
    slopes = [sign * size for size in (0.3, 0.6, 1.0, 1.7, 3.0, 5.0, 9.0) for sign in ((1.0, -1.0) if not self.free else (1.0,))]
    starts = sorted((self.at(slope, center) for slope in slopes for center in centers), key=lambda fit: fit.errorSumOfSquares)
    best = min((self._improved(start) for start in starts[:6]), key=lambda fit: fit.errorSumOfSquares)
    if self.free and best.linear[1] < best.linear[0]:
      best = self.at(-best.slope, best.center)
    if abs(best.slope) >= _steepest:
      raise AnalysisError("the whole effect falls between two neighboring rates, so the curve between them is not told; the trial needs rates in between")
    if not given.min() - 3.0 <= best.center <= given.max() + 3.0:
      raise AnalysisError("the values do not bend over the rates given, so half of the effect lies far beyond them")
    return best


def _placeColumns(plots: Sequence[PlotAssignment], designType: DesignType) -> numpy.ndarray:
  """The blocks of the design, or the rows and columns of a square, as effects that add up to nothing."""
  keys = {DesignType.crd: [], DesignType.latinSquare: [lambda plot: plot.block, lambda plot: plot.positionInBlock],
          DesignType.alphaLattice: [lambda plot: (plot.block, plot.incompleteBlock)]}.get(designType, [lambda plot: plot.block])
  columns = [numpy.empty((len(plots), 0))]
  for key in keys:
    levels = {level: index for index, level in enumerate(sorted({key(plot) for plot in plots}))}
    if len(levels) > 1:
      columns.append(codedColumns([(len(levels), numpy.array([levels[key(plot)] for plot in plots]))]))
  return numpy.hstack(columns)


def _errorOf(columns: numpy.ndarray, values: numpy.ndarray) -> tuple[float, int]:
  """The error sum of squares of a linear model and its degrees of freedom."""
  fitted, _, rank, _ = numpy.linalg.lstsq(columns, values, rcond=None)
  residuals = values - columns @ fitted
  return float(residuals @ residuals), int(values.size - rank)


def _curveOf(series: DoseSeries, model: DoseResponse, plots: Sequence[PlotAssignment], values: numpy.ndarray, designType: DesignType, significanceLevel: float) -> DoseCurve:
  doses = numpy.array([series.doses[plot.treatmentCode] for plot in plots])
  distinct = sorted(set(doses.tolist()))
  free = model is DoseResponse.fourParameters
  if len(distinct) < (4 if free else 3):
    raise AnalysisError(f"a curve of {4 if free else 3} parameters needs as many rates with values, the untreated among them, and there are {len(distinct)}")
  blocks = _placeColumns(plots, designType)
  with numpy.errstate(divide="ignore"):
    curve = _Curve(numpy.log(doses), values, blocks, free)
  freedom = values.size - curve.parameters
  if freedom < 1:
    raise AnalysisError(f"no degrees of freedom are left for error: {values.size} plots have values, and the curve takes {curve.parameters} of them")
  ones = numpy.ones((values.size, 1))
  flat, flatFreedom = _errorOf(numpy.hstack([ones, blocks]), values)
  if flat <= 1.0e-20 * float(values @ values):
    raise AnalysisError("all plots have the same value")
  pure, pureFreedom = _errorOf(numpy.hstack([(doses[:, None] == numpy.array(distinct)).astype(float), blocks]), values)
  if flat - pure <= 1.0e-12 * flat:
    raise AnalysisError("the rates make no difference at all: the values are the same at every rate, so there is no curve to draw")
  fit = curve.fitted()
  jacobian = curve.jacobian(fit)
  scale = numpy.sqrt((jacobian ** 2).sum(axis=0))
  if (scale == 0.0).any() or numpy.linalg.matrix_rank(jacobian / scale, tol=1.0e-7) < curve.parameters:
    raise AnalysisError(_untold)
  if fit.errorSumOfSquares <= 1.0e-18 * flat:
    raise AnalysisError("the curve leaves no error, so nothing can be tested")
  variance = fit.errorSumOfSquares / freedom
  effectF = (flat - fit.errorSumOfSquares) / (flatFreedom - freedom) / variance
  effectP = fDistributionSurvival(effectF, flatFreedom - freedom, freedom)
  if effectP > significanceLevel:
    raise AnalysisError(f"the rates make no difference that could not be chance (F = {effectF:.2f}, P = {effectP:.4f}), so there is no curve to draw")
  covariance = numpy.linalg.inv((jacobian / scale).T @ (jacobian / scale)) / numpy.outer(scale, scale) * variance
  error = lambda index: math.sqrt(covariance[index, index])
  critical, given = tCriticalValue(significanceLevel / 2.0, freedom), [dose for dose in distinct if dose > 0.0]
  if critical * error(1) > _widest:
    raise AnalysisError(_untold)

  def effective(percent: int) -> EffectiveDose:
    odds = math.log(percent / (100.0 - percent))
    logDose = fit.center + odds / abs(fit.slope)
    turn = -odds * math.copysign(1.0, fit.slope) / fit.slope ** 2
    logError = math.sqrt(max(covariance[1, 1] + turn ** 2 * covariance[0, 0] + 2.0 * turn * covariance[0, 1], 0.0))
    if critical * logError > 3.0 * _widest:
      raise AnalysisError(_untold)
    dose = math.exp(logDose)
    return EffectiveDose(effectPercent=percent, dose=dose, standardError=dose * logError, low=dose * math.exp(-critical * logError), high=dose * math.exp(critical * logError),
                         withinRates=given[0] <= dose <= given[-1])

  estimate = lambda value, index: Estimate(value=float(value), standardError=error(index), low=float(value) - critical * error(index), high=float(value) + critical * error(index))
  limits = [estimate(fit.linear[place], 2 + place) for place in range(2 if free else 1)]
  lack = None
  if pureFreedom >= 1 and freedom > pureFreedom and pure > 1.0e-18 * flat:
    lack = max(fit.errorSumOfSquares - pure, 0.0) / (freedom - pureFreedom) / (pure / pureFreedom)
  return DoseCurve(
    product=series.product, unit=series.unit, treatmentCodes=list(series.doses), doses=distinct, means=[float(values[doses == dose].mean()) for dose in distinct], plotCount=values.size,
    slope=estimate(fit.slope, 0), lowerLimit=limits[0] if free else None, upperLimit=limits[-1], effectiveDoses=[effective(percent) for percent in effects],
    errorSumOfSquares=fit.errorSumOfSquares, errorDegreesOfFreedom=freedom, effectFStatistic=effectF, effectPValue=effectP,
    lackOfFitFStatistic=lack, lackOfFitPValue=None if lack is None else fDistributionSurvival(lack, freedom - pureFreedom, pureFreedom))


def valueOn(curve: DoseCurve, dose: float) -> float:
  """The curve's value at a dose."""
  low = 0.0 if curve.lowerLimit is None else curve.lowerLimit.value
  center = math.log(next(one.dose for one in curve.effectiveDoses if one.effectPercent == 50))
  with numpy.errstate(divide="ignore"):
    return low + (curve.upperLimit.value - low) * float(_share(curve.slope.value, center, numpy.log(numpy.array([dose])))[0])


def analyzeDoseResponse(
  assessmentCode: str, package: TrialPackage, layout: TrialLayout, observations: list[Observation], model: DoseResponse, missingPlots: MissingPlotPolicy = MissingPlotPolicy.refuse,
  deviations: Sequence[Deviation] = (), significanceLevel: float = 0.05,
) -> DoseResponseResult:
  """The curve of every product the trial gives at three rates or more, on the scale the values were recorded on."""
  numericRating(assessmentCode, package, "a dose-response curve")
  if layout.designType.hasStrata:
    raise AnalysisError(f"a {layout.designType.value} design has plots of two sizes, each with an error of its own; a curve takes one error")
  found = doseSeriesOf(package)
  if not found:
    raise AnalysisError(f"no product is given at {fewestRates} rates or more to treatments that are alike in all else")
  excludedBy = exclusionsFor(assessmentCode, package, layout, deviations)
  recorded = {number: value for number, value in plotValues(assessmentCode, package, observations, excludedBy).items() if value is not None}
  curves, leftOut = [], {}
  for series in found:
    plots = [plot for plot in sorted(layout.plots, key=lambda plot: plot.plotNumber) if plot.treatmentCode in series.doses]
    absent = [plot.plotNumber for plot in plots if plot.plotNumber not in recorded]
    present = [plot for plot in plots if plot.plotNumber in recorded]
    try:
      if absent and missingPlots is MissingPlotPolicy.refuse:
        raise plotsWithoutValues(
          f"plots {absent} have no value, and the setting analysis.missingPlots is 'refuse'" + deviationsExplained(absent, excludedBy),
          "analysis.noValueOnPlots", {"plots": absent}, absent, excludedBy)
      if not present:
        raise AnalysisError("no plot has a value")
      curves.append(_curveOf(series, model, present, numpy.array([float(recorded[plot.plotNumber]) for plot in present]), layout.designType, significanceLevel))
    except AnalysisError as error:
      leftOut[f"{series.product} ({series.unit})"] = str(error)
  return DoseResponseResult(assessmentCode=assessmentCode, model=model, significanceLevel=significanceLevel, curves=curves, leftOut=leftOut)
