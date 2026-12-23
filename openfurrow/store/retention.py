# SPDX-License-Identifier: Apache-2.0
"""Retention in the store: what each area holds, closing and holding trials, and pruning."""

from __future__ import annotations

import datetime
import json
from dataclasses import dataclass, field
from zoneinfo import ZoneInfo

from sqlalchemy import Integer, case, delete, func, select, tuple_
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session
from sqlalchemy.sql.expression import FunctionElement

from openfurrow.identity.model import Actor
from openfurrow.retention import (
  AreaStatus,
  Hold,
  HoldRecord,
  PruneLine,
  RetainedTrial,
  RetentionError,
  RetentionPolicy,
  RetentionRule,
  RetentionStatus,
  RuleAt,
  StorageArea,
  isRetentionRecord,
  settingActions,
  settingKey,
)
from openfurrow.schema.document import contentHash
from openfurrow.settings import definitions
from openfurrow.store.archive import archivedCodes
from openfurrow.store.database import (
  AuditEventRow,
  AuthTokenRow,
  NotFoundError,
  PendingSignInRow,
  PlaceRow,
  ProviderSessionRow,
  ReceivedFileRow,
  ReplayClaimRow,
  TrialHoldRow,
  SettingValueRow,
  StoreError,
  TaskRunRow,
  TrialRow,
)
from openfurrow.store.hierarchy import ScopeError, writtenScope
from openfurrow.store.repository import deleteTrial, storedDocument
from openfurrow.store.tasks import aware, serverSetting, stored

deleteChunk = 500


class _TextBytes(FunctionElement):
  """The UTF-8 bytes of a text value, which each engine words its own way."""

  type = Integer()
  name = "textBytes"
  inherit_cache = True


@compiles(_TextBytes)
def _octetLength(element, compiler, **options) -> str:
  return f"octet_length({compiler.process(element.clauses, **options)})"


@compiles(_TextBytes, "sqlite")
def _lengthAsBlob(element, compiler, **options) -> str:
  return f"length(CAST({compiler.process(element.clauses, **options)} AS BLOB))"


def _textBytes(*columns):
  total = _TextBytes(func.coalesce(columns[0], ""))
  for column in columns[1:]:
    total = total + _TextBytes(func.coalesce(column, ""))
  return total


_eventBytes = _textBytes(AuditEventRow.actorKind, AuditEventRow.actorName, AuditEventRow.surface, AuditEventRow.action,
                         AuditEventRow.scope, AuditEventRow.detailJSON)
_tokenBytes = _textBytes(AuthTokenRow.tokenHash, AuthTokenRow.kind, AuthTokenRow.name, ProviderSessionRow.providerName,
                         ProviderSessionRow.subject, ProviderSessionRow.sessionID, ProviderSessionRow.detailJSON)
_pendingBytes = _textBytes(PendingSignInRow.keyHash, PendingSignInRow.providerName, PendingSignInRow.stateJSON)
_claimBytes = _textBytes(ReplayClaimRow.scope, ReplayClaimRow.identifier)
_runBytes = _textBytes(TaskRunRow.taskName, TaskRunRow.requestedBy, TaskRunRow.summary, TaskRunRow.output)
_tokensWithSessions = select(AuthTokenRow.tokenHash, AuthTokenRow.kind, _tokenBytes.label("size")).outerjoin(
  ProviderSessionRow, ProviderSessionRow.tokenHash == AuthTokenRow.tokenHash)


def written(moment: datetime.datetime) -> str:
  """A stored moment as the audit log writes moments."""
  return moment.isoformat(timespec="seconds") + "Z"


def _total(session: Session, query) -> tuple[int, int]:
  count, size = session.execute(query).one()
  return count, int(size)


def _measures(session: Session) -> dict[StorageArea, tuple[int, int]]:
  tokens = _tokensWithSessions.subquery()
  held = [
    _total(session, select(func.count(), func.coalesce(func.sum(tokens.c.size), 0)).select_from(tokens)),
    _total(session, select(func.count(), func.coalesce(func.sum(_pendingBytes), 0)).select_from(PendingSignInRow)),
    _total(session, select(func.count(), func.coalesce(func.sum(_claimBytes), 0)).select_from(ReplayClaimRow)),
  ]
  return {
    StorageArea.trialRecords: _total(
      session, select(func.count(), func.coalesce(func.sum(TrialRow.documentBytes), 0)).select_from(TrialRow)),
    StorageArea.receivedFiles: _total(
      session, select(func.count(), func.coalesce(func.sum(ReceivedFileRow.sizeBytes), 0)).select_from(ReceivedFileRow)),
    StorageArea.auditLog: _total(
      session, select(func.count(), func.coalesce(func.sum(_eventBytes), 0)).select_from(AuditEventRow)),
    StorageArea.sessionsAndTokens: (sum(count for count, _ in held), sum(size for _, size in held)),
    StorageArea.taskRuns: _total(
      session, select(func.count(), func.coalesce(func.sum(_runBytes), 0)).select_from(TaskRunRow)),
  }


class _Rules:
  """Each area's retention rule at any scope and where it was set."""

  def __init__(self, session: Session) -> None:
    self._set = {
      (scope, key): definitions[key].adapter.validate_python(json.loads(valueJSON))
      for scope, key, valueJSON in session.execute(
        select(SettingValueRow.scope, SettingValueRow.key, SettingValueRow.valueJSON)
        .where(SettingValueRow.key.in_([settingKey(area) for area in StorageArea]))).all()
    }
    places = {placeID: (parentID, code) for placeID, parentID, code in session.execute(
      select(PlaceRow.placeID, PlaceRow.parentID, PlaceRow.code)).all()}
    self._parentOf = {placeID: parentID for placeID, (parentID, _) in places.items()}
    self._pathOf: dict[int, str] = {}
    for placeID in places:
      codes, current = [], placeID
      while current is not None:
        codes.append(places[current][1])
        current = places[current][0]
      self._pathOf[placeID] = "/".join(reversed(codes))
    self._placeAt = {path: placeID for placeID, path in self._pathOf.items()}
    self._placeOfTrial = dict(session.execute(select(TrialRow.trialCode, TrialRow.placeID)).all())
    self._resolved: dict[str, dict[StorageArea, tuple[RetentionRule, str]] | None] = {}

  def pathOf(self, placeID: int) -> str:
    return self._pathOf[placeID]

  def _chain(self, scope: str) -> list[tuple[str, str]] | None:
    """The stored scopes that hold for a written scope, nearest first, each with its written form."""
    kind, _, name = scope.partition(":")
    chain = []
    if scope == "server":
      placeID = None
    elif kind == "place" and name:
      if name not in self._placeAt:
        return None
      placeID = self._placeAt[name]
    elif kind == "trial" and name:
      if name not in self._placeOfTrial:
        return None
      chain.append((scope, scope))
      placeID = self._placeOfTrial[name]
    else:
      raise ScopeError(f"'{scope}' is not a scope: 'server', 'place:<path>' or 'trial:<code>'")
    while placeID is not None:
      chain.append((f"place:{placeID}", f"place:{self._pathOf[placeID]}"))
      placeID = self._parentOf[placeID]
    return chain + [("server", "server")]

  def at(self, scope: str) -> dict[StorageArea, tuple[RetentionRule, str]] | None:
    """Each area's rule at a written scope, and where it was set; None for a place or a trial that is gone."""
    if scope not in self._resolved:
      chain = self._chain(scope)
      self._resolved[scope] = None if chain is None else {area: self._ruleOf(settingKey(area), chain) for area in StorageArea}
    return self._resolved[scope]

  def _ruleOf(self, key: str, chain: list[tuple[str, str]]) -> tuple[RetentionRule, str]:
    for kept, asWritten in chain:
      if (kept, key) in self._set:
        return RetentionRule.read(self._set[(kept, key)]), asWritten
    return RetentionRule.read(definitions[key].default), "default"


def status(session: Session) -> RetentionStatus:
  """Every area's count and size, the server's rule for it, and the scopes below the server that set their own."""
  measures = _measures(session)
  below: dict[str, list[RuleAt]] = {}
  for row in session.execute(select(SettingValueRow).where(SettingValueRow.key.startswith("retention."),
                                                           SettingValueRow.scope != "server")).scalars().all():
    below.setdefault(row.key, []).append(RuleAt(scope=writtenScope(session, row.scope), rule=json.loads(row.valueJSON)))
  areas = []
  for area, (rule, source) in _Rules(session).at("server").items():
    count, size = measures[area]
    areas.append(AreaStatus(area=area, count=count, sizeBytes=size, rule=rule.text, source=source,
                            setBelow=sorted(below.get(settingKey(area), []), key=lambda entry: entry.scope)))
  return RetentionStatus(areas=areas, holds=holds(session))


def _trial(session: Session, trialCode: str) -> TrialRow:
  row = session.get(TrialRow, trialCode)
  if row is None:
    raise NotFoundError(f"trial '{trialCode}' not found")
  return row


def closedOn(session: Session, trialCode: str) -> datetime.date | None:
  return _trial(session, trialCode).closedOn


def retained(session: Session, trialCode: str, at: datetime.datetime) -> RetainedTrial | None:
  """The rule that keeps a trial's record at `at`; None where nobody set one, or it lets the record go."""
  closed = closedOn(session, trialCode)
  rule, source = _Rules(session).at(f"trial:{trialCode}")[StorageArea.trialRecords]
  if source == "default" or (closed is not None and rule.letsGo(closed, today(session, at))):
    return None
  return RetainedTrial(rule=rule.text, source=source,
                       until=None if closed is None or rule.period is None else rule.period.after(closed))


def today(session: Session, at: datetime.datetime) -> datetime.date:
  """The day it is at the server, in the time zone its schedules are read in."""
  return at.astimezone(ZoneInfo(serverSetting(session, "tasks.timeZone"))).date()


def setClosedOn(session: Session, trialCode: str, day: datetime.date | None, at: datetime.datetime) -> None:
  """Record the day a trial was closed, or with None that it is open again."""
  if day is not None and day > today(session, at):
    raise RetentionError(f"trial '{trialCode}' cannot be closed on {day.isoformat()}, a day that has not come; "
                         f"it is {today(session, at).isoformat()} at the server")
  _trial(session, trialCode).closedOn = day
  session.flush()


def _hold(row: TrialHoldRow) -> Hold:
  return Hold(holdID=row.holdID, trialCode=row.trialCode, reason=row.reason, heldByKind=row.heldByKind, heldByName=row.heldByName,
              heldAt=aware(row.heldAt))


def holdsOn(session: Session, trialCode: str) -> list[Hold]:
  """The holds a trial is under, the oldest first."""
  _trial(session, trialCode)
  return [_hold(row) for row in session.execute(
    select(TrialHoldRow).where(TrialHoldRow.trialCode == trialCode).order_by(TrialHoldRow.holdID)).scalars().all()]


def holds(session: Session) -> list[Hold]:
  rows = session.execute(select(TrialHoldRow).order_by(TrialHoldRow.trialCode, TrialHoldRow.holdID)).scalars().all()
  return [_hold(row) for row in rows]


def setHold(session: Session, trialCode: str, reason: str, actor: Actor, at: datetime.datetime) -> Hold:
  """Put a trial under a hold of its own reason; it is held while any stands."""
  _trial(session, trialCode)
  if not reason.strip():
    raise RetentionError("a hold needs its reason")
  row = TrialHoldRow(trialCode=trialCode, reason=reason.strip(), heldByKind=actor.kind.value, heldByName=actor.name,
                     heldAt=stored(at))
  session.add(row)
  session.flush()
  return _hold(row)


def restoreHold(session: Session, trialCode: str, hold: HoldRecord) -> None:
  """A hold a bundle carries, under the name and the time it was set with."""
  session.add(TrialHoldRow(trialCode=trialCode, reason=hold.reason, heldByKind=hold.heldByKind, heldByName=hold.heldByName,
                           heldAt=stored(hold.heldAt)))
  session.flush()


def releaseHold(session: Session, trialCode: str, holdID: int | None) -> Hold:
  """Take one of a trial's holds away, or its only one; it is handed back for the record of its release."""
  standing = holdsOn(session, trialCode)
  if holdID is None:
    if len(standing) != 1:
      raise RetentionError(f"trial '{trialCode}' is under {len(standing) or 'no'} hold{'s; say which' if standing else ''}")
    [released] = standing
  else:
    released = next((hold for hold in standing if hold.holdID == holdID), None)
    if released is None:
      raise RetentionError(f"trial '{trialCode}' is under no hold {holdID}")
  session.delete(session.get(TrialHoldRow, released.holdID))
  session.flush()
  return released


@dataclass
class Selection:
  """What a pruning removes: the lines that say it, and the rows that are it."""

  lines: list[PruneLine] = field(default_factory=list)
  trialCodes: list[str] = field(default_factory=list)
  fileIDs: list[int] = field(default_factory=list)
  eventIDs: list[int] = field(default_factory=list)
  tokenHashes: list[str] = field(default_factory=list)
  pendingKeys: list[str] = field(default_factory=list)
  claims: list[tuple[str, str]] = field(default_factory=list)
  runIDs: list[int] = field(default_factory=list)


def _line(area: StorageArea, scope: str, count: int, size: int, ruled: tuple[RetentionRule, str], detail: dict) -> PruneLine:
  return PruneLine(area=area, scope=scope, count=count, sizeBytes=int(size), rule=ruled[0].text, source=ruled[1],
                   detail=detail)


def _selectTrialsAndFiles(session: Session, chosen: Selection, rules: _Rules, now: datetime.datetime,
                          day: datetime.date, held: set[str]) -> None:
  files: dict[str, list] = {}
  for row in session.execute(
    select(ReceivedFileRow.fileID, ReceivedFileRow.trialCode, ReceivedFileRow.kind, ReceivedFileRow.fileName,
           ReceivedFileRow.sha256, ReceivedFileRow.sizeBytes, ReceivedFileRow.importedAt)
    .order_by(ReceivedFileRow.fileID)
  ).all():
    files.setdefault(row.trialCode, []).append(row)
  fileLines = []
  for trial in session.execute(select(TrialRow.trialCode, TrialRow.title, TrialRow.season, TrialRow.closedOn, TrialRow.placeID,
                                      TrialRow.documentBytes).order_by(TrialRow.trialCode)).all():
    if trial.trialCode in held:
      continue
    scope = f"trial:{trial.trialCode}"
    ruled = rules.at(scope)
    ofRecord, ofFiles = ruled[StorageArea.trialRecords], ruled[StorageArea.receivedFiles]
    recordGoes = trial.closedOn is not None and ofRecord[0].letsGo(trial.closedOn, day)
    received = files.get(trial.trialCode, [])
    if recordGoes:
      chosen.trialCodes.append(trial.trialCode)
      chosen.lines.append(_line(StorageArea.trialRecords, scope, 1, trial.documentBytes, ofRecord, {
        "title": trial.title, "contentHash": contentHash(storedDocument(session, trial.trialCode)),
        "closedOn": trial.closedOn.isoformat(), "season": trial.season,
        "place": None if trial.placeID is None else rules.pathOf(trial.placeID),
      }))
      leaving, under, detail = received, ofRecord, {"withTheTrialRecord": True}
    elif ofFiles[0].policy is RetentionPolicy.keepUntilClosed:
      leaving = received if trial.closedOn is not None and ofFiles[0].letsGo(trial.closedOn, day) else []
      under, detail = ofFiles, {}
    else:
      leaving, under, detail = [row for row in received if ofFiles[0].letsGo(row.importedAt, now)], ofFiles, {}
    if leaving:
      chosen.fileIDs += [row.fileID for row in leaving]
      size = sum(row.sizeBytes for row in leaving)
      fileLines.append(_line(StorageArea.receivedFiles, scope, len(leaving), size, under, detail | {
        "files": [{"fileID": row.fileID, "kind": row.kind, "fileName": row.fileName, "sha256": row.sha256,
                   "sizeBytes": row.sizeBytes, "importedAt": written(row.importedAt)} for row in leaving],
      }))
  chosen.lines += fileLines


def _selectEvents(session: Session, chosen: Selection, rules: _Rules, now: datetime.datetime, day: datetime.date,
                  held: set[str]) -> None:
  closed = dict(session.execute(select(TrialRow.trialCode, TrialRow.closedOn)).all())
  events = select(
    AuditEventRow.eventID, AuditEventRow.at, AuditEventRow.action, AuditEventRow.scope, _eventBytes.label("size"),
    case((AuditEventRow.action.in_(settingActions), AuditEventRow.detailJSON)).label("settingDetail"),
  ).order_by(AuditEventRow.eventID)
  ruledAt: dict[str, tuple[RetentionRule, str]] = {}
  leaving: dict[str, list] = {}
  byAge: dict[datetime.datetime, set[str]] = {}
  for scope in session.execute(select(AuditEventRow.scope).distinct()).scalars().all():
    trialCode = scope.partition(":")[2] if scope.startswith("trial:") else None
    if trialCode in held:
      continue
    ruled = (rules.at(scope) or rules.at("server"))[StorageArea.auditLog]
    rule = ruled[0]
    if rule.policy is RetentionPolicy.keep:
      continue
    ruledAt[scope] = ruled
    if rule.policy is RetentionPolicy.keepUntilClosed and trialCode in closed:
      if closed[trialCode] is not None and rule.letsGo(closed[trialCode], day):
        leaving[scope] = [
          row for row in session.execute(events.where(AuditEventRow.scope == scope)).all()
          if rule.letsGo(row.at, now) or not isRetentionRecord(
            row.action, json.loads(row.settingDetail) if row.settingDetail is not None else {})]
    else:
      byAge.setdefault(rule.period.before(now), set()).add(scope)
  for cutoff, scopes in byAge.items():
    for row in session.execute(events.where(AuditEventRow.at <= cutoff)).all():
      if row.scope in scopes:
        leaving.setdefault(row.scope, []).append(row)
  for scope in sorted(leaving):
    rows = leaving[scope]
    if rows:
      chosen.eventIDs += [row.eventID for row in rows]
      chosen.lines.append(_line(StorageArea.auditLog, scope, len(rows), sum(row.size for row in rows), ruledAt[scope], {
        "oldest": written(min(row.at for row in rows)), "newest": written(max(row.at for row in rows)),
        "firstEventID": rows[0].eventID, "lastEventID": rows[-1].eventID,
      }))


def _selectSessionsAndTokens(session: Session, chosen: Selection, rules: _Rules, now: datetime.datetime) -> None:
  ruled = rules.at("server")[StorageArea.sessionsAndTokens]
  if ruled[0].policy is RetentionPolicy.keep:
    return
  cutoff = ruled[0].period.before(now)
  tokens = session.execute(_tokensWithSessions.where(AuthTokenRow.expiresAt <= cutoff)).all()
  pending = session.execute(select(PendingSignInRow.keyHash, _pendingBytes.label("size"))
                            .where(PendingSignInRow.expiresAt <= cutoff)).all()
  claims = session.execute(select(ReplayClaimRow.scope, ReplayClaimRow.identifier, _claimBytes.label("size"))
                           .where(ReplayClaimRow.expiresAt <= cutoff)).all()
  count = len(tokens) + len(pending) + len(claims)
  if not count:
    return
  chosen.tokenHashes += [row.tokenHash for row in tokens]
  chosen.pendingKeys += [row.keyHash for row in pending]
  chosen.claims += [(row.scope, row.identifier) for row in claims]
  chosen.lines.append(_line(
    StorageArea.sessionsAndTokens, "server", count, sum(row.size for row in (*tokens, *pending, *claims)), ruled, {
      "expiredSessions": sum(row.kind == "session" for row in tokens),
      "expiredTokens": sum(row.kind == "api" for row in tokens),
      "pendingSignIns": len(pending), "messageClaims": len(claims),
    }))


def _selectRuns(session: Session, chosen: Selection, rules: _Rules, now: datetime.datetime) -> None:
  ruled = rules.at("server")[StorageArea.taskRuns]
  if ruled[0].policy is RetentionPolicy.keep:
    return
  rows = session.execute(select(TaskRunRow.runID, TaskRunRow.taskName, TaskRunRow.finishedAt, _runBytes.label("size"))
                         .where(TaskRunRow.finishedAt <= ruled[0].period.before(now)).order_by(TaskRunRow.runID)).all()
  if not rows:
    return
  byTask: dict[str, int] = {}
  for row in rows:
    byTask[row.taskName] = byTask.get(row.taskName, 0) + 1
  chosen.runIDs += [row.runID for row in rows]
  chosen.lines.append(_line(StorageArea.taskRuns, "server", len(rows), sum(row.size for row in rows), ruled, {
    "oldest": written(min(row.finishedAt for row in rows)), "newest": written(max(row.finishedAt for row in rows)),
    "byTask": byTask,
  }))


def selection(session: Session, at: datetime.datetime) -> Selection:
  """What the retention rules let go at `at`; nothing of a trial under a hold or in the archive."""
  chosen = Selection()
  rules = _Rules(session)
  now, day = stored(at), today(session, at)
  held = set(session.execute(select(TrialHoldRow.trialCode)).scalars().all()) | archivedCodes(session)
  _selectTrialsAndFiles(session, chosen, rules, now, day, held)
  _selectEvents(session, chosen, rules, now, day, held)
  _selectSessionsAndTokens(session, chosen, rules, now)
  _selectRuns(session, chosen, rules, now)
  return chosen


def _remove(session: Session, table, column, keys: list) -> None:
  removed = 0
  for start in range(0, len(keys), deleteChunk):
    removed += session.execute(delete(table).where(column.in_(keys[start:start + deleteChunk]))).rowcount
  if removed != len(keys):
    # What was selected is what the caller records as gone; rows that left in between would make that record false.
    raise StoreError(f"{len(keys) - removed} of the {len(keys)} rows of '{table.__tablename__}' selected for pruning "
                     f"were gone before they were removed; something else removed them meanwhile, so nothing is pruned")


def prune(session: Session, at: datetime.datetime) -> list[PruneLine]:
  """Remove what `selection` selects at `at`, and say what went."""
  chosen = selection(session, at)
  _remove(session, ReceivedFileRow, ReceivedFileRow.fileID, chosen.fileIDs)
  for trialCode in chosen.trialCodes:
    deleteTrial(session, trialCode)
  _remove(session, AuditEventRow, AuditEventRow.eventID, chosen.eventIDs)
  _remove(session, AuthTokenRow, AuthTokenRow.tokenHash, chosen.tokenHashes)
  _remove(session, PendingSignInRow, PendingSignInRow.keyHash, chosen.pendingKeys)
  _remove(session, ReplayClaimRow, tuple_(ReplayClaimRow.scope, ReplayClaimRow.identifier), chosen.claims)
  _remove(session, TaskRunRow, TaskRunRow.runID, chosen.runIDs)
  session.flush()
  return chosen.lines
