# SPDX-License-Identifier: Apache-2.0
"""OpenFurrow opened by one person: the store made, copied and upgraded, one process however often it is opened, closed when its pages are."""

import json
import os
import sqlite3
import sys
import threading
import time
import urllib.request
from contextlib import closing
from pathlib import Path

import pytest

from openfurrow import desktop
from openfurrow.desktop import Running, defaultStore, makeReady, openDesktop, stopDesktop
from openfurrow.store.backup import backupsIn
from openfurrow.store.database import StoreError, storeVersion
from openfurrow.store.upgrade import versionOf
from openfurrow.workspace import Workspace
from testStoreUpgrade import stores


@pytest.fixture(autouse=True)
def pagesOpened(monkeypatch):
  opened = []
  monkeypatch.setattr(desktop.webbrowser, "open", opened.append)
  return opened


def begin(store, folder, **options):
  thread = threading.Thread(target=openDesktop, args=(store, folder), kwargs=options)
  thread.start()
  end = time.monotonic() + 30
  while (told := Running(folder).read()) is None:
    assert thread.is_alive() and time.monotonic() < end
    time.sleep(0.05)
  return thread, told


def testTheFirstTimeAStoreIsMadeAndTheNextOpeningUsesTheSameProcess(tmp_path, pagesOpened):
  store = tmp_path / "documents" / "trials.db"
  thread, told = begin(store, tmp_path / "state")
  assert Path(told["store"]) == store and told["port"] in desktop.ports
  openDesktop(store, tmp_path / "state")
  with pytest.raises(OSError, match="is open on another store"):
    openDesktop(tmp_path / "other.db", tmp_path / "state")
  page = urllib.request.urlopen(f"http://127.0.0.1:{told['port']}/places").read().decode("utf-8")
  assert "<body data-desktop>" in page and "My trials" in page
  time.sleep(0.6)
  assert pagesOpened == [f"http://localhost:{told['port']}/"] * 2
  assert stopDesktop(tmp_path / "state") and not stopDesktop(tmp_path / "state")
  thread.join(10)
  assert not thread.is_alive() and list((tmp_path / "state").iterdir()) == []


def testTwoClicksStartOne(tmp_path, pagesOpened):
  store, folder = tmp_path / "trials.db", tmp_path / "state"
  threads = [threading.Thread(target=openDesktop, args=(store, folder)) for _ in range(3)]
  for thread in threads:
    thread.start()
  end = time.monotonic() + 30
  while sum(thread.is_alive() for thread in threads) > 1 or len(pagesOpened) < 3:
    assert time.monotonic() < end
    time.sleep(0.05)
  assert len(set(pagesOpened)) == 1
  stopDesktop(folder)
  for thread in threads:
    thread.join(10)


def testItClosesItselfWhenNoPageAsks(tmp_path):
  started = time.monotonic()
  thread, told = begin(tmp_path / "trials.db", tmp_path / "state", showPage=False, idle=2.5)
  for _ in range(4):
    time.sleep(1)
    urllib.request.urlopen(f"http://127.0.0.1:{told['port']}/health").close()
  assert thread.is_alive() and time.monotonic() - started > 3.5
  thread.join(10)
  assert not thread.is_alive() and not (tmp_path / "state" / "running.json").exists()


def testAnotherProgramOnThePortItGaveUpIsNotTakenForIt(tmp_path, pagesOpened):
  thread, told = begin(tmp_path / "ours" / "trials.db", tmp_path / "ours", showPage=False)
  gone = Running(tmp_path / "gone")
  gone.path.parent.mkdir()
  gone.path.write_text(json.dumps(told | {"instance": "of a crash"}), encoding="utf-8")
  assert Running(tmp_path / "ours").read() == told and gone.read() is None
  assert not stopDesktop(gone.path.parent) and thread.is_alive()
  other, second = begin(tmp_path / "theirs" / "trials.db", gone.path.parent, showPage=False)
  assert second["port"] != told["port"] and second["store"].endswith(str(Path("theirs") / "trials.db"))
  assert stopDesktop(gone.path.parent) and stopDesktop(tmp_path / "ours")
  thread.join(20), other.join(20)
  assert not thread.is_alive() and not other.is_alive()


def testAnOlderStoreIsCopiedAndUpgradedAndAStoreIsCopiedOnceADay(tmp_path):
  store = tmp_path / "trials.db"
  with closing(sqlite3.connect(store)) as old:
    old.executescript((stores / "version24.sql").read_text(encoding="utf-8"))
  makeReady(store)
  assert versionOf(str(store)) == storeVersion and len(backupsIn(tmp_path / "backups")) == 1
  makeReady(store)
  assert len(backupsIn(tmp_path / "backups")) == 1
  [copy] = [Path(one.path) for one in backupsIn(tmp_path / "backups")]
  yesterday = copy.with_name("openfurrow-20200101T000000Z.db")
  copy.rename(yesterday)
  copy.with_name(copy.name + ".sha256").rename(yesterday.with_name(yesterday.name + ".sha256"))
  makeReady(store)
  assert len(backupsIn(tmp_path / "backups")) == 2
  with closing(sqlite3.connect(store)) as newer:
    newer.execute('UPDATE "storeVersion" SET version = 999')
    newer.commit()
  with pytest.raises(StoreError, match="written by a newer OpenFurrow"):
    makeReady(store)


def testTheStoreLiesInTheDocumentsAndTakesATrial(tmp_path, monkeypatch):
  assert defaultStore().name == "trials.db" and defaultStore().parent.name == "OpenFurrow"
  if sys.platform != "win32":
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / "Documents").mkdir()
    assert defaultStore() == tmp_path / "Documents" / "OpenFurrow" / "trials.db"
  store = tmp_path / "trials.db"
  makeReady(store)
  workspace = Workspace.open(str(store))
  assert [(place.path, place.name) for place in workspace.places()] == [("my-trials", "My trials")] and [level.levelCode for level in workspace.hierarchyLevels()] == ["study"]
  workspace.close()


def testWhatIsLeftOfACrashDoesNotKeepItShut(tmp_path):
  folder = tmp_path / "state"
  folder.mkdir()
  (folder / "running.json").write_text(json.dumps({"port": 1, "store": "gone"}), encoding="utf-8")
  (folder / "opening").write_text("", encoding="utf-8")
  os.utime(folder / "opening", (1, 1))
  thread, _ = begin(tmp_path / "trials.db", folder, showPage=False)
  assert stopDesktop(folder)
  thread.join(10)
