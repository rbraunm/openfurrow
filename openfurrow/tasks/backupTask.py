# SPDX-License-Identifier: Apache-2.0
"""The kind `backup`: copy the store while it is in use, check the copy, and keep the newest few."""

from __future__ import annotations

import datetime
import os
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from openfurrow.store.backup import backupFolderName, makeBackup, removeOldBackups
from openfurrow.store.database import isDatabaseURL
from openfurrow.tasks.model import RunContext, TaskError, TaskKind


class BackupParameters(BaseModel):
  model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

  folder: str | None = Field(default=None, description="Where backups are kept; beside the store in 'backups' unless given.")
  keep: int = Field(default=14, ge=1, le=3650, description="How many backups are kept; the oldest go first.")


def folderFor(location: str, folder: str | None) -> Path:
  if folder is not None:
    return Path(folder)
  if isDatabaseURL(location):
    raise TaskError("a PostgreSQL store has no folder to keep backups beside: name one in the task's parameters")
  return Path(location).resolve().parent / backupFolderName


def _run(context: RunContext, parameters: BackupParameters) -> str:
  location = os.environ["OPENFURROW_STORE"]
  folder = folderFor(location, parameters.folder)
  made = makeBackup(location, folder, datetime.datetime.now(datetime.UTC))
  context.logger.info("wrote %s (%s bytes, SHA-256 %s) and read it back whole", made.path, made.sizeBytes, made.sha256)
  gone = removeOldBackups(folder, parameters.keep)
  for backup in gone:
    context.logger.info("removed %s", backup.path)
  return f"backed up {made.sizeBytes} bytes to {Path(made.path).name}; {len(gone)} old backup(s) removed"


backup = TaskKind("backup", BackupParameters, "20 2 * * *", 3600, _run)
