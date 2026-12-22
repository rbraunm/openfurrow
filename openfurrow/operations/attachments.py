# SPDX-License-Identifier: Apache-2.0
"""The facade's operations on a trial's photographs and documents."""

from __future__ import annotations

import datetime

from pydantic import ValidationError

from openfurrow.attachments import Attachment, AttachmentRecord, mediaTypeOf
from openfurrow.identity.model import Permission
from openfurrow.received import Importer, sha256Of
from openfurrow.store import attachments as kept
from openfurrow.store.database import StoreError
from openfurrow.store.repository import loadCheckPlots, loadLayout, loadPackage


class AttachmentOperations:
  def addAttachment(self, trialCode: str, fileName: str, content: bytes, caption: str = "", takenOn: datetime.date | None = None,
                    plotNumber: int | None = None, assessmentCode: str | None = None, score: int | None = None) -> Attachment:
    """Keep a file with the trial, byte for byte, with what it shows and the plot, assessment or score it belongs to."""
    self._checkSize(fileName, len(content))
    if not content:
      raise StoreError(f"'{fileName}' is empty")
    scope = f"trial:{trialCode}"
    with self._acting(Permission.enterValues, scope) as session:
      package = loadPackage(session, trialCode)
      plots = {plot.plotNumber for plot in [*loadLayout(session, trialCode), *loadCheckPlots(session, trialCode)]}
      if plotNumber is not None and plotNumber not in plots:
        raise StoreError(f"trial '{trialCode}' has no plot {plotNumber}")
      if assessmentCode is not None and assessmentCode not in {one.assessmentCode for one in package.assessments}:
        raise StoreError(f"trial '{trialCode}' has no assessment '{assessmentCode}'")
      if score is not None:
        if assessmentCode is None:
          raise StoreError("a picture of a score names the assessment whose rating is scored")
        scores = package.ratingFor(assessmentCode).scores
        if score not in scores:
          raise StoreError(f"assessment '{assessmentCode}' has no score {score}; its scores are {', '.join(map(str, scores)) or 'none'}")
      try:
        record = AttachmentRecord(
          caption=caption, takenOn=takenOn, plotNumber=plotNumber, assessmentCode=assessmentCode, score=score, fileName=fileName,
          mediaType=mediaTypeOf(content), sha256=sha256Of(content), sizeBytes=len(content),
          addedBy=Importer(kind=self.actor.kind, name=self.actor.name), addedAt=self._clock())
      except ValidationError as error:
        raise StoreError(f"the attachment cannot be kept: {error.errors()[0]['msg']}") from None
      added = kept.addAttachment(session, trialCode, record, content)
      self._audit(session, "attachment.add", scope, {
        "attachment": added.attachmentID, "fileName": fileName, "sha256": added.sha256, "sizeBytes": added.sizeBytes, "caption": added.caption})
      return added

  def attachments(self, trialCode: str) -> list[Attachment]:
    with self._acting(Permission.view, f"trial:{trialCode}") as session:
      return kept.listAttachments(session, trialCode)

  def attachment(self, trialCode: str, attachmentID: int) -> tuple[Attachment, bytes]:
    """An attachment and its bytes, checked against their SHA-256 on the way out."""
    with self._acting(Permission.view, f"trial:{trialCode}") as session:
      return kept.attachmentContent(session, trialCode, attachmentID)

  def removeAttachment(self, trialCode: str, attachmentID: int, reason: str) -> None:
    """Take an attachment out, saying why; the audit log keeps what it was."""
    scope = f"trial:{trialCode}"
    if not reason.strip():
      raise StoreError("removing an attachment needs its reason")
    with self._acting(Permission.editRecord, scope) as session:
      gone = kept.removeAttachment(session, trialCode, attachmentID)
      self._audit(session, "attachment.remove", scope, {"reason": reason.strip()} | gone.model_dump(mode="json", exclude={"trialCode"}))
