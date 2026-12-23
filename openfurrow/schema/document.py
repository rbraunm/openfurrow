# SPDX-License-Identifier: Apache-2.0
"""The trial document: the portable unit of a trial."""

from __future__ import annotations

import math

import hashlib
import json
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from openfurrow.i18n import sourceLocale, translatorFor
from openfurrow.i18n.phrase import Phrase
from openfurrow.schema.assessment import AssessmentDataType, Rating
from openfurrow.schema.assessment import longestText
from openfurrow.schema.dateAndTime import isCalendarDay
from openfurrow.schema.deviation import Deviation, checkDeviations
from openfurrow.schema.layout import CheckPlot, PlotAssignment, TrialLayout
from openfurrow.schema.observation import Observation
from openfurrow.schema.plotNote import PlotNote, checkPlotNotes
from openfurrow.schema.sample import Sample, Submission, checkSamples
from openfurrow.schema.trialPackage import RandomizationMethod, TrialPackage
from openfurrow.schema.upgrade import upgraded


class TrialDocument(BaseModel):
  """A trial package, its layout, its observations, its deviations, the notes written about its plots and the samples taken from them: the exportable, hashable trial."""

  model_config = ConfigDict(extra="forbid")

  package: TrialPackage
  layout: list[PlotAssignment]
  checkPlots: list[CheckPlot] = Field(default_factory=list, description="Untreated checks beside the plots.")
  observations: list[Observation] = Field(default_factory=list)
  deviations: list[Deviation] = Field(default_factory=list, description="What happened that the plan did not foresee.")
  plotNotes: list[PlotNote] = Field(default_factory=list, description="What people wrote about single plots.")
  samples: list[Sample] = Field(default_factory=list, description="What was taken from plots for a laboratory.")
  submissions: list[Submission] = Field(default_factory=list, description="The sets of samples sent to laboratories.")

  @model_validator(mode="before")
  @classmethod
  def writtenByThisSchema(cls, given: Any) -> Any:
    return upgraded(given) if isinstance(given, dict) else given

  @model_validator(mode="after")
  def layoutBelongsToThePackage(self) -> TrialDocument:
    design = self.package.design
    layout = TrialLayout.forPackage(self.package, self.layout, self.checkPlots)

    if design.randomizationMethod is not RandomizationMethod.imported:
      # Imported here, not at the top: the design package builds on this schema
      # package, so a top-level import would make the two depend on import order.
      from openfurrow.design.randomization import generateLayout

      generated = generateLayout(self.package)
      if (_byPlotNumber(self.layout) != _byPlotNumber(generated.plots)
          or _byPlotNumber(self.checkPlots) != _byPlotNumber(generated.checkPlots)):
        raise ValueError(
          f"the layout is not the one method '{design.randomizationMethod.value}' produces "
          f"from seed {design.randomizationSeed}; a layout made or changed elsewhere is "
          f"declared with randomizationMethod '{RandomizationMethod.imported.value}'"
        )

    checkObservationValues(self.package, self.observations)
    plotNumbers = {plot.plotNumber for plot in self.layout} | {check.plotNumber for check in self.checkPlots}
    stray = sorted({observation.plotNumber for observation in self.observations} - plotNumbers)
    if stray:
      raise ValueError(f"observations reference plots that are not in the layout: {stray}")
    checkDeviations(self.package, layout, self.deviations)
    checkPlotNotes(self.package, layout, self.plotNotes)
    checkSamples(self.package, layout, self.samples, self.submissions)
    return self

  def canonicalDict(self) -> dict:
    """A deterministic dict of the document: plots, observations, deviations, notes and samples sorted, JSON-mode values."""
    return {
      "package": self.package.model_dump(mode="json"),
      "layout": sorted(
        (plot.model_dump(mode="json") for plot in self.layout),
        key=lambda row: row["plotNumber"],
      ),
      "checkPlots": sorted(
        (check.model_dump(mode="json") for check in self.checkPlots),
        key=lambda row: row["plotNumber"],
      ),
      "observations": sorted(
        (observation.model_dump(mode="json") for observation in self.observations),
        key=lambda row: (row["plotNumber"], row["assessmentCode"], row["subsample"] or 0),
      ),
      "deviations": sorted(
        (deviation.model_dump(mode="json") for deviation in self.deviations),
        key=lambda row: row["number"],
      ),
      "plotNotes": sorted(
        (note.model_dump(mode="json") for note in self.plotNotes),
        key=lambda row: row["number"],
      ),
      "samples": sorted(
        (sample.model_dump(mode="json") for sample in self.samples),
        key=lambda row: row["sampleCode"],
      ),
      "submissions": sorted(
        (submission.model_dump(mode="json") for submission in self.submissions),
        key=lambda row: row["submissionCode"],
      ),
    }


def isOutOfRange(rating: Rating, value: float) -> bool:
  """True when a numeric value lies outside the rating's limits, or between the scores of one that has scores."""
  if rating.scoreMeanings is not None and not float(value).is_integer():
    return True
  return (rating.minValue is not None and value < rating.minValue) or (
    rating.maxValue is not None and value > rating.maxValue
  )


class ValueRefused(ValueError):
  """A value that is not recorded; `phrase` says why in the reader's language, since a rater reads it."""

  def __init__(self, phrase: Phrase) -> None:
    super().__init__(phrase.said(translatorFor(sourceLocale)))
    self.phrase = phrase


def checkObservationValues(package: TrialPackage, observations: list[Observation]) -> None:
  """Raise unless every value fits its assessment's rating."""
  seen = set()
  for observation in observations:
    where = Phrase("value.where", {"plot": observation.plotNumber, "assessment": observation.assessmentCode})
    refuse = lambda key, **values: ValueRefused(Phrase(key, {"where": where} | values))
    try:
      rating = package.ratingFor(observation.assessmentCode)
    except KeyError as error:
      raise refuse("value.noSuchAssessment", said=error.args[0]) from error
    if package.assessmentFor(observation.assessmentCode).calculation is not None:
      raise refuse("value.workedOut")
    subsamples = package.assessmentFor(observation.assessmentCode).subsamples
    if subsamples is None and observation.subsample is not None:
      raise refuse("value.noSubsamples", subsample=observation.subsample)
    if subsamples is not None:
      if observation.subsample is None:
        raise refuse("value.subsampleNeeded", count=subsamples.count)
      if observation.subsample > subsamples.count:
        raise refuse("value.subsampleBeyond", subsample=observation.subsample, count=subsamples.count)
      where = Phrase("value.whereSubsample", {"plot": observation.plotNumber, "assessment": observation.assessmentCode,
                                              "subsample": observation.subsample})
    key = (observation.plotNumber, observation.assessmentCode, observation.subsample)
    if key in seen:
      raise refuse("value.twice")
    seen.add(key)
    value = observation.value
    outside = False
    if value is None:
      pass
    elif rating.dataType is AssessmentDataType.numeric:
      if isinstance(value, str) or not math.isfinite(value):
        raise refuse("value.notANumber", value=repr(value))
      outside = isOutOfRange(rating, value)
    elif rating.dataType is AssessmentDataType.date:
      if not isinstance(value, str) or not isCalendarDay(value):
        raise refuse("value.notADay", value=repr(value))
    elif rating.dataType is AssessmentDataType.text:
      if not isinstance(value, str) or not value.strip() or len(value) > longestText:
        raise refuse("value.noText", value=repr(value), most=longestText)
    elif not isinstance(value, str) or value not in rating.allowedValues:
      raise refuse("value.notACategory", value=repr(value), values=rating.allowedValues)
    whole = package.assessmentFor(observation.assessmentCode).outOf
    if whole is not None and value is not None and (not float(value).is_integer() or value < 0 or (whole.number is not None and value > whole.number)):
      raise (refuse("value.noCountOutOf", value=f"{value:g}", number=whole.number) if whole.number is not None
             else refuse("value.noCount", value=f"{value:g}"))
    if outside and not observation.outOfRangeConfirmed:
      raise refuse("value.outsideLimits", value=value)
    if observation.outOfRangeConfirmed and not outside:
      raise refuse("value.confirmedButInside")


def _byPlotNumber(plots: list[PlotAssignment] | list[CheckPlot]) -> dict[int, PlotAssignment | CheckPlot]:
  return {plot.plotNumber: plot for plot in plots}


def canonicalText(content: dict) -> str:
  return json.dumps(content, sort_keys=True, separators=(",", ":"))


def canonicalBytes(document: TrialDocument) -> bytes:
  """The canonical UTF-8 JSON bytes of a document (sorted keys, compact)."""
  return canonicalText(document.canonicalDict()).encode("utf-8")


def contentHash(document: TrialDocument) -> str:
  """A SHA-256 over what the document says.

  Fields left at their defaults and the schema's version are not part of it, so a later schema with more fields gives a trial
  the hash it always had. A field's default therefore never changes. Notes about plots, the samples taken from them and the
  submissions they went in are not part of it either: each states what someone did and changes no value the analysis reads, so
  writing one must not mark every analysis run of the trial as run on older data. A laboratory's result does change the data,
  and enters the hash as the observation it is.
  """
  def said(model: BaseModel) -> dict:
    return model.model_dump(mode="json", exclude_defaults=True)

  package = said(document.package)
  del package["schemaVersion"]
  content = {
    "package": package,
    "layout": sorted((said(plot) for plot in document.layout), key=lambda row: row["plotNumber"]),
    "checkPlots": sorted((said(check) for check in document.checkPlots), key=lambda row: row["plotNumber"]),
    "observations": sorted((said(one) for one in document.observations),
                           key=lambda row: (row["plotNumber"], row["assessmentCode"], row.get("subsample") or 0)),
    "deviations": sorted((said(deviation) for deviation in document.deviations), key=lambda row: row["number"]),
  }
  return hashlib.sha256(canonicalText({name: part for name, part in content.items() if part}).encode("utf-8")).hexdigest()
