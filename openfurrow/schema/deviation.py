# SPDX-License-Identifier: Apache-2.0
"""Deviations: what happened to a plot, a block or the trial that the plan did not foresee."""

from __future__ import annotations

from collections.abc import Sequence
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from openfurrow.schema.dateAndTime import CalendarDate
from openfurrow.schema.layout import TrialLayout
from openfurrow.schema.trialPackage import DesignType, TrialPackage


class DeviationError(ValueError):
  """A deviation that does not fit its trial, or a question about deviations that has no answer yet."""


class DeviationKind(str, Enum):
  """What kind of thing happened."""

  plotLostOrDamaged = "plotLostOrDamaged"
  treatmentMisapplied = "treatmentMisapplied"
  plantingNotAsPlanned = "plantingNotAsPlanned"
  assessmentNotAsPlanned = "assessmentNotAsPlanned"
  other = "other"


class DeviationExtent(str, Enum):
  """How much of the trial a deviation concerns; always stated, never read off an empty list."""

  trial = "trial"
  blocks = "blocks"
  plots = "plots"


class AnalysisConsequence(str, Enum):
  """What a deviation does to the analysis."""

  none = "none"
  valuesExcluded = "valuesExcluded"


analysedAsApplied = "analysedAsApplied"


class Withdrawal(BaseModel):
  """That a deviation was recorded in error: the day it was withdrawn, by whom and why."""

  model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

  withdrawnOn: CalendarDate
  withdrawnBy: str = Field(min_length=1)
  reason: str = Field(min_length=1)


class DeviationFacts(BaseModel):
  """What a person states about a deviation."""

  model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

  kind: DeviationKind
  noticedOn: CalendarDate = Field(description="The day it was noticed.")
  noticedBy: str = Field(min_length=1, description="Who noticed it.")
  description: str = Field(min_length=1, description="What happened, in the person's words.")
  extent: DeviationExtent
  blocks: list[int] = Field(default_factory=list, description="The blocks concerned, when the extent is blocks.")
  plotNumbers: list[int] = Field(
    default_factory=list, description="The plots or check plots concerned, when the extent is plots.",
  )
  applicationCode: str | None = Field(default=None, min_length=1, description="The application it concerns, if one.")
  assessmentCode: str | None = Field(default=None, min_length=1, description="The assessment it concerns, if one.")
  appliedTreatmentCode: str | None = Field(
    default=None, min_length=1,
    description="A misapplied treatment: the trial's treatment the plots actually received, when it was one of them.",
  )
  consequence: AnalysisConsequence
  excludedFrom: CalendarDate | None = Field(
    default=None, description="Values are excluded for every assessment dated on this day or later.",
  )
  excludedAssessmentCodes: list[str] = Field(
    default_factory=list, description="Values are excluded for these assessments.",
  )

  @field_validator("consequence", mode="before")
  @classmethod
  def aPlotIsNotAnalysedUnderAnotherTreatment(cls, consequence: object) -> object:
    if consequence == analysedAsApplied:
      raise ValueError(
        f"the consequence '{analysedAsApplied}' is not supported: a plot is analysed under the treatment the layout "
        f"gives it or left out, never under the treatment it received. Moving it would leave its block without one "
        f"treatment and with two plots of another, a layout no analysis here is validated for, and would compare "
        f"treatments on a plot the randomization did not give them. Record what was applied in appliedTreatmentCode "
        f"or the description, and choose '{AnalysisConsequence.valuesExcluded.value}' or "
        f"'{AnalysisConsequence.none.value}'"
      )
    return consequence

  @model_validator(mode="after")
  def factsAgreeWithEachOther(self) -> DeviationFacts:
    for name, given, wanted in (
      ("blocks", self.blocks, self.extent is DeviationExtent.blocks),
      ("plotNumbers", self.plotNumbers, self.extent is DeviationExtent.plots),
    ):
      if wanted and not given:
        raise ValueError(f"a deviation whose extent is {self.extent.value} names its {name}")
      if given and not wanted:
        raise ValueError(f"a deviation whose extent is {self.extent.value} names no {name}")
      if len(set(given)) != len(given) or any(number < 1 for number in given):
        raise ValueError(f"{name} {given} are numbers from 1, each given once")
    if self.appliedTreatmentCode is not None and self.kind is not DeviationKind.treatmentMisapplied:
      raise ValueError(
        f"appliedTreatmentCode says which treatment a misapplication put on the plots; this deviation is "
        f"{self.kind.value}"
      )
    if self.kind is DeviationKind.assessmentNotAsPlanned and self.assessmentCode is None:
      raise ValueError("an assessment not taken as planned names its assessmentCode")
    byDate, byAssessment = self.excludedFrom is not None, bool(self.excludedAssessmentCodes)
    if self.consequence is AnalysisConsequence.none and (byDate or byAssessment):
      raise ValueError("a deviation without consequence for the analysis excludes nothing; it names no excludedFrom "
                       "and no excludedAssessmentCodes")
    if self.consequence is AnalysisConsequence.valuesExcluded and byDate == byAssessment:
      raise ValueError("a deviation that excludes values says for which assessments, in exactly one way: every "
                       "assessment from a day (excludedFrom) or the assessments named (excludedAssessmentCodes)")
    if len(set(self.excludedAssessmentCodes)) != len(self.excludedAssessmentCodes):
      raise ValueError(f"excludedAssessmentCodes {self.excludedAssessmentCodes} names an assessment twice")
    return self


class Deviation(DeviationFacts):
  """A deviation as the trial records it: numbered, and withdrawn or not."""

  number: int = Field(ge=1, description="Its number in the trial, in the order recorded.")
  withdrawal: Withdrawal | None = None

  @model_validator(mode="after")
  def withdrawnAfterItWasNoticed(self) -> Deviation:
    if self.withdrawal is not None and self.withdrawal.withdrawnOn < self.noticedOn:
      raise ValueError(
        f"deviation {self.number} was noticed on {self.noticedOn} and cannot have been withdrawn before, on "
        f"{self.withdrawal.withdrawnOn}"
      )
    return self

  @property
  def inForce(self) -> bool:
    return self.withdrawal is None

  def facts(self) -> DeviationFacts:
    return DeviationFacts(**self.model_dump(exclude={"number", "withdrawal"}))


def _refusal(error: ValidationError) -> DeviationError:
  """What is wrong with what a person stated, each problem with the field it is about."""
  problems = []
  for problem in error.errors():
    message = problem["msg"].removeprefix("Value error, ")
    where = ".".join(str(part) for part in problem["loc"])
    problems.append(f"{where}: {message}" if where else message)
  return DeviationError("; ".join(problems))


def factsFrom(stated: dict) -> DeviationFacts:
  """The facts of a deviation as a surface was given them; what does not hold together is refused in one line."""
  try:
    return DeviationFacts.model_validate(stated)
  except ValidationError as error:
    raise _refusal(error) from error


def withdrawalFrom(stated: dict) -> Withdrawal:
  """A withdrawal as a surface was given it."""
  try:
    return Withdrawal.model_validate(stated)
  except ValidationError as error:
    raise _refusal(error) from error


def numbered(number: int, facts: DeviationFacts, withdrawal: Withdrawal | None = None) -> Deviation:
  """The deviation of that number stating these facts, withdrawn or not."""
  try:
    return Deviation(number=number, withdrawal=withdrawal, **facts.model_dump())
  except ValidationError as error:
    raise _refusal(error) from error


def plotsConcerned(deviation: DeviationFacts, layout: TrialLayout) -> list[int]:
  """The plots and check plots a deviation concerns, by number."""
  every = {plot.plotNumber: plot.block for plot in layout.plots} | {
    check.plotNumber: check.block for check in layout.checkPlots
  }
  if deviation.extent is DeviationExtent.plots:
    return sorted(deviation.plotNumbers)
  if deviation.extent is DeviationExtent.blocks:
    return sorted(number for number, block in every.items() if block in deviation.blocks)
  return sorted(every)


def deviationsByPlot(layout: TrialLayout, deviations: Sequence[Deviation]) -> dict[int, list[Deviation]]:
  """The deviations in force that concern each plot and check plot, in the order recorded."""
  concerning: dict[int, list[Deviation]] = {}
  for deviation in sorted(deviations, key=lambda deviation: deviation.number):
    if deviation.inForce:
      for plotNumber in plotsConcerned(deviation, layout):
        concerning.setdefault(plotNumber, []).append(deviation)
  return concerning


def checkDeviations(package: TrialPackage, layout: TrialLayout, deviations: Sequence[Deviation]) -> None:
  """Raise unless the deviations are numbered 1, 2, 3 and each names only what the trial has."""
  numbers = [deviation.number for deviation in deviations]
  if sorted(numbers) != list(range(1, len(numbers) + 1)):
    raise DeviationError(
      f"deviations are numbered 1 to {len(numbers)} in the order they were recorded, each once, and none is ever "
      f"removed; got {sorted(numbers)}"
    )
  treatmentOf = {plot.plotNumber: plot.treatmentCode for plot in layout.plots}
  plotNumbers = set(treatmentOf) | {check.plotNumber for check in layout.checkPlots}
  applicationCodes = {application.applicationCode for application in package.applications}
  assessmentCodes = {assessment.assessmentCode for assessment in package.assessments}
  treatmentCodes = {treatment.treatmentCode for treatment in package.treatments}
  for deviation in deviations:
    where = f"deviation {deviation.number}"
    if deviation.extent is DeviationExtent.blocks:
      if package.design.designType is DesignType.crd:
        raise DeviationError(f"{where}: a completely randomized design has no blocks; name the plots")
      beyond = sorted(set(deviation.blocks) - set(range(1, layout.replications + 1)))
      if beyond:
        raise DeviationError(f"{where}: blocks {beyond} are not blocks of the trial, which has 1 to {layout.replications}")
    stray = sorted(set(deviation.plotNumbers) - plotNumbers)
    if stray:
      raise DeviationError(f"{where}: plots {stray} are not in the trial's layout")
    if deviation.applicationCode is not None and deviation.applicationCode not in applicationCodes:
      raise DeviationError(f"{where}: application '{deviation.applicationCode}' is not declared in the trial")
    named = set(deviation.excludedAssessmentCodes) | ({deviation.assessmentCode} - {None})
    unknown = sorted(named - assessmentCodes)
    if unknown:
      raise DeviationError(f"{where}: assessment(s) {unknown} are not declared in the trial")
    applied = deviation.appliedTreatmentCode
    if applied is not None:
      if applied not in treatmentCodes:
        raise DeviationError(
          f"{where}: treatment '{applied}' is not one of the trial's; what else was applied belongs in the description"
        )
      planned = sorted(number for number in plotsConcerned(deviation, layout) if treatmentOf.get(number) == applied)
      if planned:
        raise DeviationError(
          f"{where}: plots {planned} are planned for treatment '{applied}', so receiving it is no misapplication"
        )


def excludedPlots(
  assessmentCode: str, package: TrialPackage, layout: TrialLayout, deviations: Sequence[Deviation],
) -> dict[int, list[Deviation]]:
  """The plots whose values one assessment's analysis leaves out; one worked out from others leaves out what they do."""
  try:
    assessment = package.assessmentFor(assessmentCode)
  except KeyError as error:
    raise DeviationError(error.args[0]) from error
  excluded: dict[int, list[Deviation]] = {}
  if assessment.calculation is not None:
    found = [excludedPlots(source, package, layout, deviations) for source in assessment.calculation.sourceCodes]
    found += [{number: [deviation] for number in plotsConcerned(deviation, layout)} for deviation in deviations
              if deviation.inForce and deviation.consequence is AnalysisConsequence.valuesExcluded and assessmentCode in deviation.excludedAssessmentCodes]
    for plots in found:
      for number, held in plots.items():
        known = excluded.setdefault(number, [])
        known += [deviation for deviation in held if deviation not in known]
    return {number: sorted(held, key=lambda deviation: deviation.number) for number, held in excluded.items()}
  for deviation in sorted(deviations, key=lambda deviation: deviation.number):
    if not deviation.inForce or deviation.consequence is not AnalysisConsequence.valuesExcluded:
      continue
    if deviation.excludedFrom is None:
      applies = assessmentCode in deviation.excludedAssessmentCodes
    elif assessment.date is None:
      raise DeviationError(
        f"assessment '{assessmentCode}' has no date, and deviation {deviation.number} excludes values from every "
        f"assessment from {deviation.excludedFrom} on; whether it falls before or after cannot be told. Record the "
        f"assessment's date, or change the deviation to name the assessments it excludes"
      )
    else:
      applies = assessment.date >= deviation.excludedFrom
    if applies:
      for plotNumber in plotsConcerned(deviation, layout):
        excluded.setdefault(plotNumber, []).append(deviation)
  return excluded
