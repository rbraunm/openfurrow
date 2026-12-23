# SPDX-License-Identifier: Apache-2.0
"""What the master schedule says of every trial, read in a few queries rather than one trial at a time."""

from __future__ import annotations

import datetime
from collections.abc import Collection
from dataclasses import dataclass, field

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from openfurrow.schema.treatment import TreatmentRole
from openfurrow.store.database import (
  AccountRow,
  ApplicationRow,
  ArchivedTrialRow,
  AssessmentRow,
  InspectionRow,
  TreatmentLineRow,
  TreatmentRow,
  TrialRow,
)


@dataclass
class ScheduleFacts:
  """One trial as the master schedule reads it."""

  title: str = ""
  testSystem: str = ""
  nature: str = ""
  sponsor: str | None = None
  closedOn: datetime.date | None = None
  studyDirector: str | None = None
  substances: list[str] = field(default_factory=list)
  firstWorkOn: datetime.date | None = None
  lastWorkOn: datetime.date | None = None
  archived: bool = False
  inspections: int = 0
  lastInspectedOn: datetime.date | None = None
  unreported: int = 0


def scheduleFacts(session: Session, trialCodes: Collection[str]) -> dict[str, ScheduleFacts]:
  """The facts of each named trial: what it is, when its work ran, where it stands, and how it was inspected."""
  held = {code: ScheduleFacts() for code in trialCodes}
  if not held:
    return held
  wanted = set(held)
  directors = dict(session.execute(select(AccountRow.accountID, AccountRow.userName)).all())
  for row in session.execute(select(TrialRow.trialCode, TrialRow.title, TrialRow.crop, TrialRow.objective, TrialRow.organization,
                                    TrialRow.closedOn, TrialRow.responsibleID)).all():
    if row.trialCode in wanted:
      held[row.trialCode] = ScheduleFacts(title=row.title, testSystem=row.crop, nature=row.objective, sponsor=row.organization,
                                          closedOn=row.closedOn, studyDirector=directors.get(row.responsibleID))
  tested = {(row.trialCode, row.treatmentCode) for row in session.execute(
    select(TreatmentRow.trialCode, TreatmentRow.treatmentCode).where(TreatmentRow.role == TreatmentRole.test.value)).all()}
  substances: dict[str, set[str]] = {}
  for row in session.execute(select(TreatmentLineRow.trialCode, TreatmentLineRow.treatmentCode, TreatmentLineRow.product)).all():
    if row.trialCode in wanted and (row.trialCode, row.treatmentCode) in tested:
      substances.setdefault(row.trialCode, set()).add(row.product)
  for code, products in substances.items():
    held[code].substances = sorted(products)
  for table in (ApplicationRow, AssessmentRow):
    for code, first, last in session.execute(
      select(table.trialCode, func.min(table.date), func.max(table.date)).where(table.date.is_not(None)).group_by(table.trialCode)
    ).all():
      if code not in wanted:
        continue
      facts = held[code]
      facts.firstWorkOn = first if facts.firstWorkOn is None else min(facts.firstWorkOn, first)
      facts.lastWorkOn = last if facts.lastWorkOn is None else max(facts.lastWorkOn, last)
  for code in session.execute(select(ArchivedTrialRow.trialCode)).scalars():
    if code in wanted:
      held[code].archived = True
  unreported = (InspectionRow.reportedToManagementOn.is_(None)) | (InspectionRow.reportedToDirectorOn.is_(None))
  for code, count, latest, waiting in session.execute(
    select(InspectionRow.trialCode, func.count(), func.max(InspectionRow.inspectedOn),
           func.sum(case((unreported, 1), else_=0))).group_by(InspectionRow.trialCode)
  ).all():
    if code in wanted:
      held[code].inspections, held[code].lastInspectedOn, held[code].unreported = count, latest, int(waiting or 0)
  return held
