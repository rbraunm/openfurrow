# SPDX-License-Identifier: Apache-2.0
"""An inspection by the quality assurance unit: what was looked at, what was found, and whom it was reported to."""

from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, ConfigDict, Field, model_validator

from openfurrow.schema.dateAndTime import CalendarDate


class InspectionKind(str, Enum):
  """What an inspection looked at."""

  studyPhase = "studyPhase"
  facility = "facility"
  process = "process"
  dataAudit = "dataAudit"
  finalReport = "finalReport"


class Inspection(BaseModel):
  """One inspection of a trial, kept as the quality assurance unit signed it."""

  model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

  inspectionID: int = Field(default=0, ge=0)
  trialCode: str = Field(min_length=1)
  kind: InspectionKind
  phase: str | None = Field(default=None, min_length=1, max_length=200, description="The phase it looked at, such as an application or an assessment.")
  inspectedOn: CalendarDate
  inspectedBy: str = Field(min_length=1, max_length=200, description="Who made it, in the quality assurance unit.")
  findings: str | None = Field(default=None, max_length=4000, description="What was found; nothing where nothing was.")
  unauthorizedDeparture: bool = Field(default=False, description="Whether the study departed from its protocol without authorization.")
  reportedToManagementOn: CalendarDate | None = None
  reportedToDirectorOn: CalendarDate | None = None

  @model_validator(mode="after")
  def itSaysWhatItLookedAtAndWhenItWasReported(self) -> Inspection:
    if self.kind is InspectionKind.studyPhase and not (self.phase or "").strip():
      raise ValueError("an inspection of a study phase names the phase it looked at")
    if self.unauthorizedDeparture and not (self.findings or "").strip():
      raise ValueError("a departure from the protocol that nobody authorized is written down in the findings")
    for day, name in ((self.reportedToManagementOn, "management"), (self.reportedToDirectorOn, "the study director")):
      if day is not None and day < self.inspectedOn:
        raise ValueError(f"an inspection is reported to {name} after it was made, not on {day}")
    return self

  @property
  def reported(self) -> bool:
    return self.reportedToManagementOn is not None and self.reportedToDirectorOn is not None
