# SPDX-License-Identifier: Apache-2.0
"""Linear mixed models: blocks and whole plots as random effects, their variances by REML, tests with Satterthwaite's degrees of freedom."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

import numpy

from openfurrow.analysis.anova import AnalysisError
from openfurrow.analysis.distributions import fDistributionSurvival

steps = 200


@dataclass(frozen=True)
class MixedFit:
  """The fixed effects at the REML estimates of the variances; a variance estimated at its limit of 0 has no part in the degrees of freedom."""

  coefficients: numpy.ndarray
  covariance: numpy.ndarray
  variances: numpy.ndarray
  derivatives: list[numpy.ndarray]
  variancesCovariance: numpy.ndarray
  deviance: float

  def estimate(self, contrast: numpy.ndarray) -> tuple[float, float, float]:
    """A combination of the fixed effects, its standard error and degrees of freedom."""
    variance = float(contrast @ self.covariance @ contrast)
    slopes = numpy.array([float(contrast @ derivative @ contrast) for derivative in self.derivatives])
    return float(contrast @ self.coefficients), math.sqrt(variance), 2.0 * variance ** 2 / float(slopes @ self.variancesCovariance @ slopes)

  def differences(self, rows: numpy.ndarray) -> tuple[numpy.ndarray, numpy.ndarray, numpy.ndarray]:
    """Every combination less every other: the estimates, their standard errors and their degrees of freedom."""
    def between(matrix: numpy.ndarray) -> numpy.ndarray:
      held = rows @ matrix @ rows.T
      own = numpy.diag(held)
      return own[:, None] + own[None, :] - 2.0 * held

    estimates, variances = rows @ self.coefficients, between(self.covariance)
    numpy.fill_diagonal(variances, numpy.nan)
    slopes = numpy.stack([between(derivative) for derivative in self.derivatives], axis=-1)
    freedoms = 2.0 * variances ** 2 / numpy.einsum("ijk,kl,ijl->ij", slopes, self.variancesCovariance, slopes)
    return estimates[:, None] - estimates[None, :], numpy.sqrt(variances), freedoms

  def test(self, contrasts: numpy.ndarray) -> tuple[float, int, float, float]:
    """F of several combinations together, its degrees of freedom and P, as Fai and Cornelius (1996) approximate the denominator."""
    sizes, axes = numpy.linalg.eigh(contrasts @ self.covariance @ contrasts.T)
    held = sizes > 1.0e-10 * sizes[-1]
    apart = axes[:, held].T @ contrasts
    statistics, freedoms = [], []
    for row in apart:
      value, standardError, freedom = self.estimate(row)
      statistics.append((value / standardError) ** 2)
      freedoms.append(freedom)
    count = len(statistics)
    statistic = sum(statistics) / count
    if count == 1:
      denominator = freedoms[0]
    else:
      expected = sum(freedom / (freedom - 2.0) for freedom in freedoms if freedom > 2.0)
      if expected <= count:
        raise AnalysisError("too few degrees of freedom are left to test the fixed effects")
      denominator = 2.0 * expected / (expected - count)
    return statistic, count, denominator, fDistributionSurvival(statistic, count, denominator)


class _Moments:
  """What REML needs of the data at given variances, all from cross products as large as the effects are many."""

  def __init__(self, fixed: numpy.ndarray, random: Sequence[numpy.ndarray], values: numpy.ndarray) -> None:
    self.count, self.fixedCount = fixed.shape
    self.places, at = [], 0
    for columns in random:
      self.places.append(slice(at, at + columns.shape[1]))
      at += columns.shape[1]
    # The values are taken about their mean, which the fixed effects hold anyway.
    self.level = float(values.mean())
    whole = numpy.hstack([fixed, (values - self.level)[:, None], *random])
    self.products = whole.T @ whole
    self.randomCount = at

  def at(self, variances: numpy.ndarray) -> _State:
    p, error = self.fixedCount, variances[-1]
    ratio = numpy.zeros(self.randomCount)
    for place, variance in zip(self.places, variances):
      ratio[place] = math.sqrt(variance / error)
    kept = self.products[:, p + 1:] * ratio
    inner = numpy.eye(self.randomCount) + ratio[:, None] * self.products[p + 1:, p + 1:] * ratio[None, :]
    triangle = numpy.linalg.cholesky(inner)
    half = numpy.linalg.solve(triangle, kept.T)
    inverse = (self.products - half.T @ half) / error
    information = inverse[:p, :p]
    covariance = numpy.linalg.inv(information)
    rest = inverse[p:, p:] - inverse[p:, :p] @ covariance @ inverse[:p, p:]
    logarithm = self.count * math.log(error) + 2.0 * float(numpy.log(numpy.diag(triangle)).sum()) + float(numpy.linalg.slogdet(information)[1])
    return _State(self, variances, inverse, covariance, float(rest[0, 0]), rest[1:, 0], rest[1:, 1:], logarithm + float(rest[0, 0]))


@dataclass(frozen=True)
class _State:
  moments: _Moments
  variances: numpy.ndarray
  inverse: numpy.ndarray
  covariance: numpy.ndarray
  square: float
  shares: numpy.ndarray
  spread: numpy.ndarray
  deviance: float

  def slopes(self) -> tuple[numpy.ndarray, numpy.ndarray, numpy.ndarray]:
    """The gradient of the restricted likelihood, its expected information and its observed information, for each variance and the error's last."""
    places, variances, error = self.moments.places, self.variances, self.variances[-1]
    freedom = self.moments.count - self.moments.fixedCount
    k = len(places)
    shares = [self.shares[place] for place in places]
    crossed = [[self.spread[one, other] for other in places] for one in places]
    own = [float(numpy.trace(crossed[index][index])) for index in range(k)]
    squares = [float(share @ share) for share in shares]
    ofError = (freedom - sum(variances[index] * own[index] for index in range(k))) / error
    squareOfError = (self.square - sum(variances[index] * squares[index] for index in range(k))) / error
    twice = [(own[index] - sum(variances[other] * float((crossed[index][other] ** 2).sum()) for other in range(k))) / error for index in range(k)]
    twiceShares = [(shares[index] - sum(variances[other] * crossed[index][other] @ shares[other] for other in range(k))) / error for index in range(k)]
    traces, quadratics = numpy.empty((k + 1, k + 1)), numpy.empty((k + 1, k + 1))
    for one in range(k):
      for other in range(k):
        traces[one, other] = float((crossed[one][other] ** 2).sum())
        quadratics[one, other] = float(shares[one] @ crossed[one][other] @ shares[other])
      traces[one, k] = traces[k, one] = twice[one]
      quadratics[one, k] = quadratics[k, one] = float(shares[one] @ twiceShares[one])
    traces[k, k] = (ofError - sum(variances[index] * twice[index] for index in range(k))) / error
    quadratics[k, k] = (squareOfError - sum(variances[index] * quadratics[index, k] for index in range(k))) / error
    gradient = 0.5 * (numpy.array([*squares, squareOfError]) - numpy.array([*own, ofError]))
    return gradient, 0.5 * traces, quadratics - 0.5 * traces

  def derivatives(self) -> list[numpy.ndarray]:
    """How the fixed effects' covariance changes with each variance."""
    p, places = self.moments.fixedCount, self.moments.places
    parts = [self.inverse[:p, p + 1:][:, place] for place in places]
    grown = [part @ part.T for part in parts]
    grown.append((self.inverse[:p, :p] - sum((variance * part for variance, part in zip(self.variances, grown)), numpy.zeros((p, p)))) / self.variances[-1])
    return [self.covariance @ part @ self.covariance for part in grown]


def fitMixed(values: numpy.ndarray, fixed: numpy.ndarray, random: Sequence[numpy.ndarray]) -> MixedFit:
  """Fit fixed effects, of full rank and with a general level first, beside random ones, each given by its indicator columns."""
  if values.size <= fixed.shape[1] or numpy.linalg.matrix_rank(fixed) != fixed.shape[1]:
    raise AnalysisError("the plots present do not let the fixed effects be estimated")
  moments = _Moments(fixed, random, values)
  residuals = values - fixed @ numpy.linalg.lstsq(fixed, values, rcond=None)[0]
  spread = float(residuals @ residuals) / (values.size - fixed.shape[1])
  if spread <= 1.0e-20 * max(1.0, float(values @ values)):
    raise AnalysisError("the fixed effects fit every value exactly; no error is left")
  state = moments.at(numpy.full(len(random) + 1, spread / (len(random) + 1)))
  for _ in range(steps):
    gradient, expected, _ = state.slopes()
    variances = state.variances
    # A variance at 0 that the likelihood pulls below stays there.
    free = numpy.array([variance > 0.0 or slope > 0.0 for variance, slope in zip(variances, gradient)])
    step = numpy.zeros_like(variances)
    step[free] = numpy.linalg.solve(expected[numpy.ix_(free, free)], gradient[free])
    size, following = 1.0, None
    while size > 1.0e-10:
      tried = numpy.maximum(variances + size * step, 0.0)
      tried[-1] = max(tried[-1], variances[-1] * 1.0e-3)
      following = moments.at(tried)
      if following.deviance <= state.deviance + 1.0e-12 * abs(state.deviance):
        break
      size /= 2.0
    moved = float(numpy.abs(following.variances - variances).max())
    state = following
    if moved <= 1.0e-12 * spread:
      break
  else:
    raise AnalysisError("the variances of the random effects could not be estimated")
  _, _, observed = state.slopes()
  held = state.variances > 1.0e-9 * spread
  covariance = numpy.zeros_like(observed)
  covariance[numpy.ix_(held, held)] = numpy.linalg.inv(observed[numpy.ix_(held, held)])
  p = moments.fixedCount
  coefficients = state.covariance @ state.inverse[:p, p]
  coefficients[0] += moments.level
  variances = numpy.where(held, state.variances, 0.0)
  constant = (values.size - p) * math.log(2.0 * math.pi)
  return MixedFit(coefficients=coefficients, covariance=state.covariance, variances=variances, derivatives=state.derivatives(), variancesCovariance=covariance,
                  deviance=state.deviance + constant)
