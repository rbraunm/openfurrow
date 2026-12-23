# SPDX-License-Identifier: Apache-2.0
"""Finding trials across the store: by what was applied, where, when, to which crop, under which protocol, and what was rated."""

from __future__ import annotations

import datetime

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from openfurrow.store.database import AssessmentRow, RatingRow, TargetRow, TreatmentLineRow, TreatmentRow, TrialRow

asked = ("product", "treatment", "site", "season", "crop", "protocol", "rating", "target")


class TrialMatch(BaseModel):
  """A trial that answers a question, and what in it answered."""

  model_config = ConfigDict(extra="forbid")

  trialCode: str
  title: str
  crop: str
  season: str
  year: int | None
  site: str
  closedOn: datetime.date | None
  matched: dict[str, list[str]] = Field(default_factory=dict, description="What answered each part of the question, and what the trial rates.")


def _like(column, text: str):
  return func.lower(column).contains(text.lower(), autoescape=True)


def findTrials(session: Session, question: dict[str, str]) -> list[TrialMatch]:
  """The trials that answer every part of the question, newest year first; `matched` says what answered each part."""
  given = {name: value.strip() for name, value in question.items() if name in asked and value and value.strip()}
  if not given:
    return []
  wanted: set[str] | None = None
  matched: dict[str, dict[str, list[str]]] = {}
  for name, value in given.items():
    found: dict[str, list[str]] = {}
    for code, said in _rowsFor(session, name, value):
      if said not in found.setdefault(code, []):
        found[code].append(said)
    matched[name] = found
    wanted = set(found) if wanted is None else wanted & set(found)
    if not wanted:
      return []
  rows = session.execute(select(
    TrialRow.trialCode, TrialRow.title, TrialRow.crop, TrialRow.season, TrialRow.year, TrialRow.site, TrialRow.closedOn,
  ).where(TrialRow.trialCode.in_(sorted(wanted or ())))).all()
  found = [TrialMatch(trialCode=row.trialCode, title=row.title, crop=row.crop, season=row.season, year=row.year, site=row.site, closedOn=row.closedOn,
                      matched={name: sorted(held[row.trialCode]) for name, held in matched.items()}) for row in rows]
  return sorted(found, key=lambda one: (-(one.year or 0), one.trialCode))


def _rowsFor(session: Session, name: str, value: str) -> list[tuple[str, str]]:
  """Every trial that answers one part of a question, with what in it answered."""
  queries = {
    "product": select(TreatmentLineRow.trialCode, TreatmentLineRow.product).where(_like(TreatmentLineRow.product, value)),
    "treatment": select(TreatmentRow.trialCode, TreatmentRow.name).where(_like(TreatmentRow.name, value) | _like(TreatmentRow.treatmentCode, value)),
    "site": select(TrialRow.trialCode, TrialRow.site).where(_like(TrialRow.site, value)),
    "season": select(TrialRow.trialCode, TrialRow.season).where(_like(TrialRow.season, value) | _like(func.cast(TrialRow.year, type_=TrialRow.season.type), value)),
    "crop": select(TrialRow.trialCode, TrialRow.crop).where(_like(TrialRow.crop, value)),
    "protocol": select(TrialRow.trialCode, TrialRow.protocolCode).where(_like(TrialRow.protocolCode, value)),
    "rating": select(RatingRow.trialCode, RatingRow.name).where(_like(RatingRow.name, value) | _like(RatingRow.ratingCode, value) | _like(RatingRow.termLabel, value)),
    "target": select(TargetRow.trialCode, TargetRow.name).where(_like(TargetRow.name, value) | _like(TargetRow.targetCode, value)),
  }
  return [(code, said or "") for code, said in session.execute(queries[name]).all()]


def ratedBy(session: Session, trialCodes: list[str]) -> dict[str, list[str]]:
  """What each of the named trials rates, by assessment code."""
  rows = session.execute(select(AssessmentRow.trialCode, AssessmentRow.assessmentCode).where(
    AssessmentRow.trialCode.in_(trialCodes)).order_by(AssessmentRow.trialCode, AssessmentRow.ordinal)).all()
  held: dict[str, list[str]] = {}
  for code, assessmentCode in rows:
    held.setdefault(code, []).append(assessmentCode)
  return held
