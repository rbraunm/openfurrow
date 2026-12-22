# SPDX-License-Identifier: Apache-2.0
"""The multivariate t distribution over a cube around 0, for correlations of a few shared factors.

Comparisons with one check share the check's error, and where plots are missing in blocks a little more: their correlations are a diagonal part plus
products of a few factors. Given the factors the comparisons are independent, so the probability is a mean over the factors and the error's estimate
alone. It is taken on rank-1 lattices whose generators are built one coordinate after the other (Nuyens and Cools, Mathematics of Computation 75, 2006,
903-920), folded by the tent map (Hickernell 2002). The lattices are fixed, so the same input gives the same figure on every machine.
"""

from __future__ import annotations

import functools
import math

import numpy

from openfurrow.analysis.distributions import tCriticalValue

latticeSizes = (2039, 8191, 32749, 131071, 524287)
agreement = 5.0e-5
_reach, _step = 9.0, 1.0 / 512.0
_places = numpy.arange(-_reach, _reach + _step / 2, _step)


@functools.cache
def _normalTable() -> tuple[numpy.ndarray, numpy.ndarray]:
  return numpy.array([0.5 * math.erfc(-place / math.sqrt(2.0)) for place in _places]), numpy.exp(-0.5 * _places ** 2) / math.sqrt(2.0 * math.pi)


def _normalCdf(x: numpy.ndarray) -> numpy.ndarray:
  """Phi at every x, by cubic interpolation between values and slopes; exact to 1e-14."""
  held, slopes = _normalTable()
  place = (numpy.clip(x, -_reach, _reach - 1.0e-9) + _reach) / _step
  index = place.astype(int)
  t = place - index
  low, high = held[index], held[index + 1]
  return numpy.clip((1 + 2 * t) * (1 - t) ** 2 * low + t * t * (3 - 2 * t) * high + _step * t * (1 - t) * ((1 - t) * slopes[index] - t * slopes[index + 1]), 0.0, 1.0)


def _normalQuantile(p: numpy.ndarray) -> numpy.ndarray:
  held, _ = _normalTable()
  x = numpy.interp(p, held, _places)
  for _ in range(2):
    x -= numpy.clip((_normalCdf(x) - p) * math.sqrt(2.0 * math.pi) * numpy.exp(0.5 * x * x), -_step, _step)
  return x


def _spreads(u: numpy.ndarray, degreesOfFreedom: float) -> numpy.ndarray:
  """The quantiles of s, the ratio of an error estimate to the true one: s squared times the degrees of freedom is chi square."""
  end = 1.0 + 9.0 / math.sqrt(degreesOfFreedom)
  s = numpy.linspace(0.0, max(end, 3.0), 200001)
  logarithm = (degreesOfFreedom - 1.0) * numpy.log(s[1:]) - 0.5 * degreesOfFreedom * (s[1:] ** 2 - 1.0)
  density = numpy.concatenate([[0.0], numpy.exp(logarithm - logarithm.max())])
  below = numpy.concatenate([[0.0], numpy.cumsum(0.5 * (density[1:] + density[:-1]))])
  return numpy.interp(u * below[-1], below, s)


@functools.lru_cache(maxsize=16)
def generators(size: int, count: int) -> tuple[int, ...]:
  """The first `count` generators of a lattice of a prime number of points, each the best that can follow those before it."""
  factors = [divisor for divisor in range(2, size) if (size - 1) % divisor == 0 and all(divisor % smaller for smaller in range(2, int(divisor ** 0.5) + 1))]
  root = next(one for one in range(2, size) if all(pow(one, (size - 1) // factor, size) != 1 for factor in factors))
  # In the order of the powers of a primitive root, every generator's column is a rotation of one and the same.
  powers = [1]
  for _ in range(size - 2):
    powers.append(powers[-1] * root % size)
  order = numpy.array(powers)
  places = order / size
  kernel = places * places - places + 1.0 / 6.0
  transformed = numpy.fft.rfft(kernel)
  held, found = numpy.ones(size - 1), []
  for index in range(count):
    # The sums over the points for a generator root^k are the correlation of what is held with the kernel at a shift of k.
    sums = numpy.fft.irfft(transformed * numpy.conj(numpy.fft.rfft(held)), size - 1)
    shift = int(numpy.argmin(numpy.round(sums, 9)))
    found.append(int(order[shift]))
    held = held * (1.0 + 2.0 * math.pi ** 2 / (index + 1) ** 2 * numpy.roll(kernel, -shift))
  return tuple(found)


def factorsOf(correlation: list[list[float]], own: list[float]) -> numpy.ndarray:
  """The loadings of the shared factors, one row a comparison, once each comparison's `own` part of its variance is taken from the diagonal."""
  sizes, axes = numpy.linalg.eigh(numpy.array(correlation, dtype=float) - numpy.diag(own))
  if sizes[0] < -1.0e-8 or min(own) <= 0.0:
    raise ValueError("the comparisons' own variances are not part of their correlations")
  held = sizes > 1.0e-10
  return axes[:, held] * numpy.sqrt(sizes[held])


class CubeProbability:
  """P(max |T_i| < d) on one lattice, for comparisons with these factors, their own variances and the error's degrees of freedom."""

  def __init__(self, factors: numpy.ndarray, own: list[float], degreesOfFreedom: float, size: int) -> None:
    count = factors.shape[1] + 1
    points = (numpy.arange(size)[None, :] * numpy.array(generators(size, count))[:, None] % size + 0.5) / size
    points = 1.0 - numpy.abs(2.0 * points - 1.0)
    # The factors are in the order of their size, smallest first; the lattice is best in its first coordinates.
    self.spreads = _spreads(points[0], degreesOfFreedom)
    self.shifts = factors[:, ::-1] @ _normalQuantile(numpy.clip(points[1:], 1.0e-16, 1.0 - 1.0e-16))
    self.deviations = numpy.sqrt(numpy.array(own))

  def __call__(self, d: float) -> float:
    inside = numpy.ones_like(self.spreads)
    for shift, deviation in zip(self.shifts, self.deviations):
      inside *= _normalCdf((d * self.spreads - shift) / deviation) - _normalCdf((-d * self.spreads - shift) / deviation)
    return float(inside.mean())


def _near(probability: float, cdf: CubeProbability, start: float) -> float:
  """The d with cdf(d) = probability, by the secant method from a value close to it."""
  one, other = start, start * 1.001
  gap, otherGap = cdf(one) - probability, cdf(other) - probability
  for _ in range(20):
    if otherGap == gap:
      return other
    one, other, gap = other, other - otherGap * (other - one) / (otherGap - gap), otherGap
    if abs(other - one) <= 1.0e-8 * other:
      return other
    otherGap = cdf(other) - probability
  raise ArithmeticError("the critical value did not converge")


def cubeQuantile(probability: float, correlation: list[list[float]], own: list[float], degreesOfFreedom: float) -> float:
  """The d with P(max |T_i| < d) = probability, on lattices that grow until two in turn agree to one part in 20,000."""
  if len(correlation) < 2 or degreesOfFreedom < 2:
    raise ValueError(f"the multivariate t needs at least 2 comparisons and 2 df, got {len(correlation)} and {degreesOfFreedom}")
  factors = factorsOf(correlation, own)
  found = tCriticalValue((1.0 - probability) / (2.0 * math.sqrt(len(correlation))), degreesOfFreedom)
  for turn, size in enumerate(latticeSizes):
    before, found = found, _near(probability, CubeProbability(factors, own, degreesOfFreedom, size), found)
    if turn and abs(found - before) <= agreement * found:
      return found
  raise ArithmeticError(f"the critical value for {len(correlation)} comparisons did not settle")
