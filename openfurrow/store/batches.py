# SPDX-License-Identifier: Apache-2.0
"""Batches of a product in the store: what they are, where each amount went, and what was mixed from them."""

from __future__ import annotations

import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from openfurrow.identity.model import Actor
from openfurrow.schema.batch import Batch, BatchMovement, MixAnalysis, MovementKind
from openfurrow.schema.quantity import Quantity
from openfurrow.store.database import BatchMovementRow, BatchRow, MixAnalysisRow, NotFoundError, StoreError
from openfurrow.store.tasks import stored


def batchKey(product: str) -> str:
  """A product's name as batches are found by it, whatever its case."""
  return product.strip().casefold()


def _quantity(value: float | None, unit: str | None) -> Quantity | None:
  return None if value is None or unit is None else Quantity(value=value, unit=unit)


def _movement(row: BatchMovementRow, product: str) -> BatchMovement:
  return BatchMovement(movementID=row.movementID, batchCode=row.batchCode, product=product, kind=MovementKind(row.kind),
                       happenedOn=row.happenedOn, amount=_quantity(row.amountValue, row.amountUnit),
                       party=row.party, trialCode=row.trialCode, note=row.note or None)


def _analysis(row: MixAnalysisRow, product: str) -> MixAnalysis:
  return MixAnalysis(analysisID=row.analysisID, batchCode=row.batchCode, product=product, trialCode=row.trialCode,
                     applicationCode=row.applicationCode, sampledOn=row.sampledOn, determinedBy=row.determinedBy,
                     expected=_quantity(row.expectedValue, row.expectedUnit), found=_quantity(row.foundValue, row.foundUnit),
                     uniformityPercent=row.uniformityPercent, stableForHours=row.stableForHours, documentReference=row.documentReference)


def batchRow(session: Session, product: str, batchCode: str) -> BatchRow:
  row = session.get(BatchRow, (batchKey(product), batchCode))
  if row is None:
    raise NotFoundError(f"there is no batch '{batchCode}' of '{product}'")
  return row


def _spelling(session: Session) -> dict[str, str]:
  """Each product's name as its batches spell it, by the key the rows carry."""
  return dict(session.execute(select(BatchRow.productKey, BatchRow.product)).all())


def saveBatch(session: Session, batch: Batch, actor: Actor, at: datetime.datetime) -> Batch | None:
  """Add a batch or replace the one of its product and lot; the one it replaced."""
  row = session.get(BatchRow, (batchKey(batch.product), batch.batchCode))
  before = None if row is None else Batch.model_validate_json(row.batchJSON)
  if row is None:
    row = BatchRow(productKey=batchKey(batch.product), batchCode=batch.batchCode)
    session.add(row)
  row.product, row.batchJSON = batch.product, batch.model_dump_json()
  row.changedByKind, row.changedByName, row.changedAt = actor.kind.value, actor.name, stored(at)
  session.flush()
  return before


def listBatches(session: Session, product: str | None = None) -> list[Batch]:
  """Every batch, by its product and lot; of one product where it is named."""
  query = select(BatchRow).order_by(BatchRow.productKey, BatchRow.batchCode)
  if product is not None:
    query = query.where(BatchRow.productKey == batchKey(product))
  return [Batch.model_validate_json(row.batchJSON) for row in session.execute(query).scalars()]


def batchNamed(session: Session, product: str, batchCode: str) -> Batch:
  return Batch.model_validate_json(batchRow(session, product, batchCode).batchJSON)


def deleteBatch(session: Session, product: str, batchCode: str) -> Batch:
  """Take a batch out; one with movements or analyses stays, since they are the record of what was used."""
  row = batchRow(session, product, batchCode)
  batch = Batch.model_validate_json(row.batchJSON)
  for table, what in ((BatchMovementRow, "a record of where it went"), (MixAnalysisRow, "an analysis of a mixture made from it")):
    held = select(table).where(table.productKey == row.productKey, table.batchCode == batchCode).limit(1)
    if session.execute(held).first() is not None:
      raise StoreError(f"batch '{batchCode}' of '{row.product}' has {what}, which is what says what was used, so it stays")
  session.delete(row)
  session.flush()
  return batch


def addMovement(session: Session, movement: BatchMovement) -> BatchMovement:
  row = batchRow(session, movement.product, movement.batchCode)
  added = BatchMovementRow(
    productKey=row.productKey, batchCode=movement.batchCode, kind=movement.kind.value, happenedOn=movement.happenedOn,
    amountValue=None if movement.amount is None else movement.amount.value,
    amountUnit=None if movement.amount is None else movement.amount.unit,
    party=movement.party, trialCode=movement.trialCode, note=movement.note or "")
  session.add(added)
  session.flush()
  return _movement(added, row.product)


def movements(session: Session, product: str | None = None, batchCode: str | None = None, trialCode: str | None = None) -> list[BatchMovement]:
  """Where amounts of the batches went, the latest day first."""
  query = select(BatchMovementRow).order_by(BatchMovementRow.happenedOn.desc(), BatchMovementRow.movementID.desc())
  if product is not None:
    query = query.where(BatchMovementRow.productKey == batchKey(product))
  if batchCode is not None:
    query = query.where(BatchMovementRow.batchCode == batchCode)
  if trialCode is not None:
    query = query.where(BatchMovementRow.trialCode == trialCode)
  names = _spelling(session)
  return [_movement(row, names[row.productKey]) for row in session.execute(query).scalars()]


def addMixAnalysis(session: Session, analysis: MixAnalysis) -> MixAnalysis:
  row = batchRow(session, analysis.product, analysis.batchCode)
  added = MixAnalysisRow(
    productKey=row.productKey, batchCode=analysis.batchCode, trialCode=analysis.trialCode, applicationCode=analysis.applicationCode,
    sampledOn=analysis.sampledOn, determinedBy=analysis.determinedBy,
    expectedValue=None if analysis.expected is None else analysis.expected.value,
    expectedUnit=None if analysis.expected is None else analysis.expected.unit,
    foundValue=None if analysis.found is None else analysis.found.value,
    foundUnit=None if analysis.found is None else analysis.found.unit,
    uniformityPercent=analysis.uniformityPercent, stableForHours=analysis.stableForHours, documentReference=analysis.documentReference)
  session.add(added)
  session.flush()
  return _analysis(added, row.product)


def mixAnalyses(session: Session, product: str | None = None, batchCode: str | None = None, trialCode: str | None = None) -> list[MixAnalysis]:
  """What mixtures were found to be, the latest day first."""
  query = select(MixAnalysisRow).order_by(MixAnalysisRow.sampledOn.desc(), MixAnalysisRow.analysisID.desc())
  if product is not None:
    query = query.where(MixAnalysisRow.productKey == batchKey(product))
  if batchCode is not None:
    query = query.where(MixAnalysisRow.batchCode == batchCode)
  if trialCode is not None:
    query = query.where(MixAnalysisRow.trialCode == trialCode)
  names = _spelling(session)
  return [_analysis(row, names[row.productKey]) for row in session.execute(query).scalars()]
