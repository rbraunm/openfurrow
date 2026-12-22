# SPDX-License-Identifier: Apache-2.0
"""Instruments and their service records in the store."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from openfurrow.schema.instrument import Instrument, ServiceKind, ServiceRecord
from openfurrow.store.database import InstrumentRow, NotFoundError, ServiceRecordRow, StoreError
from openfurrow.store.tasks import stored


def _record(row: ServiceRecordRow) -> ServiceRecord:
  return ServiceRecord(recordID=row.recordID, instrumentCode=row.instrumentCode, kind=ServiceKind(row.kind), servicedOn=row.servicedOn, servicedBy=row.servicedBy,
                       routine=row.routine, found=row.found or None, done=row.done or None, dueAgainOn=row.dueAgainOn)


def saveInstrument(session: Session, instrument: Instrument, actor, at) -> Instrument | None:
  """Add an instrument or replace the one of its code; the one it replaced."""
  row = session.get(InstrumentRow, instrument.instrumentCode)
  before = None if row is None else Instrument.model_validate_json(row.instrumentJSON)
  if row is None:
    row = InstrumentRow(instrumentCode=instrument.instrumentCode)
    session.add(row)
  row.name, row.place, row.instrumentJSON = instrument.name, instrument.place, instrument.model_dump_json()
  row.changedByKind, row.changedByName, row.changedAt = actor.kind.value, actor.name, stored(at)
  session.flush()
  return before


def listInstruments(session: Session) -> list[Instrument]:
  return [Instrument.model_validate_json(text) for text in session.execute(select(InstrumentRow.instrumentJSON).order_by(InstrumentRow.instrumentCode)).scalars()]


def instrumentNamed(session: Session, instrumentCode: str) -> Instrument:
  row = session.get(InstrumentRow, instrumentCode)
  if row is None:
    raise NotFoundError(f"there is no instrument '{instrumentCode}'")
  return Instrument.model_validate_json(row.instrumentJSON)


def deleteInstrument(session: Session, instrumentCode: str) -> Instrument:
  instrument = instrumentNamed(session, instrumentCode)
  if session.execute(select(ServiceRecordRow.recordID).where(ServiceRecordRow.instrumentCode == instrumentCode).limit(1)).first() is not None:
    raise StoreError(f"instrument '{instrumentCode}' has service records; they are what says it was fit to measure with, so it stays. Retire it instead")
  session.delete(session.get(InstrumentRow, instrumentCode))
  session.flush()
  return instrument


def addServiceRecord(session: Session, record: ServiceRecord) -> ServiceRecord:
  if session.get(InstrumentRow, record.instrumentCode) is None:
    raise NotFoundError(f"there is no instrument '{record.instrumentCode}'")
  row = ServiceRecordRow(instrumentCode=record.instrumentCode, kind=record.kind.value, servicedOn=record.servicedOn, servicedBy=record.servicedBy,
                         routine=record.routine, found=record.found or "", done=record.done or "", dueAgainOn=record.dueAgainOn)
  session.add(row)
  session.flush()
  return _record(row)


def serviceRecords(session: Session, instrumentCode: str | None = None) -> list[ServiceRecord]:
  """The service records, the latest day first; of one instrument where it is named."""
  query = select(ServiceRecordRow).order_by(ServiceRecordRow.servicedOn.desc(), ServiceRecordRow.recordID.desc())
  if instrumentCode is not None:
    query = query.where(ServiceRecordRow.instrumentCode == instrumentCode)
  return [_record(row) for row in session.execute(query).scalars()]
