# SPDX-License-Identifier: Apache-2.0
"""The file as received."""

from __future__ import annotations

import hashlib
from enum import Enum
from typing import Any

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator

from openfurrow.identity.model import ActorKind

longestFileName = 255


class ReceivedFileKind(str, Enum):
  observations = "observations"
  weather = "weather"
  layout = "layout"
  laboratory = "laboratory"


_countsOf = {
  ReceivedFileKind.observations: ("values", "missing"),
  ReceivedFileKind.weather: ("days",),
  ReceivedFileKind.layout: ("plots",),
  ReceivedFileKind.laboratory: ("samples", "values"),
}


class Importer(BaseModel):
  """Who imported a file, as the audit log names actors."""

  model_config = ConfigDict(extra="forbid")

  kind: ActorKind
  name: str | None = None

  @model_validator(mode="after")
  def namedUnlessEveryoneOrTheOperator(self) -> Importer:
    if (self.name is None) != (self.kind in (ActorKind.everyone, ActorKind.operator)):
      raise ValueError(f"an importer of kind {self.kind.value} {'has no' if self.name is not None else 'needs its'} name")
    return self


class ReceivedFileRecord(BaseModel):
  """What is kept about a received file beside its bytes; the form it travels in, in a bundle's manifest."""

  model_config = ConfigDict(extra="forbid")

  kind: ReceivedFileKind
  fileName: str | None = Field(description="The name the file was sent under; none for a request body sent without one.")
  sheetName: str | None = Field(description="The sheet of a workbook that was read.")
  sha256: str
  sizeBytes: int
  mapping: dict[str, Any] = Field(description="The columns as they were read.")
  produced: dict[str, Any] = Field(description="What the import made of the file, in counts.")
  importedBy: Importer
  importedAt: AwareDatetime

  @field_validator("fileName")
  @classmethod
  def nameCanBeShownAndSavedUnder(cls, fileName: str | None) -> str | None:
    if fileName is not None and (not fileName.strip() or len(fileName) > longestFileName or not fileName.isprintable()):
      raise ValueError(f"{fileName!r} is not a file name to keep: 1 to {longestFileName} characters, none of them "
                       f"control characters")
    return fileName

  @model_validator(mode="after")
  def producedCountsOfItsKind(self) -> ReceivedFileRecord:
    for count in _countsOf[self.kind]:
      if type(self.produced.get(count)) is not int or self.produced[count] < 0:
        raise ValueError(f"a received file of kind {self.kind.value} says how many {count} it produced")
    return self


class ReceivedFile(ReceivedFileRecord):
  """A received file as a store holds it."""

  fileID: int
  trialCode: str

  def record(self) -> ReceivedFileRecord:
    return ReceivedFileRecord(**self.model_dump(exclude={"fileID", "trialCode"}))


def sha256Of(content: bytes) -> str:
  return hashlib.sha256(content).hexdigest()
