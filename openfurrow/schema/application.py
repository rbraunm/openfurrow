# SPDX-License-Identifier: Apache-2.0
"""Applications: when, how and under what conditions treatments were put on."""

from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, ConfigDict, Field, field_validator

from openfurrow.schema.dateAndTime import CalendarDate, ClockTime
from openfurrow.schema.quantity import Quantity, requirePositive


class SoilMoisture(str, Enum):
  """Soil moisture at application, in the standard's qualitative terms."""

  dry = "dry"
  moist = "moist"
  wet = "wet"
  waterlogged = "waterlogged"


class ActualDose(BaseModel):
  """What was put on of one product of a treatment, as calibration or the spray left over tells."""

  model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)

  treatmentCode: str = Field(min_length=1)
  product: str = Field(min_length=1, description="The product, as the treatment's line names it.")
  rate: Quantity = Field(description="The rate applied, in the unit of the planned rate.")
  notes: str | None = Field(default=None, min_length=1, description="How it was found, e.g. '1.2 L of 20 L left over'.")

  @field_validator("rate")
  @classmethod
  def rateIsNotNegative(cls, rate: Quantity) -> Quantity:
    if rate.value < 0.0:
      raise ValueError(f"an actual dose must not be negative, got {rate.value}")
    return rate


class MixedBatch(BaseModel):
  """A batch the mixture applied at one application was made from."""

  model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)

  product: str = Field(min_length=1, description="The product, as the treatment's line names it.")
  batchCode: str = Field(min_length=1, max_length=120, description="The lot it was taken from.")
  amount: Quantity | None = Field(default=None, description="How much of the batch went into the mixture.")

  @field_validator("amount")
  @classmethod
  def amountIsPositive(cls, amount: Quantity | None) -> Quantity | None:
    return requirePositive(amount, "the amount taken from a batch")


class Application(BaseModel):
  """One pass over the field: its plan, and what was done and found when it was made."""

  model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)

  applicationCode: str = Field(min_length=1, description="The code treatment lines name, e.g. 'A'.")
  timing: str | None = Field(default=None, min_length=1, description="The planned timing, e.g. 'BBCH 31'.")
  date: CalendarDate | None = Field(default=None, description="The day it was made.")
  time: ClockTime | None = Field(default=None, description="The time of day it was made, by the clock at the site.")
  method: str | None = Field(default=None, min_length=1, description="E.g. 'broadcast spray'.")
  placement: str | None = Field(default=None, min_length=1, description="E.g. 'foliar', 'soil', 'in-furrow'.")
  equipment: str | None = Field(default=None, min_length=1)
  nozzle: str | None = Field(default=None, min_length=1)
  pressure: Quantity | None = None
  sprayQuality: str | None = Field(default=None, min_length=1, description="Droplet size class, e.g. 'medium'.")
  travelSpeed: Quantity | None = None
  sprayVolume: Quantity | None = None
  cropStage: str | None = Field(default=None, min_length=1, description="Growth stage of the crop, BBCH where possible.")
  targetStage: str | None = Field(default=None, min_length=1, description="Stage or level of the target.")
  airTemperature: Quantity | None = None
  relativeHumidity: float | None = Field(default=None, ge=0.0, le=100.0, description="Percent.")
  windSpeed: Quantity | None = None
  cloudCover: float | None = Field(default=None, ge=0.0, le=100.0, description="Percent.")
  soilMoisture: SoilMoisture | None = None
  actualDoses: list[ActualDose] = Field(default_factory=list, description="The rates applied, where they were determined.")
  instrumentCode: str | None = Field(default=None, min_length=1, description="The sprayer or seeder it was made with, by its code in the store.")
  mix: list[MixedBatch] = Field(default_factory=list, description="The batches the mixture was made from, where they were recorded.")
  notes: str | None = Field(default=None, min_length=1)

  @field_validator("pressure", "travelSpeed", "sprayVolume")
  @classmethod
  def amountIsPositive(cls, quantity: Quantity | None, info) -> Quantity | None:
    return requirePositive(quantity, info.field_name)

  @field_validator("mix")
  @classmethod
  def oneLineOfABatch(cls, mix: list[MixedBatch]) -> list[MixedBatch]:
    named = [(one.product, one.batchCode) for one in mix]
    if len(set(named)) != len(named):
      raise ValueError("a batch of a product is in the mixture of the application more than once")
    return mix

  @field_validator("actualDoses")
  @classmethod
  def oneDoseOfAProduct(cls, doses: list[ActualDose]) -> list[ActualDose]:
    named = [(dose.treatmentCode, dose.product) for dose in doses]
    if len(set(named)) != len(named):
      raise ValueError("a treatment's product has more than one actual dose at the application")
    return doses

  @field_validator("windSpeed")
  @classmethod
  def windSpeedIsNotNegative(cls, windSpeed: Quantity | None) -> Quantity | None:
    if windSpeed is not None and windSpeed.value < 0.0:
      raise ValueError(f"windSpeed must not be negative, got {windSpeed.value}")
    return windSpeed
