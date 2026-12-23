# SPDX-License-Identifier: Apache-2.0
"""The HTTP API of a trial's deviations."""

from __future__ import annotations

import json
from collections.abc import Callable

from flask import Flask, Response, request
from pydantic import ValidationError

from openfurrow.schema.deviation import factsFrom, withdrawalFrom
from openfurrow.schema.plotNote import PlotNoteError, PlotNoteFacts
from openfurrow.workspace import DeviationError, Workspace


def _stated() -> dict:
  try:
    stated = json.loads(request.get_data())
  except (UnicodeDecodeError, json.JSONDecodeError) as error:
    raise DeviationError(f"the request body is not JSON: {error}") from error
  if not isinstance(stated, dict):
    raise DeviationError("the request body is a JSON object stating the deviation")
  return stated


def registerDeviationRoutes(application: Flask, workspace: Workspace, jsonOf: Callable[..., Response]) -> None:
  """Add the deviation routes to the API; `jsonOf` serializes a payload as the API does."""

  def answer(trialCode: str, deviation, status: int = 200) -> Response:
    return jsonOf({"trialCode": trialCode, "deviation": deviation,
                   "contentHash": workspace.contentHashFor(trialCode)}, status)

  @application.get("/api/v1/trials/<trialCode>/deviations")
  def listDeviations(trialCode: str) -> Response:
    return jsonOf(workspace.deviations(trialCode))

  @application.get("/api/v1/trials/<trialCode>/notes")
  def listPlotNotes(trialCode: str) -> Response:
    return jsonOf(workspace.plotNotes(trialCode))

  @application.post("/api/v1/trials/<trialCode>/notes")
  def recordPlotNote(trialCode: str) -> Response:
    try:
      facts = PlotNoteFacts.model_validate(_stated())
    except ValidationError as error:
      raise PlotNoteError(error.errors()[0]["msg"]) from error
    return jsonOf({"trialCode": trialCode, "note": workspace.recordPlotNote(trialCode, facts)}, 201)

  @application.post("/api/v1/trials/<trialCode>/deviations")
  def recordDeviation(trialCode: str) -> Response:
    return answer(trialCode, workspace.recordDeviation(trialCode, factsFrom(_stated())), 201)

  @application.put("/api/v1/trials/<trialCode>/deviations/<int:number>")
  def changeDeviation(trialCode: str, number: int) -> Response:
    return answer(trialCode, workspace.changeDeviation(trialCode, number, factsFrom(_stated())))

  @application.post("/api/v1/trials/<trialCode>/deviations/<int:number>/withdrawal")
  def withdrawDeviation(trialCode: str, number: int) -> Response:
    return answer(trialCode, workspace.withdrawDeviation(trialCode, number, withdrawalFrom(_stated())))
