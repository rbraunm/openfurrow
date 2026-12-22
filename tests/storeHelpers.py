# SPDX-License-Identifier: Apache-2.0
"""A place for test trials in the default hierarchy."""

from openfurrow.identity.model import Actor
from openfurrow import Workspace

standardPath = "station/trials/study"


def standardStudy(workspace: Workspace) -> str:
  existing = {place.path for place in workspace.places()}
  parent = None
  for code, name in (("station", "Research station"), ("trials", "Trials"), ("study", "Study")):
    path = code if parent is None else f"{parent}/{code}"
    if path not in existing:
      workspace.addPlace(parent, code, name)
    parent = path
  return standardPath


def standardStudyAt(location: str) -> str:
  return standardStudy(Workspace.create(location))


def uploaded(workspace, trialCode: str, fileName: str, data: bytes) -> str:
  """The key a preview page carries for a file uploaded in a browser without sign-in."""
  return workspace.actingAs(Actor.everyone("web")).stageUpload(trialCode, fileName, data)
