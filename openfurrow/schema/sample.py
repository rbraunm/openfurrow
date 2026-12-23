# SPDX-License-Identifier: Apache-2.0
"""Samples taken from plots, the laboratories they were sent to, and what came back."""

from __future__ import annotations

from collections.abc import Sequence

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from openfurrow.i18n.phrase import Phrase
from openfurrow.schema.dateAndTime import CalendarDate
from openfurrow.schema.layout import TrialLayout
from openfurrow.schema.quantity import Quantity, requirePositive
from openfurrow.schema.trialPackage import TrialPackage

longestCode = 60
longestWords = 400


class SampleError(ValueError):
  """A sample or a submission that does not fit its trial; `phrase` says why where a sampler reads it."""

  def __init__(self, message: str, phrase: Phrase | None = None) -> None:
    super().__init__(message)
    self.phrase = phrase


class Sample(BaseModel):
  """What was taken from one plot for a laboratory to determine."""

  model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

  sampleCode: str = Field(min_length=1, max_length=longestCode, description="The code on the container, unique in the trial.")
  plotNumber: int = Field(gt=0, description="The plot it was taken from; one plot, never a composite of several.")
  subsample: int | None = Field(default=None, ge=1, description="Which subsample of the plot, when the assessments take subsamples.")
  material: str = Field(min_length=1, max_length=longestWords, description="What it is of, e.g. grain, soil 0-30 cm, youngest mature leaf.")
  takenOn: CalendarDate
  takenBy: str = Field(min_length=1, max_length=longestWords)
  amount: Quantity | None = Field(default=None, description="How much was taken, e.g. 500 g or 1 kg.")
  storage: str | None = Field(default=None, min_length=1, max_length=longestWords, description="How it is kept until it is sent, e.g. frozen at -20 C.")
  assessmentCodes: list[str] = Field(min_length=1, description="The trial's assessments the laboratory is to fill from it.")
  note: str | None = Field(default=None, min_length=1, max_length=longestWords)

  @model_validator(mode="after")
  def factsAgreeWithEachOther(self) -> Sample:
    if self.amount is not None:
      requirePositive(self.amount, "amount")
    if len(set(self.assessmentCodes)) != len(self.assessmentCodes):
      raise ValueError(f"assessmentCodes {self.assessmentCodes} names an assessment twice")
    return self


class Submission(BaseModel):
  """A set of samples sent to a laboratory, and what the laboratory returned."""

  model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

  submissionCode: str = Field(min_length=1, max_length=longestCode, description="The code of the consignment in the trial, unique in it.")
  laboratory: str = Field(min_length=1, max_length=longestWords, description="The laboratory it was sent to.")
  sentOn: CalendarDate
  sentBy: str = Field(min_length=1, max_length=longestWords)
  consignment: str | None = Field(default=None, min_length=1, max_length=longestCode, description="The carrier's tracking reference.")
  sampleCodes: list[str] = Field(min_length=1, description="The samples in it.")
  receivedOn: CalendarDate | None = Field(default=None, description="The day the laboratory said it had them.")
  reportedOn: CalendarDate | None = Field(default=None, description="The day the laboratory reported its results.")
  reportReference: str | None = Field(default=None, min_length=1, max_length=longestWords, description="The reference of the laboratory's report.")

  @model_validator(mode="after")
  def daysFollowEachOther(self) -> Submission:
    if len(set(self.sampleCodes)) != len(self.sampleCodes):
      raise ValueError(f"sampleCodes {self.sampleCodes} names a sample twice")
    if self.receivedOn is not None and self.receivedOn < self.sentOn:
      raise ValueError(f"submission '{self.submissionCode}' was sent on {self.sentOn} and cannot have been received before, on {self.receivedOn}")
    if self.reportedOn is not None:
      earliest = self.receivedOn or self.sentOn
      if self.reportedOn < earliest:
        raise ValueError(f"submission '{self.submissionCode}' was reported on {self.reportedOn}, before the day it reached the laboratory, {earliest}")
    if self.reportReference is not None and self.reportedOn is None:
      raise ValueError(f"submission '{self.submissionCode}' names a report reference but no day it was reported")
    return self

  @property
  def isReported(self) -> bool:
    return self.reportedOn is not None


def _refusal(error: ValidationError) -> SampleError:
  """What is wrong with what a person stated, each problem with the field it is about."""
  problems = []
  for problem in error.errors():
    message = problem["msg"].removeprefix("Value error, ")
    where = ".".join(str(part) for part in problem["loc"])
    problems.append(f"{where}: {message}" if where else message)
  return SampleError("; ".join(problems))


def sampleFrom(stated: dict) -> Sample:
  """A sample as a surface was given it; what does not hold together is refused in one line."""
  try:
    return Sample.model_validate(stated)
  except ValidationError as error:
    raise _refusal(error) from error


def submissionFrom(stated: dict) -> Submission:
  """A submission as a surface was given it."""
  try:
    return Submission.model_validate(stated)
  except ValidationError as error:
    raise _refusal(error) from error


def submissionOfSample(sampleCode: str, submissions: Sequence[Submission]) -> Submission | None:
  """The submission a sample went in, if it has been sent."""
  for submission in submissions:
    if sampleCode in submission.sampleCodes:
      return submission
  return None


def samplesHeld(samples: Sequence[Sample], submissions: Sequence[Submission]) -> list[Sample]:
  """The samples taken and not yet sent anywhere."""
  return [sample for sample in samples if submissionOfSample(sample.sampleCode, submissions) is None]


def samplesAwaited(samples: Sequence[Sample], submissions: Sequence[Submission]) -> list[Sample]:
  """The samples sent to a laboratory that has not reported."""
  pending = {code for submission in submissions if not submission.isReported for code in submission.sampleCodes}
  return [sample for sample in samples if sample.sampleCode in pending]


def checkSamples(
  package: TrialPackage, layout: TrialLayout, samples: Sequence[Sample], submissions: Sequence[Submission],
) -> None:
  """Raise unless every sample names a plot and assessments of the trial, and every submission samples of it."""
  codes = [sample.sampleCode for sample in samples]
  if len(set(codes)) != len(codes):
    twice = sorted({code for code in codes if codes.count(code) > 1})
    raise SampleError(f"sample codes are unique in a trial; {twice} is given twice",
                      Phrase("sample.codeTwice", {"codes": twice}))
  plotNumbers = {plot.plotNumber for plot in layout.plots} | {check.plotNumber for check in layout.checkPlots}
  for sample in samples:
    where = f"sample '{sample.sampleCode}'"
    said = Phrase("sample.where", {"sample": sample.sampleCode})
    if sample.plotNumber not in plotNumbers:
      raise SampleError(f"{where}: plot {sample.plotNumber} is not in the trial's layout",
                        Phrase("sample.noSuchPlot", {"where": said, "plot": sample.plotNumber}))
    for code in sample.assessmentCodes:
      try:
        assessment = package.assessmentFor(code)
      except KeyError as error:
        raise SampleError(f"{where}: assessment '{code}' is not declared in the trial",
                          Phrase("sample.noSuchAssessment", {"where": said, "assessment": code})) from error
      if assessment.calculation is not None:
        raise SampleError(
          f"{where}: assessment '{code}' is worked out from others, so no laboratory fills it; name the assessments "
          f"its calculation reads"
        )
      if assessment.subsamples is None and sample.subsample is not None:
        raise SampleError(f"{where}: assessment '{code}' takes no subsamples, so the sample names none",
                          Phrase("sample.noSubsamples", {"where": said, "assessment": code}))
      if assessment.subsamples is not None:
        if sample.subsample is None:
          raise SampleError(f"{where}: assessment '{code}' takes subsamples, so the sample says which it is of",
                            Phrase("sample.subsampleNeeded", {"where": said, "assessment": code}))
        if sample.subsample > assessment.subsamples.count:
          raise SampleError(
            f"{where}: assessment '{code}' takes {assessment.subsamples.count} subsamples of a plot, not a "
            f"subsample {sample.subsample}",
            Phrase("sample.subsampleBeyond", {"where": said, "assessment": code,
                                              "count": assessment.subsamples.count, "subsample": sample.subsample}))
  submissionCodes = [submission.submissionCode for submission in submissions]
  if len(set(submissionCodes)) != len(submissionCodes):
    raise SampleError(
      f"submission codes are unique in a trial; "
      f"{sorted({code for code in submissionCodes if submissionCodes.count(code) > 1})} is given twice"
    )
  taken = {sample.sampleCode: sample for sample in samples}
  sent: dict[str, str] = {}
  for submission in submissions:
    where = f"submission '{submission.submissionCode}'"
    said = Phrase("sample.whereSubmission", {"submission": submission.submissionCode})
    for code in submission.sampleCodes:
      sample = taken.get(code)
      if sample is None:
        raise SampleError(f"{where}: '{code}' is not a sample of this trial")
      if code in sent:
        raise SampleError(f"{where}: sample '{code}' was already sent in submission '{sent[code]}'; a sample is sent once",
                        Phrase("sample.sentOnce", {"where": said, "sample": code, "submission": sent[code]}))
      sent[code] = submission.submissionCode
      if submission.sentOn < sample.takenOn:
        raise SampleError(
          f"{where}: it was sent on {submission.sentOn}, before sample '{code}' was taken on {sample.takenOn}"
        )
