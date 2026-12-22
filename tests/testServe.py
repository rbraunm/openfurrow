# SPDX-License-Identifier: Apache-2.0
"""Tests for the `serve` command (B3)."""

import socket
import threading
import time
import urllib.request

import pytest

from openfurrow import StoreError, Workspace
from openfurrow.cli.main import _buildParser
from openfurrow.service import createApp
from openfurrow.service.runner import runService


@pytest.fixture
def databasePath(tmp_path, newStore):
  path = newStore("trials")
  Workspace.create(path)
  return path


def _freePort() -> int:
  with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
    probe.bind(("127.0.0.1", 0))
    return probe.getsockname()[1]


def testServeParsesHostAndPort():
  args = _buildParser().parse_args(["serve", "trials.db", "--host", "0.0.0.0", "--port", "9000"])
  assert (args.database, args.host, args.port) == ("trials.db", "0.0.0.0", 9000)


def testServeMissingDatabaseFailsLoud(tmp_path, newStore):
  from openfurrow.cli.main import _commandServe

  args = _buildParser().parse_args(["serve", newStore("absent")])
  with pytest.raises(StoreError, match="create it first"):
    _commandServe(args)


def testAStoreWithoutSignInIsNotServedToANetwork(databasePath, tmp_path, capsys):
  args = _buildParser().parse_args(["serve", databasePath, "--host", "0.0.0.0", "--port", str(_freePort())])
  assert args.handler(args) == 1
  assert "the store has no sign-in" in capsys.readouterr().err


def testServeOverridesConfigBindFromFlags(databasePath, monkeypatch):
  from openfurrow.cli import main as cli

  captured = {}

  def fakeRun(application, config):
    captured["host"] = config.service.host
    captured["port"] = config.service.port

  monkeypatch.setattr("openfurrow.service.runService", fakeRun)

  args = _buildParser().parse_args(["serve", databasePath, "--host", "::1", "--port", "9123"])
  assert cli._commandServe(args) == 0
  assert captured == {"host": "::1", "port": 9123}


def testServerBindsAndAnswers(databasePath):
  port = _freePort()
  application = createApp(databasePath)

  from openfurrow.config import OpenFurrowConfig
  config = OpenFurrowConfig.model_validate({"service": {"host": "127.0.0.1", "port": port}})
  server = threading.Thread(target=runService, args=(application, config), daemon=True)
  server.start()

  deadline = time.time() + 5
  lastError = None
  while time.time() < deadline:
    try:
      with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=1) as response:
        assert response.status == 200
        break
    except Exception as error:
      lastError = error
      time.sleep(0.1)
  else:
    raise AssertionError(f"server did not answer on port {port}: {lastError}")
