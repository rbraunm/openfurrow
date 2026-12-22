# SPDX-License-Identifier: Apache-2.0
"""The scheduler: its own process, `openfurrow scheduler <store>`, beside the web server."""

from __future__ import annotations

import datetime
import logging
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session, aliased

from openfurrow.store.database import (ScheduledTaskRow, SchedulerRow, TaskRunRow, createDatabase, serializationFailure,
                                       sqlState, transientFault)
from openfurrow.store.tasks import hasActiveRun, readSchedule, serverSetting, stored
from openfurrow.tasks.model import RunState, outputLimitBytes
from openfurrow.store.environment import storeVariable

Clock = Callable[[], datetime.datetime]
schedulerLostSeconds = 90
longestRetrySeconds = 60
log = logging.getLogger("openfurrow.scheduler")


def utcNow() -> datetime.datetime:
  return datetime.datetime.now(datetime.UTC)


def processIsAlive(processID: int) -> bool:
  if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = kernel.OpenProcess(0x1000, False, processID)
    if not handle:
      return ctypes.get_last_error() == 5
    try:
      code = wintypes.DWORD()
      if not kernel.GetExitCodeProcess(handle, ctypes.byref(code)):
        raise OSError(ctypes.get_last_error(), f"the state of process {processID} cannot be read")
      return code.value == 259
    finally:
      kernel.CloseHandle(handle)
  try:
    os.kill(processID, 0)
  except ProcessLookupError:
    return False
  except PermissionError:
    return True
  return True


class _Output:
  """A run's output as it arrives, keeping the last outputLimitBytes and counting what was left out before them."""

  def __init__(self) -> None:
    self._kept = bytearray()
    self._leftOut = 0

  def add(self, chunk: bytes) -> None:
    self._kept += chunk
    excess = len(self._kept) - outputLimitBytes
    if excess > 0:
      del self._kept[:excess]
      self._leftOut += excess

  def text(self) -> str:
    if not self._leftOut:
      return self._kept.decode("utf-8", errors="replace")
    notice = f"[{self._leftOut} earlier bytes of output left out]\n".encode("ascii")
    kept = bytes(self._kept[len(notice):])
    return (notice + kept).decode("utf-8", errors="replace")


@dataclass
class _Child:
  runID: int
  process: subprocess.Popen
  startedAt: datetime.datetime
  timeLimitSeconds: int
  output: _Output = field(default_factory=_Output)
  reader: threading.Thread | None = None
  killAt: float | None = None
  processRecorded: bool = False
  endedSeenAt: float | None = None


class Scheduler:
  def __init__(self, location: str, pollSeconds: float = 2.0, clock: Clock = utcNow,
               runCommand: list[str] | None = None, stopGraceSeconds: float = 20.0, killGraceSeconds: float = 10.0,
               host: str | None = None) -> None:
    if pollSeconds <= 0:
      raise ValueError("the scheduler polls every so many seconds, more than none")
    self.location = location
    self.engine = createDatabase(location, create=False)
    self.pollSeconds = pollSeconds
    self.clock = clock
    self.runCommand = runCommand or [sys.executable, "-m", "openfurrow.tasks.run"]
    self.stopGraceSeconds = stopGraceSeconds
    self.killGraceSeconds = killGraceSeconds
    self.host = host or socket.gethostname()
    self.processID = os.getpid()
    self.children: dict[int, _Child] = {}
    self.failedPolls = 0
    self._failure: tuple[datetime.datetime, str] | None = None
    self._unstarted: dict[int, int] = {}
    self._stopRequested = threading.Event()
    self._hurry = threading.Event()

  def tick(self) -> None:
    self._checkIn()
    self._recordProcesses()
    self._recordAbandoned()
    self._recordLost()
    self._stopTaken()
    self._collectFinished()
    self._enforceTimeLimits()
    if not self._stopRequested.is_set():
      self._requestDue()
      self._claimRequested()
    self._markSucceeded()

  def poll(self) -> float:
    """One tick, and how many seconds to wait before the next."""
    try:
      self.tick()
    except DBAPIError as error:
      fault = transientFault(error)
      if fault is None:
        raise
      self.failedPolls += 1
      self._failure = (self.clock(), fault)
      wait = min(max(longestRetrySeconds, self.pollSeconds), self.pollSeconds * 2 ** min(self.failedPolls, 16))
      log.warning("poll cut short by a transient database error, %s in a row (%s); trying again in %s seconds",
                  self.failedPolls, fault, round(wait, 1))
      return wait
    if self.failedPolls:
      log.info("the database answers again after %s polls cut short", self.failedPolls)
      self.failedPolls = 0
    return self.pollSeconds

  def _mine(self):
    return SchedulerRow.host == self.host, SchedulerRow.processID == self.processID

  def _checkIn(self) -> None:
    values = {"lastSeenAt": stored(self.clock())}
    if self._failure is not None:
      values |= {"lastFailedAt": stored(self._failure[0]), "lastFailure": self._failure[1]}
    with Session(self.engine) as session:
      if session.execute(update(SchedulerRow).where(*self._mine()).values(**values)).rowcount != 1:
        session.add(SchedulerRow(**{"host": self.host, "processID": self.processID, "lastSucceededAt": None,
                                    "lastFailedAt": None, "lastFailure": None} | values))
      try:
        session.commit()
      except IntegrityError:
        session.rollback()
        session.execute(update(SchedulerRow).where(*self._mine()).values(**values))
        session.commit()
    self._failure = None

  def _markSucceeded(self) -> None:
    now = stored(self.clock())
    with Session(self.engine) as session:
      session.execute(update(SchedulerRow).where(*self._mine()).values(lastSeenAt=now, lastSucceededAt=now))
      session.commit()

  def _requestDue(self) -> None:
    now = self.clock()
    with Session(self.engine) as session:
      zone = serverSetting(session, "tasks.timeZone")
      due = session.execute(select(ScheduledTaskRow).where(ScheduledTaskRow.enabled.is_(True),
                                                           ScheduledTaskRow.nextRunAt <= stored(now))).scalars().all()
      plans = [(row.name, row.nextRunAt, stored(readSchedule(row.schedule, zone).nextAfter(now))) for row in due]
    for name, dueAt, following in plans:
      with Session(self.engine) as session:
        taken = session.execute(update(ScheduledTaskRow).where(ScheduledTaskRow.name == name,
                                                               ScheduledTaskRow.nextRunAt == dueAt)
                                .values(nextRunAt=following)).rowcount
        if taken != 1:
          session.rollback()
          continue
        if hasActiveRun(session, name):
          session.add(TaskRunRow(taskName=name, requestedBy="schedule", requestedAt=stored(now),
                                 finishedAt=stored(now), state=RunState.skipped.value, output="",
                                 summary="skipped: the task's previous run was still going"))
        else:
          session.add(TaskRunRow(taskName=name, requestedBy="schedule", requestedAt=stored(now),
                                 state=RunState.requested.value, output=""))
        session.commit()

  def claim(self, runID: int) -> bool:
    """Move a requested run to running for this scheduler."""
    going = aliased(TaskRunRow)
    goingAtOnce = (select(func.count()).select_from(going).where(going.state == RunState.running.value)
                   .scalar_subquery())
    ofItsTask = select(going.runID).where(going.taskName == TaskRunRow.taskName,
                                          going.state == RunState.running.value).exists()
    with Session(self.engine) as session:
      limit = serverSetting(session, "tasks.maximumConcurrentRuns")
    with Session(self.engine) as session:
      session.connection(execution_options={"isolation_level": "SERIALIZABLE"})
      try:
        taken = session.execute(
          update(TaskRunRow).where(TaskRunRow.runID == runID, TaskRunRow.state == RunState.requested.value,
                                   goingAtOnce < limit, ~ofItsTask)
          .values(state=RunState.running.value, startedAt=stored(self.clock()), host=self.host,
                  schedulerProcessID=self.processID)).rowcount
        session.commit()
      except DBAPIError as error:
        if sqlState(error) != serializationFailure:
          raise
        session.rollback()
        return False
    return taken == 1

  def _claimRequested(self) -> None:
    with Session(self.engine) as session:
      limit = serverSetting(session, "tasks.maximumConcurrentRuns")
      running = session.execute(select(func.count()).select_from(TaskRunRow)
                                .where(TaskRunRow.state == RunState.running.value)).scalar_one()
      requested = session.execute(select(TaskRunRow.runID, TaskRunRow.taskName, ScheduledTaskRow.timeLimitSeconds)
                                  .join(ScheduledTaskRow, ScheduledTaskRow.name == TaskRunRow.taskName)
                                  .where(TaskRunRow.state == RunState.requested.value)
                                  .order_by(TaskRunRow.requestedAt, TaskRunRow.runID)).all()
    self._unstarted.clear()
    for runID, taskName, timeLimitSeconds in requested:
      if running >= limit:
        return
      if self._taskIsRunning(taskName):
        self._finish(runID, RunState.skipped, "skipped: a run of the task was already going",
                     fromState=RunState.requested)
        continue
      self._unstarted[runID] = timeLimitSeconds
      if self.claim(runID):
        running += 1
        self._start(runID, timeLimitSeconds)
      del self._unstarted[runID]

  def _taskIsRunning(self, taskName: str) -> bool:
    with Session(self.engine) as session:
      return session.execute(select(TaskRunRow.runID).where(TaskRunRow.taskName == taskName,
                                                            TaskRunRow.state == RunState.running.value)
                             .limit(1)).first() is not None

  def _start(self, runID: int, timeLimitSeconds: int) -> None:
    environment = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
    environment[storeVariable] = self.location
    separate = ({"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if sys.platform == "win32"
                else {"start_new_session": True})
    try:
      process = subprocess.Popen([*self.runCommand, str(runID)], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT, env=environment, **separate)
    except OSError as error:
      self._finish(runID, RunState.failed, f"the run's process could not be started: {error}")
      return
    child = _Child(runID=runID, process=process, startedAt=self.clock(), timeLimitSeconds=timeLimitSeconds)
    child.reader = threading.Thread(target=self._read, args=(child,), daemon=True)
    child.reader.start()
    self.children[runID] = child
    self._recordProcess(child)

  def _recordProcess(self, child: _Child) -> None:
    with Session(self.engine) as session:
      session.execute(update(TaskRunRow).where(TaskRunRow.runID == child.runID).values(processID=child.process.pid))
      session.commit()
    child.processRecorded = True

  def _recordProcesses(self) -> None:
    for child in self.children.values():
      if not child.processRecorded:
        self._recordProcess(child)

  @staticmethod
  def _read(child: _Child) -> None:
    while chunk := child.process.stdout.read1(65536):
      child.output.add(chunk)

  def _finish(self, runID: int, state: RunState, summary: str, fromState: RunState = RunState.running) -> bool:
    """Record a run's outcome, only while it is still in `fromState`; True when this recorded it."""
    with Session(self.engine) as session:
      taken = session.execute(update(TaskRunRow).where(TaskRunRow.runID == runID, TaskRunRow.state == fromState.value)
                              .values(state=state.value, summary=summary, finishedAt=stored(self.clock()),
                                      processID=None, schedulerProcessID=None)).rowcount
      session.commit()
    return taken == 1

  @staticmethod
  def _reap(child: _Child) -> None:
    child.reader.join()
    child.process.stdout.close()

  def _collectFinished(self) -> None:
    for runID, child in list(self.children.items()):
      code = child.process.poll()
      if code is None:
        continue
      self._reap(child)
      self._finish(runID, RunState.failed, f"failed: the run's process ended with exit code {code} without recording "
                                           f"an outcome")
      with Session(self.engine) as session:
        session.execute(update(TaskRunRow).where(TaskRunRow.runID == runID).values(output=child.output.text()))
        session.commit()
      del self.children[runID]

  def _stopProcess(self, child: _Child) -> None:
    child.process.terminate()
    child.killAt = time.monotonic() + self.killGraceSeconds

  def _stopChild(self, child: _Child, summary: str) -> None:
    if child.killAt is not None:
      return
    if self._finish(child.runID, RunState.stopped, summary):
      self._stopProcess(child)

  def _killOverdue(self) -> None:
    for child in self.children.values():
      if child.killAt is not None and time.monotonic() >= child.killAt and child.process.poll() is None:
        child.process.kill()

  def _enforceTimeLimits(self) -> None:
    now = self.clock()
    for child in list(self.children.values()):
      if child.killAt is None and (now - child.startedAt).total_seconds() > child.timeLimitSeconds:
        self._stopChild(child, f"stopped at its time limit of {child.timeLimitSeconds} seconds")
    self._killOverdue()

  def _stopTaken(self) -> None:
    """Stop the processes of this scheduler's runs that the store no longer has running."""
    watched = [runID for runID, child in self.children.items() if child.killAt is None and child.process.poll() is None]
    if not watched:
      return
    with Session(self.engine) as session:
      states = dict(session.execute(select(TaskRunRow.runID, TaskRunRow.state)
                                    .where(TaskRunRow.runID.in_(watched))).all())
    for runID in watched:
      child = self.children[runID]
      if states.get(runID) == RunState.running.value:
        continue
      if child.endedSeenAt is None:
        child.endedSeenAt = time.monotonic()
      elif time.monotonic() - child.endedSeenAt >= self.killGraceSeconds:
        log.warning("run %s is %s in the store and its process still goes; stopping it", runID,
                    states.get(runID, "removed"))
        self._stopProcess(child)

  def _recordAbandoned(self) -> None:
    """Runs this host's schedulers started that no living scheduler watches."""
    with Session(self.engine) as session:
      rows = session.execute(select(TaskRunRow.runID, TaskRunRow.schedulerProcessID, TaskRunRow.processID,
                                    TaskRunRow.startedAt, ScheduledTaskRow.timeLimitSeconds)
                             .join(ScheduledTaskRow, ScheduledTaskRow.name == TaskRunRow.taskName)
                             .where(TaskRunRow.state == RunState.running.value, TaskRunRow.host == self.host)).all()
      others = session.execute(select(SchedulerRow.processID).where(SchedulerRow.host == self.host,
                                                                    SchedulerRow.processID != self.processID)).scalars().all()
    for runID, schedulerProcessID, processID, startedAt, timeLimitSeconds in rows:
      if runID in self.children:
        continue
      if schedulerProcessID == self.processID and runID in self._unstarted:
        if self._stopRequested.is_set():
          self._finish(runID, RunState.stopped, "stopped: the scheduler was stopping")
        else:
          self._start(runID, self._unstarted[runID])
        del self._unstarted[runID]
        continue
      if schedulerProcessID is not None and schedulerProcessID != self.processID and processIsAlive(schedulerProcessID):
        continue
      if processID is None or not processIsAlive(processID):
        self._finish(runID, RunState.failed, "failed: the scheduler that started it stopped, and its process is gone")
      elif (stored(self.clock()) - startedAt).total_seconds() > timeLimitSeconds:
        if self._finish(runID, RunState.stopped, f"stopped at its time limit of {timeLimitSeconds} seconds, after "
                                                 f"the scheduler that started it stopped"):
          os.kill(processID, signal.SIGTERM)
    gone = [processID for processID in others if not processIsAlive(processID)]
    if gone:
      with Session(self.engine) as session:
        session.execute(delete(SchedulerRow).where(SchedulerRow.host == self.host, SchedulerRow.processID.in_(gone)))
        session.commit()

  def _recordLost(self) -> None:
    """Runs started on another host none of whose schedulers has checked in for schedulerLostSeconds."""
    lostBefore = stored(self.clock()) - datetime.timedelta(seconds=schedulerLostSeconds)
    with Session(self.engine) as session:
      seen = dict(session.execute(select(SchedulerRow.host, func.max(SchedulerRow.lastSeenAt))
                                  .where(SchedulerRow.host != self.host).group_by(SchedulerRow.host)).all())
      elsewhere = session.execute(select(TaskRunRow.runID, TaskRunRow.host)
                                  .where(TaskRunRow.state == RunState.running.value, TaskRunRow.host != self.host)).all()
    for runID, host in elsewhere:
      if host not in seen or seen[host] <= lostBefore:
        self._finish(runID, RunState.failed, f"failed: no scheduler on {host}, where it was started, has checked in "
                                             f"for {schedulerLostSeconds} seconds")
    lost = [host for host, last in seen.items() if last <= lostBefore]
    if lost:
      log.warning("no scheduler on %s has checked in for %s seconds; their runs are recorded failed", ", ".join(sorted(lost)),
                  schedulerLostSeconds)
      with Session(self.engine) as session:
        session.execute(delete(SchedulerRow).where(SchedulerRow.host.in_(lost), SchedulerRow.lastSeenAt <= lostBefore))
        session.commit()

  def stop(self) -> None:
    """Ask the loop to stop; asked again, stop the running runs at once."""
    if self._stopRequested.is_set():
      self._hurry.set()
    self._stopRequested.set()

  def _onSignal(self, number, frame) -> None:
    self.stop()

  def run(self) -> None:
    """Poll until a signal stops it, then wind down the running runs."""
    signals = [signal.SIGINT, signal.SIGTERM] + ([signal.SIGBREAK] if sys.platform == "win32" else [])
    previous = {number: signal.signal(number, self._onSignal) for number in signals}
    try:
      self.loop()
    finally:
      for number, handler in previous.items():
        signal.signal(number, handler)

  def loop(self) -> None:
    """Poll until `stop` is called, then wind down the running runs."""
    while not self._stopRequested.is_set():
      self._stopRequested.wait(self.poll())
    self.windDown()

  def _answered(self, *steps: Callable[[], None]) -> bool:
    """Take the steps; False when a transient database error cut them short, which is logged."""
    try:
      for step in steps:
        step()
    except DBAPIError as error:
      fault = transientFault(error)
      if fault is None:
        raise
      log.warning("the database does not answer while the scheduler stops (%s)", fault)
      return False
    return True

  def windDown(self) -> None:
    """Claim nothing more; wait up to stopGraceSeconds for the running runs."""
    self._stopRequested.set()
    deadline = time.monotonic() + self.stopGraceSeconds
    while self.children and time.monotonic() < deadline and not self._hurry.is_set():
      self.poll()
      self._hurry.wait(min(self.pollSeconds, 0.5))
    for child in list(self.children.values()):
      if not self._answered(lambda: self._stopChild(child, "stopped: the scheduler was stopping")) and child.killAt is None:
        self._stopProcess(child)
    while self.children:
      if not self._answered(self._checkIn, self._collectFinished):
        for runID, child in list(self.children.items()):
          if child.process.poll() is not None:
            self._reap(child)
            del self.children[runID]
      self._killOverdue()
      time.sleep(0.1)
