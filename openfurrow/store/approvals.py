# SPDX-License-Identifier: Apache-2.0
"""The approvals of a trial in the store."""

from __future__ import annotations

import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from openfurrow.identity.model import Actor
from openfurrow.received import Importer
from openfurrow.schema.approval import Approval, ApprovalOf, ApprovalRecord
from openfurrow.store.database import ApprovalRow, TrialNotFoundError, TrialRow
from openfurrow.store.tasks import aware, stored


def _approval(row: ApprovalRow) -> Approval:
  return Approval(
    approvalID=row.approvalID, trialCode=row.trialCode, what=ApprovalOf(row.what), contentHash=row.contentHash, protocolCode=row.protocolCode,
    protocolVersion=row.protocolVersion, runNumber=row.runNumber, approvedOn=row.approvedOn, approvedBy=row.approvedBy, position=row.position,
    changes=row.changes or None, signedBy=Importer(kind=row.signedByKind, name=row.signedByName), signedAt=aware(row.signedAt))


def addApproval(session: Session, trialCode: str, record: ApprovalRecord) -> Approval:
  """Keep an approval; one is never changed afterwards."""
  if session.get(TrialRow, trialCode) is None:
    raise TrialNotFoundError(f"trial '{trialCode}' not found")
  row = ApprovalRow(
    trialCode=trialCode, what=record.what.value, contentHash=record.contentHash, protocolCode=record.protocolCode,
    protocolVersion=record.protocolVersion, runNumber=record.runNumber, approvedOn=record.approvedOn, approvedBy=record.approvedBy,
    position=record.position, changes=record.changes or "", signedByKind=record.signedBy.kind.value, signedByName=record.signedBy.name,
    signedAt=stored(record.signedAt))
  session.add(row)
  session.flush()
  return _approval(row)


def approvals(session: Session, trialCode: str | None = None) -> list[Approval]:
  """The approvals, the latest given first; of one trial where it is named."""
  query = select(ApprovalRow).order_by(ApprovalRow.approvedOn.desc(), ApprovalRow.approvalID.desc())
  if trialCode is not None:
    query = query.where(ApprovalRow.trialCode == trialCode)
  return [_approval(row) for row in session.execute(query).scalars()]


def approvedHashes(session: Session, trialCode: str) -> dict[tuple[str, str | None, int | None], str]:
  """What each approval of the trial approved, so that a later reader sees whether the text is still the same."""
  return {(one.what.value, one.protocolCode, one.protocolVersion if one.protocolCode else one.runNumber): one.contentHash
          for one in approvals(session, trialCode)}


def signedAt(session: Session, trialCode: str, what: ApprovalOf) -> datetime.datetime | None:
  """When the trial was last approved in that way, or nothing where it was not."""
  held = [one for one in approvals(session, trialCode) if one.what is what]
  return held[0].signedAt if held else None
