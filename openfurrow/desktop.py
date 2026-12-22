# SPDX-License-Identifier: Apache-2.0
"""OpenFurrow for one person on one computer: opened from the menu, in the browser, gone when its pages are closed."""

from __future__ import annotations

import argparse
import contextlib
import ctypes
import datetime
import json
import logging
import os
import secrets
import sys
import threading
import time
import traceback
import urllib.request
import webbrowser
from pathlib import Path

from openfurrow.config import defaultConfig
from openfurrow.identity import Actor
from openfurrow.schema.hierarchy import HierarchyLevel
from openfurrow.store.backup import backupFolderName, backupsIn, makeBackup, removeOldBackups
from openfurrow.store.database import StoreError, displayLocation, storeVersion
from openfurrow.store.upgrade import upgradeStore, versionOf
from openfurrow.workspace import Workspace

ports = range(8420, 8430)
idleSeconds = 30 * 60
backupsKept = 14
log = logging.getLogger("openfurrow.desktop")


def documentsFolder() -> Path:
  if sys.platform != "win32":
    folder = Path.home() / "Documents"
    return folder if folder.is_dir() else Path.home()
  documents = (ctypes.c_ubyte * 16).from_buffer_copy(bytes.fromhex("d09ad3fd8f23af46adb46c85480369c7"))
  found = ctypes.c_wchar_p()
  result = ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(documents), 0, None, ctypes.byref(found))
  try:
    if result != 0:
      raise OSError(f"Windows does not say where the documents are (0x{result & 0xFFFFFFFF:08x})")
    return Path(found.value)
  finally:
    ctypes.windll.ole32.CoTaskMemFree(found)


def stateFolder() -> Path:
  if sys.platform == "win32":
    return Path(os.environ["LOCALAPPDATA"]) / "OpenFurrow"
  if sys.platform == "darwin":
    return Path.home() / "Library" / "Application Support" / "OpenFurrow"
  return Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state") / "openfurrow"


def defaultStore() -> Path:
  return documentsFolder() / "OpenFurrow" / "trials.db"


class Running:
  """The file that says where the running OpenFurrow answers, and as which instance: a port it gave up may be another's by now. Taking the file away asks it to stop."""

  def __init__(self, folder: Path) -> None:
    self.path = folder / "running.json"

  def read(self) -> dict | None:
    """What runs now; None when nothing does, or only a file is left of it."""
    try:
      told = json.loads(self.path.read_text(encoding="utf-8"))
      return told if answers(told) else None
    except (OSError, ValueError, KeyError):
      return None

  def write(self, port: int, store: Path, instance: str) -> None:
    self.path.write_text(json.dumps({"port": port, "store": str(store), "instance": instance}), encoding="utf-8")

  def isOf(self, instance: str) -> bool:
    try:
      return json.loads(self.path.read_text(encoding="utf-8"))["instance"] == instance
    except (OSError, ValueError, KeyError):
      return False

  def remove(self) -> None:
    """Take the file away; Windows refuses for the moment another is reading it."""
    for _ in range(50):
      with contextlib.suppress(PermissionError):
        return self.path.unlink(missing_ok=True)
      time.sleep(0.02)
    self.path.unlink()


def answers(told: dict) -> bool:
  """Whether the instance that wrote what is told still answers there."""
  with urllib.request.urlopen(f"http://127.0.0.1:{told['port']}/health", timeout=3) as answer:
    return json.loads(answer.read()).get("instance") == told["instance"]


def makeReady(store: Path) -> None:
  """The store there and of this version, with a copy of the day beside it."""
  backups = store.parent / backupFolderName
  now = datetime.datetime.now(datetime.UTC)
  if not store.exists():
    store.parent.mkdir(parents=True, exist_ok=True)
    workspace = Workspace.create(str(store), Actor.operator("desktop"))
    workspace.setHierarchyLevels([HierarchyLevel(levelCode="study", name=None)])
    workspace.addPlace(None, "my-trials", "My trials")
    workspace.close()
    log.info("made a new store")
    return
  version = versionOf(str(store))
  if version > storeVersion:
    raise StoreError(f"'{displayLocation(str(store))}' was written by a newer OpenFurrow (store version {version}, this one reads {storeVersion}); install the newest one")
  if version < storeVersion:
    makeBackup(str(store), backups, now, version)
    upgradeStore(str(store))
    log.info("upgraded the store from version %s to %s", version, storeVersion)
    return
  held = backupsIn(backups)
  if not held or now - held[0].madeAt > datetime.timedelta(days=1):
    makeBackup(str(store), backups, now)
    removeOldBackups(backups, backupsKept)
    log.info("backed the store up")


class Watch(threading.Thread):
  """Stops the server when no page has asked for anything for a while and no phone may come, or when it is asked to."""

  def __init__(self, server, running: Running, instance: str, phones, idle: float, pause: float = 1.0) -> None:
    super().__init__(daemon=True)
    self.server, self.running, self.instance, self.phones, self.idle, self.pause = server, running, instance, phones, idle, pause
    self.lastAsked = time.monotonic()

  def asked(self) -> None:
    self.lastAsked = time.monotonic()

  def run(self) -> None:
    before = time.monotonic()
    while True:
      time.sleep(self.pause)
      now = time.monotonic()
      if self.phones.tidy() or now - before > 60 + self.pause:
        # After the computer slept, its pages have had no time to ask.
        self.asked()
      before = now
      if not self.running.isOf(self.instance):
        log.info("asked to stop")
        break
      if now - self.lastAsked > self.idle:
        log.info("no page is open any more")
        break
    self.server.stop()


@contextlib.contextmanager
def _claimed(folder: Path):
  """True for the one that may start; False, once the other has started, for one that was opened a moment later."""
  claim, running = folder / "opening", Running(folder)
  end = time.monotonic() + 60
  while True:
    try:
      os.close(os.open(claim, os.O_CREAT | os.O_EXCL))
      break
    except FileExistsError:
      if running.read() is not None:
        yield False
        return
      if time.monotonic() > end or time.time() - claim.stat().st_mtime > 60:
        claim.unlink(missing_ok=True)
      time.sleep(0.2)
  try:
    yield True
  finally:
    claim.unlink(missing_ok=True)


def _serverOn(application, first: int | None):
  from openfurrow.service import ServiceError, makeServer
  config = defaultConfig()
  for port in ([] if first is None else [first]) + list(ports):
    with contextlib.suppress(ServiceError):
      return makeServer(application, config.model_copy(update={"service": config.service.model_copy(update={"port": port})}))
  raise OSError(f"the ports {ports[0]} to {ports[-1]} of this computer are all in use")


def openDesktop(store: Path, folder: Path, showPage: bool = True, idle: float = idleSeconds, port: int | None = None) -> None:
  """Open OpenFurrow on a store: in the one that runs already, or by serving it until its pages are closed."""
  folder.mkdir(parents=True, exist_ok=True)
  running = Running(folder)
  with _claimed(folder) as mayStart:
    told = running.read()
    if told is not None:
      if Path(told["store"]) != store:
        raise OSError(f"OpenFurrow is open on another store, '{told['store']}'; close its pages and stop it first (openfurrow desktop --stop)")
      if showPage:
        webbrowser.open(f"http://localhost:{told['port']}/")
      return
    if not mayStart:
      raise OSError("another OpenFurrow was starting and has stopped again; open it once more")
    makeReady(store)
    from openfurrow.service import createApp
    from openfurrow.service.phones import Phones
    application, instance = createApp(str(store)), secrets.token_hex(8)
    application.config |= {"openfurrowDesktop": True, "openfurrowInstance": instance}
    phones = application.extensions["openfurrowPhones"] = Phones(folder, application)
    server = _serverOn(application, port)
    watch = Watch(server, running, instance, phones, idle)
    application.before_request(watch.asked)
    running.write(server.port, store, instance)
  phones.resume()
  watch.start()
  log.info("open on port %s", server.port)
  if showPage:
    threading.Timer(0.5, webbrowser.open, (f"http://localhost:{server.port}/",)).start()
  try:
    server.run()
  finally:
    phones.stop()
    if running.isOf(instance):
      running.remove()
    log.info("closed")


def stopDesktop(folder: Path, seconds: float = 20) -> bool:
  """Ask the running OpenFurrow to stop, and wait until it has; False when none was running."""
  running = Running(folder)
  told = running.read()
  running.remove()
  if told is None:
    return False
  end = time.monotonic() + seconds
  while time.monotonic() < end:
    try:
      if not answers(told):
        return True
    except (OSError, ValueError):
      return True
    time.sleep(0.2)
  raise OSError(f"OpenFurrow did not stop within {seconds:.0f} seconds")


def main(arguments: list[str]) -> int:
  """The entry of the menu, which has no console: what goes wrong is shown in a window and kept in a log."""
  parser = argparse.ArgumentParser(prog="openfurrow.desktop")
  parser.add_argument("--store", type=Path)
  parser.add_argument("--port", type=int)
  parser.add_argument("--no-page", dest="showPage", action="store_false")
  parser.add_argument("--stop", action="store_true")
  given = parser.parse_args(arguments)
  from openfurrow.osService.host import openLog
  folder = stateFolder()
  logs = folder / "logs"
  logs.mkdir(parents=True, exist_ok=True)
  openLog(logs, "openfurrow-desktop")
  try:
    if given.stop:
      stopDesktop(folder)
    else:
      openDesktop((given.store or defaultStore()).resolve(), folder, given.showPage, port=given.port)
    return 0
  except Exception as error:
    log.error("could not open: %s", traceback.format_exception_only(error)[-1].strip())
    text = chr(10).join(["OpenFurrow could not open.", "", str(error), "", f"More is in the log: {logs}"])
    if sys.platform == "win32":
      ctypes.windll.user32.MessageBoxW(None, text, "OpenFurrow", 0x10)
    return 1


if __name__ == "__main__":
  sys.exit(main(sys.argv[1:]))
