# SPDX-License-Identifier: Apache-2.0
"""Photographs and documents that belong to a trial, beside its record and outside its content hash."""

from __future__ import annotations

import datetime

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

from openfurrow.received import Importer, longestFileName

_signatures = (
  (b"\xff\xd8\xff", 0, "image/jpeg"), (b"\x89PNG\r\n\x1a\n", 0, "image/png"), (b"GIF87a", 0, "image/gif"), (b"GIF89a", 0, "image/gif"),
  (b"WEBP", 8, "image/webp"), (b"%PDF-", 0, "application/pdf"),
)
# The kinds a browser shows as a picture and nothing else; every other file is only ever handed over to be saved.
shownTypes = frozenset({"image/jpeg", "image/png", "image/gif", "image/webp"})
otherType = "application/octet-stream"


class AttachmentRecord(BaseModel):
  """What is kept of an attachment beside its bytes; the form it travels in, in a bundle."""

  model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

  caption: str = Field(default="", max_length=1000)
  takenOn: datetime.date | None = None
  plotNumber: int | None = None
  assessmentCode: str | None = None
  score: int | None = Field(default=None, description="The score of its assessment's rating that the picture shows, so the field page can hold it up beside the button.")
  fileName: str
  mediaType: str
  sha256: str
  sizeBytes: int
  addedBy: Importer
  addedAt: AwareDatetime

  @field_validator("fileName")
  @classmethod
  def nameCanBeSavedUnder(cls, fileName: str) -> str:
    if not fileName.strip() or len(fileName) > longestFileName or not fileName.isprintable():
      raise ValueError(f"{fileName!r} is not a file name to keep: 1 to {longestFileName} characters, none of them control characters")
    return fileName


class Attachment(AttachmentRecord):
  attachmentID: int
  trialCode: str

  @property
  def isPicture(self) -> bool:
    return self.mediaType in shownTypes

  def record(self) -> AttachmentRecord:
    return AttachmentRecord(**self.model_dump(exclude={"attachmentID", "trialCode"}))


def mediaTypeOf(content: bytes) -> str:
  """What a file is by its first bytes; its name proves nothing."""
  return next((kind for signature, at, kind in _signatures if content[at:at + len(signature)] == signature), otherType)
