# SPDX-License-Identifier: Apache-2.0
"""One assessment of several trials: choosing them, and the analysis over all of them."""

from __future__ import annotations

import secrets
from collections.abc import Callable

from flask import Blueprint, Response, render_template, request

from openfurrow.analysis import AnalysisError, Environments
from openfurrow.workspace import Workspace


def registerAcrossTrialsPages(blueprint: Blueprint, workspace: Workspace, translatorOf: Callable, contextOf: Callable, reportHTML: Callable) -> None:
  def chosenOnes() -> tuple[list[str], str, Environments]:
    asked = request.args.get("environments", Environments.random.value)
    environments = next((one for one in Environments if one.value == asked), Environments.random)
    return request.args.getlist("trial"), request.args.get("assessment", ""), environments

  @blueprint.get("/across-trials")
  def acrossTrials() -> Response:
    """The trials to choose from and, once some are chosen with an assessment, their combined analysis."""
    translator = translatorOf()
    protocol = request.args.get("protocol", "")
    listed = [one for one in workspace.trialList() if not protocol or one.protocolCode == protocol]
    trials, assessment, environments = chosenOnes()
    chosen = [one.trialCode for one in listed if one.trialCode in trials]
    codes = [{found.assessmentCode for found in workspace.loadPackage(code).assessments} for code in chosen]
    common = sorted(set.intersection(*codes)) if codes else []
    report, problem = None, None
    if chosen and assessment:
      try:
        report = reportHTML(workspace.reportAcrossTrials(chosen, assessment, environments, translator.locale, secrets.token_hex(12)), translator)
      except AnalysisError as error:
        problem = str(error)
    return Response(render_template(
      "acrossTrials.html", trials=listed, chosen=chosen, assessments=common, assessment=assessment, environments=environments, choices=list(Environments),
      protocol=protocol, report=report, problem=problem, query=request.query_string.decode(), **contextOf(translator)), status=400 if problem else 200)

  @blueprint.get("/across-trials/report.md")
  def acrossTrialsReport() -> Response:
    """The combined analysis as Markdown, to save."""
    trials, assessment, environments = chosenOnes()
    report = workspace.reportAcrossTrials(trials, assessment, environments, translatorOf().locale)
    return Response(report.markdown, mimetype="text/markdown; charset=utf-8", headers={"Content-Disposition": 'attachment; filename="across-trials.md"'})
