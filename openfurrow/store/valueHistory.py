# SPDX-License-Identifier: Apache-2.0
"""Every value a plot has had, beside the record: outside the trial's document and its content hash."""

from __future__ import annotations

import datetime

from sqlalchemy import func, insert, select
from sqlalchemy.orm import Session

from openfurrow.identity.model import Actor
from openfurrow.schema.observation import Observation
from openfurrow.schema.valueRecord import Circumstance, ValueRevision, ValueSource
from openfurrow.store.database import ObservationRevisionRow
from openfurrow.store.tasks import stored

ValueKey = tuple[int, str, int | None]


def _split(value: float | str | None) -> tuple[float | None, str | None]:
  return (None, value) if isinstance(value, str) else (value, None)


def writeRevisions(
  session: Session, trialCode: str, observations: list[Observation], removed: list[ValueKey], actor: Actor, source: ValueSource,
  at: datetime.datetime, reason: str | None = None, circumstances: dict[ValueKey, Circumstance] | None = None,
) -> None:
  """Add the next revision of each value given and of each removed."""
  latest = dict(session.execute(
    select(
      func.concat(ObservationRevisionRow.plotNumber, "|", ObservationRevisionRow.assessmentCode, "|", ObservationRevisionRow.subsample),
      func.max(ObservationRevisionRow.revision),
    ).where(ObservationRevisionRow.trialCode == trialCode)
    .group_by(ObservationRevisionRow.plotNumber, ObservationRevisionRow.assessmentCode, ObservationRevisionRow.subsample)
  ).all())
  states = [((o.plotNumber, o.assessmentCode, o.subsample), o) for o in observations] + [(key, None) for key in removed]
  written = []
  for key, observation in states:
    plotNumber, assessmentCode, subsample = key
    numericValue, textValue = _split(observation.value if observation is not None else None)
    own = (circumstances or {}).get(key) or Circumstance()
    written.append({
      "trialCode": trialCode, "plotNumber": plotNumber, "assessmentCode": assessmentCode, "subsample": subsample or 0,
      "revision": latest.get(f"{plotNumber}|{assessmentCode}|{subsample or 0}", 0) + 1,
      "numericValue": numericValue, "textValue": textValue, "removed": observation is None,
      "outOfRangeConfirmed": observation is not None and observation.outOfRangeConfirmed,
      "recordedAt": stored(at), "actorKind": actor.kind.value, "actorName": actor.name, "surface": actor.surface,
      "source": source.value, "reason": reason, "observedAt": own.observedAt, "observedBy": own.observedBy,
      "observedWhere": own.observedWhere,
    })
  if written:
    # A revision is written once and read back by its own queries: the rows go in together, without the session making an object of each.
    session.execute(insert(ObservationRevisionRow), written)
  session.flush()


def restoreRevisions(session: Session, trialCode: str, held: list[ValueRevision]) -> None:
  """The revisions a bundle carries, each as it was recorded."""
  for one in held:
    numericValue, textValue = _split(one.value)
    session.add(ObservationRevisionRow(
      trialCode=trialCode, plotNumber=one.plotNumber, assessmentCode=one.assessmentCode, subsample=one.subsample or 0,
      revision=one.revision, numericValue=numericValue, textValue=textValue, removed=one.removed,
      outOfRangeConfirmed=one.outOfRangeConfirmed, recordedAt=stored(datetime.datetime.fromisoformat(one.recordedAt)),
      actorKind=one.actorKind, actorName=one.actorName, surface=one.surface, source=one.source.value, reason=one.reason,
      observedAt=one.observedAt, observedBy=one.observedBy, observedWhere=one.observedWhere,
    ))
  session.flush()


def revisions(
  session: Session, trialCode: str, assessmentCode: str | None = None, plotNumber: int | None = None,
) -> list[ValueRevision]:
  """A trial's value revisions, by plot, assessment and subsample, the first state first."""
  row = ObservationRevisionRow
  query = select(row).where(row.trialCode == trialCode).order_by(row.plotNumber, row.assessmentCode, row.subsample, row.revision)
  if assessmentCode is not None:
    query = query.where(row.assessmentCode == assessmentCode)
  if plotNumber is not None:
    query = query.where(row.plotNumber == plotNumber)
  return [
    ValueRevision(
      plotNumber=held.plotNumber, assessmentCode=held.assessmentCode, subsample=held.subsample or None, revision=held.revision,
      value=held.numericValue if held.textValue is None else held.textValue, removed=held.removed,
      outOfRangeConfirmed=held.outOfRangeConfirmed, recordedAt=held.recordedAt.isoformat(timespec="seconds") + "Z",
      actorKind=held.actorKind, actorName=held.actorName, surface=held.surface, source=ValueSource(held.source), reason=held.reason,
      observedAt=held.observedAt, observedBy=held.observedBy, observedWhere=held.observedWhere,
    )
    for held in session.execute(query).scalars().all()
  ]
