# SPDX-License-Identifier: Apache-2.0
"""The inspections of the quality assurance unit in the store."""

from __future__ import annotations

import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from openfurrow.identity.model import Actor
from openfurrow.schema.inspection import Inspection, InspectionKind
from openfurrow.store.database import InspectionRow, TrialNotFoundError, TrialRow
from openfurrow.store.tasks import stored


def _inspection(row: InspectionRow) -> Inspection:
  return Inspection(inspectionID=row.inspectionID, trialCode=row.trialCode, kind=InspectionKind(row.kind), phase=row.phase,
                    inspectedOn=row.inspectedOn, inspectedBy=row.inspectedBy, findings=row.findings or None,
                    unauthorizedDeparture=row.unauthorizedDeparture, reportedToManagementOn=row.reportedToManagementOn,
                    reportedToDirectorOn=row.reportedToDirectorOn)


def addInspection(session: Session, inspection: Inspection, actor: Actor, at: datetime.datetime) -> Inspection:
  """Record an inspection; one is never changed afterwards."""
  if session.get(TrialRow, inspection.trialCode) is None:
    raise TrialNotFoundError(f"trial '{inspection.trialCode}' not found")
  row = InspectionRow(
    trialCode=inspection.trialCode, kind=inspection.kind.value, phase=inspection.phase, inspectedOn=inspection.inspectedOn,
    inspectedBy=inspection.inspectedBy, findings=inspection.findings or "", unauthorizedDeparture=inspection.unauthorizedDeparture,
    reportedToManagementOn=inspection.reportedToManagementOn, reportedToDirectorOn=inspection.reportedToDirectorOn,
    recordedByKind=actor.kind.value, recordedByName=actor.name, recordedAt=stored(at))
  session.add(row)
  session.flush()
  return _inspection(row)


def inspections(session: Session, trialCode: str | None = None) -> list[Inspection]:
  """The inspections, the latest day first; of one trial where it is named."""
  query = select(InspectionRow).order_by(InspectionRow.inspectedOn.desc(), InspectionRow.inspectionID.desc())
  if trialCode is not None:
    query = query.where(InspectionRow.trialCode == trialCode)
  return [_inspection(row) for row in session.execute(query).scalars()]
