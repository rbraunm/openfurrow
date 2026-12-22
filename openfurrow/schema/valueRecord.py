# SPDX-License-Identifier: Apache-2.0
"""How a value came to be recorded: its revisions, and the circumstances it was observed under."""

from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, ConfigDict, Field


class ChangeReason(str, Enum):
  """Whether changing or removing a recorded value needs a reason."""

  optional = "optional"
  required = "required"


class ValueSource(str, Enum):
  """The way a value entered the record."""

  entered = "entered"
  imported = "imported"
  document = "document"
  merged = "merged"


class Circumstance(BaseModel):
  """When, by whom and where a value was observed, as the person or the collecting tool wrote it."""

  model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

  observedAt: str | None = Field(default=None, max_length=64)
  observedBy: str | None = Field(default=None, max_length=200)
  observedWhere: str | None = Field(default=None, max_length=200)

  @property
  def stated(self) -> bool:
    return bool(self.observedAt or self.observedBy or self.observedWhere)


class ValueRevision(BaseModel):
  """One state of a plot's value: as first recorded, changed, or removed."""

  model_config = ConfigDict(extra="forbid")

  plotNumber: int
  assessmentCode: str
  subsample: int | None
  revision: int
  value: float | str | None
  removed: bool = False
  outOfRangeConfirmed: bool = False
  recordedAt: str
  actorKind: str
  actorName: str | None
  surface: str
  source: ValueSource
  reason: str | None = None
  observedAt: str | None = None
  observedBy: str | None = None
  observedWhere: str | None = None


class HeldValue(BaseModel):
  """What someone changing a value took it to be when they opened it; no value when the plot had none."""

  model_config = ConfigDict(extra="forbid")

  value: float | str | None


class ValueConflictDetail(BaseModel):
  """One value that someone else changed after it was opened for change."""

  model_config = ConfigDict(extra="forbid")

  plotNumber: int
  subsample: int | None
  opened: float | str | None
  stored: float | str | None
  given: float | str | None
  changedBy: str | None
  changedAt: str | None


class ValueConflict(ValueError):
  """Values were changed by someone else after they were opened, so nothing is saved."""

  def __init__(self, conflicts: list[ValueConflictDetail]) -> None:
    self.conflicts = conflicts
    shown = "; ".join(
      f"plot {one.plotNumber}" + (f" subsample {one.subsample}" if one.subsample else "")
      + f" was {one.opened!r} when opened and is {one.stored!r} now" for one in conflicts[:5])
    super().__init__(
      f"{len(conflicts)} value(s) were changed meanwhile, and nothing was saved: {shown}{', ...' if len(conflicts) > 5 else ''}")
