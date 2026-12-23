# SPDX-License-Identifier: Apache-2.0
"""Quantal bioassay: the probit or logit curve of a count out of a whole over the rates of one product, by maximum likelihood, with the design's blocks taken out."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum

import numpy
from pydantic import BaseModel, ConfigDict

from openfurrow.analysis.anova import plotsWithoutValues, AnalysisError, deviationsExplained, exclusionsFor, numericRating
from openfurrow.analysis.distributions import chiSquareSurvival, inverseNormalCdf, normalCdf, tCriticalValue
from openfurrow.analysis.doseResponse import DoseSeries, doseSeriesOf, effects, fewestRates
from openfurrow.analysis.generalized import countsOf
from openfurrow.analysis.linearModel import codedColumns
from openfurrow.analysis.missingPlots import MissingPlotPolicy
from openfurrow.schema.deviation import Deviation
from openfurrow.schema.layout import PlotAssignment, TrialLayout
from openfurrow.schema.observation import Observation
from openfurrow.schema.trialPackage import DesignType, TrialPackage

# An interval wider than a hundredfold either way says the rate is not known.
_widest = math.log(100.0)


class QuantalLink(str, Enum):
  """Whether a count out of a whole is fitted over the rates, and on which scale."""

  none = "none"
  probit = "probit"
  logit = "logit"


class LethalDose(BaseModel):
  """The rate at which a share of the whole responds, its interval by Fieller's theorem; `withinRates` says whether the trial had lower and higher rates."""

  model_config = ConfigDict(extra="forbid")

  effectPercent: int
  dose: float
  standardError: float
  low: float
  high: float
  withinRates: bool


class QuantalEstimate(BaseModel):
  """A parameter of the fitted line with its standard error and its interval."""

  model_config = ConfigDict(extra="forbid")

  value: float
  standardError: float
  low: float
  high: float


class QuantalCurve(BaseModel):
  """link(share responding) = intercept + slope ln rate, fitted to the counts of one product's rates; the untreated is no part of it."""

  model_config = ConfigDict(extra="forbid")

  product: str
  unit: str
  link: QuantalLink
  treatmentCodes: list[str]
  doses: list[float]
  responded: list[int]
  wholes: list[int]
  plotCount: int
  intercept: QuantalEstimate
  slope: QuantalEstimate
  lethalDoses: list[LethalDose]
  deviance: float
  degreesOfFreedom: int
  deviancePValue: float
  pearson: float
  heterogeneity: float | None


class QuantalResult(BaseModel):
  """The quantal curves of one assessment, a product each, and why a product has none."""

  model_config = ConfigDict(extra="forbid")

  assessmentCode: str
  link: QuantalLink
  significanceLevel: float
  curves: list[QuantalCurve]
  leftOut: dict[str, str]


@dataclass(frozen=True)
class _Fit:
  coefficients: numpy.ndarray
  covariance: numpy.ndarray
  deviance: float
  pearson: float


def _share(link: QuantalLink, linear: numpy.ndarray) -> numpy.ndarray:
  held = numpy.clip(linear, -37.0, 37.0)
  if link is QuantalLink.probit:
    return numpy.array([normalCdf(float(one)) for one in held])
  return 1.0 / (1.0 + numpy.exp(-held))


def _density(link: QuantalLink, linear: numpy.ndarray) -> numpy.ndarray:
  """How fast the share responding changes with the linear predictor."""
  held = numpy.clip(linear, -37.0, 37.0)
  if link is QuantalLink.probit:
    return numpy.exp(-0.5 * held ** 2) / math.sqrt(2.0 * math.pi)
  share = 1.0 / (1.0 + numpy.exp(-held))
  return share * (1.0 - share)


def _quantileOf(link: QuantalLink, share: float) -> float:
  """The linear predictor at which this share responds."""
  return inverseNormalCdf(share) if link is QuantalLink.probit else math.log(share / (1.0 - share))


def fitQuantal(design: numpy.ndarray, responded: numpy.ndarray, wholes: numpy.ndarray, link: QuantalLink) -> _Fit:
  """The maximum likelihood of the binomial with this link, by iterated weighted least squares."""
  share = (responded + 0.5) / (wholes + 1.0)
  linear = numpy.array([_quantileOf(link, float(one)) for one in share])
  held = numpy.zeros(design.shape[1])
  for _ in range(200):
    fitted = _share(link, linear)
    density = _density(link, linear)
    if (density <= 1.0e-12).any():
      raise AnalysisError("the counts leave a rate with no finite estimate on the model's scale")
    weight = wholes * density ** 2 / (fitted * (1.0 - fitted))
    working = linear + (responded / wholes - fitted) / density
    root = numpy.sqrt(weight)
    coefficients, *_ = numpy.linalg.lstsq(design * root[:, None], working * root, rcond=None)
    linear = design @ coefficients
    fitted = _share(link, linear)
    # The deviance is flat around its best, so the estimates themselves say when the steps have stopped moving.
    settled = bool(numpy.all(numpy.abs(coefficients - held) <= 1.0e-12 * (1.0 + numpy.abs(coefficients))))
    held = coefficients
    if settled:
      density = _density(link, linear)
      weight = wholes * density ** 2 / (fitted * (1.0 - fitted))
      information = design.T @ (design * weight[:, None])
      pearson = float(((responded - wholes * fitted) ** 2 / (wholes * fitted * (1.0 - fitted))).sum())
      return _Fit(coefficients, numpy.linalg.inv(information), _deviance(responded, wholes, fitted), pearson)
  raise AnalysisError("the quantal curve did not settle on an estimate")


def _deviance(responded: numpy.ndarray, wholes: numpy.ndarray, fitted: numpy.ndarray) -> float:
  part = lambda seen, expected: numpy.where(seen > 0.0, seen * numpy.log(numpy.where(seen > 0.0, seen, 1.0) / expected), 0.0)
  others = wholes - responded
  return 2.0 * float((part(responded, wholes * fitted) + part(others, wholes * (1.0 - fitted))).sum())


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


def _fieller(ratio: float, slope: float, covariance: numpy.ndarray, critical: float, factor: float) -> tuple[float, float]:
  """The interval of ln(rate) at which a share responds, by Fieller's theorem; `ratio` is that ln(rate)."""
  varianceOfTarget, varianceOfSlope = covariance[0, 0] * factor, covariance[1, 1] * factor
  between = -covariance[0, 1] * factor
  g = critical ** 2 * varianceOfSlope / slope ** 2
  if g >= 1.0:
    raise AnalysisError("the slope is not told from zero, so the rate at which half respond could be any rate at all")
  inside = varianceOfTarget - 2.0 * ratio * between + ratio ** 2 * varianceOfSlope - g * (varianceOfTarget - between ** 2 / varianceOfSlope)
  middle = (ratio - g * between / varianceOfSlope) / (1.0 - g)
  width = critical / (abs(slope) * (1.0 - g)) * math.sqrt(max(inside, 0.0))
  return middle - width, middle + width


def curveFrom(product: str, unit: str, treatmentCodes: Sequence[str], doses: numpy.ndarray, responded: numpy.ndarray, wholes: numpy.ndarray, blocks: numpy.ndarray,
              link: QuantalLink, significanceLevel: float) -> QuantalCurve:
  """The curve through counts out of wholes at rates above zero, the blocks taken out; one row a plot."""
  distinct = sorted(set(doses.tolist()))
  if len(distinct) < fewestRates:
    raise AnalysisError(f"a quantal curve needs {fewestRates} rates above zero with counts, and there are {len(distinct)}")
  design = numpy.column_stack([numpy.ones(doses.size), numpy.log(doses), blocks])
  parameters = design.shape[1]
  freedom = doses.size - parameters
  if freedom < 1:
    raise AnalysisError(f"no degrees of freedom are left: {doses.size} plots have counts, and the curve takes {parameters} of them")
  shares = responded / wholes
  if shares.min() == shares.max():
    raise AnalysisError("the same share responded at every rate, so there is no curve to draw")
  fit = fitQuantal(design, responded, wholes, link)
  slope = float(fit.coefficients[1])
  if slope <= 0.0:
    raise AnalysisError(f"the share responding falls as the rate rises (slope {slope:.3g}), so no rate makes a given share respond")
  deviancePValue = chiSquareSurvival(fit.deviance, freedom)
  # Finney's heterogeneity factor: where the counts vary more than the binomial allows, the variances are multiplied by it and t replaces z.
  heterogeneous = deviancePValue < significanceLevel
  factor = fit.pearson / freedom if heterogeneous else 1.0
  critical = tCriticalValue(significanceLevel / 2.0, freedom) if heterogeneous else inverseNormalCdf(1.0 - significanceLevel / 2.0)
  error = lambda index: math.sqrt(fit.covariance[index, index] * factor)
  estimate = lambda index: QuantalEstimate(value=float(fit.coefficients[index]), standardError=error(index),
                                           low=float(fit.coefficients[index]) - critical * error(index), high=float(fit.coefficients[index]) + critical * error(index))

  def lethal(percent: int) -> LethalDose:
    target = _quantileOf(link, percent / 100.0)
    ratio = (target - float(fit.coefficients[0])) / slope
    turn = numpy.array([-1.0 / slope, -ratio / slope])
    standardError = math.sqrt(max(float(turn @ (fit.covariance[:2, :2] * factor) @ turn), 0.0))
    if critical * standardError > 3.0 * _widest:
      raise AnalysisError("the counts do not tell the curve apart from a flat line; the trial needs more rates where the share responding changes")
    low, high = _fieller(ratio, slope, fit.covariance[:2, :2], critical, factor)
    dose = math.exp(ratio)
    return LethalDose(effectPercent=percent, dose=dose, standardError=dose * standardError, low=math.exp(low), high=math.exp(high),
                      withinRates=distinct[0] <= dose <= distinct[-1])

  return QuantalCurve(
    product=product, unit=unit, link=link, treatmentCodes=list(treatmentCodes), doses=distinct,
    responded=[int(responded[doses == dose].sum()) for dose in distinct], wholes=[int(wholes[doses == dose].sum()) for dose in distinct], plotCount=int(doses.size),
    intercept=estimate(0), slope=estimate(1), lethalDoses=[lethal(percent) for percent in effects],
    deviance=fit.deviance, degreesOfFreedom=freedom, deviancePValue=deviancePValue, pearson=fit.pearson, heterogeneity=factor if heterogeneous else None)


def _curveOf(series: DoseSeries, link: QuantalLink, plots: Sequence[PlotAssignment], held: dict[int, tuple[float, float | None]], designType: DesignType,
             significanceLevel: float) -> QuantalCurve:
  untreated = [plot for plot in plots if series.doses[plot.treatmentCode] == 0.0]
  responding = [plot for plot in untreated if held[plot.plotNumber][0] > 0.0]
  if responding:
    raise AnalysisError(f"the untreated check responded on plots {[plot.plotNumber for plot in responding]}; a natural response is not taken off the rates yet, "
                        f"and a curve fitted as though there were none would say the rates did more than they did")
  treated = [plot for plot in plots if series.doses[plot.treatmentCode] > 0.0]
  return curveFrom(
    series.product, series.unit, [code for code, dose in series.doses.items() if dose > 0.0],
    numpy.array([series.doses[plot.treatmentCode] for plot in treated]), numpy.array([held[plot.plotNumber][0] for plot in treated]),
    numpy.array([held[plot.plotNumber][1] for plot in treated]), _placeColumns(treated, designType), link, significanceLevel)


def shareOn(curve: QuantalCurve, dose: float) -> float:
  """The share the curve says responds at a rate."""
  return float(_share(curve.link, numpy.array([curve.intercept.value + curve.slope.value * math.log(dose)]))[0])


def analyzeQuantal(
  assessmentCode: str, package: TrialPackage, layout: TrialLayout, observations: list[Observation], link: QuantalLink,
  missingPlots: MissingPlotPolicy = MissingPlotPolicy.refuse, deviations: Sequence[Deviation] = (), significanceLevel: float = 0.05,
) -> QuantalResult:
  """The quantal curve of every product the trial gives at three rates or more, from counts out of a whole."""
  if link is QuantalLink.none:
    raise AnalysisError("no quantal curve is asked for: the setting analysis.quantalCurve is 'none'")
  numericRating(assessmentCode, package, "a quantal curve")
  assessment = package.assessmentFor(assessmentCode)
  if assessment.outOf is None:
    raise AnalysisError(f"assessment '{assessmentCode}' is not a count out of a whole, which a quantal curve is fitted to; it is out of no whole")
  if layout.designType.hasStrata:
    raise AnalysisError(f"a {layout.designType.value} design has plots of two sizes, each with an error of its own; a curve takes one error")
  found = doseSeriesOf(package)
  if not found:
    raise AnalysisError(f"no product is given at {fewestRates} rates or more to treatments that are alike in all else")
  excludedBy = exclusionsFor(assessmentCode, package, layout, deviations)
  recorded = countsOf(assessmentCode, package, layout, observations, excludedBy)
  curves, leftOut = [], {}
  for series in found:
    plots = [plot for plot in sorted(layout.plots, key=lambda plot: plot.plotNumber) if plot.treatmentCode in series.doses]
    absent = [plot.plotNumber for plot in plots if plot.plotNumber not in recorded]
    present = [plot for plot in plots if plot.plotNumber in recorded]
    try:
      if absent and missingPlots is MissingPlotPolicy.refuse:
        raise plotsWithoutValues(
          f"plots {absent} have no count, and the setting analysis.missingPlots is 'refuse'" + deviationsExplained(absent, excludedBy),
          "analysis.noCountOnPlots", {"plots": absent}, absent, excludedBy)
      if not present:
        raise AnalysisError("no plot has a count")
      curves.append(_curveOf(series, link, present, recorded, layout.designType, significanceLevel))
    except AnalysisError as error:
      leftOut[f"{series.product} ({series.unit})"] = str(error)
  return QuantalResult(assessmentCode=assessmentCode, link=link, significanceLevel=significanceLevel, curves=curves, leftOut=leftOut)
