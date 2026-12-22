# SPDX-License-Identifier: Apache-2.0
"""Least squares for models of crossed factors: Type III sums of squares and least-squares means."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from itertools import product

import numpy

from openfurrow.analysis.anova import AnalysisError, residualSumOfSquares

Term = tuple[str, ...]


class NotEstimable(AnalysisError):
  """The values present leave something in the model without an estimate."""


@dataclass(frozen=True)
class ModelFactor:
  """A classification of the values: how many levels it has, and the level of each value."""

  name: str
  levelCount: int
  index: numpy.ndarray


@dataclass(frozen=True)
class ModelFit:
  """A least-squares fit: each term's Type III sum of squares, the error, and what means are taken from."""

  terms: tuple[Term, ...]
  level: float
  coefficients: numpy.ndarray
  triangle: numpy.ndarray
  columns: dict[Term, slice]
  levelCounts: dict[str, int]
  sumsOfSquares: dict[Term, float]
  degreesOfFreedom: dict[Term, int]
  errorSumOfSquares: float
  errorDegreesOfFreedom: int
  totalSumOfSquares: float
  fitted: numpy.ndarray
  residuals: numpy.ndarray

  def meansOf(self, over: Term) -> tuple[list[tuple[int, ...]], numpy.ndarray, numpy.ndarray]:
    """The least-squares means of every combination of the factors `over`: levels, means, covariance / error variance."""
    combinations = list(product(*(range(self.levelCounts[name]) for name in over)))
    contrasts = numpy.zeros((len(combinations), self.coefficients.size))
    contrasts[:, 0] = 1.0
    for term, columns in self.columns.items():
      if set(term) <= set(over):
        for row, levels in enumerate(combinations):
          contrasts[row, columns] = codedColumns(
            [(self.levelCounts[name], numpy.array([levels[over.index(name)]])) for name in term])[0]
    scaled = numpy.linalg.solve(self.triangle.T, contrasts.T)
    return combinations, self.level + contrasts @ self.coefficients, scaled.T @ scaled


def codedColumns(factors: Sequence[tuple[int, numpy.ndarray]]) -> numpy.ndarray:
  """The sum-to-zero columns of a term: products of its factors' columns."""
  columns = numpy.ones((factors[0][1].size, 1))
  for levelCount, index in factors:
    own = numpy.vstack([numpy.eye(levelCount - 1), -numpy.ones((1, levelCount - 1))])[index]
    columns = (columns[:, :, None] * own[:, None, :]).reshape(index.size, -1)
  return columns


@dataclass(frozen=True)
class ColumnFit:
  """A least-squares fit of named groups of columns beside a general level."""

  level: float
  coefficients: numpy.ndarray
  triangle: numpy.ndarray
  columns: dict
  sumsOfSquares: dict
  degreesOfFreedom: dict
  errorSumOfSquares: float
  errorDegreesOfFreedom: int
  totalSumOfSquares: float
  fitted: numpy.ndarray
  residuals: numpy.ndarray


def fitColumns(values: numpy.ndarray, groups: dict) -> ColumnFit:
  """Fit the groups of columns to the values; each group's sum of squares is what it adds to all the others."""
  blocks, columns, at = [numpy.ones((values.size, 1))], {}, 1
  for name, coded in groups.items():
    blocks.append(coded)
    columns[name] = slice(at, at + coded.shape[1])
    at += coded.shape[1]
  design = numpy.hstack(blocks)
  if values.size <= at:
    raise AnalysisError(f"no degrees of freedom are left for error: {values.size} plots have values, and the model takes {at} of them")
  if numpy.linalg.matrix_rank(design) != at:
    raise NotEstimable("not estimable with its missing plots: the plots present do not connect every level with every other")

  level = float(values.mean())
  departures = values - level
  basis, triangle = numpy.linalg.qr(design)
  coefficients = numpy.linalg.solve(triangle, basis.T @ departures)
  fitted = design @ coefficients
  residuals = departures - fitted

  def explained(name) -> float:
    without, _ = numpy.linalg.qr(numpy.delete(design, columns[name], axis=1))
    return float(((fitted - without @ (without.T @ departures)) ** 2).sum())

  return ColumnFit(
    level=level, coefficients=coefficients, triangle=triangle, columns=columns,
    sumsOfSquares={name: explained(name) for name in groups},
    degreesOfFreedom={name: columns[name].stop - columns[name].start for name in groups},
    errorSumOfSquares=residualSumOfSquares(residuals, values), errorDegreesOfFreedom=int(values.size - at),
    totalSumOfSquares=float((departures ** 2).sum()), fitted=level + fitted, residuals=residuals,
  )


def adjustedMeans(fit: ColumnFit, treatments: int) -> tuple[numpy.ndarray, numpy.ndarray]:
  """The mean of each treatment over all the rest of the model alike, and their covariance in units of the error variance; the other columns sum to 0 over what they part."""
  rows = numpy.zeros((treatments, fit.coefficients.size))
  rows[:, 0] = 1.0
  rows[:, fit.columns["treatment"]] = codedColumns([(treatments, numpy.arange(treatments))])
  scaled = numpy.linalg.solve(fit.triangle.T, rows.T)
  return fit.level + rows @ fit.coefficients, scaled.T @ scaled


def fitModel(values: numpy.ndarray, factors: Sequence[ModelFactor], terms: Sequence[Term]) -> ModelFit:
  """Fit the terms to the values; every combination a term needs must be estimable from the values present."""
  byName = {factor.name: factor for factor in factors}
  groups = {term: codedColumns([(byName[name].levelCount, byName[name].index) for name in term]) for term in terms}
  try:
    fit = fitColumns(values, groups)
  except NotEstimable as error:
    raise AnalysisError(_notEstimable(byName, terms)) from error
  return ModelFit(terms=tuple(terms), levelCounts={factor.name: factor.levelCount for factor in factors},
                  **{name: getattr(fit, name) for name in ColumnFit.__dataclass_fields__})


def _notEstimable(factors: dict[str, ModelFactor], terms: Sequence[Term]) -> str:
  """Which combinations of a term have no value at all, or that the design falls apart."""
  empty = []
  for term in terms:
    held = set(zip(*(factors[name].index.tolist() for name in term)))
    empty += [
      " x ".join(f"{name} {level + 1}" for name, level in zip(term, levels))
      for levels in product(*(range(factors[name].levelCount) for name in term)) if levels not in held
    ]
  if empty:
    return "not estimable with its missing plots: no value at all for " + "; ".join(empty)
  return "not estimable with its missing plots: the plots present do not connect every level with every other"
