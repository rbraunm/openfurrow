# SPDX-License-Identifier: Apache-2.0
"""The pages that look over what was rated, and the sheets to rate on paper."""

from __future__ import annotations

import datetime
from collections.abc import Callable

from flask import Blueprint, Response, redirect, render_template, request, url_for
from markupsafe import Markup

from openfurrow.analysis import AnalysisError, ValueSummary
from openfurrow.design.walking import walkingOrder
from openfurrow.identity.model import Permission
from openfurrow.reports.boxCharts import boxFigure
from openfurrow.reports.report import boxChartOf, spreadDecimals
from openfurrow.schema import TrialPackage
from openfurrow.service.collectPages import dueNow
from openfurrow.service.entryPages import limitsText
from openfurrow.service.deviationPages import deviationContext
from openfurrow.service.fieldMap import fieldBlocks, fieldRows, legendOf
from openfurrow.workspace import NotFoundError, StoreError, Workspace


def _shades(assessmentCode: str, package: TrialPackage, found: ValueSummary) -> tuple[dict[int, float], dict[int, float]]:
  """How strongly each plot is shaded: from 0 at the lowest value to 1 at the highest, and from -1 to 1 by its difference from its treatment's mean."""
  scale = package.ratingFor(assessmentCode).allowedValues if package.ratingFor(assessmentCode).dataType.value == "ordinal" else None
  held = {plot.plotNumber: float(scale.index(plot.value)) if scale else plot.value for plot in found.plots if plot.value is not None and (scale or isinstance(plot.value, float))}
  low, high = (min(held.values()), max(held.values())) if held else (0.0, 0.0)
  apart = {plot.plotNumber: plot.difference for plot in found.plots if plot.difference is not None}
  furthest = max(map(abs, apart.values()), default=0.0)
  return {number: (value - low) / (high - low) if high > low else 0.0 for number, value in held.items()}, {number: value / furthest if furthest > 0.0 else 0.0 for number, value in apart.items()}


def registerQualityPages(blueprint: Blueprint, workspace: Workspace, translatorOf: Callable, contextOf: Callable, momentOf: Callable, zoneOf: Callable) -> None:
  @blueprint.route("/trials/<trialCode>/quality", methods=["GET", "POST"])
  def quality(trialCode: str) -> Response:
    """What is missing and why, what to look at again, and who rated what."""
    translator, problem = translatorOf(), None
    package = workspace.loadPackage(trialCode)
    if request.method == "POST":
      try:
        workspace.signOff(trialCode, request.form.get("assessment", ""), request.form.get("note", ""))
        return redirect(url_for("web.quality", trialCode=trialCode, locale=request.args.get("locale")))
      except StoreError as error:
        problem = str(error)

    def moment(text: str | None) -> str | None:
      return None if text is None else momentOf(datetime.datetime.fromisoformat(text), zoneOf(), translator)

    return Response(render_template("quality.html", package=package, found=workspace.quality(trialCode), moment=moment, problem=problem,
                                    maySignOff=Permission.manageTrials in workspace.permissionsAt(f"trial:{trialCode}"), **contextOf(translator)), 400 if problem else 200)

  @blueprint.get("/trials/<trialCode>/values")
  def values(trialCode: str) -> Response:
    """One assessment at a glance: a box plot of each treatment, and the field shaded by value and by difference from the treatment's mean."""
    translator, package, layout = translatorOf(), workspace.loadPackage(trialCode), workspace.layoutFor(trialCode)
    shows = workspace.showsAllocation(trialCode)
    codes = [one.assessmentCode for one in package.assessments]
    code = request.args.get("assessment", codes[0] if codes else "")
    if code not in codes:
      raise NotFoundError(f"no assessment '{code}' in trial '{trialCode}'")
    found, problem, boxes = None, None, None
    try:
      found = workspace.summarizeValues(trialCode, code)
    except AnalysisError as error:
      problem = str(error)
    shades, differences = _shades(code, package, found) if found else ({}, {})
    if found and found.treatments:
      boxes = Markup(boxFigure(boxChartOf(code, package, found, translator), translator))
    shown = [plot.value for plot in found.plots if isinstance(plot.value, float)] if found else []
    return Response(render_template(
      "values.html", package=package, code=code, rating=package.ratingFor(code), found=found, problem=problem, boxes=boxes, shades=shades, differences=differences,
      valueOf={plot.plotNumber: plot for plot in found.plots} if found else {}, decimals=spreadDecimals(found) if found else 0, lowest=min(shown, default=None), highest=max(shown, default=None),
      furthest=max((abs(plot.difference) for plot in found.plots if plot.difference is not None), default=0.0) if found else 0.0,
      blocks=fieldBlocks(layout, package, shows), rows=fieldRows(layout, shows), **contextOf(translator)))

  @blueprint.get("/trials/<trialCode>/map")
  def fieldMapPage(trialCode: str) -> Response:
    """The field map on a page of its own, for a trial of more plots than its own page shows."""
    translator = translatorOf()
    package = workspace.loadPackage(trialCode)
    layout = workspace.layoutFor(trialCode)
    shows = workspace.showsAllocation(trialCode)
    legend = legendOf(package, shows)
    return Response(render_template(
      "fieldMapPage.html", package=package, legend=legend, colorOf={item["code"]: item["color"] for item in legend},
      blocks=fieldBlocks(layout, package, shows), fieldRows=fieldRows(layout, shows),
      **deviationContext(workspace, trialCode), **contextOf(translator)))

  @blueprint.get("/trials/<trialCode>/field-sheet")
  def fieldSheet(trialCode: str) -> Response:
    """A sheet to rate on paper: the plots in walking order with room for each value, the treatments left out."""
    translator = translatorOf()
    package = workspace.loadPackage(trialCode)
    layout = workspace.layoutFor(trialCode)
    known = [one.assessmentCode for one in package.assessments]
    codes = list(dict.fromkeys(request.args.getlist("assessment"))) or dueNow(package, layout, workspace.loadObservations(trialCode))
    for code in codes:
      if code not in known:
        raise NotFoundError(f"no assessment '{code}' in trial '{trialCode}'")
    columns = [{"assessment": package.assessmentFor(code), "rating": package.ratingFor(code), "limits": limitsText(package.ratingFor(code), translator)} for code in codes]
    return Response(render_template("fieldSheet.html", package=package, columns=columns, codes=codes, plots=walkingOrder(layout),
                                    paperSize=workspace.paperSizeFor(trialCode).cssSize, **contextOf(translator)))
