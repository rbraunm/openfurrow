# SPDX-License-Identifier: Apache-2.0
"""Ratings and assessments: what is rated, and each occasion it is rated on."""

from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from openfurrow.schema.calculation import Calculation
from openfurrow.schema.dateAndTime import CalendarDate
from openfurrow.schema.ontology import OntologyTerm
from openfurrow.schema.quantity import Quantity, requirePositive


mostScores = 21
longestText = 200


class AssessmentDataType(str, Enum):
  """The kind of value a rating records."""

  numeric = "numeric"
  categorical = "categorical"
  ordinal = "ordinal"
  date = "date"
  text = "text"

  @property
  def isEnumerated(self) -> bool:
    """Whether the rating's values are the ones it lists."""
    return self in (AssessmentDataType.categorical, AssessmentDataType.ordinal)


class MeasurementKind(str, Enum):
  """What a numeric rating measures, guiding transform choice and recommendation."""

  unspecified = "unspecified"
  count = "count"
  proportion = "proportion"
  continuous = "continuous"


class Transform(str, Enum):
  """A variance-stabilizing transform applied to a numeric rating."""

  none = "none"
  sqrt = "sqrt"
  log = "log"
  log10 = "log10"
  arcsinSqrt = "arcsinSqrt"
  logit = "logit"


class UntreatedCheck(str, Enum):
  """Whether an assessment's analysis takes in the untreated check."""

  included = "included"
  excluded = "excluded"


class SubsampleRule(str, Enum):
  """How a plot's value comes from its subsamples."""

  mean = "mean"
  sum = "sum"


class Subsamples(BaseModel):
  """Several values taken in each plot on one occasion, and how the plot's value is derived."""

  model_config = ConfigDict(extra="forbid")

  count: int = Field(ge=2, description="Subsamples taken in each plot, e.g. 10 leaves.")
  rule: SubsampleRule


class Whole(BaseModel):
  """What a count is a part of, such as the 10 plants looked at in every plot, or the plants another assessment counted there."""

  model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

  number: int | None = Field(default=None, ge=1, description="The same whole on every plot, e.g. 10 plants.")
  assessmentCode: str | None = Field(default=None, min_length=1, description="The assessment that counts the whole on each plot.")

  @model_validator(mode="after")
  def oneOfTheTwo(self) -> Whole:
    if (self.number is None) == (self.assessmentCode is None):
      raise ValueError("a count is out of a number that is the same everywhere or out of what another assessment counted: give one of the two")
    return self

  def told(self) -> str:
    """The whole as a number, or the code of its assessment in square brackets."""
    return str(self.number) if self.number is not None else f"[{self.assessmentCode}]"


class EfficacyMethod(str, Enum):
  """How percent control is worked out, plot by plot, against the plot's own check or the untreated treatment of its block."""

  abbott = "abbott"
  hendersonTilton = "hendersonTilton"
  percentOfUntreated = "percentOfUntreated"


class Efficacy(BaseModel):
  """Percent control for an assessment, or its values as percent of the untreated."""

  model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

  method: EfficacyMethod
  baselineAssessmentCode: str | None = Field(
    default=None, min_length=1, description="Henderson-Tilton: the assessment taken before application.",
  )

  @model_validator(mode="after")
  def baselineGoesWithHendersonTilton(self) -> Efficacy:
    needsBaseline = self.method is EfficacyMethod.hendersonTilton
    if needsBaseline and self.baselineAssessmentCode is None:
      raise ValueError("Henderson-Tilton needs the baselineAssessmentCode taken before application")
    if not needsBaseline and self.baselineAssessmentCode is not None:
      raise ValueError(f"{self.method.value} takes no baselineAssessmentCode")
    return self


class Rating(BaseModel):
  """What is rated and the rules its values must obey."""

  model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)

  ratingCode: str = Field(min_length=1, description="Stable per-trial code, e.g. 'SEV'.")
  name: str = Field(min_length=1)
  ratingType: str | None = Field(default=None, min_length=1, description="E.g. 'disease severity', 'percent control'.")
  partRated: str | None = Field(default=None, min_length=1, description="E.g. 'flag leaf', 'whole plot'.")
  method: str | None = Field(default=None, min_length=1, description="How the value is obtained.")
  targetCode: str | None = Field(default=None, min_length=1, description="The target rated, when there is one.")
  dataType: AssessmentDataType
  unit: str | None = Field(default=None, min_length=1, description="Unit of a numeric rating, e.g. 'kg/ha'.")
  minValue: float | None = Field(default=None, description="Inclusive lower limit of a numeric value.")
  maxValue: float | None = Field(default=None, description="Inclusive upper limit of a numeric value.")
  scoreMeanings: list[str] | None = Field(
    default=None, description="What each whole score of a numeric rating means, from minValue to maxValue, e.g. 'no symptoms' for 0.",
  )
  allowedValues: list[str] | None = Field(default=None, description="Permitted values of a categorical or ordinal rating.")
  measurementKind: MeasurementKind = Field(
    default=MeasurementKind.unspecified,
    description="What a numeric rating measures; guides transform recommendation. Declared, not inferred.",
  )
  transform: Transform = Field(
    default=Transform.none,
    description="Variance-stabilizing transform for a numeric rating; part of the content hash.",
  )
  transformOffset: float = Field(
    default=0.0, ge=0.0, description="Added before a log or square-root transform, e.g. 1 for log10(x + 1).",
  )
  term: OntologyTerm | None = Field(
    default=None, description="The term a public ontology gives what this rating measures, so another trial's rating of the same thing can be matched with it.",
  )

  @model_validator(mode="after")
  def domainMatchesDataType(self) -> Rating:
    code = self.ratingCode
    offsetTakers = {Transform.log, Transform.log10, Transform.sqrt}
    if self.transformOffset != 0.0 and self.transform not in offsetTakers:
      raise ValueError(
        f"rating '{code}': a transformOffset goes with a log, log10 or sqrt transform, not {self.transform.value}"
      )
    if self.dataType is AssessmentDataType.numeric:
      if self.allowedValues is not None:
        raise ValueError(f"rating '{code}': numeric type cannot define allowedValues")
      if self.minValue is not None and self.maxValue is not None and self.minValue > self.maxValue:
        raise ValueError(f"rating '{code}': minValue {self.minValue} exceeds maxValue {self.maxValue}")
      if self.scoreMeanings is not None:
        self._requireAMeaningForEachScore()
    elif self.dataType in (AssessmentDataType.date, AssessmentDataType.text):
      given = [name for name in ("unit", "minValue", "maxValue", "scoreMeanings", "allowedValues") if getattr(self, name) is not None]
      if given:
        what = "a date is a day of the calendar" if self.dataType is AssessmentDataType.date else "text is written as it is"
        raise ValueError(f"rating '{code}': {what}, so it takes no {', '.join(given)}")
      if self.transform is not Transform.none:
        raise ValueError(f"rating '{code}': {self.dataType.value} type cannot declare a transform")
      if self.measurementKind is not MeasurementKind.unspecified:
        raise ValueError(f"rating '{code}': {self.dataType.value} type cannot declare a measurementKind")
    else:
      if self.scoreMeanings is not None:
        raise ValueError(f"rating '{code}': {self.dataType.value} type takes no scoreMeanings; its allowedValues say what they mean")
      if self.transform is not Transform.none:
        raise ValueError(f"rating '{code}': {self.dataType.value} type cannot declare a transform")
      if self.measurementKind is not MeasurementKind.unspecified:
        raise ValueError(f"rating '{code}': {self.dataType.value} type cannot declare a measurementKind")
      if self.minValue is not None or self.maxValue is not None:
        raise ValueError(f"rating '{code}': {self.dataType.value} type cannot define a numeric range")
      if self.unit is not None:
        raise ValueError(f"rating '{code}': {self.dataType.value} type cannot declare a unit")
      if not self.allowedValues:
        raise ValueError(f"rating '{code}': {self.dataType.value} type must enumerate allowedValues")
      if len(set(self.allowedValues)) != len(self.allowedValues):
        raise ValueError(f"rating '{code}': allowedValues contains duplicates")
    return self

  def _requireAMeaningForEachScore(self) -> None:
    low, high = self.minValue, self.maxValue
    if low is None or high is None or not low.is_integer() or not high.is_integer():
      raise ValueError(f"rating '{self.ratingCode}': scoreMeanings go with a whole minValue and maxValue")
    scores = int(high - low) + 1
    if scores > mostScores or len(self.scoreMeanings) != scores or not all(meaning.strip() for meaning in self.scoreMeanings):
      raise ValueError(f"rating '{self.ratingCode}': the scores {low:g} to {high:g} need {scores} meanings (at most {mostScores}), "
                       f"got {len(self.scoreMeanings)}")

  @property
  def scores(self) -> dict[int, str]:
    """Each score and what it means; empty for a rating that is not scored so."""
    return {int(self.minValue) + step: meaning for step, meaning in enumerate(self.scoreMeanings or [])}


class Assessment(BaseModel):
  """One occasion a rating is taken: its plan, and when and how it was done."""

  model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)

  assessmentCode: str = Field(min_length=1, description="Stable per-trial code observations are keyed by.")
  ratingCode: str = Field(min_length=1, description="The rating taken on this occasion.")
  timing: str | None = Field(default=None, min_length=1, description="The planned timing, e.g. '14 DA-A'.")
  date: CalendarDate | None = Field(default=None, description="The day it was done.")
  cropStage: str | None = Field(default=None, min_length=1, description="Growth stage of the crop, BBCH where possible.")
  targetStage: str | None = Field(default=None, min_length=1, description="Stage of the target.")
  timedFromApplicationCode: str | None = Field(
    default=None, min_length=1, description="The application days are counted from.",
  )
  assessedBy: str | None = Field(default=None, min_length=1)
  sampleSize: Quantity | None = Field(default=None, description="E.g. 10 plants, 1 m2.")
  notes: str | None = Field(default=None, min_length=1)
  efficacy: Efficacy | None = Field(default=None, description="Percent control against the untreated checks.")
  untreatedCheck: UntreatedCheck = Field(
    default=UntreatedCheck.included,
    description="Whether the analysis takes in the untreated control treatment or leaves it beside the table.",
  )
  subsamples: Subsamples | None = Field(
    default=None, description="Several values per plot, the plot's value derived from them.",
  )
  calculation: Calculation | None = Field(
    default=None, description="How the values follow from other assessments of the trial; then none are recorded for this one.",
  )

  analysed: bool = Field(
    default=True,
    description="Whether the report analyses it. A plot's weight, its area or a soil test before sowing is recorded and kept, but comparing the treatments by it says nothing.",
  )

  instrumentCode: str | None = Field(default=None, min_length=1, description="The instrument it is measured with, by its code in the store.")
  outOf: Whole | None = Field(
    default=None, description="For a count of some out of a known whole, e.g. diseased plants out of those looked at: that whole.",
  )

  @model_validator(mode="after")
  def aPartOfAWholeIsACount(self) -> Assessment:
    if self.outOf is not None and self.subsamples is not None and self.subsamples.rule is not SubsampleRule.sum:
      raise ValueError(f"assessment '{self.assessmentCode}': a count out of a whole adds its subsamples up; a mean of them is no count")
    if self.outOf is not None and self.outOf.assessmentCode == self.assessmentCode:
      raise ValueError(f"assessment '{self.assessmentCode}': the whole it is out of is another assessment")
    return self

  @model_validator(mode="after")
  def calculatedValuesHaveNoSubsamples(self) -> Assessment:
    if self.calculation is not None and self.subsamples is not None:
      raise ValueError(f"assessment '{self.assessmentCode}': its values are worked out from other assessments, so it takes no subsamples")
    return self

  @field_validator("sampleSize")
  @classmethod
  def sampleSizeIsPositive(cls, sampleSize: Quantity | None) -> Quantity | None:
    return requirePositive(sampleSize, "sampleSize")
