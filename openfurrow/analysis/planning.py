# SPDX-License-Identifier: Apache-2.0
"""How many replications a trial needs to find a difference worth finding, from the coefficient of variation to expect."""

from __future__ import annotations

import math
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field

from openfurrow.analysis.distributions import regularizedIncompleteBeta, tCriticalValue

mostReplications = 100
optionsShown = 12
_enough = 1.0e-13


class PlannedDesign(str, Enum):
  """The designs a plan is made for: with complete blocks, or without any."""

  rcbd = "rcbd"
  crd = "crd"


class ReplicationQuestion(BaseModel):
  """What a plan is made from. The coefficient of variation and the difference are in percent of the trial's mean."""

  model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

  design: PlannedDesign = PlannedDesign.rcbd
  treatments: int = Field(ge=2, le=500)
  coefficientOfVariation: float = Field(gt=0, le=500)
  difference: float = Field(gt=0, le=1000)
  significanceLevel: float = Field(default=0.05, ge=0.001, le=0.25)
  power: float = Field(default=0.8, ge=0.5, le=0.99)


class PlannedReplications(BaseModel):
  """What a number of replications gives: `power` to tell two treatments the difference apart, `overallPower` of the F test when all others lie midway between
  them, the least significant difference to expect, and the difference that is found with the power asked for."""

  model_config = ConfigDict(extra="forbid")

  replications: int
  plots: int
  errorDegreesOfFreedom: int
  power: float
  overallPower: float
  leastSignificantDifference: float
  differenceFound: float


class ReplicationPlan(BaseModel):
  """The fewest replications with the power asked for, None where the most looked at are too few, and what the numbers around it give."""

  model_config = ConfigDict(extra="forbid")

  question: ReplicationQuestion
  replications: int | None
  overallReplications: int | None
  options: list[PlannedReplications]


def noncentralFSurvival(f: float, numeratorDf: int, denominatorDf: int, noncentrality: float) -> float:
  """P(F > f) for a noncentral F: the central beta tails weighted by the Poisson probabilities of half the noncentrality, from the likeliest outwards."""
  if numeratorDf <= 0 or denominatorDf <= 0 or noncentrality < 0.0:
    raise ValueError(f"degrees of freedom must be positive and the noncentrality not negative, got {numeratorDf}, {denominatorDf}, {noncentrality}")
  if f <= 0.0:
    return 1.0
  half, x = noncentrality / 2.0, denominatorDf / (denominatorDf + numeratorDf * f)
  tail = lambda index: regularizedIncompleteBeta(x, denominatorDf / 2.0, numeratorDf / 2.0 + index)
  if half == 0.0:
    return tail(0)
  likeliest = int(half)
  start = math.exp(-half + likeliest * math.log(half) - math.lgamma(likeliest + 1.0))
  total, weight, index = 0.0, start, likeliest
  while weight > _enough * start and index >= 0:
    total += weight * tail(index)
    weight *= index / half
    index -= 1
  weight, index = start * half / (likeliest + 1), likeliest + 1
  while weight > _enough * start:
    total += weight * tail(index)
    index += 1
    weight *= half / index
  return min(1.0, total)


def _criticalF(significanceLevel: float, numeratorDf: int, denominatorDf: int) -> float:
  low, high = 0.0, 1.0
  while noncentralFSurvival(high, numeratorDf, denominatorDf, 0.0) > significanceLevel:
    low, high = high, high * 2.0
  for _ in range(200):
    middle = 0.5 * (low + high)
    low, high = (middle, high) if noncentralFSurvival(middle, numeratorDf, denominatorDf, 0.0) > significanceLevel else (low, middle)
    if high - low < 1.0e-12 * high:
      break
  return 0.5 * (low + high)


class _Tried:
  """A number of replications on trial for a question."""

  def __init__(self, question: ReplicationQuestion, replications: int) -> None:
    self.question, self.replications = question, replications
    self.between = question.treatments - 1
    self.freedom = self.between * (replications - 1) if question.design is PlannedDesign.rcbd else question.treatments * (replications - 1)
    self.critical = tCriticalValue(question.significanceLevel / 2.0, self.freedom)
    self.error = question.coefficientOfVariation * math.sqrt(2.0 / replications)

  def powerFor(self, difference: float) -> float:
    """The chance that the t test of two treatments so far apart is significant; a two-sided t test is the F test of its square."""
    return noncentralFSurvival(self.critical ** 2, 1, self.freedom, (difference / self.error) ** 2)

  def overallPower(self) -> float:
    noncentrality = self.replications * (self.question.difference / self.question.coefficientOfVariation) ** 2 / 2.0
    return noncentralFSurvival(_criticalF(self.question.significanceLevel, self.between, self.freedom), self.between, self.freedom, noncentrality)

  def differenceFound(self) -> float:
    low, high = 0.0, self.critical * self.error
    while self.powerFor(high) < self.question.power:
      low, high = high, high * 2.0
    while high - low > 1.0e-8 * high:
      middle = 0.5 * (low + high)
      low, high = (middle, high) if self.powerFor(middle) < self.question.power else (low, middle)
    return high

  def option(self) -> PlannedReplications:
    return PlannedReplications(
      replications=self.replications, plots=self.replications * self.question.treatments, errorDegreesOfFreedom=self.freedom, power=self.powerFor(self.question.difference),
      overallPower=self.overallPower(), leastSignificantDifference=self.critical * self.error, differenceFound=self.differenceFound())


def planReplications(question: ReplicationQuestion) -> ReplicationPlan:
  """The plan for one question, with the numbers of replications around the one needed."""
  pair = next((one for one in range(2, mostReplications + 1) if _Tried(question, one).powerFor(question.difference) >= question.power), None)
  overall = next((one for one in range(2, mostReplications + 1) if _Tried(question, one).overallPower() >= question.power), None)
  last = max(8, pair + 3) if pair is not None else 12
  return ReplicationPlan(question=question, replications=pair, overallReplications=overall,
                         options=[_Tried(question, one).option() for one in range(max(2, min(last, mostReplications) - optionsShown + 1), min(last, mostReplications) + 1)])
