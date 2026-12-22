# SPDX-License-Identifier: Apache-2.0
"""How the crop was grown, the soil it grew in, and the weather it had."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from openfurrow.schema.dateAndTime import CalendarDate
from openfurrow.schema.quantity import Quantity, requirePositive


def _requireSomething(model: BaseModel, what: str) -> None:
  if all(getattr(model, name) in (None, []) for name in type(model).model_fields):
    raise ValueError(f"{what} holds nothing; leave it out instead")


def _requireNotNegative(quantity: Quantity | None, what: str) -> Quantity | None:
  if quantity is not None and quantity.value < 0.0:
    raise ValueError(f"{what} must not be negative, got {quantity.value}")
  return quantity


class Planting(BaseModel):
  """How and when the crop was established."""

  model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)

  cultivar: str | None = Field(default=None, min_length=1)
  cropEPPOCode: str | None = Field(default=None, pattern=r"^[0-9A-Z]{5,6}$", description="E.g. 'TRZAW'.")
  sowingDate: CalendarDate | None = None
  seedingRate: Quantity | None = Field(default=None, description="E.g. 350 seeds/m2, 160 kg/ha.")
  plantDensity: Quantity | None = Field(default=None, description="E.g. 280 plants/m2.")
  rowSpacing: Quantity | None = None
  inRowSpacing: Quantity | None = None
  sowingDepth: Quantity | None = None
  emergenceDate: CalendarDate | None = None
  precedingCrop: str | None = Field(default=None, min_length=1)
  tillage: str | None = Field(default=None, min_length=1)
  trainingSystem: str | None = Field(default=None, min_length=1, description="Perennial crops, e.g. 'trellis'.")
  rootstock: str | None = Field(default=None, min_length=1, description="Perennial crops.")
  plantedYear: int | None = Field(default=None, ge=1800, le=2200, description="Perennial crops: the year planted.")
  notes: str | None = Field(default=None, min_length=1)

  @field_validator("seedingRate", "plantDensity", "rowSpacing", "inRowSpacing", "sowingDepth")
  @classmethod
  def amountIsPositive(cls, quantity: Quantity | None, info) -> Quantity | None:
    return requirePositive(quantity, info.field_name)

  @model_validator(mode="after")
  def isConsistent(self) -> Planting:
    _requireSomething(self, "planting")
    if self.sowingDate and self.emergenceDate and self.emergenceDate < self.sowingDate:
      raise ValueError(f"emergenceDate {self.emergenceDate} is before sowingDate {self.sowingDate}")
    return self


class SoilLayer(BaseModel):
  """A sampled depth of the soil and what the laboratory found in it."""

  model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)

  top: Quantity = Field(description="Where the layer begins, e.g. 0 cm.")
  bottom: Quantity = Field(description="Where it ends, e.g. 30 cm.")
  sampledOn: CalendarDate | None = None
  laboratory: str | None = Field(default=None, min_length=1)
  sand: float | None = Field(default=None, ge=0.0, le=100.0, description="Percent.")
  silt: float | None = Field(default=None, ge=0.0, le=100.0, description="Percent.")
  clay: float | None = Field(default=None, ge=0.0, le=100.0, description="Percent.")
  pH: float | None = Field(default=None, ge=0.0, le=14.0)
  organicMatter: float | None = Field(default=None, ge=0.0, le=100.0, description="Percent.")
  electricalConductivity: Quantity | None = Field(default=None, description="Salinity, e.g. 1.8 dS/m of a saturated paste extract.")
  cationExchangeCapacity: Quantity | None = Field(default=None, description="E.g. 22 cmol(+)/kg.")
  nitrate: Quantity | None = Field(default=None, description="Nitrate nitrogen, e.g. 14 mg/kg.")
  phosphorus: Quantity | None = Field(default=None, description="E.g. 11 mg/kg.")
  potassium: Quantity | None = Field(default=None, description="E.g. 240 mg/kg.")
  notes: str | None = Field(default=None, min_length=1, description="Extraction methods and other results.")

  @field_validator("electricalConductivity", "cationExchangeCapacity", "nitrate", "phosphorus", "potassium")
  @classmethod
  def amountIsNotNegative(cls, quantity: Quantity | None, info) -> Quantity | None:
    return _requireNotNegative(quantity, info.field_name)

  @model_validator(mode="after")
  def isConsistent(self) -> SoilLayer:
    if self.top.unit != self.bottom.unit or not 0.0 <= self.top.value < self.bottom.value:
      raise ValueError(f"a soil layer runs from a depth to a deeper one in the same unit, not from {self.top.value} {self.top.unit} "
                       f"to {self.bottom.value} {self.bottom.unit}")
    fractions = [one for one in (self.sand, self.silt, self.clay) if one is not None]
    if sum(fractions) > 100.5 or (len(fractions) == 3 and sum(fractions) < 99.5):
      raise ValueError(f"sand, silt and clay add up to {sum(fractions):g} percent, not to 100")
    if all(getattr(self, name) is None for name in type(self).model_fields if name not in ("top", "bottom", "sampledOn", "laboratory")):
      raise ValueError("the soil layer has no result")
    return self


class Soil(BaseModel):
  """The soil of the trial site and how it was fed."""

  model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)

  soilType: str | None = Field(default=None, min_length=1, description="E.g. 'Luvisol', 'alluvial'.")
  texture: str | None = Field(default=None, min_length=1, description="E.g. 'silty clay loam'.")
  pH: float | None = Field(default=None, ge=0.0, le=14.0)
  pHMethod: str | None = Field(default=None, min_length=1, description="E.g. 'water 1:2.5', 'CaCl2'.")
  organicMatter: float | None = Field(default=None, ge=0.0, le=100.0, description="Percent.")
  seedbedQuality: str | None = Field(default=None, min_length=1)
  fertilizerRegime: str | None = Field(default=None, min_length=1)
  layers: list[SoilLayer] = Field(default_factory=list, description="Laboratory results by depth, the uppermost first.")
  notes: str | None = Field(default=None, min_length=1)

  @model_validator(mode="after")
  def isConsistent(self) -> Soil:
    if not self.layers:
      _requireSomething(self, "soil")
    if self.pHMethod is not None and self.pH is None:
      raise ValueError("pHMethod is given without a pH")
    return self


class WeatherRecord(BaseModel):
  """One day of the trial's weather log."""

  model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)

  date: CalendarDate
  rainfall: Quantity | None = None
  irrigation: Quantity | None = None
  minimumTemperature: Quantity | None = None
  maximumTemperature: Quantity | None = None
  notes: str | None = Field(default=None, min_length=1)

  @field_validator("rainfall", "irrigation")
  @classmethod
  def amountIsNotNegative(cls, quantity: Quantity | None, info) -> Quantity | None:
    return _requireNotNegative(quantity, info.field_name)

  @model_validator(mode="after")
  def isConsistent(self) -> WeatherRecord:
    if all(getattr(self, name) is None for name in type(self).model_fields if name != "date"):
      raise ValueError(f"weather record for {self.date} holds nothing")
    low, high = self.minimumTemperature, self.maximumTemperature
    if low is not None and high is not None:
      if low.unit != high.unit:
        raise ValueError(
          f"weather record for {self.date}: temperatures in '{low.unit}' and '{high.unit}' cannot be compared"
        )
      if low.value > high.value:
        raise ValueError(
          f"weather record for {self.date}: minimum {low.value} is above maximum {high.value}"
        )
    return self
