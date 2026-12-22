# SPDX-License-Identifier: Apache-2.0
"""Handing a trial over, and what the audit log keeps of who read one."""

from __future__ import annotations

import json
from collections.abc import Callable

from flask import Blueprint, Flask, Response, g, redirect, render_template, request, url_for
from pydantic import BaseModel, ConfigDict

from openfurrow.identity.model import Permission
from openfurrow.service.invitationPages import invitedRoles
from openfurrow.workspace import IdentityError, Workspace

# The address a trial is read or taken out at, and what the audit log calls it.
_read = {"web.trial": "record", "getTrial": "record", "web.report": "report", "report": "report", "getObservations": "values", "web.entry": "values", "web.quality": "values",
         "web.valueHistory": "history", "valueHistory": "history"}
_exported = {"web.reportInWord": "report", "wordReport": "report", "web.reportMarkdown": "report", "web.trialWorkbook": "workbook", "web.analysisFiles": "analysis files",
             "analysisFiles": "analysis files", "web.miappe": "MIAPPE workbook", "miappe": "MIAPPE workbook", "web.bundle": "bundle", "exportBundle": "bundle", "exportDocument": "document", "web.receivedFile": "received file",
             "getReceivedFile": "received file", "web.attachment": "attachment", "getAttachment": "attachment", "web.dataset": "dataset"}


class HandOver(BaseModel):
  """Who answers for a trial from now on."""

  model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

  userName: str
  note: str = ""
  roleCode: str | None = None


def recordReadings(application: Flask, workspace: Workspace) -> None:
  @application.after_request
  def readings(response: Response) -> Response:
    """A trial read or taken out, noted where the trial's settings ask for it."""
    trialCode = (request.view_args or {}).get("trialCode")
    exported = request.endpoint in _exported and (request.endpoint != "web.dataset" or request.method == "POST")
    if response.status_code == 200 and trialCode is not None and (exported or (request.endpoint in _read and request.method == "GET")):
      workspace.recordReading(trialCode, (_exported if exported else _read)[request.endpoint], exported)
    return response


def registerResponsibilityPages(blueprint: Blueprint, workspace: Workspace, translatorOf: Callable, contextOf: Callable, localized: Callable) -> None:
  @blueprint.route("/trials/<trialCode>/hand-over", methods=["GET", "POST"])
  def handOver(trialCode: str) -> Response:
    """Who answers for a trial, and a form to name somebody else."""
    translator, problem = translatorOf(), None
    workspace.require(Permission.manageTrials, f"trial:{trialCode}")
    typed = {"userName": request.form.get("userName", "").strip(), "note": request.form.get("note", "").strip(), "roleCode": request.form.get("roleCode", "trialManager")}
    if request.method == "POST":
      try:
        workspace.handOver(trialCode, typed["userName"], typed["note"], typed["roleCode"] or None)
        return redirect(localized(url_for("web.trial", trialCode=trialCode), translator))
      except IdentityError as error:
        problem = str(error)
    return Response(render_template(
      "handOver.html", package=workspace.loadPackage(trialCode), responsible=workspace.responsibleFor(trialCode), roles=("trialManager", *invitedRoles), typed=typed, problem=problem,
      withAccounts=g.signedIn is not None, **contextOf(translator)), 400 if problem else 200)


def registerResponsibilityRoutes(application: Flask, workspace: Workspace, answer: Callable) -> None:
  @application.get("/api/v1/trials/<trialCode>/responsible")
  def getResponsible(trialCode: str) -> Response:
    found = workspace.responsibleFor(trialCode)
    return answer({"trialCode": trialCode, "responsible": None if found is None else found.userName})

  @application.post("/api/v1/trials/<trialCode>/responsible")
  def handTrialOver(trialCode: str) -> Response:
    asked = HandOver.model_validate(json.loads(request.get_data()))
    return answer(workspace.handOver(trialCode, asked.userName, asked.note, asked.roleCode))
