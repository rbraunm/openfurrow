# SPDX-License-Identifier: Apache-2.0
"""The audit log: every change, who made it, from where, and what it changed."""

from __future__ import annotations

import datetime
import json
from contextvars import ContextVar
from dataclasses import dataclass
from typing import NamedTuple

from pydantic import BaseModel, ConfigDict
from sqlalchemy import and_, or_, select, update
from sqlalchemy.orm import Session

from openfurrow.identity.model import Actor
from openfurrow.store.database import AuditEventRow, AuditForwardRow
from openfurrow.store.tasks import stored


class AuditEvent(BaseModel):
  model_config = ConfigDict(extra="forbid")

  eventID: int
  at: str
  actorKind: str
  actorName: str | None
  surface: str
  action: str
  scope: str
  detail: dict
  address: str | None = None


class Origin(NamedTuple):
  """Where the request at hand comes from, and for how many days that is kept."""

  address: str
  days: int


origin: ContextVar[Origin | None] = ContextVar("origin", default=None)
_lastCleared: dict[int, datetime.date] = {}


def clearAddresses(session: Session, before: datetime.datetime | None) -> None:
  """Take the addresses out of the events before a moment, or out of every one."""
  held = [AuditEventRow.address.is_not(None)] + ([] if before is None else [AuditEventRow.at < stored(before)])
  session.execute(update(AuditEventRow).where(*held).values(address=None))


def _clearOldAddresses(session: Session, days: int, at: datetime.datetime) -> None:
  """`clearAddresses`, once a day."""
  engine = id(session.get_bind())
  if _lastCleared.get(engine) == at.date():
    return
  clearAddresses(session, at - datetime.timedelta(days=days))
  _lastCleared[engine] = at.date()


def record(session: Session, actor: Actor, action: str, scope: str, detail: dict, at: datetime.datetime) -> None:
  """Write an event."""
  from_ = origin.get()
  if actor.run is not None:
    detail = detail | {"workloadRun": actor.run}
  session.add(AuditEventRow(
    at=stored(at), actorKind=actor.kind.value, actorName=actor.name, surface=actor.surface, action=action,
    scope=scope, detailJSON=json.dumps(detail, sort_keys=True, default=str), address=None if from_ is None else from_.address,
  ))
  if from_ is not None:
    _clearOldAddresses(session, from_.days, at)
  session.flush()


@dataclass(frozen=True)
class EventFilter:
  """Which events to read; `actor` is an account, a task, a workload rule, or 'operator' and 'everyone'."""

  actor: str | None = None
  action: str | None = None
  since: datetime.datetime | None = None
  until: datetime.datetime | None = None
  before: int | None = None


def events(session: Session, place: str | None = None, trialCodes: list[str] | None = None, limit: int | None = 200,
           chosen: EventFilter = EventFilter()) -> list[AuditEvent]:
  """The latest events, newest first."""
  query = select(AuditEventRow).order_by(AuditEventRow.eventID.desc()).limit(limit)
  if place is not None or trialCodes is not None:
    scopes = [AuditEventRow.scope.in_([f"trial:{code}" for code in trialCodes or []])]
    if place is not None:
      scopes += [AuditEventRow.scope == f"place:{place}", AuditEventRow.scope.startswith(f"place:{place}/", autoescape=True)]
    query = query.where(or_(*scopes))
  if chosen.actor is not None:
    query = query.where(or_(AuditEventRow.actorName == chosen.actor,
                            and_(AuditEventRow.actorName.is_(None), AuditEventRow.actorKind == chosen.actor)))
  if chosen.action is not None:
    query = query.where(AuditEventRow.action.startswith(chosen.action, autoescape=True))
  if chosen.since is not None:
    query = query.where(AuditEventRow.at >= stored(chosen.since))
  if chosen.until is not None:
    query = query.where(AuditEventRow.at < stored(chosen.until))
  if chosen.before is not None:
    query = query.where(AuditEventRow.eventID < chosen.before)
  return [_event(row) for row in session.execute(query).scalars().all()]


def _event(row: AuditEventRow) -> AuditEvent:
  return AuditEvent(eventID=row.eventID, at=row.at.isoformat(timespec="seconds") + "Z", actorKind=row.actorKind, actorName=row.actorName, surface=row.surface,
                    action=row.action, scope=row.scope, detail=json.loads(row.detailJSON), address=row.address)


def eventsToForward(session: Session, taskName: str, limit: int) -> list[AuditEvent]:
  """The events a task has not sent on yet, oldest first."""
  held = session.get(AuditForwardRow, taskName)
  query = select(AuditEventRow).where(AuditEventRow.eventID > (0 if held is None else held.lastEventID)).order_by(AuditEventRow.eventID).limit(limit)
  return [_event(row) for row in session.execute(query).scalars().all()]


def eventsForwarded(session: Session, taskName: str, lastEventID: int) -> None:
  held = session.get(AuditForwardRow, taskName)
  if held is None:
    session.add(AuditForwardRow(taskName=taskName, lastEventID=lastEventID))
  else:
    held.lastEventID = lastEventID
