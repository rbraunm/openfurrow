# SPDX-License-Identifier: Apache-2.0
"""A treatment over several environments: how it answers the environment (Finlay and Wilkinson, Eberhart and Russell), the interaction's
principal components (AMMI), and which environments agree."""

from __future__ import annotations

import math
from collections.abc import Sequence
from enum import Enum

import numpy
from pydantic import BaseModel, ConfigDict, Field

from openfurrow.analysis.anova import AnalysisError
from openfurrow.analysis.distributions import fDistributionSurvival, tDistributionSurvival

fewestEnvironments = 3


class StabilityAnalysis(str, Enum):
  """Whether a combined analysis also says how each treatment answers the environment."""

  none = "none"
  stability = "stability"


class Partition(BaseModel):
  """One line of the interaction's partition."""

  model_config = ConfigDict(extra="forbid")

  source: str
  sumOfSquares: float
  degreesOfFreedom: int
  meanSquare: float
  fStatistic: float | None
  pValue: float | None


class StabilityLine(BaseModel):
  """One treatment's answer to the environment: its mean, the slope of its regression on the environment's mean, and what it leaves unexplained.

  A slope of 1 answers the environment as the average treatment does; above 1 it gains more than the average where the environment is good and
  loses more where it is poor, and below 1 it holds its ground. `settled` is a slope not told from 1 with deviations no larger than error.
  """

  model_config = ConfigDict(extra="forbid")

  treatmentCode: str
  mean: float
  slope: float
  slopeStandardError: float
  slopePValue: float
  deviationMeanSquare: float
  deviationDegreesOfFreedom: int
  deviationFStatistic: float
  deviationPValue: float
  settled: bool
  stabilityVariance: float | None = Field(
    default=None, description="Shukla's (1972) stability variance: this treatment's own share of the interaction, on the scale of a plot. Absent with fewer "
                              "than three treatments, which leave it undefined.")
  stabilityFStatistic: float | None = None
  stabilityPValue: float | None = None
  yieldRank: int | None = Field(default=None, description="1 for the highest mean.")
  stabilityRank: int | None = Field(default=None, description="1 for the smallest stability variance.")
  rankSum: int | None = Field(default=None, description="Kang's (1988) rank-sum: the two ranks added, the smallest being the treatment to pick.")


class Component(BaseModel):
  """One principal component of the treatment-by-environment interaction, on Gollob's degrees of freedom."""

  model_config = ConfigDict(extra="forbid")

  number: int
  singularValue: float
  sumOfSquares: float
  degreesOfFreedom: int
  meanSquare: float
  fStatistic: float
  pValue: float
  sharePercent: float
  cumulativePercent: float


class StabilityResult(BaseModel):
  """How the treatments of a combined analysis answer its environments."""

  model_config = ConfigDict(extra="forbid")

  assessmentCode: str
  treatments: list[str]
  environments: list[str]
  environmentMeans: list[float]
  grandMean: float
  replications: int
  errorMeanSquare: float
  errorDegreesOfFreedom: int
  interactionSumOfSquares: float
  partition: list[Partition]
  lines: list[StabilityLine]
  components: list[Component]
  treatmentScores: dict[str, list[float]]
  environmentScores: dict[str, list[float]]
  environmentCorrelations: list[list[float]]
  significanceLevel: float


def meanMatrix(means: Sequence[dict[str, float]], treatments: Sequence[str]) -> numpy.ndarray:
  """The treatments by the environments, each cell a treatment's mean in one trial; a cell with no mean is refused."""
  rows = []
  for code in treatments:
    held = [own.get(code) for own in means]
    missing = [index for index, value in enumerate(held) if value is None]
    if missing:
      raise AnalysisError(f"treatment '{code}' has no mean in environment {missing[0] + 1}; every treatment is in every environment of this analysis")
    rows.append([float(value) for value in held])
  return numpy.array(rows)


def analyzeStability(
  assessmentCode: str, treatments: Sequence[str], environments: Sequence[str], means: Sequence[dict[str, float]], replications: Sequence[int],
  errorMeanSquare: float, errorDegreesOfFreedom: int, interactionSumOfSquares: float, significanceLevel: float = 0.05,
) -> StabilityResult:
  """Every treatment's regression on the environment's mean, the interaction's components, and the correlations between environments."""
  if len(environments) < fewestEnvironments:
    raise AnalysisError(f"a treatment's answer to the environment is told from {fewestEnvironments} environments or more, and there are {len(environments)}")
  if len(treatments) < 2:
    raise AnalysisError("fewer than two treatments are in every environment")
  if len(set(replications)) != 1:
    raise AnalysisError(f"the trials have {sorted(set(replications))} replications; this analysis takes the same number in every environment, because a "
                        f"component's sum of squares and a deviation's test are on that number of plots a mean")
  if errorDegreesOfFreedom < 1 or errorMeanSquare <= 0.0:
    raise AnalysisError("the pooled error has nothing to test against")
  held = meanMatrix(means, treatments)
  perMean = replications[0]
  environmentMeans = held.mean(axis=0)
  grandMean = float(held.mean())
  index = environmentMeans - grandMean
  spread = float(index @ index)
  if spread <= 0.0:
    raise AnalysisError("the environments have one mean between them, so no treatment can answer them")

  treatmentMeans = held.mean(axis=1)
  lines, deviationSums = [], 0.0
  slopeSums = 0.0
  for place, code in enumerate(treatments):
    own = held[place] - treatmentMeans[place]
    slope = float(own @ index) / spread
    residual = own - slope * index
    deviationSum = float(residual @ residual)
    deviationSums += deviationSum
    slopeSums += (slope - 1.0) ** 2 * spread
    freedom = len(environments) - 2
    deviationMeanSquare = deviationSum / freedom
    variance = errorMeanSquare / perMean
    standardError = math.sqrt(deviationMeanSquare / spread)
    statistic = abs(slope - 1.0) / standardError if standardError > 0.0 else math.inf
    ratio = deviationMeanSquare / variance
    deviationPValue = fDistributionSurvival(ratio, freedom, errorDegreesOfFreedom)
    slopePValue = 2.0 * tDistributionSurvival(statistic, freedom)
    lines.append(StabilityLine(
      treatmentCode=code, mean=float(treatmentMeans[place]), slope=slope, slopeStandardError=standardError, slopePValue=min(slopePValue, 1.0),
      deviationMeanSquare=deviationMeanSquare, deviationDegreesOfFreedom=freedom, deviationFStatistic=ratio, deviationPValue=deviationPValue,
      settled=slopePValue > significanceLevel and deviationPValue > significanceLevel))

  interaction = held - treatmentMeans[:, None] - environmentMeans[None, :] + grandMean
  singular = numpy.linalg.svd(interaction, compute_uv=False)
  kept = min(len(treatments), len(environments)) - 1
  components = []
  running = 0.0
  shares = perMean * singular[:kept] ** 2
  total = float(shares.sum())
  for number in range(1, kept + 1):
    sumOfSquares = float(shares[number - 1])
    freedom = len(treatments) + len(environments) - 1 - 2 * number
    if freedom < 1:
      break
    meanSquare = sumOfSquares / freedom
    ratio = meanSquare / errorMeanSquare
    running += 100.0 * sumOfSquares / total if total > 0.0 else 0.0
    components.append(Component(
      number=number, singularValue=float(singular[number - 1]), sumOfSquares=sumOfSquares, degreesOfFreedom=freedom, meanSquare=meanSquare,
      fStatistic=ratio, pValue=fDistributionSurvival(ratio, freedom, errorDegreesOfFreedom),
      sharePercent=100.0 * sumOfSquares / total if total > 0.0 else 0.0, cumulativePercent=running))

  lines = _withStabilityVariance(lines, interaction, perMean, errorMeanSquare, errorDegreesOfFreedom)
  left, values, right = numpy.linalg.svd(interaction, full_matrices=False)
  scaled = numpy.sqrt(values[:len(components)])
  treatmentScores = {code: [float(one) for one in left[place, :len(components)] * scaled] for place, code in enumerate(treatments)}
  environmentScores = {code: [float(one) for one in right[:len(components), place] * scaled] for place, code in enumerate(environments)}
  spreadOfMeans = held - held.mean(axis=0)
  correlations = numpy.corrcoef(spreadOfMeans.T) if len(treatments) > 2 else numpy.eye(len(environments))
  return StabilityResult(
    assessmentCode=assessmentCode, treatments=list(treatments), environments=list(environments),
    environmentMeans=[float(one) for one in environmentMeans], grandMean=grandMean, replications=perMean,
    errorMeanSquare=errorMeanSquare, errorDegreesOfFreedom=errorDegreesOfFreedom, interactionSumOfSquares=interactionSumOfSquares,
    partition=_partition(perMean * slopeSums, perMean * deviationSums, len(treatments), len(environments), errorMeanSquare, errorDegreesOfFreedom),
    lines=lines, components=components, treatmentScores=treatmentScores, environmentScores=environmentScores,
    environmentCorrelations=[[float(one) for one in row] for row in numpy.atleast_2d(correlations)], significanceLevel=significanceLevel)


def _ranked(values: Sequence[float]) -> list[int]:
  """Each value's place from the smallest, the same place where they are equal."""
  order = sorted(range(len(values)), key=lambda place: values[place])
  places = [0] * len(values)
  for index, place in enumerate(order):
    places[place] = index + 1 if index == 0 or values[place] != values[order[index - 1]] else places[order[index - 1]]
  return places


def _withStabilityVariance(
  lines: list[StabilityLine], interaction: numpy.ndarray, perMean: int, errorMeanSquare: float, errorDegreesOfFreedom: int,
) -> list[StabilityLine]:
  """Shukla's stability variance of each treatment, its test against the error, and Kang's rank-sum of yield and stability."""
  treatments, environments = interaction.shape
  if treatments < 3:
    return lines
  own = (interaction ** 2).sum(axis=1)
  variances = perMean * (treatments * (treatments - 1) * own - float(own.sum())) / ((environments - 1) * (treatments - 1) * (treatments - 2))
  stabilityRanks = _ranked([float(one) for one in variances])
  yieldRanks = _ranked([-one.mean for one in lines])
  held = []
  for line, variance, stabilityRank, yieldRank in zip(lines, variances, stabilityRanks, yieldRanks):
    ratio = float(variance) / errorMeanSquare
    held.append(line.model_copy(update={
      "stabilityVariance": float(variance), "stabilityFStatistic": ratio,
      "stabilityPValue": fDistributionSurvival(ratio, environments - 1, errorDegreesOfFreedom),
      "yieldRank": yieldRank, "stabilityRank": stabilityRank, "rankSum": yieldRank + stabilityRank}))
  return held


def _partition(slopes: float, deviations: float, treatments: int, environments: int, errorMeanSquare: float, errorDegreesOfFreedom: int) -> list[Partition]:
  """The interaction as Eberhart and Russell divide it: how much the regressions differ, and what they leave."""
  lines = []
  deviationFreedom = (treatments - 1) * (environments - 2)
  deviationMeanSquare = deviations / deviationFreedom if deviationFreedom > 0 else 0.0
  # Eberhart and Russell test how much the regressions differ against what they leave, and what they leave against the pooled error.
  against = ((("regressions", slopes, treatments - 1), deviationMeanSquare, deviationFreedom),
             (("deviations", deviations, deviationFreedom), errorMeanSquare, errorDegreesOfFreedom))
  for (source, sumOfSquares, freedom), denominator, denominatorFreedom in against:
    meanSquare = sumOfSquares / freedom if freedom > 0 else 0.0
    ratio = meanSquare / denominator if denominator > 0.0 else None
    lines.append(Partition(
      source=source, sumOfSquares=sumOfSquares, degreesOfFreedom=freedom, meanSquare=meanSquare, fStatistic=ratio,
      pValue=None if ratio is None or freedom < 1 else fDistributionSurvival(ratio, freedom, denominatorFreedom)))
  return lines
