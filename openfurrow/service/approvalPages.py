# SPDX-License-Identifier: Apache-2.0
"""The page a study director approves the protocol, a change to it, or a final report on."""

from __future__ import annotations

import datetime
from collections.abc import Callable

from flask import Blueprint, Response, redirect, render_template, request, url_for
from pydantic import ValidationError

from openfurrow.identity.model import Permission
from openfurrow.schema.approval import ApprovalOf
from openfurrow.store.database import StoreError
from openfurrow.workspace import NotFoundError, Workspace


def registerApprovalPages(blueprint: Blueprint, workspace: Workspace, translatorOf: Callable, contextOf: Callable, localized: Callable) -> None:
  @blueprint.route("/trials/<trialCode>/approvals", methods=["GET", "POST"])
  def approvals(trialCode: str) -> Response:
    """A trial's approvals, and the form a study director gives one with."""
    translator = translatorOf()
    package = workspace.loadPackage(trialCode)
    mayApprove = Permission.approveStudy in workspace.permissionsAt(f"trial:{trialCode}")
    typed = {name: "" for name in ("approvedBy", "position", "approvedOn", "changes")}
    problem, status = None, 200
    if request.method == "POST":
      workspace.require(Permission.approveStudy, f"trial:{trialCode}")
      typed = {name: request.form.get(name, "").strip() for name in typed}
      try:
        what = ApprovalOf(request.form.get("what", ""))
      except ValueError:
        what = None
      if what is None:
        problem, status = translator.text("web.record.problem.choice"), 400
      else:
        try:
          workspace.approve(
            trialCode, what, typed["approvedBy"], typed["position"], typed["approvedOn"] or None,
            protocolVersion=request.form.get("protocolVersion", type=int), runNumber=request.form.get("runNumber", type=int),
            changes=typed["changes"] or None)
          return redirect(localized(url_for("web.approvals", trialCode=trialCode), translator))
        except (ValidationError, StoreError, NotFoundError) as error:
          problem, status = _said(error, translator), 400
    versions = [one.version for one in workspace.protocolVersions(package.trial.protocol.protocolCode)] if package.trial.protocol else []
    return Response(render_template(
      "approvals.html", package=package, approvals=workspace.approvals(trialCode), mayApprove=mayApprove, kinds=list(ApprovalOf),
      versions=versions, runs=workspace.analysisRuns(trialCode), typed=typed | ({"approvedOn": typed["approvedOn"] or datetime.date.today().isoformat()}),
      problem=problem, **contextOf(translator)), status=status)


def _said(error: Exception, translator) -> str:
  """What went wrong, in the reader's words where the schema is what refused it."""
  if isinstance(error, ValidationError):
    return "; ".join(problem["msg"].removeprefix("Value error, ") for problem in error.errors())
  return str(error)
