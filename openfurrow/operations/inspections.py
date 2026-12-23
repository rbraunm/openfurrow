# SPDX-License-Identifier: Apache-2.0
"""The facade's operations on the quality assurance unit: its master schedule and its inspections."""

from __future__ import annotations

import datetime
from enum import Enum

from pydantic import BaseModel, ConfigDict

from openfurrow.identity.model import ActorKind, Permission
from openfurrow.schema.inspection import Inspection
from openfurrow.store import inspections as kept
from openfurrow.store.database import StoreError
from openfurrow.store.identity import permissionsAt
from openfurrow.store.schedule import scheduleFacts


class StudyStatus(str, Enum):
  """Where a study stands, as the master schedule says it."""

  planned = "planned"
  running = "running"
  closed = "closed"
  archived = "archived"


class ScheduleEntry(BaseModel):
  """One line of the master schedule 40 CFR 160.35(b)(1) asks the quality assurance unit to keep."""

  model_config = ConfigDict(extra="forbid")

  trialCode: str
  title: str
  substances: list[str]
  testSystem: str
  nature: str
  startedOn: datetime.date | None
  status: StudyStatus
  sponsor: str | None
  studyDirector: str | None
  inspections: int
  lastInspectedOn: datetime.date | None
  unreported: int


class InspectionOperations:
  def recordInspection(self, inspection: Inspection) -> Inspection:
    """Record an inspection of a trial; the quality assurance unit is separate from whoever runs the study."""
    scope = f"trial:{inspection.trialCode}"
    with self._acting(Permission.inspectQuality, scope) as session:
      if self.actor.kind is ActorKind.account and Permission.enterValues in permissionsAt(session, self.actor, scope):
        raise StoreError(f"{self.actor.label} both enters values of trial '{inspection.trialCode}' and would inspect it; "
                         "the quality assurance unit is separate from whoever runs the study (40 CFR 160.35(a))")
      written = kept.addInspection(session, inspection, self.actor, self._clock())
      self._audit(session, "quality.inspection", scope, {
        "inspection": written.inspectionID, "kind": written.kind.value, "phase": written.phase,
        "inspectedOn": written.inspectedOn.isoformat(), "inspectedBy": written.inspectedBy,
        "unauthorizedDeparture": written.unauthorizedDeparture})
      return written

  def inspections(self, trialCode: str) -> list[Inspection]:
    """The trial's inspections, the latest first."""
    with self._acting(Permission.view, f"trial:{trialCode}") as session:
      return kept.inspections(session, trialCode)

  def masterSchedule(self) -> list[ScheduleEntry]:
    """Every trial the actor may see as a line of the master schedule, indexed by test substance."""
    codes = {entry.trialCode for entry in self.trialList()}
    if not codes:
      return []
    today = self._clock().date()
    with self._actingAnywhere(Permission.view) as session:
      facts = scheduleFacts(session, codes)
    entries = []
    for code in sorted(codes):
      held = facts[code]
      started = held.firstWorkOn
      entries.append(ScheduleEntry(
        trialCode=code, title=held.title, substances=held.substances, testSystem=held.testSystem, nature=held.nature,
        startedOn=started,
        status=(StudyStatus.archived if held.archived else StudyStatus.closed if held.closedOn is not None
                else StudyStatus.running if started is not None and started <= today else StudyStatus.planned),
        sponsor=held.sponsor, studyDirector=held.studyDirector, inspections=held.inspections,
        lastInspectedOn=held.lastInspectedOn, unreported=held.unreported))
    return sorted(entries, key=lambda entry: ((entry.substances or [""])[0].casefold(), entry.trialCode))
