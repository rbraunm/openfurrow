# SPDX-License-Identifier: Apache-2.0
"""Analyses against the untreated: checks beside the plots, or a treatment of the trial."""

from __future__ import annotations

import math
from collections.abc import Sequence

import numpy
from pydantic import BaseModel, ConfigDict

from openfurrow.analysis.subsamples import plotValues
from openfurrow.analysis.anova import (
  AnalysisError,
  AnovaResult,
  TreatmentMean,
  deviationsExplained,
  exclusionsFor,
  numericRating,
  withoutExcluded,
)
from openfurrow.analysis.distributions import tDistributionSurvival
from openfurrow.analysis.missingPlots import MissingPlotPolicy
from openfurrow.analysis.oneFactor import analyzeTreatments
from openfurrow.analysis.plotsPresent import plotsPresent
from openfurrow.analysis.splitPlot import SplitPlotResult, twoStrataAnova
from openfurrow.analysis.transforms import TransformError, applyTransform
from openfurrow.schema.assessment import AssessmentDataType, EfficacyMethod, Transform, UntreatedCheck
from openfurrow.schema.deviation import Deviation
from openfurrow.schema.layout import PlotAssignment, TrialLayout
from openfurrow.schema.observation import Observation
from openfurrow.schema.treatment import TreatmentRole
from openfurrow.schema.trialPackage import CheckArrangement, DesignType, TrialPackage

treatedLevel = "treated"
untreatedLevel = "untreated"


class CheckPair(BaseModel):
  """A treated plot's value and its check's, as recorded."""

  model_config = ConfigDict(extra="forbid")

  plotNumber: int
  checkPlotNumber: int
  treatmentCode: str
  block: int
  treated: float
  check: float


class PlotEfficacy(BaseModel):
  """Percent control on one treated plot, against its own check."""

  model_config = ConfigDict(extra="forbid")

  plotNumber: int
  treatmentCode: str
  block: int
  efficacy: float


class PairedComparison(BaseModel):
  """One treatment's plots against their checks: a paired t-test over the blocks."""

  model_config = ConfigDict(extra="forbid")

  treatmentCode: str
  pairCount: int
  treatedMean: float
  checkMean: float
  meanDifference: float
  standardError: float
  tStatistic: float
  degreesOfFreedom: int
  pValue: float


def checkPairs(
  assessmentCode: str, package: TrialPackage, layout: TrialLayout, observations: list[Observation],
  missingPlots: MissingPlotPolicy = MissingPlotPolicy.refuse, deviations: Sequence[Deviation] = (),
) -> list[CheckPair]:
  """Every treated plot with its check where both have a value; a pair without one is refused unless the policy handles it."""
  if layout.checkArrangement is CheckArrangement.none:
    raise AnalysisError(f"trial '{layout.trialCode}' has no untreated checks beside its plots")
  try:
    rating = package.ratingFor(assessmentCode)
  except KeyError as error:
    raise AnalysisError(error.args[0]) from error
  if rating.dataType is not AssessmentDataType.numeric:
    raise AnalysisError(f"assessment '{assessmentCode}' is {rating.dataType.value}; checks are compared on numbers")
  excludedBy = exclusionsFor(assessmentCode, package, layout, deviations)
  values = {
    plotNumber: value
    for plotNumber, value in plotValues(
      assessmentCode, package, withoutExcluded(assessmentCode, observations, excludedBy),
    ).items()
    if value is not None
  }
  needed = [plot.plotNumber for plot in layout.plots] + [check.plotNumber for check in layout.checkPlots]
  missing = sorted(number for number in needed if number not in values)
  if missing and missingPlots is MissingPlotPolicy.refuse:
    excluded = [number for number in missing if number in excludedBy]
    raise AnalysisError(
      f"assessment '{assessmentCode}' has missing values; comparing with the checks needs every plot "
      f"and every check plot while the setting analysis.missingPlots is 'refuse'. Missing: {missing}"
      + (f"; of these a deviation excludes {excluded}" if excluded else "")
      + deviationsExplained(missing, excludedBy)
    )
  pairs = []
  for plot in sorted(layout.plots, key=lambda plot: plot.plotNumber):
    check = layout.checkFor(plot.plotNumber)
    if plot.plotNumber not in values or check.plotNumber not in values:
      continue
    pairs.append(CheckPair(
      plotNumber=plot.plotNumber, checkPlotNumber=check.plotNumber, treatmentCode=plot.treatmentCode,
      block=plot.block, treated=float(values[plot.plotNumber]), check=float(values[check.plotNumber]),
    ))
  if not pairs:
    raise AnalysisError(f"assessment '{assessmentCode}': no plot has both its own value and one from its check")
  return pairs


def _againstUntreatedTreatment(
  assessmentCode: str, package: TrialPackage, layout: TrialLayout, observations: list[Observation], missingPlots: MissingPlotPolicy, deviations: Sequence[Deviation],
) -> list[tuple[PlotAssignment, float, float]]:
  """Every other plot with its value and the untreated treatment's: that of its block, or the mean of them all where a design has no complete blocks."""
  rating = numericRating(assessmentCode, package, "percent control")
  [control] = [treatment.treatmentCode for treatment in package.treatments if treatment.role is TreatmentRole.untreatedControl]
  held = plotsPresent(assessmentCode, package.model_copy(update={
    "ratings": [one.model_copy(update={"transform": Transform.none}) if one.ratingCode == rating.ratingCode else one for one in package.ratings],
    "assessments": [one.model_copy(update={"untreatedCheck": UntreatedCheck.included}) for one in package.assessments]}), layout, observations, missingPlots, deviations, "the trial")
  whole = layout.designType in (DesignType.crd, DesignType.latinSquare)
  untreated: dict[int, list[float]] = {}
  for plot, value in zip(held.plots, held.values):
    if plot.treatmentCode == control:
      untreated.setdefault(0 if whole else plot.block, []).append(float(value))
  return [(plot, float(value), sum(own) / len(own)) for plot, value in zip(held.plots, held.values)
          if plot.treatmentCode != control and (own := untreated.get(0 if whole else plot.block))]


def _againstUntreated(
  assessmentCode: str, package: TrialPackage, layout: TrialLayout, observations: list[Observation], missingPlots: MissingPlotPolicy, deviations: Sequence[Deviation],
) -> dict[int, tuple[PlotAssignment, float, float]]:
  if layout.checkArrangement is CheckArrangement.none:
    found = _againstUntreatedTreatment(assessmentCode, package, layout, observations, missingPlots, deviations)
  else:
    plots = {plot.plotNumber: plot for plot in layout.plots}
    found = [(plots[pair.plotNumber], pair.treated, pair.check) for pair in checkPairs(assessmentCode, package, layout, observations, missingPlots, deviations)]
  return {plot.plotNumber: (plot, treated, untreated) for plot, treated, untreated in found}


def plotEfficacies(
  assessmentCode: str, package: TrialPackage, layout: TrialLayout, observations: list[Observation],
  missingPlots: MissingPlotPolicy = MissingPlotPolicy.refuse, deviations: Sequence[Deviation] = (),
) -> list[PlotEfficacy]:
  """Percent control, or percent of the untreated, on every treated plot whose values it needs are there, by the method the assessment declares."""
  efficacy = package.assessmentFor(assessmentCode).efficacy
  if efficacy is None:
    raise AnalysisError(f"assessment '{assessmentCode}' does not ask for percent control")
  held = (package, layout, observations, missingPlots, deviations)
  after = _againstUntreated(assessmentCode, *held)
  before = _againstUntreated(efficacy.baselineAssessmentCode, *held) if efficacy.method is EfficacyMethod.hendersonTilton else None
  results = []
  for plotNumber, (plot, treated, untreated) in after.items():
    if before is None:
      numerator, denominator = treated, untreated
    elif plotNumber not in before:
      continue
    else:
      _, treatedBefore, untreatedBefore = before[plotNumber]
      numerator, denominator = treated * untreatedBefore, treatedBefore * untreated
    if denominator == 0.0:
      raise AnalysisError(
        f"assessment '{assessmentCode}': plot {plotNumber} has no percent control by "
        f"{efficacy.method.value}; its check gives nothing to compare against (a zero divisor)"
      )
    percent = 100.0 * numerator / denominator
    results.append(PlotEfficacy(
      plotNumber=plotNumber, treatmentCode=plot.treatmentCode, block=plot.block, efficacy=percent if efficacy.method is EfficacyMethod.percentOfUntreated else 100.0 - percent))
  return results


def analyzeEfficacy(
  assessmentCode: str, package: TrialPackage, layout: TrialLayout, observations: list[Observation],
  missingPlots: MissingPlotPolicy = MissingPlotPolicy.refuse, deviations: Sequence[Deviation] = (),
) -> AnovaResult:
  """The trial's ANOVA of percent control, plot by plot; an untreated treatment, which it is measured by, has none and is left out."""
  found = [Observation(plotNumber=one.plotNumber, assessmentCode=assessmentCode, value=one.efficacy)
           for one in plotEfficacies(assessmentCode, package, layout, observations, missingPlots, deviations)]
  assessment, rating = package.assessmentFor(assessmentCode), package.ratingFor(assessmentCode)
  derived = package.model_copy(update={
    "ratings": [rating.model_copy(update={"unit": "%", "minValue": None, "maxValue": None, "scoreMeanings": None, "transform": Transform.none, "transformOffset": 0.0})],
    "assessments": [assessment.model_copy(update={"efficacy": None, "subsamples": None} | (
      {"untreatedCheck": UntreatedCheck.excluded} if layout.checkArrangement is CheckArrangement.none else {}))]})
  return analyzeTreatments(assessmentCode, derived, layout, found, missingPlots, deviations)


def _onDeclaredScale(
  assessmentCode: str, package: TrialPackage, values: list[float],
) -> tuple[list[float], Transform, float]:
  rating = package.ratingFor(assessmentCode)
  if rating.transform is Transform.none:
    return values, rating.transform, rating.transformOffset
  try:
    return applyTransform(rating.transform, values, rating.transformOffset), rating.transform, rating.transformOffset
  except TransformError as error:
    raise AnalysisError(f"assessment '{assessmentCode}': {error}") from error


def analyzeHalves(
  assessmentCode: str, package: TrialPackage, layout: TrialLayout, observations: list[Observation],
  deviations: Sequence[Deviation] = (),
) -> SplitPlotResult:
  """Treated and untreated halves as subplots of each plot (adjacent checks)."""
  if layout.checkArrangement is not CheckArrangement.adjacent:
    raise AnalysisError("treated and untreated halves are analysed together only for adjacent checks")
  pairs = checkPairs(assessmentCode, package, layout, observations, deviations=deviations)
  treatmentCodes = [treatment.treatmentCode for treatment in package.treatments]
  scaled, transform, offset = _onDeclaredScale(
    assessmentCode, package, [value for pair in pairs for value in (pair.treated, pair.check)],
  )
  values = numpy.empty((layout.replications, len(treatmentCodes), 2), dtype=float)
  for index, pair in enumerate(pairs):
    position = (pair.block - 1, treatmentCodes.index(pair.treatmentCode))
    values[position + (0,)] = scaled[2 * index]
    values[position + (1,)] = scaled[2 * index + 1]
  treatmentMeans = [
    TreatmentMean(treatmentCode=code, mean=float(values[:, index, 0].mean()), observationCount=layout.replications)
    for index, code in enumerate(treatmentCodes)
  ]
  return twoStrataAnova(
    assessmentCode, values, treatmentCodes, [treatedLevel, untreatedLevel], "treatment", "half",
    transform, offset, treatmentMeans, DesignType.rcbd,
  )


def compareWithChecks(
  assessmentCode: str, package: TrialPackage, layout: TrialLayout, observations: list[Observation],
  missingPlots: MissingPlotPolicy = MissingPlotPolicy.refuse, deviations: Sequence[Deviation] = (),
) -> list[PairedComparison]:
  """For each treatment, a paired t-test of its plots against their checks, over the pairs whose values are there."""
  pairs = checkPairs(assessmentCode, package, layout, observations, missingPlots, deviations)
  scaled, _, _ = _onDeclaredScale(
    assessmentCode, package, [value for pair in pairs for value in (pair.treated, pair.check)],
  )
  byTreatment: dict[str, list[tuple[float, float]]] = {}
  for index, pair in enumerate(pairs):
    byTreatment.setdefault(pair.treatmentCode, []).append((scaled[2 * index], scaled[2 * index + 1]))
  comparisons = []
  for treatment in package.treatments:
    members = byTreatment.get(treatment.treatmentCode, [])
    count = len(members)
    if count < 2:
      raise AnalysisError(
        f"assessment '{assessmentCode}', treatment '{treatment.treatmentCode}': {count} plot(s) with a check to compare; "
        f"a paired t-test needs two"
      )
    differences = [treated - check for treated, check in members]
    meanDifference = sum(differences) / count
    variance = sum((difference - meanDifference) ** 2 for difference in differences) / (count - 1)
    if variance == 0.0:
      raise AnalysisError(
        f"assessment '{assessmentCode}', treatment '{treatment.treatmentCode}': every plot differs from its "
        f"check by the same amount, so the paired t-test has no variation to test against"
      )
    standardError = math.sqrt(variance / count)
    tStatistic = meanDifference / standardError
    comparisons.append(PairedComparison(
      treatmentCode=treatment.treatmentCode,
      pairCount=count,
      treatedMean=sum(treated for treated, _ in members) / count,
      checkMean=sum(check for _, check in members) / count,
      meanDifference=meanDifference,
      standardError=standardError,
      tStatistic=tStatistic,
      degreesOfFreedom=count - 1,
      pValue=min(1.0, 2.0 * tDistributionSurvival(abs(tStatistic), count - 1)),
    ))
  return comparisons
