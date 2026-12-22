# SPDX-License-Identifier: Apache-2.0
"""Scheduled tasks and their runs in the store."""

from __future__ import annotations

import datetime
import json

from pydantic import BaseModel, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from openfurrow.retention import retentionTaskName
from openfurrow.store.database import NotFoundError, RunFileRow, ScheduledTaskRow, SchedulerRow, TaskRunRow
from openfurrow.store.settingValues import effectiveSettings
from openfurrow.tasks.kinds import kindNamed
from openfurrow.tasks.retentionPrune import retentionPrune
from openfurrow.tasks.model import (RunFile, RunState, SchedulerHeartbeat, Task, TaskError, TaskRun, activeStates,
                                    checkedTaskName, checkedTimeLimit)
from openfurrow.tasks.schedule import Schedule, ScheduleError


def stored(moment: datetime.datetime) -> datetime.datetime:
  if moment.tzinfo is None:
    raise ValueError("a moment carries its time zone")
  return moment.astimezone(datetime.UTC).replace(tzinfo=None)


def aware(moment: datetime.datetime | None) -> datetime.datetime | None:
  return None if moment is None else moment.replace(tzinfo=datetime.UTC)


def serverSetting(session: Session, key: str):
  return {setting.key: setting.value for setting in effectiveSettings(session, "server")}[key]


def readSchedule(expression: str, zone: str) -> Schedule:
  try:
    return Schedule.read(expression, zone)
  except ScheduleError as error:
    raise TaskError(str(error)) from None


def nextRun(row: ScheduledTaskRow, zone: str, at: datetime.datetime) -> datetime.datetime | None:
  if not row.enabled:
    return None
  return stored(readSchedule(row.schedule, zone).nextAfter(at))


def checkedParameters(kind: str, parameters: dict) -> BaseModel:
  try:
    return kindNamed(kind).parameters.model_validate(parameters)
  except ValidationError as error:
    raise TaskError(f"a {kind} task does not take {parameters}: {error.errors()[0]['msg']}") from None


def taskRow(session: Session, name: str) -> ScheduledTaskRow:
  row = session.get(ScheduledTaskRow, name)
  if row is None:
    raise NotFoundError(f"task '{name}' not found")
  return row


def createTask(session: Session, name: str, kind: str, parameters: dict, at: datetime.datetime,
               ownerProvider: str | None = None, ownerFeature: str | None = None) -> None:
  checkedTaskName(name)
  definition = kindNamed(kind)
  checked = checkedParameters(kind, parameters)
  if session.get(ScheduledTaskRow, name) is not None:
    raise TaskError(f"task '{name}' already exists")
  row = ScheduledTaskRow(name=name, kind=kind, parametersJSON=checked.model_dump_json(),
                         schedule=definition.defaultSchedule, enabled=True,
                         timeLimitSeconds=definition.defaultTimeLimitSeconds, createdAt=stored(at),
                         ownerProvider=ownerProvider, ownerFeature=ownerFeature)
  row.nextRunAt = nextRun(row, serverSetting(session, "tasks.timeZone"), at)
  session.add(row)
  session.flush()


def deleteTask(session: Session, name: str) -> None:
  """Delete a task and its runs."""
  row = taskRow(session, name)
  if row.ownerProvider is not None:
    raise TaskError(f"task '{name}' is kept for the identity provider '{row.ownerProvider}' and is not deleted "
                    "while that provider uses it")
  if row.ownerFeature is not None:
    raise TaskError(f"task '{name}' is kept for the store's own {row.ownerFeature} and is not deleted; disable it "
                    "to stop its runs")
  if hasActiveRun(session, name):
    raise TaskError(f"task '{name}' has a run requested or running; delete it once that run has ended")
  session.delete(row)
  session.flush()


def tasksKeptFor(session: Session, providerName: str) -> list[str]:
  """The tasks kept for an identity provider, by name."""
  return list(session.execute(select(ScheduledTaskRow.name).where(ScheduledTaskRow.ownerProvider == providerName)
                              .order_by(ScheduledTaskRow.name)).scalars().all())


def deleteTasksKeptFor(session: Session, providerName: str) -> None:
  """Delete the tasks kept for an identity provider that no longer needs them, with their runs."""
  for row in session.execute(select(ScheduledTaskRow).where(ScheduledTaskRow.ownerProvider == providerName)).scalars().all():
    session.delete(row)
  session.flush()


def createFeatureTasks(session: Session, at: datetime.datetime) -> None:
  """The tasks a store's own features need, made with the store: retention's daily pruning."""
  createTask(session, retentionTaskName, retentionPrune.name, {}, at, ownerFeature="retention")


def keepFile(session: Session, taskName: str, runID: int, fileName: str, mediaType: str, content: bytes, digest: str, onlyIfNew: bool) -> bool:
  """Keep a file with its run; with `onlyIfNew` not when the task's last file of the name says the same. Whether it was kept."""
  if onlyIfNew:
    last = session.execute(select(RunFileRow.digest).join(TaskRunRow, TaskRunRow.runID == RunFileRow.runID).where(
      TaskRunRow.taskName == taskName, RunFileRow.fileName == fileName).order_by(RunFileRow.fileID.desc()).limit(1)).scalar_one_or_none()
    if last == digest:
      return False
  session.add(RunFileRow(runID=runID, fileName=fileName, mediaType=mediaType, sizeBytes=len(content), digest=digest, content=content))
  session.flush()
  return True


def runFile(session: Session, fileID: int) -> tuple[RunFile, bytes]:
  row = session.get(RunFileRow, fileID)
  if row is None:
    raise TaskError(f"no run wrote a file {fileID}")
  return RunFile(fileID=row.fileID, runID=row.runID, fileName=row.fileName, mediaType=row.mediaType, sizeBytes=row.sizeBytes), row.content


def _withFiles(session: Session, runs: list[TaskRun]) -> list[TaskRun]:
  rows = session.execute(select(RunFileRow.fileID, RunFileRow.runID, RunFileRow.fileName, RunFileRow.mediaType, RunFileRow.sizeBytes).where(
    RunFileRow.runID.in_([run.runID for run in runs])).order_by(RunFileRow.fileID)).all()
  return [run.model_copy(update={"files": [RunFile(**row._mapping) for row in rows if row.runID == run.runID]}) for run in runs]


def _run(row: TaskRunRow) -> TaskRun:
  return TaskRun(runID=row.runID, taskName=row.taskName, requestedBy=row.requestedBy,
                 requestedAt=aware(row.requestedAt), startedAt=aware(row.startedAt), finishedAt=aware(row.finishedAt),
                 state=RunState(row.state), summary=row.summary, output=row.output)


def _latestRun(session: Session, name: str) -> TaskRunRow | None:
  return session.execute(select(TaskRunRow).where(TaskRunRow.taskName == name)
                         .order_by(TaskRunRow.runID.desc()).limit(1)).scalar_one_or_none()


def _task(session: Session, row: ScheduledTaskRow, zone: str) -> Task:
  latest = _latestRun(session, row.name)
  return Task(name=row.name, kind=row.kind, parameters=json.loads(row.parametersJSON), schedule=row.schedule,
              timeZone=zone, enabled=row.enabled, timeLimitSeconds=row.timeLimitSeconds,
              nextRunAt=aware(row.nextRunAt), ownerProvider=row.ownerProvider, ownerFeature=row.ownerFeature,
              lastRun=None if latest is None else _run(latest))


def listTasks(session: Session) -> list[Task]:
  zone = serverSetting(session, "tasks.timeZone")
  rows = session.execute(select(ScheduledTaskRow).order_by(ScheduledTaskRow.name)).scalars().all()
  return [_task(session, row, zone) for row in rows]


def task(session: Session, name: str) -> Task:
  return _task(session, taskRow(session, name), serverSetting(session, "tasks.timeZone"))


def setSchedule(session: Session, name: str, expression: str, at: datetime.datetime) -> None:
  row = taskRow(session, name)
  zone = serverSetting(session, "tasks.timeZone")
  row.schedule = readSchedule(expression, zone).expression
  row.nextRunAt = nextRun(row, zone, at)
  session.flush()


def setTimeLimit(session: Session, name: str, seconds: int) -> None:
  taskRow(session, name).timeLimitSeconds = checkedTimeLimit(seconds)
  session.flush()


def setEnabled(session: Session, name: str, enabled: bool, at: datetime.datetime) -> None:
  row = taskRow(session, name)
  row.enabled = enabled
  row.nextRunAt = nextRun(row, serverSetting(session, "tasks.timeZone"), at)
  session.flush()


def rescheduleAll(session: Session, at: datetime.datetime) -> None:
  """Every task's next run worked out again, after the server's time zone changed."""
  zone = serverSetting(session, "tasks.timeZone")
  for row in session.execute(select(ScheduledTaskRow)).scalars().all():
    row.nextRunAt = nextRun(row, zone, at)
  session.flush()


def hasActiveRun(session: Session, name: str) -> bool:
  return session.execute(select(TaskRunRow.runID).where(TaskRunRow.taskName == name,
                                                        TaskRunRow.state.in_(activeStates)).limit(1)).first() is not None


def requestRun(session: Session, name: str, requestedBy: str, at: datetime.datetime) -> int:
  taskRow(session, name)
  if hasActiveRun(session, name):
    raise TaskError(f"task '{name}' has a run requested or running already")
  row = TaskRunRow(taskName=name, requestedBy=requestedBy, requestedAt=stored(at), state=RunState.requested.value,
                   output="")
  session.add(row)
  session.flush()
  return row.runID


def runs(session: Session, name: str, limit: int) -> list[TaskRun]:
  taskRow(session, name)
  rows = session.execute(select(TaskRunRow).where(TaskRunRow.taskName == name)
                         .order_by(TaskRunRow.runID.desc()).limit(limit)).scalars().all()
  return _withFiles(session, [_run(row) for row in rows])


def schedulers(session: Session) -> list[SchedulerHeartbeat]:
  """Every scheduler that checks in, the one seen last first."""
  rows = session.execute(select(SchedulerRow).order_by(SchedulerRow.lastSeenAt.desc(), SchedulerRow.host,
                                                       SchedulerRow.processID)).scalars().all()
  return [SchedulerHeartbeat(host=row.host, processID=row.processID, lastSeenAt=aware(row.lastSeenAt),
                             lastSucceededAt=aware(row.lastSucceededAt), lastFailedAt=aware(row.lastFailedAt),
                             lastFailure=row.lastFailure) for row in rows]
