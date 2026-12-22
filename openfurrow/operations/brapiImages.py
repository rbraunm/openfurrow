# SPDX-License-Identifier: Apache-2.0
"""Pictures over BrAPI: a client announces one, sends its bytes, and they are kept as an attachment of the plot."""

from __future__ import annotations

from typing import Any

from openfurrow.attachments import mediaTypeOf, shownTypes
from openfurrow.identity.model import Permission
from openfurrow.interop import brapi
from openfurrow.interop.brapi import BrAPIError
from openfurrow.received import Importer
from openfurrow.store import brapiImages as kept
from openfurrow.store.brapiImages import BrAPIImage
from openfurrow.store.database import NotFoundError, StoreError
from openfurrow.store.repository import loadCheckPlots, loadLayout

longestDescription = 1000


def _text(given: Any, name: str, longest: int = 300) -> str:
  if given is None:
    return ""
  if not isinstance(given, str) or len(given) > longest:
    raise BrAPIError(f"an image's {name} is text of at most {longest} characters")
  return given.strip()


class BrAPIImageOperations:
  def _imagePlace(self, dbID: str | None, number: str) -> tuple[str, int | None, int | None]:
    """The trial, plot and subsample an image belongs to; a picture of the whole trial names no unit."""
    if dbID is None:
      raise BrAPIError(f"image {number}: a picture names the observationUnitDbId of the plot it shows")
    place = brapi.unitOf(dbID)
    if place is None:
      raise BrAPIError(f"image {number}: '{dbID}' is no observationUnitDbId")
    return place

  def brapiAddImages(self, given: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Announce pictures: what each shows and where, before its bytes come."""
    written = []
    for number, one in enumerate(given, start=1):
      if not isinstance(one, dict):
        raise BrAPIError(f"image {number}: an image is a JSON object")
      trialCode, plotNumber, subsample = self._imagePlace(one.get("observationUnitDbId"), str(number))
      scope = f"trial:{trialCode}"
      with self._acting(Permission.enterValues, scope) as session:
        plots = {plot.plotNumber for plot in [*loadLayout(session, trialCode), *loadCheckPlots(session, trialCode)]}
        if plotNumber not in plots:
          raise BrAPIError(f"image {number}: trial '{trialCode}' has no plot {plotNumber}")
        image = kept.addImage(session, trialCode, BrAPIImage(
          imageID=0, trialCode=trialCode, plotNumber=plotNumber, subsample=subsample,
          observationDbIds=[_text(held, "observationDbId") for held in one.get("observationDbIds") or []],
          fileName=_text(one.get("imageFileName"), "imageFileName") or f"plot{plotNumber}.jpg", description=_text(one.get("description"), "description", longestDescription),
          takenAt=_text(one.get("imageTimeStamp"), "imageTimeStamp") or None, attachmentID=None, addedBy=Importer(kind=self.actor.kind, name=self.actor.name), addedAt=self._clock()))
        self._audit(session, "brapi.image.announce", scope, {"image": image.imageID, "plot": plotNumber, "fileName": image.fileName})
      written.append(self.brapiImageRecord(trialCode, image.imageID))
    return written

  def brapiSetImageContent(self, dbID: str, content: bytes) -> dict[str, Any]:
    """The bytes of an announced picture, kept as an attachment of its plot; a picture is sent once."""
    trialCode, imageID = self._imageNamed(dbID)
    mediaType = mediaTypeOf(content)
    if mediaType not in shownTypes:
      raise BrAPIError(f"image '{dbID}': its bytes are no picture this server shows ({', '.join(sorted(shownTypes))})")
    with self._acting(Permission.enterValues, f"trial:{trialCode}") as session:
      image = kept.imageOf(session, trialCode, imageID)
      if image.attachmentID is not None:
        raise BrAPIError(f"image '{dbID}' already has its bytes; a picture is sent once")
    attachment = self.addAttachment(trialCode, image.fileName, content, caption=image.description, plotNumber=image.plotNumber)
    with self._acting(Permission.enterValues, f"trial:{trialCode}") as session:
      kept.changeImage(session, trialCode, imageID, {"attachmentID": attachment.attachmentID})
    return self.brapiImageRecord(trialCode, imageID)

  def brapiChangeImage(self, dbID: str, given: dict[str, Any]) -> dict[str, Any]:
    """What a client says of a picture afterwards; its bytes and the plot it shows stay as they were."""
    trialCode, imageID = self._imageNamed(dbID)
    changed: dict[str, Any] = {}
    if "description" in given:
      changed["description"] = _text(given.get("description"), "description", longestDescription)
    if "imageFileName" in given:
      changed["fileName"] = _text(given.get("imageFileName"), "imageFileName") or "picture.jpg"
    if "imageTimeStamp" in given:
      changed["takenAt"] = _text(given.get("imageTimeStamp"), "imageTimeStamp") or None
    if "observationDbIds" in given:
      changed["observationDbIds"] = [_text(one, "observationDbId") for one in given.get("observationDbIds") or []]
    with self._acting(Permission.enterValues, f"trial:{trialCode}") as session:
      kept.changeImage(session, trialCode, imageID, changed)
      self._audit(session, "brapi.image.change", f"trial:{trialCode}", {"image": imageID, "changed": sorted(changed)})
    return self.brapiImageRecord(trialCode, imageID)

  def brapiImageRecord(self, trialCode: str, imageID: int) -> dict[str, Any]:
    with self._acting(Permission.view, f"trial:{trialCode}") as session:
      image = kept.imageOf(session, trialCode, imageID)
    return brapi.imageRecord(image, self._brapiStudyFor(trialCode), self._imageBytes(image))

  def brapiImages(self, trialCode: str | None = None) -> list[dict[str, Any]]:
    """Every picture of the trials the actor may see, or of one of them."""
    found = []
    for entry in self.trialList():
      if trialCode is not None and entry.trialCode != trialCode:
        continue
      with self._acting(Permission.view, f"trial:{entry.trialCode}") as session:
        images = kept.listImages(session, entry.trialCode)
      study = self._brapiStudyFor(entry.trialCode)
      found += [brapi.imageRecord(one, study, self._imageBytes(one)) for one in images]
    return found

  def brapiImageContent(self, dbID: str) -> tuple[bytes, str]:
    """The bytes of a picture and what kind they are."""
    trialCode, imageID = self._imageNamed(dbID)
    with self._acting(Permission.view, f"trial:{trialCode}") as session:
      image = kept.imageOf(session, trialCode, imageID)
    if image.attachmentID is None:
      raise NotFoundError(f"image '{dbID}' has no bytes yet")
    attachment, content = self.attachment(trialCode, image.attachmentID)
    return content, attachment.mediaType

  def _imageBytes(self, image: BrAPIImage) -> tuple[int, str] | None:
    if image.attachmentID is None:
      return None
    try:
      attachment, _ = self.attachment(image.trialCode, image.attachmentID)
    except (NotFoundError, StoreError):
      return None
    return attachment.sizeBytes, attachment.mediaType

  def _imageNamed(self, dbID: str) -> tuple[str, int]:
    found = brapi.imageOf(dbID)
    if found is None:
      raise NotFoundError(f"there is no imageDbId '{dbID}'")
    return found
