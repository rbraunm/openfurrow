# SPDX-License-Identifier: Apache-2.0
"""Photographs and documents that belong to a trial, beside its record and outside its content hash."""

from __future__ import annotations

import datetime

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

from openfurrow.received import Importer, longestFileName

_signatures = (
  (b"\xff\xd8\xff", 0, "image/jpeg"), (b"\x89PNG\r\n\x1a\n", 0, "image/png"), (b"GIF87a", 0, "image/gif"), (b"GIF89a", 0, "image/gif"),
  (b"WEBP", 8, "image/webp"), (b"%PDF-", 0, "application/pdf"), (b"OggS", 0, "audio/ogg"), (b"ID3", 0, "audio/mpeg"),
)
# The kinds a browser shows as a picture and nothing else; every other file is only ever handed over to be saved.
shownTypes = frozenset({"image/jpeg", "image/png", "image/gif", "image/webp"})
# The kinds a browser plays as sound.
heardTypes = frozenset({"audio/ogg", "audio/mpeg", "audio/wav", "audio/webm", "audio/mp4"})
otherType = "application/octet-stream"
_headBytes = 4096
_audioCodecs = (b"A_OPUS", b"A_VORBIS", b"A_AAC", b"A_MPEG")
_videoCodecs = (b"V_VP8", b"V_VP9", b"V_AV1", b"V_MPEG")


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

  @property
  def isRecording(self) -> bool:
    return self.mediaType in heardTypes

  def record(self) -> AttachmentRecord:
    return AttachmentRecord(**self.model_dump(exclude={"attachmentID", "trialCode"}))


def mediaTypeOf(content: bytes) -> str:
  """What a file is by its first bytes; its name proves nothing. A container that can hold both sound and pictures is read far enough to tell which it holds."""
  if content[:4] == bytes((0x1A, 0x45, 0xDF, 0xA3)):
    return _containerOf(content, "webm")
  if content[4:8] == b"ftyp":
    return _containerOf(content, "mp4")
  if content[:4] == b"RIFF" and content[8:12] == b"WAVE":
    return "audio/wav"
  return next((kind for signature, at, kind in _signatures if content[at:at + len(signature)] == signature), otherType)


def _containerOf(content: bytes, container: str) -> str:
  """Whether a WebM or an MP4 holds sound alone: the codecs named in its head say so."""
  head = content[:_headBytes]
  if container == "webm":
    pictures, sound = any(one in head for one in _videoCodecs), any(one in head for one in _audioCodecs)
  else:
    pictures = any(one in head for one in (b"avc1", b"hvc1", b"hev1", b"av01", b"vp09"))
    sound = b"mp4a" in head or head[8:12] == b"M4A "
  return f"audio/{container}" if sound and not pictures else f"video/{container}"
