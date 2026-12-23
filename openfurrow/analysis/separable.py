# SPDX-License-Identifier: Apache-2.0
"""The separable autoregressive error of a field trial: AR1 along the rows and AR1 across them, fitted by residual maximum likelihood.

A field's fertility does not jump from plot to plot; neighbouring plots agree, and the further apart two plots stand the less they agree. This analysis says
how much, with one correlation along the rows and one across them, and estimates the treatments by generalized least squares under that error. The treatments'
standard errors then answer the field as it is, which is what the spatial literature on variety trials (Cullis and Gleeson 1991, Gilmour, Cullis and Verbyla
1997) fits with ASReml and what SpATS answers with splines. The correlations are profiled: for any pair the error variance has a closed form, so only the two
correlations are searched, over a grid and then by golden sections, which is deterministic and needs nothing beyond numpy.

Where the plots fill a rectangle of rows and columns that run one after another, the error is never held as the correlation of every pair: its inverse is the
Kronecker product of two small tridiagonal matrices, each written in closed form, and its determinant the sum of their two determinants, so a solve costs two
small multiplications instead of one large factorization. A rectangle with some cells empty - a trial with a few gaps - is reached from the whole rectangle
through those cells alone. The plots of a field that is no rectangle are held pair by pair, which has a limit of a few hundred.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum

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
mostCells = 40000
mostForDegreesOfFreedom = 1200
_mostEmpty = 0.25
_widest = 0.98
_coarse = 7
_passes = 4
_step = 2.0 * _widest / (_coarse - 1)
_tolerance = 1.0e-5
_goldenRatio = (math.sqrt(5.0) - 1.0) / 2.0


class DegreesOfFreedom(str, Enum):
  """How the denominator's degrees of freedom of the treatment test were reached."""

  residual = "residual"
  satterthwaite = "satterthwaite"
  kenwardRoger = "kenwardRoger"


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
  modelColumns: int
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
  treatmentDenominatorDegreesOfFreedom: float
  degreesOfFreedom: DegreesOfFreedom
  scale: float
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
  factor: numpy.ndarray

  @property
  def covariance(self) -> numpy.ndarray:
    """The covariance of the coefficients, from the factored information; numpy's own inverse takes no account of the triangle."""
    unit = numpy.eye(self.factor.shape[0])
    return self.variance * _whitened(self.factor.T, _whitened(self.factor, unit), upper=True)


def correlationMatrix(rows: numpy.ndarray, columns: numpy.ndarray, rowCorrelation: float, columnCorrelation: float) -> numpy.ndarray:
  """How every two plots of the trial agree: the correlation along the rows times the one across them, each to the power of the plots apart."""
  return numpy.power(rowCorrelation, numpy.abs(rows[:, None] - rows[None, :])) * numpy.power(columnCorrelation, numpy.abs(columns[:, None] - columns[None, :]))


@dataclass(frozen=True)
class Grid:
  """The rectangle of rows and columns the plots stand in: where each plot sits in it, and which of its cells hold no plot."""

  rows: int
  columns: int
  places: numpy.ndarray
  empty: numpy.ndarray

  @property
  def cells(self) -> int:
    return self.rows * self.columns


def gridOf(rows: numpy.ndarray, columns: numpy.ndarray) -> Grid | None:
  """The grid the plots fill, where their rows and their columns run one after another; nothing where they do not, which the whole matrix answers instead."""
  held = []
  for places in (rows, columns):
    ordered = numpy.unique(places)
    if ordered.size > 1 and not numpy.allclose(numpy.diff(ordered), 1.0):
      return None
    held.append(ordered)
  downPlaces, acrossPlaces = (numpy.searchsorted(ordered, places) for ordered, places in zip(held, (rows, columns)))
  at = downPlaces * held[1].size + acrossPlaces
  if numpy.unique(at).size != at.size:
    return None
  grid = Grid(held[0].size, held[1].size, at, numpy.setdiff1d(numpy.arange(held[0].size * held[1].size), at))
  return grid if grid.cells <= mostCells and grid.empty.size <= _mostEmpty * grid.cells else None


def inverseAR1(size: int, correlation: float) -> tuple[numpy.ndarray, float]:
  """The inverse of an AR1 correlation matrix, which is tridiagonal and written in closed form, and the logarithm of its determinant."""
  if size == 1:
    return numpy.ones((1, 1)), 0.0
  spread = 1.0 - correlation ** 2
  held = numpy.zeros((size, size))
  numpy.fill_diagonal(held, 1.0 + correlation ** 2)
  held[0, 0] = held[-1, -1] = 1.0
  rest = numpy.arange(size - 1)
  held[rest, rest + 1] = held[rest + 1, rest] = -correlation
  return held / spread, (size - 1) * math.log(spread)


def _overGrid(grid: Grid, down: numpy.ndarray, across: numpy.ndarray, right: numpy.ndarray) -> numpy.ndarray:
  """The inverse of the whole grid's correlation applied to some columns: the two small inverses, one down the rows and one across them."""
  held = numpy.zeros((grid.cells, right.shape[1]))
  held[grid.places] = right
  shaped = held.reshape(grid.rows, grid.columns, right.shape[1])
  return numpy.einsum("ij,jkc,lk->ilc", down, shaped, across, optimize=True).reshape(grid.cells, right.shape[1])


@dataclass(frozen=True)
class _Error:
  """What a pair of correlations makes of the error: how to solve with it, and the logarithm of its determinant."""

  solve: object
  logDeterminant: float


def _errorOverGrid(grid: Grid, rowCorrelation: float, columnCorrelation: float) -> _Error:
  """The error of a field whose plots fill a rectangle, without ever holding every pair of plots in one matrix."""
  down, logDown = inverseAR1(grid.rows, rowCorrelation)
  across, logAcross = inverseAR1(grid.columns, columnCorrelation)
  logWhole = grid.columns * logDown + grid.rows * logAcross
  if grid.empty.size == 0:
    return _Error(lambda right: _overGrid(grid, down, across, right)[grid.places], logWhole)
  # The plots present are a part of the grid: their own inverse follows from the whole grid's through the cells that hold no plot.
  unit = numpy.zeros((grid.cells, grid.empty.size))
  unit[grid.empty, numpy.arange(grid.empty.size)] = 1.0
  shaped = unit.reshape(grid.rows, grid.columns, grid.empty.size)
  columnsOfInverse = numpy.einsum("ij,jkc,lk->ilc", down, shaped, across, optimize=True).reshape(grid.cells, grid.empty.size)
  missing = columnsOfInverse[grid.empty]
  present = columnsOfInverse[grid.places]
  sign, logMissing = numpy.linalg.slogdet(missing)
  if sign <= 0.0:
    raise AnalysisError(f"the correlations {rowCorrelation:.3f} along the rows and {columnCorrelation:.3f} across them describe no field")
  correction = numpy.linalg.solve(missing, present.T)

  def solve(right: numpy.ndarray) -> numpy.ndarray:
    whole = _overGrid(grid, down, across, right)[grid.places]
    return whole - present @ (correction @ right)

  return _Error(solve, logWhole + logMissing)


def _errorOverPairs(down: numpy.ndarray, across: numpy.ndarray, rowCorrelation: float, columnCorrelation: float) -> _Error:
  """The error as the correlation of every pair of plots, factored whole; the answer for a field the plots do not fill a rectangle of."""
  correlation = numpy.power(rowCorrelation, down) * numpy.power(columnCorrelation, across)
  try:
    factor = numpy.linalg.cholesky(correlation)
  except numpy.linalg.LinAlgError as error:
    raise AnalysisError(f"the correlations {rowCorrelation:.3f} along the rows and {columnCorrelation:.3f} across them describe no field") from error
  logDeterminant = 2.0 * float(numpy.log(numpy.diagonal(factor)).sum())
  return _Error(lambda right: _whitened(factor.T, _whitened(factor, right), upper=True), logDeterminant)


def _whitened(factor: numpy.ndarray, right: numpy.ndarray, upper: bool = False) -> numpy.ndarray:
  """The solution of L X = B for a triangular L, row by row; numpy's own solver takes no account of the triangle."""
  held = numpy.array(right, dtype=float)
  size = factor.shape[0]
  for step in range(size):
    index = size - 1 - step if upper else step
    beyond = slice(index + 1, size) if upper else slice(0, index)
    held[index] -= factor[index, beyond] @ held[beyond]
    held[index] /= factor[index, index]
  return held


def _at(values: numpy.ndarray, model: numpy.ndarray, down: numpy.ndarray, across: numpy.ndarray, rowCorrelation: float, columnCorrelation: float,
        scale: float = 0.0, grid: Grid | None = None) -> _Fit:
  """The generalized least squares fit at one pair of correlations, with the residual log-likelihood the error variance is profiled out of."""
  error = _errorOverGrid(grid, rowCorrelation, columnCorrelation) if grid is not None else _errorOverPairs(down, across, rowCorrelation, columnCorrelation)
  solved = error.solve(numpy.hstack([model, values[:, None]]))
  solvedModel, solvedValues = solved[:, :-1], solved[:, -1]
  information = model.T @ solvedModel
  try:
    factor = numpy.linalg.cholesky(information)
  except numpy.linalg.LinAlgError as error:
    raise AnalysisError(f"the model is not estimable under the correlations {rowCorrelation:.3f} and {columnCorrelation:.3f}") from error
  rhs = model.T @ solvedValues
  coefficients = _whitened(factor.T, _whitened(factor, rhs[:, None]), upper=True)[:, 0]
  freedom = values.size - model.shape[1]
  variance = (float(values @ solvedValues) - float(rhs @ coefficients)) / freedom
  logInformation = 2.0 * float(numpy.log(numpy.diagonal(factor)).sum())
  # The determinant is of an orthonormal basis of the model, so that the likelihood does not depend on how the design's columns happen to be coded.
  logLikelihood = -0.5 * (freedom * (math.log(2.0 * math.pi * variance) + 1.0) + error.logDeterminant + logInformation - scale)
  return _Fit(logLikelihood, variance, coefficients, factor)


def _bestCorrelations(values, model, down, across, scale, grid: Grid | None) -> tuple[float, float]:
  """The pair of correlations where the residual likelihood is highest: a grid first, then golden sections along each in turn."""
  likelihood = lambda pair: _at(values, model, down, across, *pair, scale, grid).logLikelihood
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


def errorDerivatives(down: numpy.ndarray, across: numpy.ndarray, rowCorrelation: float, columnCorrelation: float, variance: float) -> list[numpy.ndarray]:
  """How the error changes with each of its three parameters: the variance, the correlation along the rows, and the one across them."""
  correlation = numpy.power(rowCorrelation, down) * numpy.power(columnCorrelation, across)

  def byCorrelation(places: numpy.ndarray, value: float, other: numpy.ndarray) -> numpy.ndarray:
    stepped = numpy.where(places > 0, places * numpy.power(value, numpy.maximum(places - 1.0, 0.0)), 0.0)
    return variance * stepped * other

  return [correlation,
          byCorrelation(down, rowCorrelation, numpy.power(columnCorrelation, across)),
          byCorrelation(across, columnCorrelation, numpy.power(rowCorrelation, down))]


def contrastGradient(row: numpy.ndarray, covariance: numpy.ndarray, weighted: numpy.ndarray, changes: Sequence[numpy.ndarray]) -> numpy.ndarray:
  """How the variance of one contrast moves with each parameter of the error; `weighted` is the model under the inverse of that error."""
  held = covariance @ (weighted.T @ row if row.size == weighted.shape[0] else row)
  return numpy.array([float((weighted @ held) @ one @ (weighted @ held)) for one in changes])


def satterthwaiteDegreesOfFreedom(model: numpy.ndarray, contrasts: numpy.ndarray, error: numpy.ndarray, changes: Sequence[numpy.ndarray]) -> float | None:
  """The denominator's degrees of freedom of a test of several contrasts, as Giesbrecht and Burns (1985) and Fai and Cornelius (1996) reach them.

  `error` is the inverse of the fitted error and `changes` how that error moves with each of its parameters. The variance of a contrast moves with them too;
  how far the parameters themselves are known is the inverse of the residual information, and the two together give each direction of the test its own degrees
  of freedom, which are then put together as one. Nothing where a direction leaves none to put together. Where the error has one parameter, a variance the
  whole of it is proportional to, this gives the residual degrees of freedom exactly, which is what the test of that case holds it to.
  """
  weighted = error @ model
  information = model.T @ weighted
  covariance = numpy.linalg.inv(information)
  projection = error - weighted @ covariance @ weighted.T
  projected = [projection @ one for one in changes]
  held = numpy.array([[0.5 * float(numpy.einsum("ij,ji->", one, other)) for other in projected] for one in projected])
  if numpy.linalg.matrix_rank(held) != held.shape[0]:
    return None
  spread = numpy.linalg.inv(held)
  shaped = contrasts @ covariance @ contrasts.T
  sizes, directions = numpy.linalg.eigh(shaped)
  rows = directions.T @ contrasts
  summed, counted = 0.0, 0
  for size, row in zip(sizes, rows):
    if size <= 1.0e-12 * max(sizes.max(), 1.0):
      continue
    counted += 1
    gradient = contrastGradient(row, covariance, weighted, changes)
    spreadOfSize = float(gradient @ spread @ gradient)
    if spreadOfSize <= 0.0:
      return None
    freedom = 2.0 * size ** 2 / spreadOfSize
    if freedom <= 2.0:
      return None
    summed += freedom / (freedom - 2.0)
  return 2.0 * summed / (summed - counted) if summed > counted else None


@dataclass(frozen=True)
class Corrected:
  """A test corrected as Kenward and Roger correct it: the statistic scaled, the freedom its denominator has, and the scale itself."""

  statistic: float
  degreesOfFreedom: float
  scale: float
  covariance: numpy.ndarray


def errorSecondDerivatives(
  down: numpy.ndarray, across: numpy.ndarray, rowCorrelation: float, columnCorrelation: float, variance: float,
) -> list[list[numpy.ndarray]]:
  """How each derivative of the error changes again with each parameter; the variance enters the error once, so its own second derivative is nothing."""
  rowPower, columnPower = numpy.power(rowCorrelation, down), numpy.power(columnCorrelation, across)
  stepped = lambda places, value: numpy.where(places > 0, places * numpy.power(value, numpy.maximum(places - 1.0, 0.0)), 0.0)
  bent = lambda places, value: numpy.where(places > 1, places * (places - 1.0) * numpy.power(value, numpy.maximum(places - 2.0, 0.0)), 0.0)
  downStep, acrossStep = stepped(down, rowCorrelation), stepped(across, columnCorrelation)
  nothing = numpy.zeros_like(rowPower)
  return [[nothing, downStep * columnPower, rowPower * acrossStep],
          [downStep * columnPower, variance * bent(down, rowCorrelation) * columnPower, variance * downStep * acrossStep],
          [rowPower * acrossStep, variance * downStep * acrossStep, variance * rowPower * bent(across, columnCorrelation)]]


def kenwardRoger(
  model: numpy.ndarray, contrasts: numpy.ndarray, coefficients: numpy.ndarray, error: numpy.ndarray, changes: Sequence[numpy.ndarray],
  bends: Sequence[Sequence[numpy.ndarray]],
) -> Corrected | None:
  """A test of several contrasts as Kenward and Roger (1997) correct it.

  Their section 2 inflates the covariance of the estimates for the error having been estimated, which a naive generalized least squares takes no account of;
  their section 4 then scales the statistic and gives its denominator the freedom that makes it an F. `error` is the inverse of the fitted error, `changes`
  how that error moves with each of its parameters and `bends` how each of those moves again. Nothing where the information cannot be inverted or where the
  scaling leaves no freedom to speak of.
  """
  weighted = error @ model
  information = model.T @ weighted
  covariance = numpy.linalg.inv(information)
  projection = error - weighted @ covariance @ weighted.T
  count = len(changes)
  held = numpy.array([[0.5 * float(numpy.einsum("ij,ji->", projection @ changes[one], projection @ changes[other])) for other in range(count)]
                      for one in range(count)])
  if numpy.linalg.matrix_rank(held) != count:
    return None
  spread = numpy.linalg.inv(held)
  sides = [weighted.T @ one @ weighted for one in changes]
  middles = [[weighted.T @ changes[one] @ error @ changes[other] @ weighted for other in range(count)] for one in range(count)]
  again = [[weighted.T @ bends[one][other] @ weighted for other in range(count)] for one in range(count)]
  correction = sum(spread[one, other] * (middles[one][other] - sides[one] @ covariance @ sides[other] - 0.25 * again[one][other])
                   for one in range(count) for other in range(count))
  adjusted = covariance + 2.0 * covariance @ correction @ covariance
  rank = contrasts.shape[0]
  estimate = contrasts @ coefficients
  statistic = float(estimate @ numpy.linalg.solve(contrasts @ adjusted @ contrasts.T, estimate)) / rank
  theta = contrasts.T @ numpy.linalg.inv(contrasts @ covariance @ contrasts.T) @ contrasts
  parts = [theta @ covariance @ one @ covariance for one in sides]
  first = sum(spread[one, other] * float(numpy.trace(parts[one])) * float(numpy.trace(parts[other])) for one in range(count) for other in range(count))
  second = sum(spread[one, other] * float(numpy.einsum("ij,ji->", parts[one], parts[other])) for one in range(count) for other in range(count))
  if not 0.0 < second < rank:
    return None
  bulk = (first + 6.0 * second) / (2.0 * rank)
  gap = ((rank + 1.0) * first - (rank + 4.0) * second) / ((rank + 2.0) * second)
  under = 3.0 * rank + 2.0 * (1.0 - gap)
  if under == 0.0:
    return None
  shares = (gap / under, (rank - gap) / under, (rank + 2.0 - gap) / under)
  above, first3, second3 = 1.0 + shares[0] * bulk, 1.0 - shares[1] * bulk, 1.0 - shares[2] * bulk
  if first3 == 0.0 or second3 == 0.0:
    return None
  ratio = ((1.0 - second / rank) / first3) ** 2 * above / second3 / rank
  if rank * ratio <= 1.0:
    return None
  freedom = 4.0 + (rank + 2.0) / (rank * ratio - 1.0)
  scale = 1.0 if abs(freedom - 2.0) < 0.01 else freedom * (1.0 - second / rank) / (freedom - 2.0)
  return Corrected(scale * statistic, freedom, scale, adjusted)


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
  rows = numpy.array([plot.row for plot in held.plots], dtype=float)
  columns = numpy.array([plot.column for plot in held.plots], dtype=float)
  grid = gridOf(rows, columns)
  if grid is None and held.values.size > mostPlots:
    raise AnalysisError(f"the plots of this trial do not fill a rectangle of rows and columns, so every pair of them is held in one matrix, and "
                        f"{held.values.size} plots are more than the {mostPlots} that fits. A nearest-neighbour adjustment or a trend across the field "
                        "answers a trial of this size")
  places = designColumns(package, layout, held)
  treatments = codedColumns([(len(held.treatmentCodes), held.treatmentIndex)])
  model = numpy.hstack([numpy.ones((held.values.size, 1)), *places.values(), treatments])
  if numpy.linalg.matrix_rank(model) != model.shape[1]:
    raise AnalysisError(f"assessment '{assessmentCode}' is not estimable with its missing plots: the plots present do not connect every level with every other")
  down, across = (numpy.zeros((0, 0)), numpy.zeros((0, 0))) if grid is not None else (
    numpy.abs(rows[:, None] - rows[None, :]), numpy.abs(columns[:, None] - columns[None, :]))
  scale = 2.0 * float(numpy.log(numpy.abs(numpy.diagonal(numpy.linalg.qr(model, mode="r")))).sum())
  rowCorrelation, columnCorrelation = _bestCorrelations(held.values, model, down, across, scale, grid)
  fit = _at(held.values, model, down, across, rowCorrelation, columnCorrelation, scale, grid)
  independent = _at(held.values, model, down, across, 0.0, 0.0, scale, grid)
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
  settled, corrected = None, None
  if held.values.size <= mostForDegreesOfFreedom:
    distances = (down, across) if grid is None else (numpy.abs(rows[:, None] - rows[None, :]), numpy.abs(columns[:, None] - columns[None, :]))
    whole = fit.variance * numpy.power(rowCorrelation, distances[0]) * numpy.power(columnCorrelation, distances[1])
    inverse = numpy.linalg.inv(whole)
    changes = errorDerivatives(*distances, rowCorrelation, columnCorrelation, fit.variance)
    corrected = kenwardRoger(model, apart @ contrasts, fit.coefficients, inverse, changes,
                             errorSecondDerivatives(*distances, rowCorrelation, columnCorrelation, fit.variance))
    settled = satterthwaiteDegreesOfFreedom(model, apart @ contrasts, inverse, changes)
  if corrected is not None:
    covariance = contrasts @ corrected.covariance @ contrasts.T
    differences = numpy.array([covariance[one, one] + covariance[other, other] - 2.0 * covariance[one, other]
                               for one in range(count) for other in range(one + 1, count)])
    statistic, settled = corrected.statistic, corrected.degreesOfFreedom
  grandMean = float(means.mean())
  averageDifference = float(numpy.sqrt(differences.mean()))
  return SeparableResult(
    assessmentCode=assessmentCode, designType=layout.designType, transform=rating.transform, transformOffset=rating.transformOffset,
    plotCount=held.values.size, modelColumns=model.shape[1], rowCorrelation=rowCorrelation, columnCorrelation=columnCorrelation, errorVariance=fit.variance,
    logLikelihood=fit.logLikelihood, logLikelihoodIndependent=independent.logLikelihood, likelihoodRatio=ratio,
    likelihoodRatioPValue=chiSquareSurvival(max(ratio, 0.0), 2), grandMean=grandMean,
    coefficientOfVariation=coefficientOfVariation(fit.variance, grandMean),
    treatmentNumeratorDegreesOfFreedom=count - 1, treatmentDenominatorDegreesOfFreedom=settled if settled is not None else float(freedom),
    degreesOfFreedom=DegreesOfFreedom.kenwardRoger if corrected is not None else DegreesOfFreedom.residual if settled is None
    else DegreesOfFreedom.satterthwaite, scale=1.0 if corrected is None else corrected.scale, treatmentFStatistic=statistic,
    treatmentPValue=fDistributionSurvival(statistic, count - 1, settled if settled is not None else freedom),
    means=[SeparableMean(treatmentCode=code, mean=float(mean), standardError=math.sqrt(float(covariance[place, place])), observationCount=held.countOf(place))
           for place, (code, mean) in enumerate(zip(held.treatmentCodes, means))],
    averageStandardErrorOfDifference=averageDifference,
    averageStandardErrorOfDifferenceIndependent=float(numpy.sqrt(plainDifferences.mean())),
    leastSignificantDifference=tCriticalValue(significanceLevel / 2.0, freedom) * averageDifference,
    significanceLevel=significanceLevel, missingPlotPolicy=missingPlots, missingCells=held.missing)
