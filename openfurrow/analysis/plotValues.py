# SPDX-License-Identifier: Apache-2.0
"""Each plot's value of an assessment: as recorded, from its subsamples, or worked out from other assessments."""

from __future__ import annotations

import datetime
from collections.abc import Container

from openfurrow.analysis.anova import AnalysisError, sowingDay
from openfurrow.schema.assessment import Assessment, AssessmentDataType, SubsampleRule
from openfurrow.schema.formula import FormulaError, formulaOf
from openfurrow.schema.observation import Observation
from openfurrow.schema.trialPackage import TrialPackage


def analysedValues(
  assessmentCode: str, package: TrialPackage, observations: list[Observation], excluded: Container[int] = (),
) -> dict[int, float | str | None]:
  """Every plot's value as an analysis measures it: a number as it was recorded, a date as the days from the day the trial was sown."""
  held = plotValues(assessmentCode, package, observations, excluded)
  if package.ratingFor(assessmentCode).dataType is not AssessmentDataType.date:
    return held
  sown = sowingDay(assessmentCode, package, "the analysis")
  return {plotNumber: None if value is None else float((datetime.date.fromisoformat(str(value)) - sown).days)
          for plotNumber, value in held.items()}


def plotValues(
  assessmentCode: str, package: TrialPackage, observations: list[Observation], excluded: Container[int] = (),
) -> dict[int, float | str | None]:
  """The value of every plot that has something recorded for the assessment or for what it is worked out from, but those `excluded`."""
  try:
    assessment = package.assessmentFor(assessmentCode)
  except KeyError as error:
    raise AnalysisError(error.args[0]) from error
  if assessment.calculation is not None:
    return _calculated(assessment, package, observations, excluded)
  subsamples = assessment.subsamples
  given = [observation for observation in observations if observation.assessmentCode == assessmentCode and observation.plotNumber not in excluded]
  if subsamples is None:
    return {observation.plotNumber: observation.value for observation in given}
  recorded: dict[int, list[float]] = {}
  for observation in given:
    values = recorded.setdefault(observation.plotNumber, [])
    if observation.value is not None:
      values.append(float(observation.value))
  if subsamples.rule is SubsampleRule.sum:
    short = sorted(plot for plot, values in recorded.items() if 0 < len(values) < subsamples.count)
    if short:
      raise AnalysisError(
        f"assessment '{assessmentCode}' sums its {subsamples.count} subsamples, and plots {short} are short of "
        f"some; a total over fewer units is not comparable"
      )
    return {plot: (sum(values) if values else None) for plot, values in recorded.items()}
  return {plot: (sum(values) / len(values) if values else None) for plot, values in recorded.items()}


def _calculated(assessment: Assessment, package: TrialPackage, observations: list[Observation], excluded: Container[int]) -> dict[int, float | None]:
  """A plot without one of the values it takes has none."""
  calculation, code = assessment.calculation, assessment.assessmentCode
  held = {source: plotValues(source, package, observations, excluded) for source in calculation.sourceCodes}
  numbers = sorted(set().union(*held.values()))
  if calculation.formula is not None:
    worked = formulaOf(calculation.formula).valueFor
  else:
    parts = calculation.yieldFromPlot
    factor = parts.factor(package.ratingFor(parts.weightAssessmentCode).unit, package.ratingFor(code).unit)

    def worked(values: dict[str, float]) -> float:
      if parts.moistureAssessmentCode is None:
        return values[parts.weightAssessmentCode] * factor
      moisture = values[parts.moistureAssessmentCode]
      if not 0.0 <= moisture < 100.0:
        raise FormulaError(f"a moisture is from 0 to less than 100 %, got {moisture:g}")
      return values[parts.weightAssessmentCode] * (100.0 - moisture) / (100.0 - parts.standardMoisture) * factor

  results: dict[int, float | None] = {}
  for number in numbers:
    values = {source: found.get(number) for source, found in held.items()}
    if any(value is None for value in values.values()):
      results[number] = None
      continue
    try:
      results[number] = worked({source: float(value) for source, value in values.items()})
    except FormulaError as error:
      raise AnalysisError(f"assessment '{code}' cannot be worked out on plot {number}: {error}") from error
  return results


def missingSubsamples(assessmentCode: str, package: TrialPackage, observations: list[Observation]) -> dict[int, int]:
  """For a mean of subsamples: each plot with a value but fewer than the full count, and how many it lacks."""
  subsamples = package.assessmentFor(assessmentCode).subsamples
  if subsamples is None:
    return {}
  recorded: dict[int, int] = {}
  for observation in observations:
    if observation.assessmentCode == assessmentCode:
      recorded.setdefault(observation.plotNumber, 0)
      if observation.value is not None:
        recorded[observation.plotNumber] += 1
  return {plot: subsamples.count - count for plot, count in sorted(recorded.items()) if 0 < count < subsamples.count}
