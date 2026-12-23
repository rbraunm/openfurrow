# SPDX-License-Identifier: Apache-2.0
"""The approvals a study is run under: the study director's of the protocol and of every change to it, and of the final report and its amendments.

40 CFR 160.120(a)(14) and (b), and 160.185(b) and (c). An approval binds three things that are already in the record to one another: the exact text, by the
content hash the store computes for it; the person who approved it, by the account they were signed in as and the name they signed; and the moment, by the
server's clock. An approval is never changed afterwards, and the report says of each one whether the text it approved is still the text the trial holds.
"""

from __future__ import annotations

import re
from enum import Enum

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from openfurrow.received import Importer
from openfurrow.schema.dateAndTime import CalendarDate

hashPattern = re.compile(r"[0-9a-f]{64}")


class ApprovalOf(str, Enum):
  """What was approved."""

  protocol = "protocol"
  protocolChange = "protocolChange"
  finalReport = "finalReport"
  reportAmendment = "reportAmendment"

  @property
  def isOfAProtocol(self) -> bool:
    return self in (ApprovalOf.protocol, ApprovalOf.protocolChange)

  @property
  def saysWhatChanged(self) -> bool:
    """Whether the regulation asks this approval to name what it changes and why."""
    return self in (ApprovalOf.protocolChange, ApprovalOf.reportAmendment)


class ApprovalRecord(BaseModel):
  """One approval as it travels with a trial, without the number the store gives it."""

  model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

  what: ApprovalOf
  contentHash: str = Field(description="The SHA-256 of the exact text approved, as the store computes it; it is not given by hand.")
  protocolCode: str | None = Field(default=None, min_length=1, description="The protocol approved, for an approval of a protocol or of a change to one.")
  protocolVersion: int | None = Field(default=None, ge=1)
  runNumber: int | None = Field(default=None, ge=1, description="The kept analysis whose report was approved, for an approval of a final report.")
  approvedOn: CalendarDate
  approvedBy: str = Field(min_length=1, max_length=200, description="The person who approved it, as they signed: the study director.")
  position: str = Field(min_length=1, max_length=200, description="What they hold in the study, such as study director.")
  changes: str | None = Field(default=None, max_length=4000, description="What this changes and why; the regulation asks for it on a change and an amendment.")
  signedBy: Importer
  signedAt: AwareDatetime

  @model_validator(mode="after")
  def itNamesWhatItApprovedAndWhatChanged(self) -> ApprovalRecord:
    if not hashPattern.fullmatch(self.contentHash):
      raise ValueError(f"'{self.contentHash}' is no content hash: 64 hexadecimal characters, in lower case")
    if self.what.isOfAProtocol:
      if self.protocolCode is None or self.protocolVersion is None:
        raise ValueError(f"an approval of a {self.what.value} names the protocol and the version approved")
      if self.runNumber is not None:
        raise ValueError(f"an approval of a {self.what.value} is of a protocol, not of a kept analysis")
    else:
      if self.runNumber is None:
        raise ValueError(f"an approval of a {self.what.value} names the kept analysis whose report it approves")
      if self.protocolCode is not None or self.protocolVersion is not None:
        raise ValueError(f"an approval of a {self.what.value} is of a report, not of a protocol")
    if self.what.saysWhatChanged and not (self.changes or "").strip():
      raise ValueError(f"an approval of a {self.what.value} names what it changes and why (40 CFR 160.120(b), 160.185(c))")
    if self.signedAt.date() < self.approvedOn:
      raise ValueError(f"an approval is recorded on the day it was given or after it, not on {self.signedAt.date()} for {self.approvedOn}")
    return self


class Approval(ApprovalRecord):
  """An approval of one trial, with the number the store gave it."""

  approvalID: int = Field(ge=1)
  trialCode: str = Field(min_length=1)

  def record(self) -> ApprovalRecord:
    return ApprovalRecord(**self.model_dump(exclude={"approvalID", "trialCode"}))
