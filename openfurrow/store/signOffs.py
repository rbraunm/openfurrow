# SPDX-License-Identifier: Apache-2.0
"""That someone answerable has looked over an assessment's values and stands by them, as they were then."""

from __future__ import annotations

import datetime
import hashlib
import json
from collections.abc import Sequence

from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from openfurrow.identity.model import Actor
from openfurrow.schema.observation import Observation
from openfurrow.store.database import SignOffRow


class SignOff(BaseModel):
  """Who signed an assessment off and when, and the digest of the values it had."""

  model_config = ConfigDict(extra="forbid")

  assessmentCode: str
  signedAt: str
  signedByKind: str
  signedByName: str | None
  valuesDigest: str
  note: str = ""


def digestOf(assessmentCode: str, observations: Sequence[Observation]) -> str:
  """A SHA-256 over an assessment's values; any change, removal or addition gives another."""
  own = sorted((one.plotNumber, one.subsample or 0, one.value if isinstance(one.value, str) or one.value is None else float(one.value))
               for one in observations if one.assessmentCode == assessmentCode)
  return hashlib.sha256(json.dumps(own).encode("utf-8")).hexdigest()


def signOffs(session: Session, trialCode: str) -> list[SignOff]:
  """Every sign-off of a trial, the oldest first."""
  rows = session.scalars(select(SignOffRow).where(SignOffRow.trialCode == trialCode).order_by(SignOffRow.signOffID))
  return [SignOff(assessmentCode=row.assessmentCode, signedAt=row.signedAt.replace(tzinfo=datetime.UTC).isoformat(), signedByKind=row.signedByKind,
                  signedByName=row.signedByName, valuesDigest=row.valuesDigest, note=row.note) for row in rows]


def addSignOff(session: Session, trialCode: str, assessmentCode: str, digest: str, note: str, actor: Actor, at: datetime.datetime) -> None:
  restoreSignOff(session, trialCode, SignOff(assessmentCode=assessmentCode, signedAt=at.isoformat(), signedByKind=actor.kind.value, signedByName=actor.userName,
                                             valuesDigest=digest, note=note))


def restoreSignOff(session: Session, trialCode: str, signOff: SignOff) -> None:
  """Record a sign-off as it was given, here or in the store a bundle comes from."""
  moment = datetime.datetime.fromisoformat(signOff.signedAt).astimezone(datetime.UTC).replace(tzinfo=None)
  session.add(SignOffRow(trialCode=trialCode, assessmentCode=signOff.assessmentCode, signedAt=moment, signedByKind=signOff.signedByKind,
                         signedByName=signOff.signedByName, valuesDigest=signOff.valuesDigest, note=signOff.note))
  session.flush()
