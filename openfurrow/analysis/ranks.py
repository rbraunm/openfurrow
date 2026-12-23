# SPDX-License-Identifier: Apache-2.0
"""Treatments compared by ranks: Friedman's test in complete blocks and Kruskal and Wallis's without them, with Conover's comparisons of pairs (Conover, 1999,
Practical Nonparametric Statistics). For ordinal scores, and for values no transformation makes fit an analysis of variance."""

from __future__ import annotations

import math
from collections.abc import Sequence
from enum import Enum

import numpy
from pydantic import BaseModel, ConfigDict

from openfurrow.analysis.anova import plotsWithoutValues, AnalysisError, deviationsExplained, exclusionsFor
from openfurrow.analysis.distributions import chiSquareSurvival, fDistributionSurvival, tCriticalValue
from openfurrow.analysis.meanSeparation import lettersFor
from openfurrow.analysis.missingPlots import MissingPlotPolicy
from openfurrow.analysis.plotValues import plotValues
from openfurrow.schema.assessment import AssessmentDataType
from openfurrow.schema.deviation import Deviation
from openfurrow.schema.layout import TrialLayout
from openfurrow.schema.observation import Observation
from openfurrow.schema.trialPackage import DesignType, TrialPackage


class RankTests(str, Enum):
  """Which ratings are compared by ranks: the ordinal ones, which have no other test, or the numeric ones too, beside their analysis of variance."""

  ordinal = "ordinal"
  everyRating = "everyRating"

  def analysed(self, dataType: AssessmentDataType) -> bool:
    return dataType is AssessmentDataType.ordinal or (self is RankTests.everyRating and dataType is AssessmentDataType.numeric)


class RankedTreatment(BaseModel):
  """A treatment by its ranks: its mean rank, the middle value (the lower of the two middle ones of an ordinal rating), and the letters that compare it."""

  model_config = ConfigDict(extra="forbid")

  treatmentCode: str
  plotCount: int
  median: float | str
  meanRank: float
  group: str | None


class RankResult(BaseModel):
  """Friedman's or Kruskal and Wallis's test of one assessment. F is Iman and Davenport's form of Friedman's test, which decides; it has no value where every block
  ranks the treatments alike, and the probability is then the exact one."""

  model_config = ConfigDict(extra="forbid")

  assessmentCode: str
  method: str
  blockCount: int | None
  leftOutBlocks: list[int]
  leftOutPlots: list[int]
  chiSquare: float
  degreesOfFreedom: int
  chiSquarePValue: float
  fStatistic: float | None = None
  errorDegreesOfFreedom: int
  pValue: float
  significanceLevel: float
  leastDifference: float | None
  treatments: list[RankedTreatment]


def midRanks(values: numpy.ndarray) -> numpy.ndarray:
  """Each value's rank from 1, equal ones sharing the mean of theirs."""
  _, places, counts = numpy.unique(values, return_inverse=True, return_counts=True)
  ends = numpy.cumsum(counts)
  return ((ends - counts + 1 + ends) / 2.0)[places]


def _friedman(table: numpy.ndarray) -> tuple[float, float | None, float, int, numpy.ndarray, float]:
  """Friedman's chi-square corrected for ties, F, its probability and error degrees of freedom, the mean ranks, and the variance of one treatment's mean rank for comparing pairs."""
  blocks, count = table.shape
  ranks = numpy.array([midRanks(row) for row in table])
  sums, squares = ranks.sum(axis=0), float((ranks ** 2).sum())
  between, spread = float(((sums - sums.mean()) ** 2).sum()) / blocks, squares - blocks * count * (count + 1) ** 2 / 4.0
  if spread <= 0.0:
    raise AnalysisError("in every block all plots have the same value, so there is nothing to rank")
  freedom = (blocks - 1) * (count - 1)
  within = spread - between
  chiSquare = (count - 1) * blocks * between / spread
  if within <= 1.0e-12 * spread:
    orders = math.factorial(count) // math.prod(math.factorial(int(tied)) for tied in numpy.unique(ranks[0], return_counts=True)[1])
    return chiSquare, None, (1.0 / orders) ** (blocks - 1), freedom, sums / blocks, 0.0
  statistic = (blocks - 1) * between / within
  return chiSquare, statistic, fDistributionSurvival(statistic, count - 1, freedom), freedom, sums / blocks, within / freedom / blocks


def _kruskalWallis(groups: list[numpy.ndarray]) -> tuple[float, int, numpy.ndarray, float]:
  """Kruskal and Wallis's chi-square corrected for ties, the error degrees of freedom, the mean ranks, and the variance of one plot's rank for comparing pairs."""
  ranks = midRanks(numpy.concatenate(groups))
  total, sizes = ranks.size, numpy.array([group.size for group in groups])
  own = numpy.split(ranks, numpy.cumsum(sizes)[:-1])
  spread = float(((ranks - ranks.mean()) ** 2).sum()) / (total - 1)
  if spread <= 0.0:
    raise AnalysisError("all plots have the same value, so there is nothing to rank")
  means = numpy.array([part.mean() for part in own])
  chiSquare = float((sizes * (means - ranks.mean()) ** 2).sum()) / spread
  freedom = total - len(groups)
  return chiSquare, freedom, means, spread * (total - 1 - chiSquare) / freedom


def analyzeRanks(
  assessmentCode: str, package: TrialPackage, layout: TrialLayout, observations: list[Observation], missingPlots: MissingPlotPolicy = MissingPlotPolicy.refuse,
  deviations: Sequence[Deviation] = (), significanceLevel: float = 0.05,
) -> RankResult:
  """Compare the treatments of one ordinal or numeric assessment by ranks. Pairs are told apart only when the test as a whole finds a difference."""
  try:
    rating = package.ratingFor(assessmentCode)
  except KeyError as error:
    raise AnalysisError(error.args[0]) from error
  if rating.dataType is AssessmentDataType.categorical:
    raise AnalysisError(f"assessment '{assessmentCode}' is categorical; its values have no order to rank them by")
  if layout.designType not in (DesignType.rcbd, DesignType.crd):
    raise AnalysisError(f"ranks compare the treatments of complete blocks or of a completely randomized trial, not of a {layout.designType.value} design")
  codes = package.analysedTreatmentCodes(assessmentCode)
  excludedBy = exclusionsFor(assessmentCode, package, layout, deviations)
  recorded = {number: value for number, value in plotValues(assessmentCode, package, observations, excludedBy).items() if value is not None}
  order = {value: place for place, value in enumerate(rating.allowedValues)} if rating.dataType is AssessmentDataType.ordinal else None
  plots = [plot for plot in sorted(layout.plots, key=lambda plot: plot.plotNumber) if plot.treatmentCode in codes]
  absent = [plot for plot in plots if plot.plotNumber not in recorded]
  if absent and missingPlots is MissingPlotPolicy.refuse:
    raise plotsWithoutValues(
      f"assessment '{assessmentCode}' has missing values, on plots {[plot.plotNumber for plot in absent]}, and the setting analysis.missingPlots is 'refuse'"
      + deviationsExplained([plot.plotNumber for plot in absent], excludedBy),
      "analysis.missingOnPlots", {"assessment": assessmentCode, "plots": [plot.plotNumber for plot in absent]},
      [plot.plotNumber for plot in absent], excludedBy)
  leftOut = sorted({plot.block for plot in absent}) if layout.designType is DesignType.rcbd else []
  present = [plot for plot in plots if plot.plotNumber in recorded and plot.block not in leftOut]
  valueOf = lambda plot: float(recorded[plot.plotNumber] if order is None else order[recorded[plot.plotNumber]])
  groups = [numpy.array(sorted(valueOf(plot) for plot in present if plot.treatmentCode == code)) for code in codes]
  if min(group.size for group in groups) == 0 or len(present) <= len(codes):
    raise AnalysisError(f"assessment '{assessmentCode}': after the plots without a value too few are left to rank the treatments"
                        + (f"; the incomplete blocks {leftOut} are left out whole" if leftOut else ""))
  try:
    if layout.designType is DesignType.rcbd:
      kept = sorted({plot.block for plot in present})
      if len(kept) < 2:
        raise AnalysisError(f"only {len(kept)} block has every plot, and Friedman's test needs two; the incomplete blocks {leftOut} are left out whole")
      held = {(plot.block, plot.treatmentCode): valueOf(plot) for plot in present}
      chiSquare, statistic, pValue, freedom, means, variance = _friedman(numpy.array([[held[block, code] for code in codes] for block in kept]))
      errors = numpy.full(len(codes), variance)
    else:
      kept, statistic = None, None
      chiSquare, freedom, means, variance = _kruskalWallis(groups)
      pValue = chiSquareSurvival(chiSquare, len(codes) - 1)
      errors = variance / numpy.array([group.size for group in groups])
  except AnalysisError as error:
    raise AnalysisError(f"assessment '{assessmentCode}': {error}") from error
  critical = tCriticalValue(significanceLevel / 2.0, freedom)
  ranking = sorted(range(len(codes)), key=lambda index: means[index], reverse=True)
  reach = lambda one, other: critical * math.sqrt(errors[one] + errors[other])
  letters = lettersFor(len(codes), lambda higher, lower: pValue <= significanceLevel and means[ranking[higher]] - means[ranking[lower]] > reach(ranking[higher], ranking[lower]))

  def median(group: numpy.ndarray) -> float | str:
    if order is not None:
      return rating.allowedValues[int(group[(group.size - 1) // 2])]
    return float((group[(group.size - 1) // 2] + group[group.size // 2]) / 2.0)

  return RankResult(
    assessmentCode=assessmentCode, method="kruskalWallis" if kept is None else "friedman", blockCount=None if kept is None else len(kept), leftOutBlocks=leftOut,
    leftOutPlots=[plot.plotNumber for plot in absent], chiSquare=chiSquare, degreesOfFreedom=len(codes) - 1, chiSquarePValue=chiSquareSurvival(chiSquare, len(codes) - 1),
    fStatistic=statistic, errorDegreesOfFreedom=freedom, pValue=pValue, significanceLevel=significanceLevel,
    leastDifference=reach(0, 1) if max(errors) - min(errors) <= 1.0e-12 * max(errors) else None,
    treatments=[RankedTreatment(treatmentCode=codes[index], plotCount=int(groups[index].size), median=median(groups[index]), meanRank=float(means[index]), group=letters[position])
                for position, index in enumerate(ranking)])
