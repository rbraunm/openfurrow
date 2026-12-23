# SPDX-License-Identifier: Apache-2.0
"""Levene's test on the residuals of a design with blocks, corrected for how the residuals hang together.

O'Neill and Mathews, Levene tests of homogeneity of variance for general block and treatment designs, Biometrics 58 (2002), 216-224: the ANOVA of
the absolute residuals over blocks and treatments, its F multiplied by the ratio of the two mean squares' expectations when all variances are equal.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum

import numpy
from pydantic import BaseModel, ConfigDict

from openfurrow.analysis.distributions import chiSquareSurvival, fDistributionSurvival
from openfurrow.analysis.linearModel import codedColumns


class EqualVarianceTest(str, Enum):
  """Which test of equal variances across treatments a trial's report prints."""

  levene = "levene"
  bartlett = "bartlett"


class Homogeneity(BaseModel):
  """Bartlett's test that several variances are one."""

  model_config = ConfigDict(extra="forbid")

  statistic: float
  degreesOfFreedom: int
  pValue: float


def bartlett(variances: Sequence[float], degreesOfFreedom: Sequence[int]) -> Homogeneity:
  """Bartlett's chi-square for variances with their degrees of freedom, with his correction."""
  total = sum(degreesOfFreedom)
  pooled = sum(variance * df for variance, df in zip(variances, degreesOfFreedom)) / total
  statistic = total * math.log(pooled) - sum(df * math.log(variance) for variance, df in zip(variances, degreesOfFreedom))
  correction = 1.0 + (sum(1.0 / df for df in degreesOfFreedom) - 1.0 / total) / (3.0 * (len(variances) - 1))
  corrected = max(0.0, statistic / correction)
  return Homogeneity(statistic=corrected, degreesOfFreedom=len(variances) - 1, pValue=chiSquareSurvival(corrected, len(variances) - 1))


class Mirrored(ValueError):
  """At least half of the residuals are the opposite of another, as with two treatments or two blocks: they tell nothing about variances."""


@dataclass(frozen=True)
class LeveneResult:
  statistic: float
  numeratorDegreesOfFreedom: int
  denominatorDegreesOfFreedom: int
  pValue: float


def _covariance(correlation):
  """The covariance of |x| and |y| for standard normal x and y with this correlation."""
  return 2.0 / math.pi * (numpy.sqrt(numpy.maximum(1.0 - correlation * correlation, 0.0)) + correlation * numpy.arcsin(numpy.clip(correlation, -1.0, 1.0)) - 1.0)


def _space(columns: numpy.ndarray) -> numpy.ndarray:
  """An orthonormal basis of what the columns span."""
  sizes, axes = numpy.linalg.eigh(columns.T @ columns)
  held = sizes > 1.0e-10 * sizes[-1]
  return columns @ (axes[:, held] / numpy.sqrt(sizes[held]))


def _result(correction: float, treatmentSquares: float, treatmentFreedom: int, errorSquares: float, errorFreedom: int) -> LeveneResult | None:
  if errorSquares <= 1.0e-12 * (treatmentSquares + errorSquares):
    return None
  statistic = correction * (treatmentSquares / treatmentFreedom) / (errorSquares / errorFreedom)
  return LeveneResult(statistic, treatmentFreedom, errorFreedom, fDistributionSurvival(statistic, treatmentFreedom, errorFreedom))


def leveneOfTable(residuals: numpy.ndarray) -> LeveneResult | None:
  """The test on the residuals of a complete table of blocks (rows) and treatments (columns); None when they do not vary."""
  blocks, treatments = residuals.shape
  if blocks < 3 or treatments < 3:
    raise Mirrored
  absolute = numpy.abs(residuals)
  byTreatment, byBlock, mean = absolute.mean(axis=0), absolute.mean(axis=1), absolute.mean()
  own, sameBlock, sameTreatment, neither = _covariance(numpy.array([
    1.0, -1.0 / (treatments - 1), -1.0 / (blocks - 1), 1.0 / ((treatments - 1) * (blocks - 1))]))
  ofError = own - sameBlock - sameTreatment + neither
  ofTreatments = own - sameBlock + (blocks - 1) * (sameTreatment - neither)
  return _result(float(ofError / ofTreatments), blocks * float(((byTreatment - mean) ** 2).sum()), treatments - 1,
                 float(((absolute - byTreatment[None, :] - byBlock[:, None] + mean) ** 2).sum()), (treatments - 1) * (blocks - 1))


def leveneOfModel(residuals: numpy.ndarray, model: Sequence[numpy.ndarray], blocks: Sequence[numpy.ndarray], treatmentIndex: numpy.ndarray) -> LeveneResult | None:
  """The test on the residuals of any model of these columns beside a general level, over blocks and treatments; None when they do not vary."""
  basis = _space(numpy.hstack([numpy.ones((residuals.size, 1)), *model]))
  kept = 1.0 - (basis ** 2).sum(axis=1) > 1.0e-9
  # A plot the model fits exactly has no residual to judge by.
  basis, treatmentIndex = basis[kept], numpy.unique(treatmentIndex[kept], return_inverse=True)[1]
  spread = numpy.sqrt(1.0 - (basis ** 2).sum(axis=1))
  correlation = -(basis @ basis.T) / numpy.outer(spread, spread)
  numpy.fill_diagonal(correlation, 0.0)
  if (numpy.abs(correlation).max(axis=1) > 1.0 - 1.0e-9).mean() >= 0.5:
    raise Mirrored
  numpy.fill_diagonal(correlation, 1.0)
  covariance = _covariance(correlation)
  absolute = numpy.abs(residuals[kept]) / spread
  base = numpy.hstack([numpy.ones((absolute.size, 1)), *(columns[kept] for columns in blocks)])
  treatments = int(treatmentIndex.max()) + 1

  def explained(columns: numpy.ndarray) -> tuple[int, float, float]:
    """The rank of the columns, the sum of squares they explain, and what they explain of the covariance."""
    space = _space(columns)
    return space.shape[1], float(((space.T @ absolute) ** 2).sum()), float((space * (covariance @ space)).sum())

  baseRank, baseSquares, baseCovariance = explained(base)
  rank, squares, explainedCovariance = explained(numpy.hstack([base, codedColumns([(treatments, treatmentIndex)])]))
  treatmentFreedom, errorFreedom = rank - baseRank, absolute.size - rank
  if treatmentFreedom < 1 or errorFreedom < 1:
    return None
  correction = ((float(numpy.trace(covariance)) - explainedCovariance) / errorFreedom) / ((explainedCovariance - baseCovariance) / treatmentFreedom)
  return _result(correction, squares - baseSquares, treatmentFreedom, float((absolute ** 2).sum()) - squares, errorFreedom)
