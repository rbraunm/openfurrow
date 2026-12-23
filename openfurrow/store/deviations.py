# SPDX-License-Identifier: Apache-2.0
"""A trial's deviations in the store."""

from __future__ import annotations

import json

from sqlalchemy import select
from sqlalchemy.orm import Session

from openfurrow.schema.deviation import (
  AnalysisConsequence,
  Deviation,
  DeviationExtent,
  DeviationKind,
  Withdrawal,
)
from openfurrow.store.database import DeviationRow, NumberTakenError, StoreError, TrialNotFoundError, TrialRow


def _columns(deviation: Deviation) -> dict:
  withdrawal = deviation.withdrawal
  return {
    "kind": deviation.kind.value,
    "noticedOn": deviation.noticedOn,
    "noticedBy": deviation.noticedBy,
    "description": deviation.description,
    "extent": deviation.extent.value,
    "blocks": json.dumps(deviation.blocks),
    "plotNumbers": json.dumps(deviation.plotNumbers),
    "applicationCode": deviation.applicationCode,
    "assessmentCode": deviation.assessmentCode,
    "appliedTreatmentCode": deviation.appliedTreatmentCode,
    "consequence": deviation.consequence.value,
    "excludedFrom": deviation.excludedFrom,
    "excludedAssessmentCodes": json.dumps(deviation.excludedAssessmentCodes),
    "withdrawnOn": None if withdrawal is None else withdrawal.withdrawnOn,
    "withdrawnBy": None if withdrawal is None else withdrawal.withdrawnBy,
    "withdrawalReason": None if withdrawal is None else withdrawal.reason,
  }


def _deviationFrom(row: DeviationRow) -> Deviation:
  return Deviation(
    number=row.number,
    kind=DeviationKind(row.kind),
    noticedOn=row.noticedOn,
    noticedBy=row.noticedBy,
    description=row.description,
    extent=DeviationExtent(row.extent),
    blocks=json.loads(row.blocks),
    plotNumbers=json.loads(row.plotNumbers),
    applicationCode=row.applicationCode,
    assessmentCode=row.assessmentCode,
    appliedTreatmentCode=row.appliedTreatmentCode,
    consequence=AnalysisConsequence(row.consequence),
    excludedFrom=row.excludedFrom,
    excludedAssessmentCodes=json.loads(row.excludedAssessmentCodes),
    withdrawal=None if row.withdrawnOn is None else Withdrawal(
      withdrawnOn=row.withdrawnOn, withdrawnBy=row.withdrawnBy, reason=row.withdrawalReason,
    ),
  )


def loadDeviations(session: Session, trialCode: str) -> list[Deviation]:
  """A trial's deviations in the order they were recorded."""
  if session.get(TrialRow, trialCode) is None:
    raise TrialNotFoundError(f"trial '{trialCode}' not found")
  rows = session.execute(
    select(DeviationRow).where(DeviationRow.trialCode == trialCode).order_by(DeviationRow.number)
  ).scalars().all()
  return [_deviationFrom(row) for row in rows]


def saveDeviations(session: Session, trialCode: str, deviations: list[Deviation]) -> None:
  """Persist deviations of an existing trial that holds none of their numbers yet."""
  if session.get(TrialRow, trialCode) is None:
    raise TrialNotFoundError(f"trial '{trialCode}' not found; save the package first")
  for deviation in deviations:
    if session.get(DeviationRow, (trialCode, deviation.number)) is not None:
      raise NumberTakenError(f"trial '{trialCode}' already holds a deviation {deviation.number}")
    session.add(DeviationRow(trialCode=trialCode, number=deviation.number, **_columns(deviation)))
  session.flush()


def replaceDeviation(session: Session, trialCode: str, deviation: Deviation) -> None:
  """Write a stored deviation as it now stands: changed, or withdrawn."""
  row = session.get(DeviationRow, (trialCode, deviation.number))
  if row is None:
    raise StoreError(f"trial '{trialCode}' holds no deviation {deviation.number}")
  for column, value in _columns(deviation).items():
    setattr(row, column, value)
  session.flush()
