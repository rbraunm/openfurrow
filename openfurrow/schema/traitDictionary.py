# SPDX-License-Identifier: Apache-2.0
"""A crop's trait dictionary: the variables a researcher picks a rating from, as Crop Ontology publishes them.

Crop Ontology publishes one dictionary per crop (template 5: 47 columns), where a variable is a trait, a method and a scale together, each with its own
identifier. A rating made from a variable carries the variable's identifier as its term, so that the same thing measured in two trials, or in two institutes,
is known to be the same thing. What the scale says - its class, its limits and its categories - is what the rating's own rules become.
"""

from __future__ import annotations

import re
from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from openfurrow.schema.assessment import AssessmentDataType
from openfurrow.schema.ontology import Ontology, identifierPatterns

mostCategories = 10


class ScaleClass(str, Enum):
  """What kind of value a variable's scale takes, in Crop Ontology's own words."""

  numerical = "Numerical"
  ordinal = "Ordinal"
  nominal = "Nominal"
  code = "Code"
  date = "Date"
  duration = "Duration"
  text = "Text"

  @property
  def dataType(self) -> AssessmentDataType:
    """The kind of rating this scale makes."""
    return {
      ScaleClass.numerical: AssessmentDataType.numeric,
      ScaleClass.duration: AssessmentDataType.numeric,
      ScaleClass.ordinal: AssessmentDataType.ordinal,
      ScaleClass.nominal: AssessmentDataType.categorical,
      ScaleClass.code: AssessmentDataType.categorical,
      ScaleClass.date: AssessmentDataType.date,
      ScaleClass.text: AssessmentDataType.text,
    }[self]


class TraitVariable(BaseModel):
  """One variable of a crop's dictionary: what is measured, how, and on what scale."""

  model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

  variableIdentifier: str = Field(min_length=1, description="The variable's own identifier, e.g. 'CO_374:0000001'.")
  variableName: str = Field(min_length=1, max_length=200)
  crop: str = Field(min_length=1, max_length=200)
  traitIdentifier: str | None = Field(default=None, min_length=1)
  traitName: str = Field(min_length=1, max_length=200)
  traitClass: str | None = Field(default=None, max_length=200)
  traitDescription: str | None = Field(default=None, max_length=4000)
  entity: str | None = Field(default=None, max_length=200, description="What carries the trait, such as the plant or a leaf.")
  methodIdentifier: str | None = Field(default=None, min_length=1)
  methodName: str | None = Field(default=None, max_length=200)
  methodClass: str | None = Field(default=None, max_length=200)
  methodDescription: str | None = Field(default=None, max_length=4000)
  scaleIdentifier: str | None = Field(default=None, min_length=1)
  scaleName: str | None = Field(default=None, max_length=200, description="What the scale is called; for a numerical scale this is its unit.")
  scaleClass: ScaleClass
  decimalPlaces: int | None = Field(default=None, ge=0, le=10)
  lowerLimit: float | None = None
  upperLimit: float | None = None
  categories: list[str] = Field(default_factory=list, max_length=mostCategories, description="A nominal or ordinal scale's values, as the dictionary writes them.")

  @model_validator(mode="after")
  def itIsAVariableOfAnOntologyThatNamesItsValues(self) -> TraitVariable:
    if not identifierPatterns[Ontology.cropOntology].match(self.variableIdentifier):
      raise ValueError(f"'{self.variableIdentifier}' is not a Crop Ontology variable, which are written like 'CO_321:0000020'")
    if self.lowerLimit is not None and self.upperLimit is not None and self.lowerLimit > self.upperLimit:
      raise ValueError(f"variable '{self.variableIdentifier}': the lower limit {self.lowerLimit} is above the upper limit {self.upperLimit}")
    return self

  @property
  def usable(self) -> str | None:
    """Why no rating can be made from this variable as the dictionary writes it, or nothing where one can.

    A published dictionary is kept as published, never corrected here: some of its ordinal and nominal variables name no values at all, and a rating of ours
    says what its values are.
    """
    if self.scaleClass.dataType.isEnumerated and not self.categories:
      return "noValues"
    return None

  @property
  def term(self) -> dict[str, Any]:
    """The variable as a rating's term."""
    return {"ontology": Ontology.cropOntology.value, "identifier": self.variableIdentifier, "label": self.variableName}

  def rating(self, ratingCode: str) -> dict[str, Any]:
    """The rating this variable makes, as a trial package holds one; a variable whose scale names no values makes none."""
    if self.usable is not None:
      raise ValueError(f"variable '{self.variableIdentifier}' has a {self.scaleClass.value} scale that names no values, so no rating is made from it as it "
                       "stands; its values have to be written in")
    held: dict[str, Any] = {
      "ratingCode": ratingCode, "name": self.traitName, "dataType": self.scaleClass.dataType.value, "term": self.term,
      "ratingType": self.traitClass or None, "method": self.methodName or None, "partRated": self.entity or None,
    }
    if self.scaleClass.dataType is AssessmentDataType.numeric:
      if self.scaleName and self.scaleName not in ("1", "number"):
        held["unit"] = self.scaleName
      if self.lowerLimit is not None:
        held["minValue"] = self.lowerLimit
      if self.upperLimit is not None:
        held["maxValue"] = self.upperLimit
    elif self.scaleClass.dataType.isEnumerated:
      held["allowedValues"] = list(self.categories)
    return {name: value for name, value in held.items() if value is not None}


def codeFor(variable: TraitVariable, taken: set[str]) -> str:
  """A rating code of the variable's own name: letters, digits and the marks a code takes, cut to what a code holds, and not one already in the trial."""
  base = re.sub(r"[^A-Za-z0-9_.-]", "", variable.variableName.replace(" ", "_"))[:20] or "TRAIT"
  if base not in taken:
    return base
  for number in range(2, 100):
    held = f"{base[:20 - len(str(number)) - 1]}_{number}"
    if held not in taken:
      return held
  raise ValueError(f"no rating code is free for '{variable.variableName}'")
