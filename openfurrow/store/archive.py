# SPDX-License-Identifier: Apache-2.0
"""The archive: a trial closed to change, where what is held with it is kept, and what has been taken out."""

from __future__ import annotations

import datetime

from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from openfurrow.identity.model import Actor
from openfurrow.store.database import (
  AccountRow,
  AnalysisRunRow,
  ArchiveRemovalRow,
  ArchivedTrialRow,
  ApplicationRow,
  AssessmentRow,
  AttachmentRow,
  DeviationRow,
  ObservationRow,
  ReceivedFileRow,
  SignOffRow,
  StoreError,
  TrialRow,
)
from openfurrow.store.tasks import aware, stored


class ArchiveError(StoreError):
  """Something the archive refuses: archiving a trial that is still open, or changing one that is archived."""


class ArchivedTrial(BaseModel):
  """A trial in the archive: who put it there, and where what belongs to it is held."""

  model_config = ConfigDict(extra="forbid")

  trialCode: str
  archivedAt: datetime.datetime
  archivedByKind: str
  archivedByName: str | None
  rawDataAt: str
  reportAt: str = ""
  alsoHeld: str = ""


class ArchiveRemoval(BaseModel):
  """Something taken out of the archive: what it was, who holds it and why, and the day it came back."""

  model_config = ConfigDict(extra="forbid")

  removalID: int
  trialCode: str
  item: str
  reason: str
  takenBy: str
  takenAt: datetime.datetime
  recordedByKind: str
  recordedByName: str | None
  returnedAt: datetime.datetime | None = None

  @property
  def out(self) -> bool:
    return self.returnedAt is None


class IndexEntry(BaseModel):
  """A line of the index an inspector is handed."""

  model_config = ConfigDict(extra="forbid")

  trialCode: str
  title: str
  studyDirector: str | None
  site: str
  crop: str
  season: str
  firstWorkOn: datetime.date | None
  lastWorkOn: datetime.date | None
  closedOn: datetime.date | None
  archivedAt: datetime.datetime
  rawDataAt: str
  reportAt: str
  alsoHeld: str
  values: int
  attachments: int
  receivedFiles: int
  analyses: int
  deviations: int
  signOffs: int
  out: int


def _archived(row: ArchivedTrialRow) -> ArchivedTrial:
  return ArchivedTrial(trialCode=row.trialCode, archivedAt=aware(row.archivedAt), archivedByKind=row.archivedByKind,
                       archivedByName=row.archivedByName, rawDataAt=row.rawDataAt, reportAt=row.reportAt, alsoHeld=row.alsoHeld)


def _removal(row: ArchiveRemovalRow) -> ArchiveRemoval:
  return ArchiveRemoval(removalID=row.removalID, trialCode=row.trialCode, item=row.item, reason=row.reason, takenBy=row.takenBy,
                        takenAt=aware(row.takenAt), recordedByKind=row.recordedByKind, recordedByName=row.recordedByName,
                        returnedAt=None if row.returnedAt is None else aware(row.returnedAt))


def _trial(session: Session, trialCode: str) -> TrialRow:
  row = session.get(TrialRow, trialCode)
  if row is None:
    raise ArchiveError(f"trial '{trialCode}' not found")
  return row


def archiveOf(session: Session, trialCode: str) -> ArchivedTrial | None:
  """The trial's place in the archive, or None while it is not archived."""
  _trial(session, trialCode)
  row = session.get(ArchivedTrialRow, trialCode)
  return None if row is None else _archived(row)


def archivedCodes(session: Session) -> set[str]:
  """The codes of the archived trials."""
  return set(session.execute(select(ArchivedTrialRow.trialCode)).scalars())


def putInArchive(session: Session, trialCode: str, rawDataAt: str, reportAt: str, alsoHeld: str, actor: Actor,
                 at: datetime.datetime) -> ArchivedTrial:
  """Take a closed trial into the archive, saying where its raw data and its report are held."""
  trial = _trial(session, trialCode)
  if trial.closedOn is None:
    raise ArchiveError(f"trial '{trialCode}' is not closed, so it is not archived; close it on the day its work ended first")
  if session.get(ArchivedTrialRow, trialCode) is not None:
    raise ArchiveError(f"trial '{trialCode}' is in the archive already")
  if not rawDataAt.strip():
    raise ArchiveError(f"trial '{trialCode}' is archived with the place its raw data is held, so that it can be found again")
  row = ArchivedTrialRow(trialCode=trialCode, archivedAt=stored(at), archivedByKind=actor.kind.value, archivedByName=actor.name,
                         rawDataAt=rawDataAt.strip(), reportAt=reportAt.strip(), alsoHeld=alsoHeld.strip())
  session.add(row)
  session.flush()
  return _archived(row)


def takeOutOfArchive(session: Session, trialCode: str) -> ArchivedTrial:
  """Take a trial out of the archive; what was recorded of it is handed back for the record of its removal."""
  row = session.get(ArchivedTrialRow, trialCode)
  if row is None:
    _trial(session, trialCode)
    raise ArchiveError(f"trial '{trialCode}' is not in the archive")
  held = _archived(row)
  session.delete(row)
  session.flush()
  return held


def addRemoval(session: Session, trialCode: str, item: str, reason: str, takenBy: str, actor: Actor,
               at: datetime.datetime) -> ArchiveRemoval:
  """Record that something of an archived trial is out of the archive and who holds it."""
  if session.get(ArchivedTrialRow, trialCode) is None:
    _trial(session, trialCode)
    raise ArchiveError(f"trial '{trialCode}' is not in the archive, so nothing is taken out of it")
  for name, text in (("what was taken", item), ("why it was taken", reason), ("who holds it", takenBy)):
    if not text.strip():
      raise ArchiveError(f"what leaves the archive is recorded with {name}")
  row = ArchiveRemovalRow(trialCode=trialCode, item=item.strip(), reason=reason.strip(), takenBy=takenBy.strip(),
                          takenAt=stored(at), recordedByKind=actor.kind.value, recordedByName=actor.name)
  session.add(row)
  session.flush()
  return _removal(row)


def returnRemoval(session: Session, removalID: int, at: datetime.datetime) -> ArchiveRemoval:
  """Record that what was taken out is back in the archive."""
  row = session.get(ArchiveRemovalRow, removalID)
  if row is None:
    raise ArchiveError(f"there is no removal {removalID}")
  if row.returnedAt is not None:
    raise ArchiveError(f"'{row.item}' of trial '{row.trialCode}' came back on {aware(row.returnedAt).date().isoformat()} already")
  row.returnedAt = stored(at)
  session.flush()
  return _removal(row)


def removals(session: Session, trialCode: str | None = None, outOnly: bool = False) -> list[ArchiveRemoval]:
  """What has been taken out of the archive, the latest first; of one trial where it is named."""
  query = select(ArchiveRemovalRow).order_by(ArchiveRemovalRow.takenAt.desc(), ArchiveRemovalRow.removalID.desc())
  if trialCode is not None:
    query = query.where(ArchiveRemovalRow.trialCode == trialCode)
  if outOnly:
    query = query.where(ArchiveRemovalRow.returnedAt.is_(None))
  return [_removal(row) for row in session.execute(query).scalars()]


def _counts(session: Session, table, column) -> dict[str, int]:
  return dict(session.execute(select(column, func.count()).group_by(column)).all())


def _days(session: Session) -> dict[str, tuple[datetime.date | None, datetime.date | None]]:
  found: dict[str, list[datetime.date]] = {}
  for table in (ApplicationRow, AssessmentRow):
    for code, day in session.execute(select(table.trialCode, table.date).where(table.date.is_not(None))).all():
      found.setdefault(code, []).append(day)
  return {code: (min(days), max(days)) for code, days in found.items()}


def indexEntries(session: Session) -> list[IndexEntry]:
  """Every archived trial with who answered for it, its days, where it is held and what is held with it."""
  rows = session.execute(select(ArchivedTrialRow).order_by(ArchivedTrialRow.trialCode)).scalars().all()
  if not rows:
    return []
  trials = {trial.trialCode: trial for trial in session.execute(select(TrialRow)).scalars()}
  directors = dict(session.execute(select(AccountRow.accountID, AccountRow.userName)).all())
  values = _counts(session, ObservationRow, ObservationRow.trialCode)
  attachments = _counts(session, AttachmentRow, AttachmentRow.trialCode)
  files = _counts(session, ReceivedFileRow, ReceivedFileRow.trialCode)
  analyses = _counts(session, AnalysisRunRow, AnalysisRunRow.trialCode)
  deviations = _counts(session, DeviationRow, DeviationRow.trialCode)
  signOffs = _counts(session, SignOffRow, SignOffRow.trialCode)
  outstanding = _counts(session, ArchiveRemovalRow, ArchiveRemovalRow.trialCode)
  returned: dict[str, int] = dict(session.execute(
    select(ArchiveRemovalRow.trialCode, func.count()).where(ArchiveRemovalRow.returnedAt.is_not(None))
    .group_by(ArchiveRemovalRow.trialCode)).all())
  days = _days(session)
  entries = []
  for row in rows:
    trial = trials[row.trialCode]
    first, last = days.get(row.trialCode, (None, None))
    entries.append(IndexEntry(
      trialCode=row.trialCode, title=trial.title, studyDirector=directors.get(trial.responsibleID), site=trial.site,
      crop=trial.crop, season=trial.season, firstWorkOn=first, lastWorkOn=last, closedOn=trial.closedOn,
      archivedAt=aware(row.archivedAt), rawDataAt=row.rawDataAt, reportAt=row.reportAt, alsoHeld=row.alsoHeld,
      values=values.get(row.trialCode, 0), attachments=attachments.get(row.trialCode, 0),
      receivedFiles=files.get(row.trialCode, 0), analyses=analyses.get(row.trialCode, 0),
      deviations=deviations.get(row.trialCode, 0), signOffs=signOffs.get(row.trialCode, 0),
      out=outstanding.get(row.trialCode, 0) - returned.get(row.trialCode, 0)))
  return entries
