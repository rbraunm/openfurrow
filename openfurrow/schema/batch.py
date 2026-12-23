# SPDX-License-Identifier: Apache-2.0
"""A batch of a test, control or reference substance: what it was found to be, where it went, and what was mixed from it."""

from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, ConfigDict, Field, model_validator

from openfurrow.schema.dateAndTime import CalendarDate
from openfurrow.schema.quantity import Quantity, requirePositive


class MovementKind(str, Enum):
  """What happened to an amount of a batch on a day."""

  received = "received"
  distributed = "distributed"
  returned = "returned"
  disposed = "disposed"
  reserved = "reserved"


class Characterization(BaseModel):
  """What a batch was determined to be before it was used."""

  model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)

  determinedOn: CalendarDate
  determinedBy: str = Field(min_length=1, max_length=200, description="The laboratory that determined it.")
  method: str | None = Field(default=None, min_length=1, max_length=200, description="The method it was determined by.")
  strength: Quantity | None = Field(default=None, description="How much active substance it holds, e.g. 480 g/L.")
  purity: float | None = Field(default=None, gt=0.0, le=100.0, description="Percent.")
  composition: str | None = Field(default=None, min_length=1, max_length=2000, description="What it is made of, where strength and purity do not say it.")
  documentReference: str | None = Field(default=None, min_length=1, max_length=400, description="Where the certificate of analysis is held.")

  @model_validator(mode="after")
  def itSaysWhatWasFound(self) -> Characterization:
    requirePositive(self.strength, "the strength")
    if self.strength is None and self.purity is None and not self.composition:
      raise ValueError("a characterization says what was found: the strength, the purity, or the composition")
    return self


class Batch(BaseModel):
  """One batch of a product, by the lot it carries."""

  model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

  batchCode: str = Field(min_length=1, max_length=120, description="The lot as the label carries it.")
  product: str = Field(min_length=1, max_length=200, description="The product in the catalog it is a batch of.")
  characterization: Characterization | None = None
  stableUntil: CalendarDate | None = Field(default=None, description="The day its stability was determined to hold until.")
  storedAt: str | None = Field(default=None, min_length=1, max_length=400, description="The conditions it is kept under.")
  labelled: bool = Field(default=True, description="Whether the container carries its name, lot, expiry and storage conditions.")
  notes: str | None = Field(default=None, min_length=1, max_length=2000)


class BatchMovement(BaseModel):
  """An amount of a batch received, given out, returned, disposed of, or held back as a reserve sample."""

  model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

  movementID: int = Field(default=0, ge=0)
  batchCode: str = Field(min_length=1)
  product: str = Field(min_length=1)
  kind: MovementKind
  happenedOn: CalendarDate
  amount: Quantity | None = None
  party: str = Field(min_length=1, max_length=200, description="Whom it came from or went to, or where a reserve sample is held.")
  trialCode: str | None = Field(default=None, min_length=1, description="The trial it went to or was reserved for.")
  note: str | None = Field(default=None, min_length=1, max_length=2000)

  @model_validator(mode="after")
  def aReserveSampleIsForATrial(self) -> BatchMovement:
    requirePositive(self.amount, "the amount")
    if self.kind is MovementKind.reserved and self.trialCode is None:
      raise ValueError("a reserve sample is held back for one trial; name it")
    return self


class MixAnalysis(BaseModel):
  """What a mixture of a batch with its carrier was found to be: how evenly it was mixed, how strong it was, and how long it held."""

  model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)

  analysisID: int = Field(default=0, ge=0)
  batchCode: str = Field(min_length=1)
  product: str = Field(min_length=1)
  trialCode: str = Field(min_length=1)
  applicationCode: str | None = Field(default=None, min_length=1, description="The application the mixture was made for.")
  sampledOn: CalendarDate
  determinedBy: str = Field(min_length=1, max_length=200)
  expected: Quantity | None = Field(default=None, description="The concentration the mixture was made to.")
  found: Quantity | None = Field(default=None, description="The concentration determined.")
  uniformityPercent: float | None = Field(default=None, ge=0.0, le=100.0, description="How much the samples of one mixture differ, as a percent of their mean.")
  stableForHours: float | None = Field(default=None, gt=0.0, description="How long the mixture was determined to hold.")
  documentReference: str | None = Field(default=None, min_length=1, max_length=400)

  @model_validator(mode="after")
  def itSaysWhatWasFound(self) -> MixAnalysis:
    for quantity, name in ((self.expected, "the expected concentration"), (self.found, "the concentration found")):
      requirePositive(quantity, name)
    if self.expected is not None and self.found is not None and self.expected.unit != self.found.unit:
      raise ValueError(f"the mixture was made to {self.expected.unit} and found in {self.found.unit}; give both in one unit")
    if self.found is None and self.uniformityPercent is None and self.stableForHours is None:
      raise ValueError("an analysis of a mixture says what was found: its concentration, how evenly it was mixed, or how long it held")
    return self


def recoveryPercent(analysis: MixAnalysis) -> float | None:
  """What was found as a percent of what the mixture was made to."""
  if analysis.expected is None or analysis.found is None or analysis.expected.value == 0.0:
    return None
  return analysis.found.value / analysis.expected.value * 100.0
