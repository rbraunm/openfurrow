# SPDX-License-Identifier: Apache-2.0
"""Kept analyses: the list beside the report, one of them, and whether it still comes out the same."""

from __future__ import annotations

import secrets
from collections.abc import Callable

from flask import Blueprint, Response, redirect, render_template, request, url_for

from openfurrow.analysisRuns import RunError
from openfurrow.identity.model import Permission
from openfurrow.version import softwareVersion
from openfurrow.workspace import Workspace

shownDifferences = 40


def registerAnalysisPages(blueprint: Blueprint, workspace: Workspace, translatorOf: Callable, contextOf: Callable,
                          localized: Callable, momentOf: Callable, zoneOf: Callable, reportHTML: Callable) -> None:
  def rowOf(run, translator) -> dict:
    return {"run": run, "kept": momentOf(run.keptAt, zoneOf(), translator)}

  def page(trialCode: str, translator, status: int = 200, **changed) -> Response:
    held = workspace.permissionsAt(f"trial:{trialCode}")
    context = {
      "trialCode": trialCode, "runs": [rowOf(run, translator) for run in workspace.analysisRuns(trialCode)], "zone": zoneOf(),
      "mayKeep": Permission.keepAnalyses in held, "problem": None, "note": "",
    } | changed
    return Response(render_template("analysisRuns.html", **context, **contextOf(translator)), status=status)

  @blueprint.route("/trials/<trialCode>/analyses", methods=["GET", "POST"])
  def analysisRuns(trialCode: str) -> Response:
    """The trial's kept analyses; a POST keeps one more."""
    translator = translatorOf()
    if request.method == "GET":
      return page(trialCode, translator)
    try:
      run = workspace.keepAnalysis(trialCode, request.form.get("note", ""))
    except RunError as error:
      return page(trialCode, translator, 400, problem=str(error), note=request.form.get("note", ""))
    return redirect(localized(url_for("web.analysisRun", trialCode=trialCode, number=run.number), translator))

  @blueprint.route("/trials/<trialCode>/analyses/<int:number>", methods=["GET", "POST"])
  def analysisRun(trialCode: str, number: int) -> Response:
    """One kept analysis with its report; a POST computes it again, or sets or takes away the mark of the published one."""
    translator = translatorOf()
    check = None
    if request.method == "POST":
      if request.form.get("action") == "reproduce":
        check = workspace.reproduceAnalysis(trialCode, number)
      else:
        workspace.publishAnalysis(trialCode, number, request.form.get("action") == "publish")
        return redirect(localized(url_for("web.analysisRun", trialCode=trialCode, number=number), translator))
    run = workspace.analysisRun(trialCode, number)
    built = workspace.keptReportWithCharts(trialCode, number, secrets.token_hex(12), translator.locale)
    context = {
      "trialCode": trialCode, "zone": zoneOf(), "check": check, "shownBy": softwareVersion if run.softwareVersion != softwareVersion else None, "shownDifferences": shownDifferences,
      "reportHtml": reportHTML(built, translator), "mayPublish": Permission.manageTrials in workspace.permissionsAt(f"trial:{trialCode}"),
    } | rowOf(run, translator)
    return Response(render_template("analysisRun.html", **context, **contextOf(translator)))

  @blueprint.get("/trials/<trialCode>/analyses/<int:number>/report.md")
  def analysisRunReport(trialCode: str, number: int) -> Response:
    """The report exactly as it was kept."""
    return Response(workspace.keptReport(trialCode, number), mimetype="text/markdown; charset=utf-8", headers={
      "Content-Disposition": f'attachment; filename="{trialCode}-analysis-{number}.md"'})
