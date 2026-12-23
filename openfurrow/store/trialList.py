# SPDX-License-Identifier: Apache-2.0
"""The trials of a store as a list shows them, read from their own rows alone."""

from __future__ import annotations

import datetime
from collections.abc import Collection

from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from openfurrow.store.database import CheckPlotRow, ObservationRow, PlaceRow, PlotRow, TrialRow


class TrialEntry(BaseModel):
  model_config = ConfigDict(extra="forbid")

  trialCode: str
  title: str
  crop: str
  season: str
  year: int | None
  site: str
  place: str | None
  plotCount: int
  protocolCode: str | None
  protocolVersion: int | None
  closedOn: datetime.date | None

  def holds(self, find: str = "", year: str = "", crop: str = "", protocol: str = "", state: str = "") -> bool:
    """Whether the entry is among those looked for; the words of `find` are looked for in its code, title, site, season and place."""
    told = " ".join((self.trialCode, self.title, self.site, self.season, self.place or "")).casefold()
    standing = {"open": self.closedOn is None, "closed": self.closedOn is not None}.get(state, True)
    return (all(word in told for word in find.casefold().split()) and (not year or str(self.year) == year) and (not crop or self.crop == crop)
            and (not protocol or self.protocolCode == protocol) and standing)


def trialEntries(session: Session) -> list[TrialEntry]:
  """Every trial, the latest year first and by code within it; those without a year last."""
  places = {row.placeID: (row.parentID, row.code) for row in session.execute(select(PlaceRow.placeID, PlaceRow.parentID, PlaceRow.code)).all()}

  def pathOf(placeID: int | None) -> str | None:
    codes = []
    while placeID is not None:
      placeID, code = places[placeID]
      codes.append(code)
    return "/".join(reversed(codes)) or None

  counts = dict(session.execute(select(PlotRow.trialCode, func.count()).group_by(PlotRow.trialCode)).all())
  entries = [
    TrialEntry(trialCode=row.trialCode, title=row.title, crop=row.crop, season=row.season, year=row.year, site=row.site,
               place=pathOf(row.placeID), plotCount=counts.get(row.trialCode, 0), protocolCode=row.protocolCode, protocolVersion=row.protocolVersion,
               closedOn=row.closedOn)
    for row in session.execute(select(TrialRow.trialCode, TrialRow.title, TrialRow.crop, TrialRow.season, TrialRow.year, TrialRow.site, TrialRow.placeID,
                                      TrialRow.protocolCode, TrialRow.protocolVersion, TrialRow.closedOn)).all()]
  return sorted(entries, key=lambda entry: (-(entry.year or 0), entry.trialCode))


def plotCounts(session: Session, trialCodes: Collection[str]) -> dict[str, int]:
  """How many plots each named trial has, its check plots among them."""
  held = {code: 0 for code in trialCodes}
  for table in (PlotRow, CheckPlotRow):
    for code, count in session.execute(select(table.trialCode, func.count()).group_by(table.trialCode)).all():
      if code in held:
        held[code] += count
  return held


def valuesRecorded(session: Session, trialCodes: Collection[str]) -> dict[tuple[str, str], int]:
  """How many plots of each named trial are done for each assessment: a value, or the mark that there was nothing to record."""
  wanted = set(trialCodes)
  recorded = select(ObservationRow.trialCode, ObservationRow.assessmentCode, func.count(func.distinct(ObservationRow.plotNumber))).where(
    (ObservationRow.numericValue.is_not(None)) | (ObservationRow.textValue.is_not(None)) | (ObservationRow.notAvailable)
  ).group_by(ObservationRow.trialCode, ObservationRow.assessmentCode)
  return {(code, assessmentCode): count for code, assessmentCode, count in session.execute(recorded).all() if code in wanted}


def plotNumbersOf(session: Session, trialCode: str) -> set[int]:
  """The numbers of a trial's plots, its check plots among them, without reading the layout itself."""
  held: set[int] = set()
  for table in (PlotRow, CheckPlotRow):
    held |= set(session.execute(select(table.plotNumber).where(table.trialCode == trialCode)).scalars())
  return held
