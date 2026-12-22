# SPDX-License-Identifier: Apache-2.0
"""How the installation is: the facade's checks."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from openfurrow.health import Check, Level, checkBackup, checkCertificate, checkDisk, checkScheduler, checkTasks
from openfurrow.identity.model import Permission
from openfurrow.store.database import ScheduledTaskRow, StoreVersionRow, TaskRunRow, storeVersion
from openfurrow.store.repository import sessionScope
from openfurrow.store.tasks import aware, listTasks, schedulers
from openfurrow.tasks.model import RunState


class HealthOperations:
  """What `Workspace` tells of the installation itself."""

  def _storeFolder(self) -> Path | None:
    url = self._engine.url
    return Path(url.database).resolve().parent if url.get_backend_name() == "sqlite" and url.database else None

  def notReady(self) -> list[str]:
    """What keeps this process from serving, by name; empty when it can. Needs no permission."""
    failing = []
    try:
      with sessionScope(self._engine) as session:
        if session.execute(select(StoreVersionRow.version)).scalars().all() != [storeVersion]:
          failing.append("storeVersion")
    except SQLAlchemyError:
      failing.append("store")
    if checkDisk(self._storeFolder()).level is Level.failed:
      failing.append("disk")
    return failing

  def health(self, certificateFile: str | None = None) -> list[Check]:
    """Each part of the installation and the state it is in."""
    now = self._clock()
    with self._acting(Permission.manageTasks, "server") as session:
      tasks, seen = listTasks(session), schedulers(session)
      lastMade = session.execute(
        select(func.max(TaskRunRow.finishedAt)).join(ScheduledTaskRow, ScheduledTaskRow.name == TaskRunRow.taskName)
        .where(ScheduledTaskRow.kind == "backup", TaskRunRow.state == RunState.succeeded.value)).scalar()
    return [
      Check(name="store", state="ok", level=Level.ok, facts={"version": storeVersion}),
      checkScheduler(seen, tasks, now), checkTasks(tasks), checkBackup(tasks, aware(lastMade)),
      checkDisk(self._storeFolder()), checkCertificate(certificateFile, now),
    ]
