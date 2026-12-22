# SPDX-License-Identifier: Apache-2.0
"""Mean separation for an ANOVA: Fisher's LSD, protected or not, Tukey's HSD, the multiple range tests of Duncan and of Student, Newman and Keuls, and Waller and Duncan's k-ratio test."""

from __future__ import annotations

import math
from collections.abc import Callable

from enum import Enum
from string import ascii_letters

from pydantic import BaseModel, ConfigDict

from openfurrow.analysis.anova import AnalysisError, AnovaResult, differenceStandardError, meanStandardError
from openfurrow.analysis.distributions import tCriticalValue
from openfurrow.analysis.studentizedRange import studentizedRangeQuantile
from openfurrow.analysis.wallerDuncan import ratioFor, wallerDuncanValue


class MeanComparison(str, Enum):
  """The test that separates means after an analysis of variance."""

  protectedLSD = "protectedLSD"
  lsd = "lsd"
  tukeyHSD = "tukeyHSD"
  duncan = "duncan"
  studentNewmanKeuls = "studentNewmanKeuls"
  wallerDuncan = "wallerDuncan"
  dunnett = "dunnett"


multipleRange = frozenset({MeanComparison.duncan, MeanComparison.studentNewmanKeuls})
# The tests that hold for a table of treatments and not for the levels of factors.
ownTreatmentsOnly = multipleRange | {MeanComparison.dunnett, MeanComparison.wallerDuncan}


def criticalValue(
  meanComparison: MeanComparison, significanceLevel: float, meanCount: int, errorDegreesOfFreedom: int,
) -> float:
  """What the standard error of a difference between two of `meanCount` means is multiplied by to test it."""
  if meanComparison is MeanComparison.dunnett:
    raise AnalysisError("Dunnett's critical difference compares with the check; see analysis.dunnett")
  if meanComparison in multipleRange:
    raise AnalysisError("a multiple range test has a critical value for each number of means spanned; see rangeValue")
  if meanComparison is MeanComparison.wallerDuncan:
    raise AnalysisError("Waller and Duncan's critical value depends on F; see wallerDuncanValue")
  if meanComparison is MeanComparison.tukeyHSD:
    return studentizedRangeQuantile(1.0 - significanceLevel, meanCount, errorDegreesOfFreedom) / math.sqrt(2.0)
  return tCriticalValue(significanceLevel / 2.0, errorDegreesOfFreedom)


def rangeValue(meanComparison: MeanComparison, significanceLevel: float, spanned: int, errorDegreesOfFreedom: int) -> float:
  """What the standard error of a difference is multiplied by to test the outer two of `spanned` means in order (Duncan 1955; Newman 1939, Keuls 1952)."""
  confidence = (1.0 - significanceLevel) ** (spanned - 1) if meanComparison is MeanComparison.duncan else 1.0 - significanceLevel
  return studentizedRangeQuantile(confidence, spanned, errorDegreesOfFreedom) / math.sqrt(2.0)


def commonValue(values: list[float]) -> float | None:
  """The one value `values` share, or None when they differ by more than rounding."""
  low, high = min(values), max(values)
  return high if high - low <= 1.0e-9 * abs(high) else None


class TreatmentGroup(BaseModel):
  """A treatment's mean, its standard error and its letter grouping."""

  model_config = ConfigDict(extra="forbid")

  treatmentCode: str
  mean: float
  standardError: float
  group: str | None


class PairComparison(BaseModel):
  """Two treatment means: their difference, its standard error, and the difference it must exceed."""

  model_config = ConfigDict(extra="forbid")

  firstTreatmentCode: str
  secondTreatmentCode: str
  difference: float
  standardError: float
  criticalDifference: float
  significant: bool


def methodKeyFor(meanComparison: MeanComparison, unequalReplication: bool = False) -> str:
  """The catalog key naming the separation method."""
  if meanComparison is MeanComparison.tukeyHSD and unequalReplication:
    return "report.method.tukeyKramer"
  return {
    MeanComparison.protectedLSD: "report.method.fisherProtectedLSD",
    MeanComparison.lsd: "report.method.fisherLSD",
    MeanComparison.tukeyHSD: "report.method.tukeyHSD",
    MeanComparison.duncan: "report.method.duncan",
    MeanComparison.studentNewmanKeuls: "report.method.studentNewmanKeuls",
    MeanComparison.wallerDuncan: "report.method.wallerDuncan",
    MeanComparison.dunnett: "report.method.dunnett",
  }[meanComparison]


class MeanSeparation(BaseModel):
  """The result of mean separation: the lettered treatment means and every pair compared."""

  model_config = ConfigDict(extra="forbid")

  methodKey: str
  significanceLevel: float
  criticalValue: float | None
  criticalDifference: float | None
  criticalRanges: list[float] | None = None
  standardError: float | None
  treatmentSignificant: bool
  groups: list[TreatmentGroup]
  comparisons: list[PairComparison]


def separateMeans(
  anovaResult: AnovaResult,
  significanceLevel: float = 0.05,
  meanComparison: MeanComparison = MeanComparison.protectedLSD,
) -> MeanSeparation:
  """Separate treatment means by the chosen test into letter groups."""
  if meanComparison is MeanComparison.dunnett:
    raise AnalysisError("Dunnett's test compares each treatment with the check rather than grouping them; use compareWithControl")
  if not 0.0 < significanceLevel < 1.0:
    raise AnalysisError(f"significance level must be in (0, 1), got {significanceLevel}")
  count, freedom = anovaResult.treatmentCount, anovaResult.errorDegreesOfFreedom
  byRange = meanComparison in multipleRange
  treatmentRow = next(row for row in anovaResult.table if row.source == "treatment")
  if byRange:
    # By how many means a pair spans, from two on; the other tests hold every pair to one value.
    critical = [rangeValue(meanComparison, significanceLevel, spanned, freedom) for spanned in range(2, count + 1)]
  elif meanComparison is MeanComparison.wallerDuncan:
    critical = [wallerDuncanValue(ratioFor(significanceLevel), treatmentRow.degreesOfFreedom, freedom, treatmentRow.fStatistic)] * (count - 1)
  else:
    critical = [criticalValue(meanComparison, significanceLevel, count, freedom)] * (count - 1)
  treatmentSignificant = treatmentRow.pValue is not None and treatmentRow.pValue <= significanceLevel
  separated = meanComparison is not MeanComparison.protectedLSD or treatmentSignificant
  means = anovaResult.treatmentMeans
  order = sorted(range(len(means)), key=lambda index: means[index].mean, reverse=True)
  comparisons = []
  differing = set()
  for higher in range(len(order)):
    for lower in range(len(order) - 1, higher, -1) if byRange else range(higher + 1, len(order)):
      first, second = order[higher], order[lower]
      difference = means[first].mean - means[second].mean
      standardError = differenceStandardError(anovaResult, first, second)
      needed = critical[lower - higher - 1] * standardError
      significant = separated and difference > needed
      if byRange:
        # No two means within a range that is not significant are told apart.
        significant = significant and all(pair in differing for pair in ((higher, lower + 1), (higher - 1, lower)) if pair[0] >= 0 and pair[1] < len(order))
      if significant:
        differing.add((higher, lower))
      comparisons.append(PairComparison(
        firstTreatmentCode=means[first].treatmentCode, secondTreatmentCode=means[second].treatmentCode,
        difference=difference, standardError=standardError, criticalDifference=needed,
        significant=significant,
      ))
  places = {means[index].treatmentCode: place for place, index in enumerate(order)}
  comparisons.sort(key=lambda pair: (places[pair.firstTreatmentCode], places[pair.secondTreatmentCode]))
  letters = lettersFor(len(order), lambda higher, lower: (higher, lower) in differing)
  commonError = commonValue([comparison.standardError for comparison in comparisons])
  common = None if byRange else commonValue([comparison.criticalDifference for comparison in comparisons])
  standardErrors = [meanStandardError(anovaResult, index) for index in order]
  return MeanSeparation(
    methodKey=methodKeyFor(meanComparison, unequalReplication=commonError is None),
    significanceLevel=significanceLevel,
    criticalValue=None if byRange else critical[0],
    criticalDifference=common,
    criticalRanges=[value * commonError for value in critical] if byRange and commonError is not None else None,
    standardError=commonValue(standardErrors),
    treatmentSignificant=treatmentSignificant,
    groups=[
      TreatmentGroup(
        treatmentCode=means[index].treatmentCode, mean=means[index].mean, standardError=standardErrors[position],
        group=letters[position],
      )
      for position, index in enumerate(order)
    ],
    comparisons=comparisons,
  )


class _TooManyGroups(Exception):
  """There are more groups of means alike than there are letters."""


def lettersFor(count: int, differ: Callable[[int, int], bool]) -> list[str] | list[None]:
  """Compact letter display for `count` means in descending order; None for each where more groups overlap than there are letters."""
  alike = [
    {other for other in range(count) if other != index and not differ(min(index, other), max(index, other))}
    for index in range(count)
  ]
  sets: list[list[int]] = []

  def grow(chosen: list[int], candidates: set[int], excluded: set[int]) -> None:
    if not candidates and not excluded:
      if len(sets) == len(ascii_letters):
        raise _TooManyGroups
      sets.append(sorted(chosen))
      return
    pivot = max(sorted(candidates | excluded), key=lambda index: len(candidates & alike[index]))
    for index in sorted(candidates - alike[pivot]):
      grow(chosen + [index], candidates & alike[index], excluded & alike[index])
      candidates = candidates - {index}
      excluded = excluded | {index}

  try:
    grow([], set(range(count)), set())
  except _TooManyGroups:
    return [None] * count
  membership: list[list[int]] = [[] for _ in range(count)]
  for letterIndex, members in enumerate(sorted(sets)):
    for position in members:
      membership[position].append(letterIndex)
  return ["".join(ascii_letters[letterIndex] for letterIndex in letters) for letters in membership]
