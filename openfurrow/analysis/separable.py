# SPDX-License-Identifier: Apache-2.0
"""The separable autoregressive error of a field trial: AR1 along the rows and AR1 across them, fitted by residual maximum likelihood.

A field's fertility does not jump from plot to plot; neighbouring plots agree, and the further apart two plots stand the less they agree. This analysis says
how much, with one correlation along the rows and one across them, and estimates the treatments by generalized least squares under that error. The treatments'
standard errors then answer the field as it is, which is what the spatial literature on variety trials (Cullis and Gleeson 1991, Gilmour, Cullis and Verbyla
1997) fits with ASReml and what SpATS answers with splines. The correlations are profiled: for any pair the error variance has a closed form, so only the two
correlations are searched, over a grid and then by golden sections, which is deterministic and needs nothing beyond numpy.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

import numpy
from pydantic import BaseModel, ConfigDict

from openfurrow.analysis.anova import AnalysisError, TreatmentMean, coefficientOfVariation, measuredRating
from openfurrow.analysis.distributions import chiSquareSurvival, fDistributionSurvival, tCriticalValue
from openfurrow.analysis.linearModel import codedColumns
from openfurrow.analysis.missingPlots import MissingCell, MissingPlotPolicy
from openfurrow.analysis.plotsPresent import plotsPresent
from openfurrow.analysis.spatial import designColumns
from openfurrow.schema.assessment import Transform
from openfurrow.schema.deviation import Deviation
from openfurrow.schema.layout import TrialLayout
from openfurrow.schema.observation import Observation
from openfurrow.schema.trialPackage import DesignType, TrialPackage

mostPlots = 600
_widest = 0.98
_coarse = 7
_passes = 4
_step = 2.0 * _widest / (_coarse - 1)
_tolerance = 1.0e-5
_goldenRatio = (math.sqrt(5.0) - 1.0) / 2.0


class SeparableMean(BaseModel):
  """One treatment's mean under the fitted error, and what that mean is worth."""

  model_config = ConfigDict(extra="forbid")

  treatmentCode: str
  mean: float
  standardError: float
  observationCount: int


class SeparableResult(BaseModel):
  """A trial whose error is correlated along the rows and across them: how much, and what the treatments are under it."""

  model_config = ConfigDict(extra="forbid")

  assessmentCode: str
  designType: DesignType
  transform: Transform
  transformOffset: float
  plotCount: int
  rowCorrelation: float
  columnCorrelation: float
  errorVariance: float
  logLikelihood: float
  logLikelihoodIndependent: float
  likelihoodRatio: float
  likelihoodRatioPValue: float
  grandMean: float
  coefficientOfVariation: float | None
  treatmentNumeratorDegreesOfFreedom: int
  treatmentDenominatorDegreesOfFreedom: int
  treatmentFStatistic: float
  treatmentPValue: float
  means: list[SeparableMean]
  averageStandardErrorOfDifference: float
  averageStandardErrorOfDifferenceIndependent: float
  leastSignificantDifference: float
  significanceLevel: float
  missingPlotPolicy: MissingPlotPolicy
  missingCells: list[MissingCell]


@dataclass(frozen=True)
class _Fit:
  """One pair of correlations and what the model is under them."""

  logLikelihood: float
  variance: float
  coefficients: numpy.ndarray
  covariance: numpy.ndarray
  information: numpy.ndarray


def correlationMatrix(rows: numpy.ndarray, columns: numpy.ndarray, rowCorrelation: float, columnCorrelation: float) -> numpy.ndarray:
  """How every two plots of the trial agree: the correlation along the rows times the one across them, each to the power of the plots apart."""
  return numpy.power(rowCorrelation, numpy.abs(rows[:, None] - rows[None, :])) * numpy.power(columnCorrelation, numpy.abs(columns[:, None] - columns[None, :]))


def _whitened(factor: numpy.ndarray, right: numpy.ndarray) -> numpy.ndarray:
  """The solution of L X = B for a lower triangular L, row by row; numpy's own solver takes no account of the triangle."""
  held = numpy.array(right, dtype=float)
  for index in range(factor.shape[0]):
    held[index] -= factor[index, :index] @ held[:index]
    held[index] /= factor[index, index]
  return held


def _at(values: numpy.ndarray, model: numpy.ndarray, down: numpy.ndarray, across: numpy.ndarray, rowCorrelation: float, columnCorrelation: float,
        scale: float = 0.0) -> _Fit:
  """The generalized least squares fit at one pair of correlations, with the residual log-likelihood the error variance is profiled out of."""
  correlation = numpy.power(rowCorrelation, down) * numpy.power(columnCorrelation, across)
  try:
    factor = numpy.linalg.cholesky(correlation)
  except numpy.linalg.LinAlgError as error:
    raise AnalysisError(f"the correlations {rowCorrelation:.3f} along the rows and {columnCorrelation:.3f} across them describe no field") from error
  whitened = _whitened(factor, numpy.hstack([model, values[:, None]]))
  whitenedModel, whitenedValues = whitened[:, :-1], whitened[:, -1]
  information = whitenedModel.T @ whitenedModel
  coefficients = numpy.linalg.solve(information, whitenedModel.T @ whitenedValues)
  residuals = whitenedValues - whitenedModel @ coefficients
  freedom = values.size - model.shape[1]
  variance = float(residuals @ residuals) / freedom
  logCorrelation = 2.0 * float(numpy.log(numpy.diagonal(factor)).sum())
  _, logInformation = numpy.linalg.slogdet(information)
  # The determinant is of an orthonormal basis of the model, so that the likelihood does not depend on how the design's columns happen to be coded.
  logLikelihood = -0.5 * (freedom * (math.log(2.0 * math.pi * variance) + 1.0) + logCorrelation + float(logInformation) - scale)
  return _Fit(logLikelihood, variance, coefficients, variance * numpy.linalg.inv(information), numpy.linalg.inv(information))


def _bestCorrelations(values, model, down, across, scale) -> tuple[float, float]:
  """The pair of correlations where the residual likelihood is highest: a grid first, then golden sections along each in turn."""
  likelihood = lambda pair: _at(values, model, down, across, *pair, scale).logLikelihood
  places = numpy.linspace(-_widest, _widest, _coarse)
  rowCorrelation, columnCorrelation = max(((float(one), float(other)) for one in places for other in places), key=likelihood)
  for _ in range(_passes):
    moved = 0.0
    for first in (True, False):
      middle = rowCorrelation if first else columnCorrelation
      low, high = max(-_widest, middle - _step), min(_widest, middle + _step)
      while high - low > _tolerance:
        left, right = high - _goldenRatio * (high - low), low + _goldenRatio * (high - low)
        pair = lambda value: (value, columnCorrelation) if first else (rowCorrelation, value)
        if likelihood(pair(left)) >= likelihood(pair(right)):
          high = right
        else:
          low = left
      settled = (low + high) / 2.0
      moved = max(moved, abs(settled - middle))
      rowCorrelation, columnCorrelation = (settled, columnCorrelation) if first else (rowCorrelation, settled)
    if moved <= _tolerance:
      break
  return rowCorrelation, columnCorrelation


def analyzeSeparableAR1(
  assessmentCode: str, package: TrialPackage, layout: TrialLayout, observations: list[Observation],
  missingPlots: MissingPlotPolicy = MissingPlotPolicy.refuse, deviations: Sequence[Deviation] = (), significanceLevel: float = 0.05,
) -> SeparableResult:
  """The trial under an error correlated along the rows and across them, with the treatments estimated under it."""
  rating = measuredRating(assessmentCode, package, "a separable autoregressive error")
  held = plotsPresent(assessmentCode, package, layout, observations, missingPlots, deviations, "a separable autoregressive error")
  without = [plot.plotNumber for plot in held.plots if plot.row is None or plot.column is None]
  if without:
    raise AnalysisError(f"plots {without[:5]} have no row and column; an error of the field is fitted on where the plots stood")
  if held.values.size > mostPlots:
    raise AnalysisError(f"{held.values.size} plots are more than the {mostPlots} this analysis fits: every pair of plots is held in one matrix. "
                        "A nearest-neighbour adjustment or a trend across the field answers a trial of this size")
  places = designColumns(package, layout, held)
  treatments = codedColumns([(len(held.treatmentCodes), held.treatmentIndex)])
  model = numpy.hstack([numpy.ones((held.values.size, 1)), *places.values(), treatments])
  if numpy.linalg.matrix_rank(model) != model.shape[1]:
    raise AnalysisError(f"assessment '{assessmentCode}' is not estimable with its missing plots: the plots present do not connect every level with every other")
  rows = numpy.array([plot.row for plot in held.plots], dtype=float)
  columns = numpy.array([plot.column for plot in held.plots], dtype=float)
  down, across = numpy.abs(rows[:, None] - rows[None, :]), numpy.abs(columns[:, None] - columns[None, :])
  scale = 2.0 * float(numpy.log(numpy.abs(numpy.diagonal(numpy.linalg.qr(model, mode="r")))).sum())
  rowCorrelation, columnCorrelation = _bestCorrelations(held.values, model, down, across, scale)
  fit = _at(held.values, model, down, across, rowCorrelation, columnCorrelation, scale)
  independent = _at(held.values, model, down, across, 0.0, 0.0, scale)
  ratio = 2.0 * (fit.logLikelihood - independent.logLikelihood)
  count = len(held.treatmentCodes)
  at = model.shape[1] - count + 1
  contrasts = numpy.zeros((count, model.shape[1]))
  contrasts[:, 0] = 1.0
  contrasts[:, at:] = codedColumns([(count, numpy.arange(count))])
  means = contrasts @ fit.coefficients
  covariance = contrasts @ fit.covariance @ contrasts.T
  freedom = held.values.size - model.shape[1]
  differences = numpy.array([covariance[one, one] + covariance[other, other] - 2.0 * covariance[one, other]
                             for one in range(count) for other in range(one + 1, count)])
  plain = contrasts @ independent.covariance @ contrasts.T
  plainDifferences = numpy.array([plain[one, one] + plain[other, other] - 2.0 * plain[one, other]
                                  for one in range(count) for other in range(one + 1, count)])
  apart = numpy.zeros((count - 1, count))
  apart[:, 0], apart[numpy.arange(count - 1), numpy.arange(1, count)] = 1.0, -1.0
  spread = apart @ means
  statistic = float(spread @ numpy.linalg.solve(apart @ covariance @ apart.T, spread)) / (count - 1)
  grandMean = float(means.mean())
  averageDifference = float(numpy.sqrt(differences.mean()))
  return SeparableResult(
    assessmentCode=assessmentCode, designType=layout.designType, transform=rating.transform, transformOffset=rating.transformOffset,
    plotCount=held.values.size, rowCorrelation=rowCorrelation, columnCorrelation=columnCorrelation, errorVariance=fit.variance,
    logLikelihood=fit.logLikelihood, logLikelihoodIndependent=independent.logLikelihood, likelihoodRatio=ratio,
    likelihoodRatioPValue=chiSquareSurvival(max(ratio, 0.0), 2), grandMean=grandMean,
    coefficientOfVariation=coefficientOfVariation(fit.variance, grandMean),
    treatmentNumeratorDegreesOfFreedom=count - 1, treatmentDenominatorDegreesOfFreedom=freedom, treatmentFStatistic=statistic,
    treatmentPValue=fDistributionSurvival(statistic, count - 1, freedom),
    means=[SeparableMean(treatmentCode=code, mean=float(mean), standardError=math.sqrt(float(covariance[place, place])), observationCount=held.countOf(place))
           for place, (code, mean) in enumerate(zip(held.treatmentCodes, means))],
    averageStandardErrorOfDifference=averageDifference,
    averageStandardErrorOfDifferenceIndependent=float(numpy.sqrt(plainDifferences.mean())),
    leastSignificantDifference=tCriticalValue(significanceLevel / 2.0, freedom) * averageDifference,
    significanceLevel=significanceLevel, missingPlotPolicy=missingPlots, missingCells=held.missing)
