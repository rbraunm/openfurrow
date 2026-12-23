# SPDX-License-Identifier: Apache-2.0
"""A copy of the store that is whole while people work: made, checked by reading it, and restored to a new place."""

from __future__ import annotations

import datetime
import hashlib
import os
import re
import shutil
import sqlite3
import subprocess
from contextlib import closing
from pathlib import Path

from pydantic import AwareDatetime, BaseModel, ConfigDict
from sqlalchemy.engine import make_url

from openfurrow.store.database import StoreError, isDatabaseURL, storeVersion

backupFolderName = "backups"
_made = re.compile(r"openfurrow-(\d{8}T\d{6}Z)\.(db|dump)")


class Backup(BaseModel):
  """A backup file, and its SHA-256 as written beside it."""

  model_config = ConfigDict(extra="forbid")

  path: str
  madeAt: AwareDatetime
  sizeBytes: int
  sha256: str


def _digest(path: Path) -> str:
  with path.open("rb") as handle:
    return hashlib.file_digest(handle, "sha256").hexdigest()


def _momentOf(path: Path) -> datetime.datetime:
  return datetime.datetime.strptime(_made.fullmatch(path.name).group(1), "%Y%m%dT%H%M%SZ").replace(tzinfo=datetime.UTC)


def checkSQLite(path: Path, version: int | None = storeVersion) -> int:
  """Read a SQLite store from end to end; its store version, refused when it is damaged or not the one expected."""
  try:
    with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as store:
      problems = [row[0] for row in store.execute("PRAGMA integrity_check").fetchall()]
      if problems != ["ok"]:
        raise StoreError(f"'{path}' is damaged: {'; '.join(problems[:3])}")
      broken = store.execute("PRAGMA foreign_key_check").fetchall()
      if broken:
        raise StoreError(f"'{path}' is damaged: {len(broken)} row(s) name others that are not there")
      [(held,)] = store.execute("SELECT version FROM storeVersion").fetchall()
  except (sqlite3.Error, ValueError) as error:
    raise StoreError(f"'{path}' is not an OpenFurrow store: {error}") from error
  if version is not None and held != version:
    raise StoreError(f"'{path}' is of store version {held}, not {version}")
  return held


def makeBackup(location: str, folder: Path, at: datetime.datetime, version: int | None = storeVersion) -> Backup:
  """Copy the store at `location` into `folder` while it is in use, check the copy, and write its SHA-256 beside it."""
  folder.mkdir(parents=True, exist_ok=True)
  database = isDatabaseURL(location)
  path = folder / f"openfurrow-{at.astimezone(datetime.UTC):%Y%m%dT%H%M%SZ}.{'dump' if database else 'db'}"
  if path.exists():
    raise StoreError(f"a backup '{path}' is there already")
  partial = path.with_name(path.name + ".partial")
  try:
    if database:
      _dumpPostgreSQL(location, partial)
    else:
      with closing(sqlite3.connect(f"{Path(location).resolve().as_uri()}?mode=ro", uri=True)) as store, closing(sqlite3.connect(partial)) as copy:
        store.backup(copy)
        # A backup is one file: a copy of a store that keeps a write-ahead log would carry that log beside it.
        copy.execute("PRAGMA journal_mode=DELETE")
      checkSQLite(partial, version)
    os.replace(partial, path)
  finally:
    for left in (partial, partial.with_name(partial.name + "-wal"), partial.with_name(partial.name + "-shm")):
      left.unlink(missing_ok=True)
  digest = _digest(path)
  path.with_name(path.name + ".sha256").write_text(f"{digest} *{path.name}\n", encoding="ascii", newline="\n")
  return Backup(path=str(path), madeAt=_momentOf(path), sizeBytes=path.stat().st_size, sha256=digest)


def _postgreSQLTool(name: str, location: str, arguments: list[str]) -> None:
  """Run one of PostgreSQL's own programs on the store, its password out of sight of other users of the machine."""
  program = shutil.which(name)
  if program is None:
    raise StoreError(f"PostgreSQL's {name} is not on this machine's PATH; it comes with PostgreSQL's client programs")
  url = make_url(location)
  environment = dict(os.environ, PGPASSWORD=url.password or "")
  connection = ["--host", url.host or "localhost", "--port", str(url.port or 5432), "--username", url.username or "", "--dbname", url.database]
  done = subprocess.run([program, "--no-password", *connection, *arguments], capture_output=True, text=True, env=environment)
  if done.returncode != 0:
    raise StoreError(f"{name} failed: {done.stderr.strip().splitlines()[-1] if done.stderr.strip() else done.returncode}")


def _dumpPostgreSQL(location: str, path: Path) -> None:
  _postgreSQLTool("pg_dump", location, ["--format", "custom", "--no-owner", "--file", str(path)])
  listing = subprocess.run([shutil.which("pg_restore") or "pg_restore", "--list", str(path)], capture_output=True, text=True)
  if listing.returncode != 0 or "storeVersion" not in listing.stdout:
    raise StoreError("the dump could not be read back")


def backupsIn(folder: Path) -> list[Backup]:
  """The backups in a folder, the newest first."""
  if not folder.is_dir():
    return []
  found = []
  for path in folder.iterdir():
    beside = path.with_name(path.name + ".sha256")
    if _made.fullmatch(path.name) and beside.exists():
      found.append(Backup(path=str(path), madeAt=_momentOf(path), sizeBytes=path.stat().st_size, sha256=beside.read_text(encoding="ascii").split()[0]))
  return sorted(found, key=lambda backup: backup.madeAt, reverse=True)


def removeOldBackups(folder: Path, keep: int) -> list[Backup]:
  """Take away all but the newest `keep` backups of a folder; those that went."""
  going = backupsIn(folder)[keep:]
  for backup in going:
    path = Path(backup.path)
    path.unlink()
    path.with_name(path.name + ".sha256").unlink(missing_ok=True)
  return going


def restoreBackup(backup: Path, location: str) -> int:
  """Put a backup's store at a new location, after checking it against its SHA-256 and by reading it; its store version."""
  if not backup.is_file():
    raise StoreError(f"there is no backup '{backup}'")
  beside = backup.with_name(backup.name + ".sha256")
  if beside.exists() and beside.read_text(encoding="ascii").split()[0] != _digest(backup):
    raise StoreError(f"backup '{backup}' is not the file it was when it was made: its SHA-256 differs")
  if isDatabaseURL(location):
    _postgreSQLTool("pg_restore", location, ["--exit-on-error", "--single-transaction", "--no-owner", str(backup)])
    return storeVersion
  target = Path(location)
  if target.exists():
    raise StoreError(f"'{location}' exists; a backup is restored to a new place, never over a store")
  version = checkSQLite(backup, None)
  shutil.copyfile(backup, target)
  checkSQLite(target, version)
  return version
