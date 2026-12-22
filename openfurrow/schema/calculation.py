# SPDX-License-Identifier: Apache-2.0
"""Assessments worked out from others: a yield from what was weighed on each plot, or a formula."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, model_validator

from openfurrow.schema.formula import formulaOf, longestFormula
from openfurrow.schema.quantity import Quantity, requirePositive
from openfurrow.units import UnitKind, partsOf, sizeIn


def kilogramsPer(unit: str | None) -> float:
  """How many kilograms a unit of weight is."""
  return sizeIn(unit or "", UnitKind.mass)


def squareMetersPer(unit: str) -> float:
  """How many square meters a unit of area is."""
  return sizeIn(unit, UnitKind.area)


def yieldUnit(unit: str | None) -> tuple[str, str]:
  """The weight (or bu for bushels) and the area of a unit of yield such as kg/ha or bu/ac."""
  weight, area = partsOf(unit or "")
  if area is None:
    raise ValueError(f"{unit!r} is no unit of yield: it is a weight or bu over an area, such as kg/ha, t/ha, lb/ac or bu/ac")
  squareMetersPer(area)
  if weight.lower() != "bu":
    kilogramsPer(weight)
  return weight, area


class YieldFromPlot(BaseModel):
  """A yield per area from the weight harvested on each plot, brought to a standard moisture where the moisture was taken too."""

  model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)

  weightAssessmentCode: str = Field(min_length=1, description="The assessment of what was harvested on the plot; its rating's unit is a weight.")
  harvestedArea: Quantity = Field(description="The area harvested on every plot, not the plot's size, e.g. 400 ft2 or 12 m2.")
  moistureAssessmentCode: str | None = Field(default=None, min_length=1, description="The assessment of its moisture, in percent of the wet weight.")
  standardMoisture: float | None = Field(default=None, ge=0, lt=100, description="The moisture the yield is reported at, in percent, e.g. 15.5 for corn; 0 for dry matter.")
  bushelWeight: Quantity | None = Field(default=None, description="What a bushel weighs, for a yield in bushels, e.g. 56 lb for corn.")

  @model_validator(mode="after")
  def partsGoTogether(self) -> YieldFromPlot:
    if (self.moistureAssessmentCode is None) != (self.standardMoisture is None):
      raise ValueError("the moisture taken and the standard moisture go together: give both or neither")
    requirePositive(self.harvestedArea, "harvestedArea")
    squareMetersPer(self.harvestedArea.unit)
    if self.bushelWeight is not None:
      requirePositive(self.bushelWeight, "bushelWeight")
      kilogramsPer(self.bushelWeight.unit)
    return self

  @property
  def sourceCodes(self) -> list[str]:
    return [self.weightAssessmentCode] + ([self.moistureAssessmentCode] if self.moistureAssessmentCode is not None else [])

  def factor(self, weightUnit: str | None, unit: str | None) -> float:
    """What a plot's weight at standard moisture is multiplied by to give the yield in its unit."""
    weight, area = yieldUnit(unit)
    if (weight.lower() == "bu") != (self.bushelWeight is not None):
      raise ValueError("a yield in bushels needs the bushelWeight, and no other yield takes one")
    into = self.bushelWeight.value * kilogramsPer(self.bushelWeight.unit) if self.bushelWeight is not None else kilogramsPer(weight)
    return kilogramsPer(weightUnit) / into * squareMetersPer(area) / (self.harvestedArea.value * squareMetersPer(self.harvestedArea.unit))


class Calculation(BaseModel):
  """How an assessment's values follow from others; nothing is recorded for it."""

  model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

  yieldFromPlot: YieldFromPlot | None = None
  formula: str | None = Field(default=None, min_length=1, max_length=longestFormula, description="E.g. 100 * [DISEASED] / [PLANTS]: codes in square brackets, + - * / ^, sqrt, ln, log10, exp, abs, min, max, sum, mean.")

  @model_validator(mode="after")
  def oneWay(self) -> Calculation:
    if (self.yieldFromPlot is None) == (self.formula is None):
      raise ValueError("a calculation is either a yield from the plot or a formula")
    if self.formula is not None:
      formulaOf(self.formula)
    return self

  @property
  def sourceCodes(self) -> list[str]:
    """The assessments it takes its values from."""
    return self.yieldFromPlot.sourceCodes if self.yieldFromPlot is not None else formulaOf(self.formula).codes

  def told(self) -> str:
    """The whole calculation as one line, for a report and for files; the yield's unit and the weight's are their ratings'."""
    if self.yieldFromPlot is None:
      return self.formula
    parts = self.yieldFromPlot
    moisture = "" if parts.moistureAssessmentCode is None else f" * (100 - [{parts.moistureAssessmentCode}]) / (100 - {parts.standardMoisture:g})"
    bushel = "" if parts.bushelWeight is None else f" / ({parts.bushelWeight.value:g} {parts.bushelWeight.unit}/bu)"
    return f"[{parts.weightAssessmentCode}]{moisture} / ({parts.harvestedArea.value:g} {parts.harvestedArea.unit}){bushel}"
