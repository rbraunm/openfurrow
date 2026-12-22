# SPDX-License-Identifier: Apache-2.0
"""A file between its preview and its import: kept here, not in the browser, for whoever uploaded it and a short while."""

from __future__ import annotations

import datetime
import hashlib
import secrets

from sqlalchemy import delete
from sqlalchemy.orm import Session

from openfurrow.identity.model import Actor
from openfurrow.store.database import NotFoundError, StagedUploadRow
from openfurrow.store.identity import now

stagedHours = 2


def _hashed(key: str) -> str:
  return hashlib.sha256(key.encode("utf-8")).hexdigest()


def stage(session: Session, trialCode: str, actor: Actor, fileName: str, content: bytes) -> str:
  """Keep an upload and return the key its preview carries; uploads nobody came back for go at the same time."""
  session.execute(delete(StagedUploadRow).where(StagedUploadRow.expiresAt < now()))
  key = secrets.token_urlsafe(32)
  session.add(StagedUploadRow(
    keyHash=_hashed(key), trialCode=trialCode, actorKind=actor.kind.value, actorName=actor.name, fileName=fileName,
    content=content, expiresAt=now() + datetime.timedelta(hours=stagedHours)))
  session.flush()
  return key


def staged(session: Session, trialCode: str, actor: Actor, key: str) -> tuple[str, bytes]:
  """The name and bytes of an upload its uploader previews."""
  row = session.get(StagedUploadRow, _hashed(key))
  if row is None or row.expiresAt < now() or (row.trialCode, row.actorKind, row.actorName) != (trialCode, actor.kind.value, actor.name):
    raise NotFoundError("the uploaded file is no longer held; choose it again")
  return row.fileName, row.content


def discard(session: Session, key: str) -> None:
  session.execute(delete(StagedUploadRow).where(StagedUploadRow.keyHash == _hashed(key)))
