# SPDX-License-Identifier: Apache-2.0
"""A trial's samples and the submissions that carried them, in the store."""

from __future__ import annotations

import json

from sqlalchemy import select
from sqlalchemy.orm import Session

from openfurrow.schema.quantity import Quantity
from openfurrow.schema.sample import Sample, Submission
from openfurrow.store.database import SampleRow, StoreError, SubmissionRow, TrialNotFoundError, TrialRow


def _sampleColumns(sample: Sample) -> dict:
  amount = sample.amount
  return {
    "plotNumber": sample.plotNumber,
    "subsample": sample.subsample,
    "material": sample.material,
    "takenOn": sample.takenOn,
    "takenBy": sample.takenBy,
    "amountValue": None if amount is None else amount.value,
    "amountUnit": None if amount is None else amount.unit,
    "storage": sample.storage,
    "assessmentCodes": json.dumps(sample.assessmentCodes),
    "note": sample.note,
  }


def _sampleFrom(row: SampleRow) -> Sample:
  return Sample(
    sampleCode=row.sampleCode,
    plotNumber=row.plotNumber,
    subsample=row.subsample,
    material=row.material,
    takenOn=row.takenOn,
    takenBy=row.takenBy,
    amount=None if row.amountValue is None else Quantity(value=row.amountValue, unit=row.amountUnit),
    storage=row.storage,
    assessmentCodes=json.loads(row.assessmentCodes),
    note=row.note,
  )


def _submissionColumns(submission: Submission) -> dict:
  return {
    "laboratory": submission.laboratory,
    "sentOn": submission.sentOn,
    "sentBy": submission.sentBy,
    "consignment": submission.consignment,
    "sampleCodes": json.dumps(submission.sampleCodes),
    "receivedOn": submission.receivedOn,
    "reportedOn": submission.reportedOn,
    "reportReference": submission.reportReference,
  }


def _submissionFrom(row: SubmissionRow) -> Submission:
  return Submission(
    submissionCode=row.submissionCode,
    laboratory=row.laboratory,
    sentOn=row.sentOn,
    sentBy=row.sentBy,
    consignment=row.consignment,
    sampleCodes=json.loads(row.sampleCodes),
    receivedOn=row.receivedOn,
    reportedOn=row.reportedOn,
    reportReference=row.reportReference,
  )


def _trialIsThere(session: Session, trialCode: str) -> None:
  if session.get(TrialRow, trialCode) is None:
    raise TrialNotFoundError(f"trial '{trialCode}' not found")


def loadSamples(session: Session, trialCode: str) -> list[Sample]:
  """A trial's samples, by the day they were taken and then by their code."""
  _trialIsThere(session, trialCode)
  rows = session.execute(
    select(SampleRow).where(SampleRow.trialCode == trialCode).order_by(SampleRow.takenOn, SampleRow.sampleCode)
  ).scalars().all()
  return [_sampleFrom(row) for row in rows]


def loadSubmissions(session: Session, trialCode: str) -> list[Submission]:
  """A trial's submissions, by the day they were sent and then by their code."""
  _trialIsThere(session, trialCode)
  rows = session.execute(
    select(SubmissionRow).where(SubmissionRow.trialCode == trialCode).order_by(SubmissionRow.sentOn, SubmissionRow.submissionCode)
  ).scalars().all()
  return [_submissionFrom(row) for row in rows]


def saveSamples(session: Session, trialCode: str, samples: list[Sample]) -> None:
  """Persist samples of an existing trial that holds none of their codes yet."""
  if session.get(TrialRow, trialCode) is None:
    raise TrialNotFoundError(f"trial '{trialCode}' not found; save the package first")
  for sample in samples:
    if session.get(SampleRow, (trialCode, sample.sampleCode)) is not None:
      raise StoreError(f"trial '{trialCode}' already holds a sample '{sample.sampleCode}'")
    session.add(SampleRow(trialCode=trialCode, sampleCode=sample.sampleCode, **_sampleColumns(sample)))
  session.flush()


def saveSubmissions(session: Session, trialCode: str, submissions: list[Submission]) -> None:
  """Persist submissions of an existing trial that holds none of their codes yet."""
  if session.get(TrialRow, trialCode) is None:
    raise TrialNotFoundError(f"trial '{trialCode}' not found; save the package first")
  for submission in submissions:
    if session.get(SubmissionRow, (trialCode, submission.submissionCode)) is not None:
      raise StoreError(f"trial '{trialCode}' already holds a submission '{submission.submissionCode}'")
    session.add(SubmissionRow(trialCode=trialCode, submissionCode=submission.submissionCode, **_submissionColumns(submission)))
  session.flush()


def replaceSample(session: Session, trialCode: str, sample: Sample) -> None:
  """Write a stored sample as it now stands."""
  row = session.get(SampleRow, (trialCode, sample.sampleCode))
  if row is None:
    raise StoreError(f"trial '{trialCode}' holds no sample '{sample.sampleCode}'")
  for columnName, value in _sampleColumns(sample).items():
    setattr(row, columnName, value)
  session.flush()


def replaceSubmission(session: Session, trialCode: str, submission: Submission) -> None:
  """Write a stored submission as it now stands: sent, received or reported."""
  row = session.get(SubmissionRow, (trialCode, submission.submissionCode))
  if row is None:
    raise StoreError(f"trial '{trialCode}' holds no submission '{submission.submissionCode}'")
  for columnName, value in _submissionColumns(submission).items():
    setattr(row, columnName, value)
  session.flush()
