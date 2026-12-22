# SPDX-License-Identifier: Apache-2.0
"""The instruments a trial is measured with, and the records that say they were fit to measure with."""

from __future__ import annotations

import datetime
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field, model_validator

from openfurrow.schema.dateAndTime import CalendarDate


class InstrumentKind(str, Enum):
  """What an instrument does, for the pages to group them by."""

  scale = "scale"
  moistureMeter = "moistureMeter"
  sprayer = "sprayer"
  seeder = "seeder"
  harvester = "harvester"
  sensor = "sensor"
  other = "other"


class ServiceKind(str, Enum):
  """What was done to an instrument on a day."""

  calibration = "calibration"
  maintenance = "maintenance"
  inspection = "inspection"
  repair = "repair"


class Instrument(BaseModel):
  """One instrument that generates or measures what a trial records."""

  model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

  instrumentCode: str = Field(min_length=1, max_length=60, description="Stable code the trials name it by, e.g. 'SCALE-1'.")
  name: str = Field(min_length=1, max_length=200)
  kind: InstrumentKind = InstrumentKind.other
  manufacturer: str | None = Field(default=None, min_length=1, max_length=200)
  model: str | None = Field(default=None, min_length=1, max_length=200)
  serialNumber: str | None = Field(default=None, min_length=1, max_length=200)
  place: str | None = Field(default=None, min_length=1, description="The place of the hierarchy it belongs to, such as a station.")
  responsible: str | None = Field(default=None, min_length=1, max_length=200, description="Who answers for it.")
  procedure: str | None = Field(default=None, min_length=1, max_length=200, description="The written procedure its routine service follows.")
  notes: str | None = Field(default=None, min_length=1, max_length=2000)
  retiredOn: CalendarDate | None = None


class ServiceRecord(BaseModel):
  """What was done to an instrument, by whom, and what was found; a routine one followed the written procedure."""

  model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

  recordID: int = Field(default=0, ge=0)
  instrumentCode: str = Field(min_length=1)
  kind: ServiceKind
  servicedOn: CalendarDate
  servicedBy: str = Field(min_length=1, max_length=200)
  routine: bool = Field(default=True, description="Whether it followed the written procedure; a repair never does.")
  found: str | None = Field(default=None, max_length=2000, description="What was found: the readings of a calibration, or the defect and how it showed.")
  done: str | None = Field(default=None, max_length=2000, description="What was done about it.")
  dueAgainOn: CalendarDate | None = Field(default=None, description="When it is to be done again.")

  @model_validator(mode="after")
  def aRepairSaysWhatWasFound(self) -> ServiceRecord:
    if self.kind is ServiceKind.repair:
      if self.routine:
        raise ValueError("a repair follows a failure, not the written procedure; its routine is false")
      if not (self.found or "").strip():
        raise ValueError("a repair says what the defect was and how it showed")
    if self.dueAgainOn is not None and self.dueAgainOn < self.servicedOn:
      raise ValueError(f"an instrument is due again after it was serviced, not on {self.dueAgainOn}")
    return self


def nextDue(records: list[ServiceRecord]) -> datetime.date | None:
  """When the instrument is next due: what the latest record that named a day said."""
  named = [one for one in records if one.dueAgainOn is not None]
  return max(named, key=lambda one: (one.servicedOn, one.recordID)).dueAgainOn if named else None


def lastServiced(records: list[ServiceRecord], kind: ServiceKind) -> ServiceRecord | None:
  """The latest record of a kind, by the day it was done."""
  own = [one for one in records if one.kind is kind]
  return max(own, key=lambda one: (one.servicedOn, one.recordID)) if own else None
