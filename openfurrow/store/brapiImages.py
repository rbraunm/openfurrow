# SPDX-License-Identifier: Apache-2.0
"""Images a BrAPI client announced, and the attachment that holds the bytes once they come."""

from __future__ import annotations

import datetime

from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from openfurrow.received import Importer
from openfurrow.store.database import BrAPIImageRow, NotFoundError, TrialRow
from openfurrow.store.tasks import aware, stored


class BrAPIImage(BaseModel):
  """What a client said of a picture; `attachmentID` is there once its bytes have come."""

  model_config = ConfigDict(extra="forbid")

  imageID: int
  trialCode: str
  plotNumber: int | None
  subsample: int | None
  observationDbIds: list[str]
  fileName: str
  description: str
  takenAt: str | None
  attachmentID: int | None
  addedBy: Importer
  addedAt: datetime.datetime


def _image(row: BrAPIImageRow) -> BrAPIImage:
  return BrAPIImage(
    imageID=row.imageID, trialCode=row.trialCode, plotNumber=row.plotNumber, subsample=row.subsample, observationDbIds=[one for one in (row.observationDbIds or "").split(" ") if one],
    fileName=row.fileName, description=row.description, takenAt=row.takenAt, attachmentID=row.attachmentID, addedBy=Importer(kind=row.addedByKind, name=row.addedByName), addedAt=aware(row.addedAt))


def addImage(session: Session, trialCode: str, image: BrAPIImage) -> BrAPIImage:
  if session.get(TrialRow, trialCode) is None:
    raise NotFoundError(f"trial '{trialCode}' not found")
  row = BrAPIImageRow(
    trialCode=trialCode, plotNumber=image.plotNumber, subsample=image.subsample, observationDbIds=" ".join(image.observationDbIds), fileName=image.fileName, description=image.description,
    takenAt=image.takenAt, attachmentID=image.attachmentID, addedByKind=image.addedBy.kind.value, addedByName=image.addedBy.name, addedAt=stored(image.addedAt))
  session.add(row)
  session.flush()
  return _image(row)


def listImages(session: Session, trialCode: str) -> list[BrAPIImage]:
  """A trial's images in the order they were announced."""
  return [_image(row) for row in session.execute(select(BrAPIImageRow).where(BrAPIImageRow.trialCode == trialCode).order_by(BrAPIImageRow.imageID)).scalars()]


def imageOf(session: Session, trialCode: str, imageID: int) -> BrAPIImage:
  row = session.get(BrAPIImageRow, imageID)
  if row is None or row.trialCode != trialCode:
    raise NotFoundError(f"trial '{trialCode}' has no image {imageID}")
  return _image(row)


def changeImage(session: Session, trialCode: str, imageID: int, changed: dict) -> BrAPIImage:
  """What a client says of an image afterwards; the bytes themselves are an attachment and never change."""
  row = session.get(BrAPIImageRow, imageID)
  if row is None or row.trialCode != trialCode:
    raise NotFoundError(f"trial '{trialCode}' has no image {imageID}")
  for name, value in changed.items():
    setattr(row, name, " ".join(value) if name == "observationDbIds" else value)
  session.flush()
  return _image(row)
