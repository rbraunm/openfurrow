# SPDX-License-Identifier: Apache-2.0
"""Attachments in the store."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from openfurrow.attachments import Attachment, AttachmentRecord
from openfurrow.received import Importer, sha256Of
from openfurrow.store.database import AttachmentRow, NotFoundError, StoreError, TrialRow
from openfurrow.store.tasks import aware, stored


def _attachment(row: AttachmentRow) -> Attachment:
  return Attachment(
    attachmentID=row.attachmentID, trialCode=row.trialCode, caption=row.caption, takenOn=row.takenOn, plotNumber=row.plotNumber,
    assessmentCode=row.assessmentCode, score=row.score, fileName=row.fileName, mediaType=row.mediaType, sha256=row.sha256, sizeBytes=row.sizeBytes,
    addedBy=Importer(kind=row.addedByKind, name=row.addedByName), addedAt=aware(row.addedAt))


def addAttachment(session: Session, trialCode: str, record: AttachmentRecord, content: bytes) -> Attachment:
  if session.get(TrialRow, trialCode) is None:
    raise NotFoundError(f"trial '{trialCode}' not found")
  if len(content) != record.sizeBytes or sha256Of(content) != record.sha256:
    raise StoreError(f"the bytes given for attachment '{record.fileName}' are not those its record names")
  row = AttachmentRow(
    trialCode=trialCode, caption=record.caption, takenOn=record.takenOn, plotNumber=record.plotNumber, assessmentCode=record.assessmentCode, score=record.score,
    fileName=record.fileName, mediaType=record.mediaType, sha256=record.sha256, sizeBytes=record.sizeBytes, content=content,
    addedByKind=record.addedBy.kind.value, addedByName=record.addedBy.name, addedAt=stored(record.addedAt))
  session.add(row)
  session.flush()
  return _attachment(row)


_told = [column for column in AttachmentRow.__table__.columns if column.name != "content"]


def listAttachments(session: Session, trialCode: str) -> list[Attachment]:
  """A trial's attachments in the order they were added, without their bytes."""
  if session.get(TrialRow, trialCode) is None:
    raise NotFoundError(f"trial '{trialCode}' not found")
  return [_attachment(row) for row in session.execute(
    select(*_told).where(AttachmentRow.trialCode == trialCode).order_by(AttachmentRow.attachmentID)).all()]


def attachmentContent(session: Session, trialCode: str, attachmentID: int) -> tuple[Attachment, bytes]:
  row = session.get(AttachmentRow, attachmentID)
  if row is None or row.trialCode != trialCode:
    raise NotFoundError(f"trial '{trialCode}' has no attachment {attachmentID}")
  if sha256Of(row.content) != row.sha256:
    raise StoreError(f"attachment {attachmentID} of trial '{trialCode}' is not the file that was added: its SHA-256 differs")
  return _attachment(row), row.content


def removeAttachment(session: Session, trialCode: str, attachmentID: int) -> Attachment:
  attachment, _ = attachmentContent(session, trialCode, attachmentID)
  session.delete(session.get(AttachmentRow, attachmentID))
  session.flush()
  return attachment
