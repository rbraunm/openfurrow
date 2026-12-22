# SPDX-License-Identifier: Apache-2.0
"""What the container image runs: `web`, `scheduler`, `healthy`, or any `openfurrow` command."""

from __future__ import annotations

import datetime
import json
import logging
import os
import signal
import ssl
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from sqlalchemy.exc import DBAPIError

from openfurrow.config import OpenFurrowConfig
from openfurrow.config.profile import ServiceSettings
from openfurrow.osService.host import SchedulerWork, Supervisor, WebWork
from openfurrow.store.backup import makeBackup
from openfurrow.store.database import StoreError, storeVersion
from openfurrow.store.environment import storeFromEnvironment, storeWord
from openfurrow.store.upgrade import upgradeStore, versionOf

port = 8420
log = logging.getLogger("openfurrow.service")


def configFile() -> Path | None:
  path = Path(os.environ.get("OPENFURROW_CONFIG", "/etc/openfurrow/openfurrow.yaml"))
  return path if path.exists() else None


def withEnvironment(config: OpenFurrowConfig) -> OpenFurrowConfig:
  """The config with the public address and the trusted proxies the environment names."""
  given = config.service.model_dump()
  if os.environ.get("OPENFURROW_PUBLIC_ADDRESS"):
    given["publicAddress"] = os.environ["OPENFURROW_PUBLIC_ADDRESS"]
  if os.environ.get("OPENFURROW_TRUSTED_PROXIES"):
    given["trustedProxies"] = os.environ["OPENFURROW_TRUSTED_PROXIES"].split(",")
  return config.model_copy(update={"service": ServiceSettings.model_validate(given)})


class _WaitsForStore:
  """Work that begins once the store is there and of this version."""

  stopping: threading.Event

  def awaitStore(self, upgrades: bool) -> None:
    location, told = storeFromEnvironment(), ""
    while not self.stopping.is_set():
      try:
        version = versionOf(location)
      except (StoreError, DBAPIError) as error:
        if isinstance(error, DBAPIError):
          message = "the database does not answer yet"
        else:
          message = "there is no store yet; make it with: setup @store --administrator USERNAME"
      else:
        if version == storeVersion:
          return
        if version > storeVersion:
          raise StoreError(f"the store is of version {version}, written by a later OpenFurrow; this one reads version {storeVersion}")
        if upgrades:
          made = makeBackup(location, Path(os.environ["OPENFURROW_BACKUPS"]), datetime.datetime.now(datetime.UTC), version)
          log.info("backed the store up to %s", Path(made.path).name)
          upgradeStore(location)
          log.info("upgraded the store from version %s to %s", version, storeVersion)
          return
        message = "waiting for the web server to upgrade the store"
      if message != told:
        log.info("%s", message)
        told = message
      self.stopping.wait(2)


class ContainerWeb(_WaitsForStore, WebWork):
  def __init__(self) -> None:
    super().__init__(storeFromEnvironment(), None, "0.0.0.0", port, configFile())
    self.stopping = threading.Event()

  def config(self) -> OpenFurrowConfig:
    return withEnvironment(super().config())

  def start(self) -> None:
    self.awaitStore(upgrades=True)
    if not self.stopping.is_set():
      super().start()


class ContainerScheduler(_WaitsForStore, SchedulerWork):
  def __init__(self) -> None:
    super().__init__(storeFromEnvironment(), None)
    self.stopping = threading.Event()

  def start(self) -> None:
    self.awaitStore(upgrades=False)
    super().start()


def _logToOutput() -> None:
  formatter = logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s", "%Y-%m-%dT%H:%M:%SZ")
  formatter.converter = time.gmtime
  handler = logging.StreamHandler(sys.stdout)
  handler.setFormatter(formatter)
  logging.basicConfig(level=logging.INFO, handlers=[handler])


def _serve(work: ContainerWeb | ContainerScheduler) -> int:
  _logToOutput()
  supervisor = Supervisor(work, lambda phase, exitCode: None, log)

  def onSignal(number, frame) -> None:
    work.stopping.set()
    threading.Thread(target=supervisor.requestStop, daemon=True).start()

  for number in (signal.SIGINT, signal.SIGTERM):
    signal.signal(number, onSignal)
  return supervisor.serve()


def _healthy() -> int:
  """Exit code 0 when the web server of this container can serve; the image's health check."""
  config = WebWork(None, None, "127.0.0.1", port, configFile()).config()
  scheme = "https" if config.service.tls.enabled else "http"
  # The certificate names the public address, not the loopback this check goes over.
  context = ssl._create_unverified_context() if config.service.tls.enabled else None
  try:
    with urllib.request.urlopen(f"{scheme}://127.0.0.1:{port}/ready", timeout=5, context=context) as answer:
      print(answer.read().decode("utf-8"))
      return 0
  except urllib.error.HTTPError as error:
    print(json.dumps({"status": error.code}))
  except OSError as error:
    print(type(error).__name__)
  return 1


def main(argv: list[str]) -> int:
  match argv or ["web"]:
    case ["web"]:
      return _serve(ContainerWeb())
    case ["scheduler"]:
      return _serve(ContainerScheduler())
    case ["healthy"]:
      return _healthy()
    case ["setup", *rest]:
      from openfurrow.cli.main import main as command
      return command(["setup", *(rest if storeWord in rest else [storeWord, *rest]), "--backups", os.environ["OPENFURROW_BACKUPS"]])
    case arguments:
      from openfurrow.cli.main import main as command
      return command(list(arguments))


if __name__ == "__main__":
  sys.exit(main(sys.argv[1:]))
