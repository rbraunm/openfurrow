# SPDX-License-Identifier: Apache-2.0
"""The notes about a trial's plots in the store."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from openfurrow.schema.plotNote import PlotNote
from openfurrow.store.database import NumberTakenError, PlotNoteRow, StoreError, TrialNotFoundError, TrialRow


def _noteFrom(row: PlotNoteRow) -> PlotNote:
  return PlotNote(number=row.number, plotNumber=row.plotNumber, assessmentCode=row.assessmentCode,
                  text=row.text, writtenOn=row.writtenOn, writtenBy=row.writtenBy)


def loadPlotNotes(session: Session, trialCode: str) -> list[PlotNote]:
  """A trial's notes in the order they were written."""
  if session.get(TrialRow, trialCode) is None:
    raise TrialNotFoundError(f"trial '{trialCode}' not found")
  rows = session.execute(
    select(PlotNoteRow).where(PlotNoteRow.trialCode == trialCode).order_by(PlotNoteRow.number)
  ).scalars().all()
  return [_noteFrom(row) for row in rows]


def savePlotNotes(session: Session, trialCode: str, notes: list[PlotNote]) -> None:
  """Persist notes of an existing trial that holds none of their numbers yet."""
  if session.get(TrialRow, trialCode) is None:
    raise TrialNotFoundError(f"trial '{trialCode}' not found; save the package first")
  for note in notes:
    if session.get(PlotNoteRow, (trialCode, note.number)) is not None:
      raise NumberTakenError(f"trial '{trialCode}' already holds a note {note.number}")
    session.add(PlotNoteRow(trialCode=trialCode, number=note.number, plotNumber=note.plotNumber,
                            assessmentCode=note.assessmentCode, text=note.text,
                            writtenOn=note.writtenOn, writtenBy=note.writtenBy))
  session.flush()
