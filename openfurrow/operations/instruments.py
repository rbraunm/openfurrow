# SPDX-License-Identifier: Apache-2.0
"""The facade's operations on instruments and their service records."""

from __future__ import annotations

from openfurrow.identity.model import Permission
from openfurrow.schema.instrument import Instrument, ServiceRecord
from openfurrow.store import instruments as kept
from openfurrow.store.database import StoreError
from openfurrow.store.hierarchy import listPlaces


class InstrumentOperations:
  def instruments(self) -> list[Instrument]:
    """Every instrument, by its code."""
    with self._actingAnywhere(Permission.view) as session:
      return kept.listInstruments(session)

  def instrument(self, instrumentCode: str) -> Instrument:
    with self._actingAnywhere(Permission.view) as session:
      return kept.instrumentNamed(session, instrumentCode)

  def saveInstrument(self, instrument: Instrument) -> None:
    """Add an instrument or change the one of its code."""
    with self._actingAnywhere(Permission.manageRegistry) as session:
      if instrument.place is not None and instrument.place not in {place.path for place in listPlaces(session)}:
        raise StoreError(f"there is no place '{instrument.place}'")
      before = kept.saveInstrument(session, instrument, self.actor, self._clock())
      self._audit(session, "instrument.save", "server", {
        "before": None if before is None else before.model_dump(mode="json", exclude_defaults=True), "after": instrument.model_dump(mode="json", exclude_defaults=True)})

  def deleteInstrument(self, instrumentCode: str) -> None:
    """Take an instrument out; one with service records stays, since they are what says it was fit to measure with."""
    with self._actingAnywhere(Permission.manageRegistry) as session:
      gone = kept.deleteInstrument(session, instrumentCode)
      self._audit(session, "instrument.delete", "server", {"instrument": gone.model_dump(mode="json", exclude_defaults=True)})

  def addServiceRecord(self, record: ServiceRecord) -> ServiceRecord:
    """Record a calibration, maintenance, an inspection or a repair; a record is never changed afterwards."""
    with self._actingAnywhere(Permission.manageRegistry) as session:
      written = kept.addServiceRecord(session, record)
      self._audit(session, "instrument.service", "server", {
        "instrument": record.instrumentCode, "record": written.recordID, "kind": record.kind.value, "servicedOn": record.servicedOn.isoformat(), "routine": record.routine})
      return written

  def serviceRecords(self, instrumentCode: str | None = None) -> list[ServiceRecord]:
    """The service records, the latest first; of one instrument where it is named."""
    with self._actingAnywhere(Permission.view) as session:
      if instrumentCode is not None:
        kept.instrumentNamed(session, instrumentCode)
      return kept.serviceRecords(session, instrumentCode)
