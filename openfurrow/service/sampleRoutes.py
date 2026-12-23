# SPDX-License-Identifier: Apache-2.0
"""The HTTP API of a trial's samples and the laboratories they went to."""

from __future__ import annotations

import datetime
import json
from collections.abc import Callable

from flask import Flask, Response, request

from openfurrow.schema.sample import SampleError, sampleFrom, submissionFrom
from openfurrow.workspace import Workspace


def _body() -> object:
  try:
    return json.loads(request.get_data())
  except (UnicodeDecodeError, json.JSONDecodeError) as error:
    raise SampleError(f"the request body is not JSON: {error}") from error


def _stated() -> dict:
  stated = _body()
  if not isinstance(stated, dict):
    raise SampleError("the request body is a JSON object")
  return stated


def _day(stated: dict, name: str) -> datetime.date:
  given = stated.get(name)
  if not isinstance(given, str):
    raise SampleError(f"the request body names the day as '{name}', written as 2026-10-02")
  try:
    return datetime.date.fromisoformat(given)
  except ValueError as error:
    raise SampleError(f"'{given}' is no day, which is written as 2026-10-02") from error


def registerSampleRoutes(application: Flask, workspace: Workspace, jsonOf: Callable[..., Response]) -> None:
  """Add the sample routes to the API; `jsonOf` serializes a payload as the API does."""

  @application.get("/api/v1/trials/<trialCode>/samples")
  def listSamples(trialCode: str) -> Response:
    return jsonOf(workspace.samples(trialCode))

  @application.post("/api/v1/trials/<trialCode>/samples")
  def takeSample(trialCode: str) -> Response:
    stated = _body()
    if isinstance(stated, list):
      taken = workspace.takeSamples(trialCode, [sampleFrom(one if isinstance(one, dict) else {}) for one in stated])
      return jsonOf({"trialCode": trialCode, "samples": taken}, 201)
    if not isinstance(stated, dict):
      raise SampleError("the request body states one sample as a JSON object, or a round of them as an array")
    return jsonOf({"trialCode": trialCode, "samples": [workspace.takeSample(trialCode, sampleFrom(stated))]}, 201)

  @application.put("/api/v1/trials/<trialCode>/samples/<sampleCode>")
  def changeSample(trialCode: str, sampleCode: str) -> Response:
    stated = _stated()
    if stated.get("sampleCode", sampleCode) != sampleCode:
      raise SampleError(f"the body states sample '{stated['sampleCode']}' and the address sample '{sampleCode}'")
    return jsonOf(workspace.changeSample(trialCode, sampleFrom(stated | {"sampleCode": sampleCode})))

  @application.get("/api/v1/trials/<trialCode>/submissions")
  def listSubmissions(trialCode: str) -> Response:
    return jsonOf(workspace.submissions(trialCode))

  @application.post("/api/v1/trials/<trialCode>/submissions")
  def submitSamples(trialCode: str) -> Response:
    sent = workspace.submitSamples(trialCode, submissionFrom(_stated()))
    return jsonOf({"trialCode": trialCode, "submission": sent}, 201)

  @application.post("/api/v1/trials/<trialCode>/submissions/<submissionCode>/receipt")
  def recordLaboratoryReceipt(trialCode: str, submissionCode: str) -> Response:
    stated = _stated()
    held = workspace.recordLaboratoryReceipt(trialCode, submissionCode, _day(stated, "receivedOn"))
    return jsonOf({"trialCode": trialCode, "submission": held})

  @application.post("/api/v1/trials/<trialCode>/submissions/<submissionCode>/report")
  def recordLaboratoryReport(trialCode: str, submissionCode: str) -> Response:
    stated = _stated()
    reported = workspace.recordLaboratoryReport(
      trialCode, submissionCode, _day(stated, "reportedOn"), stated.get("reportReference"))
    return jsonOf({"trialCode": trialCode, "submission": reported})

  @application.post("/api/v1/trials/<trialCode>/submissions/<submissionCode>/results")
  def recordLaboratoryResults(trialCode: str, submissionCode: str) -> Response:
    stated = _stated()
    results = stated.get("results")
    if not isinstance(results, dict):
      raise SampleError("the request body states its 'results' as an object of sample code to assessment code to value")
    changed = workspace.recordLaboratoryResults(trialCode, submissionCode, results, stated.get("reason"))
    return jsonOf({"trialCode": trialCode, "submissionCode": submissionCode, "values": changed})
