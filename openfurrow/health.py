# SPDX-License-Identifier: Apache-2.0
"""Whether an installation is well: its store, scheduler, tasks, backups, disk and certificate."""

from __future__ import annotations

import datetime
import shutil
from enum import Enum
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict

from openfurrow.tasks.model import RunState, SchedulerHeartbeat, Task

schedulerLateSeconds = 60
littleFreeBytes = 2 * 10 ** 9
tooLittleFreeBytes = 200 * 10 ** 6
certificateWarningDays = 21
unfinishedStates = (RunState.requested, RunState.running)


class Level(str, Enum):
  ok = "ok"
  warning = "warning"
  failed = "failed"


class Check(BaseModel):
  """One thing looked at: what state it is in, and the facts its words need."""

  model_config = ConfigDict(extra="forbid")

  name: str
  state: str
  level: Level
  facts: dict[str, Any] = {}


def worst(checks: list[Check]) -> Level:
  levels = {check.level for check in checks}
  return next(level for level in (Level.failed, Level.warning, Level.ok) if level in levels or level is Level.ok)


def checkScheduler(schedulers: list[SchedulerHeartbeat], tasks: list[Task], now: datetime.datetime) -> Check:
  if not schedulers:
    waiting = any(task.enabled for task in tasks)
    return Check(name="scheduler", state="never", level=Level.warning if waiting else Level.ok)
  last = schedulers[0]
  age = max(0, int((now - last.lastSeenAt).total_seconds()))
  if age > schedulerLateSeconds:
    return Check(name="scheduler", state="late", level=Level.warning, facts={"seconds": age, "host": last.host})
  return Check(name="scheduler", state="ok", level=Level.ok, facts={"seconds": age, "host": last.host})


def _outcome(task: Task) -> RunState | None:
  return None if task.lastRun is None or task.lastRun.state in unfinishedStates else task.lastRun.state


def checkTasks(tasks: list[Task]) -> Check:
  failing = [task.name for task in tasks if task.enabled and _outcome(task) in (RunState.failed, RunState.stopped)]
  if failing:
    return Check(name="tasks", state="failing", level=Level.warning, facts={"names": ", ".join(failing)})
  return Check(name="tasks", state="ok", level=Level.ok, facts={"count": len(tasks)})


def checkBackup(tasks: list[Task], lastMade: datetime.datetime | None) -> Check:
  """`lastMade` is when the latest backup that succeeded was finished."""
  backing = [task for task in tasks if task.kind == "backup" and task.enabled]
  if not backing:
    return Check(name="backup", state="noTask", level=Level.warning)
  if lastMade is None:
    return Check(name="backup", state="never", level=Level.warning)
  if all(_outcome(task) in (RunState.failed, RunState.stopped) for task in backing):
    return Check(name="backup", state="failing", level=Level.warning, facts={"at": lastMade})
  return Check(name="backup", state="ok", level=Level.ok, facts={"at": lastMade})


def checkDisk(folder: Path | None) -> Check:
  """The room left where the store is; a store on a database server has none of its own."""
  if folder is None:
    return Check(name="disk", state="elsewhere", level=Level.ok)
  return diskLevel(shutil.disk_usage(folder).free)


def diskLevel(free: int) -> Check:
  level = Level.failed if free < tooLittleFreeBytes else Level.warning if free < littleFreeBytes else Level.ok
  return Check(name="disk", state="ok" if level is Level.ok else "low", level=level, facts={"free": free})


def checkCertificate(certificateFile: str | None, now: datetime.datetime) -> Check:
  from cryptography import x509

  if certificateFile is None:
    return Check(name="certificate", state="none", level=Level.ok)
  try:
    ends = x509.load_pem_x509_certificate(Path(certificateFile).read_bytes()).not_valid_after_utc
  except (OSError, ValueError):
    return Check(name="certificate", state="unreadable", level=Level.failed)
  days = (ends - now).days
  if ends <= now:
    return Check(name="certificate", state="expired", level=Level.failed, facts={"on": ends.date()})
  return Check(name="certificate", state="ends", level=Level.warning if days < certificateWarningDays else Level.ok,
               facts={"on": ends.date(), "days": days})


def checkText(check: Check, translator) -> str:
  """What a check found, in the reader's words."""
  def said(name: str, value: Any) -> str:
    if name == "free":
      return translator.text("web.size.gigabytes", count=translator.number(value / 10 ** 9, decimals=1))
    if isinstance(value, datetime.datetime):
      return f"{translator.date(value.date())} {translator.time(value.time().replace(microsecond=0))} UTC"
    if isinstance(value, datetime.date):
      return translator.date(value)
    return translator.integer(value) if isinstance(value, int) else str(value)

  return translator.text(f"health.{check.name}.{check.state}", **{name: said(name, value) for name, value in check.facts.items()})
