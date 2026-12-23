# SPDX-License-Identifier: Apache-2.0
"""The facade's operations on the quality assurance unit: its master schedule and its inspections."""

from __future__ import annotations

import datetime
from enum import Enum

from pydantic import BaseModel, ConfigDict

from openfurrow.identity.model import ActorKind, Permission
from openfurrow.schema.inspection import Inspection
from openfurrow.schema.treatment import TreatmentRole
from openfurrow.store import inspections as kept
from openfurrow.store.database import StoreError
from openfurrow.store.identity import permissionsAt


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
    entries = []
    for entry in self.trialList():
      package = self.loadPackage(entry.trialCode)
      substances = sorted({line.product for treatment in package.treatments if treatment.role is TreatmentRole.test
                           for line in treatment.lines})
      days = [application.date for application in package.applications if application.date is not None]
      days += [assessment.date for assessment in package.assessments if assessment.date is not None]
      own = self.inspections(entry.trialCode)
      archived = self.archiveOf(entry.trialCode) is not None
      started = min(days) if days else None
      entries.append(ScheduleEntry(
        trialCode=entry.trialCode, title=entry.title, substances=substances, testSystem=package.trial.crop,
        nature=package.trial.objective, startedOn=started,
        status=(StudyStatus.archived if archived else StudyStatus.closed if entry.closedOn is not None
                else StudyStatus.running if started is not None and started <= self._clock().date() else StudyStatus.planned),
        sponsor=package.trial.organization, studyDirector=(lambda found: None if found is None else found.userName)(self.responsibleFor(entry.trialCode)),
        inspections=len(own), lastInspectedOn=max((one.inspectedOn for one in own), default=None),
        unreported=sum(1 for one in own if not one.reported)))
    return sorted(entries, key=lambda entry: ((entry.substances or [""])[0].casefold(), entry.trialCode))
