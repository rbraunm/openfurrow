# SPDX-License-Identifier: Apache-2.0
"""The API's end of a trial's life: closing it, reopening it, putting it in the archive and taking it out."""

from __future__ import annotations

import datetime

from flask import Flask, Response, request
from pydantic import BaseModel, ConfigDict, Field

from openfurrow.workspace import Workspace


class Closing(BaseModel):
  """The day a trial was closed, and the consequences of closing it that are confirmed."""

  model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

  closedOn: datetime.date
  confirm: list[str] = Field(default_factory=list)


class Archiving(BaseModel):
  """Where what belongs to the trial is held, now that its record is in the archive."""

  model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

  rawDataAt: str = Field(min_length=1)
  reportAt: str = ""
  alsoHeld: str = ""


class TakingOut(BaseModel):
  """Why a trial comes out of the archive."""

  model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

  reason: str = Field(min_length=1)


def registerLifecycleRoutes(application: Flask, workspace: Workspace, answer) -> None:
  @application.post("/api/v1/trials/<trialCode>/closed")
  def closeTrial(trialCode: str) -> Response:
    asked = Closing.model_validate_json(request.get_data())
    workspace.closeTrial(trialCode, asked.closedOn, frozenset(asked.confirm))
    return answer({"trialCode": trialCode, "closedOn": asked.closedOn})

  @application.delete("/api/v1/trials/<trialCode>/closed")
  def reopenTrial(trialCode: str) -> Response:
    workspace.reopenTrial(trialCode)
    return answer({"trialCode": trialCode, "closedOn": None})

  @application.post("/api/v1/trials/<trialCode>/archive")
  def archiveTrial(trialCode: str) -> Response:
    asked = Archiving.model_validate_json(request.get_data())
    return answer(workspace.archiveTrial(trialCode, asked.rawDataAt, asked.reportAt, asked.alsoHeld), 201)

  @application.delete("/api/v1/trials/<trialCode>/archive")
  def takeOutOfArchive(trialCode: str) -> Response:
    asked = TakingOut.model_validate_json(request.get_data())
    return answer(workspace.takeOutOfArchive(trialCode, asked.reason))
