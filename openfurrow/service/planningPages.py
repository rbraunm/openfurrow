# SPDX-License-Identifier: Apache-2.0
"""The page that says how many replications a trial needs."""

from __future__ import annotations

from collections.abc import Callable

from flask import Blueprint, Response, render_template, request
from markupsafe import Markup
from pydantic import ValidationError

from openfurrow.analysis import AnalysisError, PlannedDesign, ReplicationQuestion
from openfurrow.reports.figures import figureOf
from openfurrow.reports.lineCharts import ChartSeries, LineChart
from openfurrow.workspace import Workspace

_numbers = ("treatments", "coefficientOfVariation", "difference", "power")


def registerPlanningPages(blueprint: Blueprint, workspace: Workspace, translatorOf: Callable, contextOf: Callable) -> None:
  def asked(translator) -> tuple[dict[str, str], str | None]:
    """What the form holds: as sent, or taken from an earlier trial's assessment, with the reason where that has nothing to give."""
    typed = {"design": PlannedDesign.rcbd.value, "treatments": "", "coefficientOfVariation": "", "difference": "", "power": "80", **{name: request.args[name].strip() for name in ("design", *_numbers) if name in request.args}}
    trial, assessment = request.args.get("trial"), request.args.get("assessment")
    if not trial or not assessment:
      return typed, None
    try:
      known = workspace.variationOf(trial, assessment)
    except AnalysisError as error:
      return typed, str(error)
    given = {"design": known.design.value, "treatments": str(known.treatments), "coefficientOfVariation": translator.number(known.coefficientOfVariation, decimals=1)}
    return typed | {name: value for name, value in given.items() if not request.args.get(name)}, None

  def questionOf(typed: dict[str, str], translator) -> tuple[ReplicationQuestion | None, list[str]]:
    """The question the form asks, and the fields that cannot be read; nothing asked yet has neither."""
    if not typed["difference"]:
      return None, []
    plain = {name: typed[name].replace(translator.decimalSeparator, ".") for name in _numbers}
    try:
      return ReplicationQuestion.model_validate(plain | {"design": typed["design"], "power": float(plain["power"]) / 100.0, "significanceLevel": workspace.significanceLevel()}), []
    except ValidationError as error:
      return None, sorted({str(problem["loc"][0]) for problem in error.errors()})
    except ValueError:
      return None, ["power"]

  @blueprint.get("/replications")
  def replications() -> Response:
    """How many replications find the difference worth finding."""
    translator = translatorOf()
    typed, missing = asked(translator)
    question, wrong = questionOf(typed, translator)
    plan = workspace.planReplications(question) if question else None
    chart = None
    if plan:
      chart = Markup(figureOf(LineChart(
        title=translator.text("web.replications.chart"), axisTitle="%", caption=translator.text("web.replications.chartCaption"), decimals=0,
        places=[translator.integer(one.replications) for one in plan.options],
        series=[ChartSeries(label=translator.text("web.replications.pair"), means=[100 * one.power for one in plan.options]),
                ChartSeries(label=translator.text("web.replications.overall"), means=[100 * one.overallPower for one in plan.options])]), translator))
    return Response(render_template("replications.html", typed=typed, missing=missing, wrong=wrong, plan=plan, chart=chart, designs=list(PlannedDesign), trialCode=request.args.get("trial"),
                                    alpha=workspace.significanceLevel(), **contextOf(translator)), status=400 if wrong else 200)
