# SPDX-License-Identifier: Apache-2.0
"""The pages that look over what was rated, and the sheets to rate on paper."""

from __future__ import annotations

import datetime
from collections.abc import Callable

from flask import Blueprint, Response, redirect, render_template, request, url_for

from openfurrow.design.walking import walkingOrder
from openfurrow.identity.model import Permission
from openfurrow.service.collectPages import dueNow
from openfurrow.service.entryPages import limitsText
from openfurrow.workspace import NotFoundError, StoreError, Workspace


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
    return Response(render_template("fieldSheet.html", package=package, columns=columns, codes=codes, plots=walkingOrder(layout), **contextOf(translator)))
