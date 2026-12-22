# SPDX-License-Identifier: Apache-2.0
"""A store made ready for a group in one step, the store named in the environment, and what a container waits for."""

import io
import sqlite3
import threading
import time
from contextlib import closing

import pytest

from openfurrow.cli.main import main
from openfurrow.config import defaultConfig
from openfurrow.identity import Actor
from openfurrow.osService.container import ContainerScheduler, ContainerWeb, withEnvironment
from openfurrow.store.database import StoreError, storeVersion
from openfurrow.store.environment import storeFromEnvironment
from openfurrow.store.upgrade import versionOf
from openfurrow.workspace import Workspace
from testStoreUpgrade import stores

password = "a long enough password"


def run(monkeypatch, capsys, *arguments, given=""):
  monkeypatch.setattr("sys.stdin", io.StringIO(given))
  code = main(list(arguments))
  shown = capsys.readouterr()
  return code, shown.out + shown.err


def testOneCommandMakesAStoreAGroupCanSignInTo(newStore, monkeypatch, capsys):
  location = newStore("fresh")
  monkeypatch.setenv("OPENFURROW_STORE", location)
  code, said = run(monkeypatch, capsys, "setup", "@store", "--administrator", "ana", "--backups", "/backups", given=password + "\n")
  assert code == 0 and "'ana' signs in" in said and password not in said
  workspace = Workspace.open(location)
  account = workspace.actingAs(workspace.actorForSession(workspace.signIn("ana", password, "web")[1], "web"))
  assert {one.key: one.value for one in account.effectiveSettings("server")}["identity.signInMode"] == "accounts"
  assert [(task.name, task.parameters) for task in account.tasks() if task.kind == "backup"] == [("backup", {"folder": "/backups", "keep": 14})]
  workspace.close()
  code, said = run(monkeypatch, capsys, "setup", "@store", "--administrator", "ben", given=password + "\n")
  assert code == 1 and "has an administrator already: ana" in said


def testAPasswordIsNeededAndAWeakOneLeavesTheStoreToBeSetUpAgain(newStore, monkeypatch, capsys):
  location = newStore("fresh")
  assert "no password was given" in run(monkeypatch, capsys, "setup", location, "--administrator", "ana")[1]
  assert run(monkeypatch, capsys, "setup", location, "--administrator", "ana", given="short\n")[0] == 1
  assert run(monkeypatch, capsys, "setup", location, "--administrator", "ana", given=password + "\n")[0] == 0


def testTheStoreOfTheEnvironmentTakesItsPasswordFromAFile(tmp_path, monkeypatch, capsys):
  monkeypatch.delenv("OPENFURROW_STORE", raising=False)
  assert "it is not set" in run(monkeypatch, capsys, "list", "@store")[1]
  monkeypatch.setenv("OPENFURROW_STORE", "postgresql+pg8000://openfurrow@database:5432/openfurrow")
  (tmp_path / "password").write_text("p@ss/word:1\n", encoding="utf-8")
  monkeypatch.setenv("OPENFURROW_STORE_PASSWORD_FILE", str(tmp_path / "password"))
  assert storeFromEnvironment() == "postgresql+pg8000://openfurrow:p%40ss%2Fword%3A1@database:5432/openfurrow"
  (tmp_path / "password").write_text("\n", encoding="utf-8")
  with pytest.raises(StoreError, match="is empty"):
    storeFromEnvironment()


def testTheEnvironmentSaysWhereAContainerIsReached(monkeypatch):
  monkeypatch.setenv("OPENFURROW_PUBLIC_ADDRESS", "https://trials.example.edu")
  monkeypatch.setenv("OPENFURROW_TRUSTED_PROXIES", "172.30.84.0/24,10.0.0.1")
  service = withEnvironment(defaultConfig()).service
  assert (service.publicAddress, service.trustedProxies) == ("https://trials.example.edu", ["172.30.84.0/24", "10.0.0.1"])
  monkeypatch.setenv("OPENFURROW_PUBLIC_ADDRESS", "trials.example.edu")
  with pytest.raises(ValueError, match="a scheme and a host"):
    withEnvironment(defaultConfig())


def testAContainerWaitsForItsStoreAndTheSchedulerForTheUpgrade(tmp_path, monkeypatch, storeKind):
  if storeKind != "sqlite":
    pytest.skip("the older store is a SQLite file")
  location = str(tmp_path / "store.db")
  monkeypatch.setenv("OPENFURROW_STORE", location)
  monkeypatch.setenv("OPENFURROW_BACKUPS", str(tmp_path / "backups"))
  web, scheduler = ContainerWeb(), ContainerScheduler()
  waiting = threading.Thread(target=web.awaitStore, args=(True,))
  waiting.start()
  time.sleep(0.5)
  assert waiting.is_alive()
  Workspace.create(location, Actor.operator("test")).close()
  waiting.join(10)
  assert not waiting.is_alive() and not (tmp_path / "backups").exists()

  (tmp_path / "store.db").unlink()
  with closing(sqlite3.connect(location)) as store:
    store.executescript((stores / "version24.sql").read_text(encoding="utf-8"))
  behind = threading.Thread(target=scheduler.awaitStore, args=(False,))
  behind.start()
  time.sleep(0.5)
  assert behind.is_alive() and versionOf(location) < storeVersion
  web.awaitStore(upgrades=True)
  behind.join(10)
  assert not behind.is_alive() and versionOf(location) == storeVersion and len(list((tmp_path / "backups").glob("*.db"))) == 1
