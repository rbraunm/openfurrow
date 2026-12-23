# SPDX-License-Identifier: Apache-2.0
"""Notes about plots: what a person saw at one plot, in their own words."""

from __future__ import annotations

from collections.abc import Sequence

from pydantic import BaseModel, ConfigDict, Field

from openfurrow.schema.dateAndTime import CalendarDate
from openfurrow.schema.layout import TrialLayout
from openfurrow.schema.trialPackage import TrialPackage


class PlotNoteError(ValueError):
  """A note that does not fit its trial."""


class PlotNoteFacts(BaseModel):
  """What a person says about a plot."""

  model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

  plotNumber: int = Field(gt=0, description="The plot or check plot the note is about.")
  assessmentCode: str | None = Field(default=None, min_length=1, description="The assessment it concerns, if one.")
  text: str = Field(min_length=1, max_length=2000, description="What the person wrote.")
  writtenOn: CalendarDate = Field(description="The day it was written.")
  writtenBy: str = Field(min_length=1, description="Who wrote it.")


class PlotNote(PlotNoteFacts):
  """A note as it stands in the record: never changed and never removed, because it is what was said on the day."""

  number: int = Field(gt=0, description="Its number in the trial, in the order the notes were written.")

  def facts(self) -> PlotNoteFacts:
    """What the person wrote, without the number this store gave it."""
    return PlotNoteFacts(**self.model_dump(exclude={"number"}))


def numbered(number: int, facts: PlotNoteFacts) -> PlotNote:
  """The facts as a note of the trial."""
  return PlotNote(number=number, **facts.model_dump())


def checkPlotNotes(package: TrialPackage, layout: TrialLayout, notes: Sequence[PlotNote]) -> None:
  """Refuse notes that name a plot or an assessment the trial does not have, or a number twice."""
  plots = {plot.plotNumber for plot in (*layout.plots, *layout.checkPlots)}
  assessments = {one.assessmentCode for one in package.assessments}
  seen: set[int] = set()
  for note in notes:
    if note.number in seen:
      raise PlotNoteError(f"note {note.number} is given twice")
    seen.add(note.number)
    if note.plotNumber not in plots:
      raise PlotNoteError(f"note {note.number} is about plot {note.plotNumber}, which this trial does not have")
    if note.assessmentCode is not None and note.assessmentCode not in assessments:
      raise PlotNoteError(f"note {note.number} names assessment '{note.assessmentCode}', which this trial does not have")


def notesByPlot(notes: Sequence[PlotNote]) -> dict[int, list[PlotNote]]:
  """The notes of each plot that has one, each plot's in the order they were written."""
  byPlot: dict[int, list[PlotNote]] = {}
  for note in sorted(notes, key=lambda one: one.number):
    byPlot.setdefault(note.plotNumber, []).append(note)
  return byPlot
