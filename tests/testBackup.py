# SPDX-License-Identifier: Apache-2.0
"""A backup is whole although the store is in use, is known by its SHA-256, and gives the store back."""

import datetime
import shutil
import sqlite3
import threading
from contextlib import closing
from pathlib import Path

import pytest

from openfurrow.cli.main import main
from openfurrow.identity import Actor
from openfurrow.store.backup import backupsIn, checkSQLite, makeBackup, removeOldBackups, restoreBackup
from openfurrow.store.database import StoreError, storeVersion
from openfurrow.tasks.backupTask import BackupParameters, folderFor
from openfurrow.tasks.model import TaskError
from openfurrow.workspace import Workspace
from storeHelpers import standardStudy

noon = datetime.datetime(2026, 12, 1, 12, tzinfo=datetime.UTC)


def testABackupTakenWhileValuesAreWrittenIsWholeAndHoldsAStateTheStoreWasIn(tmp_path):
  location = str(tmp_path / "store.db")
  Workspace.create(location, Actor.operator("test")).close()
  stop = threading.Event()
  written = []

  def write():
    workspace = Workspace.open(location, Actor.operator("test"))
    while not stop.is_set():
      workspace.createGroup(f"group{len(written):04d}")
      written.append(1)
    workspace.close()

  writer = threading.Thread(target=write)
  writer.start()
  try:
    while len(written) < 5:
      pass
    made = [makeBackup(location, tmp_path / "backups", noon + datetime.timedelta(minutes=minute)) for minute in range(4)]
  finally:
    stop.set()
    writer.join()
  counts = []
  for one in made:
    assert checkSQLite(Path(one.path)) == storeVersion
    with closing(sqlite3.connect(one.path)) as copy:
      names = [name for name, in copy.execute("SELECT name FROM accountGroup ORDER BY name")]
      audited = copy.execute("SELECT count(*) FROM auditEvent WHERE action = 'group.create'").fetchone()[0]
    assert names == [f"group{index:04d}" for index in range(len(names))] and audited == len(names)
    counts.append(len(names))
  assert counts == sorted(counts) and counts[0] >= 5


def testABackupIsRestoredToANewPlaceOnlyWhileItIsTheFileItWas(tmp_path, capsys):
  location = str(tmp_path / "store.db")
  workspace = Workspace.create(location, Actor.operator("test"))
  workspace.createGroup("Entomology")
  workspace.close()
  assert main(["backup", location]) == 0
  [made] = backupsIn(tmp_path / "backups")
  assert capsys.readouterr().out == f"Wrote {made.path}\t{made.sizeBytes} bytes\tSHA-256 {made.sha256}\n"
  target = str(tmp_path / "restored.db")
  assert main(["restore", made.path, target]) == 0
  assert capsys.readouterr().out == f"Restored '{target}' at store version {storeVersion}\n"
  assert [group.name for group in Workspace.open(target, Actor.operator("test")).groups()] == ["Entomology"]
  assert main(["restore", made.path, target]) == 1
  assert "exists; a backup is restored to a new place, never over a store" in capsys.readouterr().err
  with open(made.path, "r+b") as handle:
    handle.seek(5000)
    handle.write(b"\xff\xff")
  with pytest.raises(StoreError, match="is not the file it was when it was made: its SHA-256 differs"):
    restoreBackup(Path(made.path), str(tmp_path / "third.db"))
  assert not (tmp_path / "third.db").exists()


def testAPostgreSQLStoreIsDumpedAndRestoredToAnEmptyDatabase(newStore, storeKind, tmp_path):
  if storeKind != "postgresql" or shutil.which("pg_dump") is None:
    pytest.skip("needs --store postgresql and PostgreSQL's client programs")
  location, target = newStore("dumped"), newStore("restored")
  workspace = Workspace.create(location, Actor.operator("test"))
  workspace.createGroup("Entomology")
  made = makeBackup(location, tmp_path, noon)
  workspace.createGroup("Agronomy")
  workspace.close()
  assert restoreBackup(Path(made.path), target) == storeVersion
  restored = Workspace.open(target, Actor.operator("test"))
  assert [group.name for group in restored.groups()] == ["Entomology"]
  restored.close()


def testADamagedOrForeignFileIsRefused(tmp_path):
  (tmp_path / "notes.db").write_text("not a store")
  with pytest.raises(StoreError, match="is not an OpenFurrow store"):
    checkSQLite(tmp_path / "notes.db")
  with closing(sqlite3.connect(tmp_path / "empty.db")) as other:
    other.execute("CREATE TABLE thing (one INTEGER)")
  with pytest.raises(StoreError, match="is not an OpenFurrow store"):
    makeBackup(str(tmp_path / "empty.db"), tmp_path / "backups", noon)
  assert list((tmp_path / "backups").iterdir()) == []


def testTheNewestAreKeptAndOtherFilesAreLeftAlone(tmp_path):
  location = str(tmp_path / "store.db")
  Workspace.create(location).close()
  folder = tmp_path / "backups"
  made = [makeBackup(location, folder, noon + datetime.timedelta(days=day)) for day in range(5)]
  (folder / "notes.txt").write_text("mine")
  gone = removeOldBackups(folder, 2)
  assert [one.path for one in gone] == [made[2].path, made[1].path, made[0].path]
  assert sorted(path.name for path in folder.iterdir()) == sorted(
    ["notes.txt"] + [name for one in made[3:] for name in (Path(one.path).name, Path(one.path).name + ".sha256")])
  with pytest.raises(StoreError, match="is there already"):
    makeBackup(location, folder, noon + datetime.timedelta(days=4))


def testAPostgreSQLStoreNeedsAFolderNamed():
  with pytest.raises(TaskError, match="a PostgreSQL store has no folder to keep backups beside"):
    folderFor("postgresql+pg8000://db.example.org/openfurrow", BackupParameters().folder)


def testAStoreKeepsAWriteAheadLogAndABackupDoesNot(newStore, storeKind, tmp_path):
  if storeKind != "sqlite":
    pytest.skip("the write-ahead log is SQLite's own")
  location = newStore("journal")
  workspace = Workspace.create(location)
  try:
    with closing(sqlite3.connect(location)) as store:
      assert store.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
      assert store.execute("PRAGMA synchronous").fetchone()[0] == 2, "FULL: every commit reaches the disk"
    standardStudy(workspace)
    backup = makeBackup(location, tmp_path, datetime.datetime(2026, 6, 1, tzinfo=datetime.UTC))
  finally:
    workspace.close()
  held = Path(backup.path)
  assert held.exists() and not held.with_name(held.name + "-wal").exists() and not held.with_name(held.name + "-shm").exists()
  assert not any(one.name.endswith(".partial") or one.name.endswith("-shm") for one in tmp_path.iterdir())
  with closing(sqlite3.connect(held)) as copy:
    assert copy.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
    assert copy.execute("SELECT count(*) FROM place").fetchone()[0] == 3
