# SPDX-License-Identifier: Apache-2.0
"""Adding a level to a hierarchy that holds trials, and taking one out; who may do what where, and which settings hold, stays as it was."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from openfurrow.schema.hierarchy import HierarchyLevel, checkPlaceCode
from openfurrow.store.database import HierarchyLevelRow, PlaceRow, RoleAssignmentRow, SettingValueRow, StoreError, TrialRow
from openfurrow.store.hierarchy import loadLevels, pathOf


class LevelAddition(BaseModel):
  """A new level above `above`, or below every other when that is None, and the place at it that takes in what is there now."""

  model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

  level: HierarchyLevel
  above: str | None = None
  placeCode: str
  placeName: str = Field(min_length=1)


class MovedPath(BaseModel):
  """A place or a trial before and after; None where there was or will be none."""

  model_config = ConfigDict(extra="forbid")

  before: str | None
  after: str | None


class Reshaping(BaseModel):
  """What a change of the levels does."""

  model_config = ConfigDict(extra="forbid")

  levels: list[str]
  places: list[MovedPath]
  trials: int
  carriedDown: list[str] = Field(description="Roles and settings of the places that go, given to what was in them.")


def _paths(session: Session) -> dict[int, str]:
  return {placeID: pathOf(session, placeID) for placeID in session.execute(select(PlaceRow.placeID)).scalars()}


def _told(session: Session, before: dict[int, str], homes: dict[str, int | None], carried: list[str]) -> Reshaping:
  after = _paths(session)
  moved = [MovedPath(before=before.get(placeID), after=after.get(placeID)) for placeID in sorted({*before, *after}) if before.get(placeID) != after.get(placeID)]
  now = dict(session.execute(select(TrialRow.trialCode, TrialRow.placeID)).all())
  return Reshaping(levels=[level.levelCode for level in loadLevels(session)], places=sorted(moved, key=lambda one: (one.before or one.after or "").split("/")),
                   trials=sum(homes[code] != placeID for code, placeID in now.items()), carriedDown=sorted(carried))


def _homes(session: Session) -> dict[str, int | None]:
  return dict(session.execute(select(TrialRow.trialCode, TrialRow.placeID)).all())


def _setLevels(session: Session, levels: list[HierarchyLevel]) -> None:
  """Places name their level, so the rows that stay are renumbered, by way of numbers no level has."""
  held = {row.levelCode: row for row in session.execute(select(HierarchyLevelRow)).scalars()}
  for index, row in enumerate(held.values()):
    row.ordinal = -1 - index
  session.flush()
  for code, row in held.items():
    if code not in {level.levelCode for level in levels}:
      session.delete(row)
  session.flush()
  for ordinal, level in enumerate(levels):
    if level.levelCode in held:
      held[level.levelCode].ordinal = ordinal
    else:
      session.add(HierarchyLevelRow(levelCode=level.levelCode, ordinal=ordinal, name=level.name))
  session.flush()


def addLevel(session: Session, asked: LevelAddition) -> Reshaping:
  """Put a level in, with one place at it in each place above that holds something now."""
  levels = loadLevels(session)
  codes = [level.levelCode for level in levels]
  if asked.level.levelCode in codes or asked.level.levelCode == "trial":
    raise StoreError(f"the hierarchy has a level '{asked.level.levelCode}' already")
  if asked.above is not None and asked.above not in codes:
    raise StoreError(f"the hierarchy has no level '{asked.above}'; it has {codes}")
  checkPlaceCode(asked.placeCode)
  before, homes = _paths(session), _homes(session)
  at = len(codes) if asked.above is None else codes.index(asked.above)
  _setLevels(session, [*levels[:at], asked.level, *levels[at:]])

  def made(parentID: int | None) -> int:
    place = PlaceRow(levelCode=asked.level.levelCode, parentID=parentID, code=asked.placeCode, name=asked.placeName)
    session.add(place)
    session.flush()
    return place.placeID

  if asked.above is None:
    held = session.execute(select(TrialRow)).scalars().all()
    of = lambda trial: trial.placeID
  else:
    held = session.execute(select(PlaceRow).where(PlaceRow.levelCode == asked.above)).scalars().all()
    of = lambda place: place.parentID
  within = {parentID: made(parentID) for parentID in sorted({of(one) for one in held}, key=lambda one: one or 0)}
  for one in held:
    if asked.above is None:
      one.placeID = within[one.placeID]
    else:
      one.parentID = within[one.parentID]
  session.flush()
  return _told(session, before, homes, [])


def removeLevel(session: Session, levelCode: str) -> Reshaping:
  """Take a level out: what is in its places goes to the places above them, and keeps the roles and settings it had through them."""
  levels = loadLevels(session)
  codes = [level.levelCode for level in levels]
  if levelCode not in codes:
    raise StoreError(f"the hierarchy has no level '{levelCode}'; it has {codes}")
  before, homes, carried = _paths(session), _homes(session), []
  isLast = codes[-1] == levelCode
  going = session.execute(select(PlaceRow).where(PlaceRow.levelCode == levelCode)).scalars().all()
  children = {place.placeID: session.execute(select(PlaceRow).where(PlaceRow.parentID == place.placeID)).scalars().all() for place in going}

  taken: dict[int | None, dict[str, int]] = {}
  for place in going:
    for child in children[place.placeID]:
      counted = taken.setdefault(place.parentID, {})
      counted[child.code] = counted.get(child.code, 0) + 1
  for place in going:
    trials = session.execute(select(TrialRow).where(TrialRow.placeID == place.placeID)).scalars().all() if isLast else []
    inside = [f"place:{child.placeID}" for child in children[place.placeID]] + [f"trial:{trial.trialCode}" for trial in trials]
    _carryDown(session, f"place:{place.placeID}", inside, before[place.placeID], carried)
    for child in children[place.placeID]:
      child.parentID = place.parentID
      # Two places of one code that come together keep apart by the code of the place each was in.
      if taken[place.parentID][child.code] > 1:
        child.code = f"{place.code}-{child.code}"
    for trial in trials:
      trial.placeID = place.parentID
  session.flush()
  for place in going:
    session.delete(place)
  session.flush()
  _setLevels(session, [level for level in levels if level.levelCode != levelCode])
  siblings: set[tuple[int | None, str]] = set()
  for row in session.execute(select(PlaceRow)).scalars():
    if (row.parentID, row.code) in siblings:
      raise StoreError(f"taking the level '{levelCode}' out would leave two places at '{pathOf(session, row.placeID)}'")
    siblings.add((row.parentID, row.code))
  return _told(session, before, homes, carried)


def _carryDown(session: Session, stored: str, inside: list[str], path: str, carried: list[str]) -> None:
  for row in session.execute(select(SettingValueRow).where(SettingValueRow.scope == stored)).scalars().all():
    for scope in inside:
      if session.get(SettingValueRow, (scope, row.key)) is None:
        session.add(SettingValueRow(scope=scope, key=row.key, valueJSON=row.valueJSON))
    carried.append(f"{row.key} of {path}")
    session.delete(row)
  for row in session.execute(select(RoleAssignmentRow).where(RoleAssignmentRow.scope == stored)).scalars().all():
    for scope in inside:
      same = select(RoleAssignmentRow).where(RoleAssignmentRow.scope == scope, RoleAssignmentRow.roleCode == row.roleCode, RoleAssignmentRow.accountID.is_not_distinct_from(row.accountID),
                                             RoleAssignmentRow.groupID.is_not_distinct_from(row.groupID), RoleAssignmentRow.ruleName.is_not_distinct_from(row.ruleName))
      if session.execute(same).first() is None:
        session.add(RoleAssignmentRow(roleCode=row.roleCode, scope=scope, accountID=row.accountID, groupID=row.groupID, ruleName=row.ruleName))
    carried.append(f"{row.roleCode} at {path}")
    session.delete(row)
  session.flush()
