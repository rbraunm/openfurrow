# SPDX-License-Identifier: Apache-2.0
"""The deposits of a trial's dataset in the store."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from openfurrow.interop.deposit import DepositRecord, DepositTarget
from openfurrow.received import Importer
from openfurrow.store.database import DepositRow, TrialNotFoundError, TrialRow
from openfurrow.store.tasks import aware, stored


def _deposit(row: DepositRow) -> DepositRecord:
  return DepositRecord(
    target=DepositTarget(row.target), depositionID=row.depositionID, doi=row.doi, recordURL=row.recordURL, archiveSha256=row.archiveSha256,
    sizeBytes=row.sizeBytes, depositedBy=Importer(kind=row.depositedByKind, name=row.depositedByName), depositedAt=aware(row.depositedAt))


def addDeposit(session: Session, trialCode: str, record: DepositRecord) -> DepositRecord:
  """Keep a deposit; one is never changed afterwards."""
  if session.get(TrialRow, trialCode) is None:
    raise TrialNotFoundError(f"trial '{trialCode}' not found")
  session.add(DepositRow(
    trialCode=trialCode, target=record.target.value, depositionID=record.depositionID, doi=record.doi, recordURL=record.recordURL,
    archiveSha256=record.archiveSha256, sizeBytes=record.sizeBytes, depositedByKind=record.depositedBy.kind.value,
    depositedByName=record.depositedBy.name, depositedAt=stored(record.depositedAt)))
  session.flush()
  return record


def deposits(session: Session, trialCode: str | None = None) -> list[DepositRecord]:
  """The deposits, the latest first; of one trial where it is named."""
  query = select(DepositRow).order_by(DepositRow.depositedAt.desc(), DepositRow.depositID.desc())
  if trialCode is not None:
    query = query.where(DepositRow.trialCode == trialCode)
  return [_deposit(row) for row in session.execute(query).scalars()]
