# SPDX-License-Identifier: Apache-2.0
"""Rating plots on a phone: the page, the trial it carries along, what it sends back, and the labels that lead to it."""

from __future__ import annotations

import datetime
import json
from collections.abc import Callable
from pathlib import Path

from flask import Blueprint, Response, current_app, render_template, request, send_file, url_for
from pydantic import BaseModel, ConfigDict, ValidationError

from openfurrow.editing import EditRefused
from openfurrow.identity.model import ActorKind, Permission
from openfurrow.reports.qrCode import qrSVG
from openfurrow.schema.document import isOutOfRange
from openfurrow.schema.layout import TrialLayout
from openfurrow.schema.observation import Observation
from openfurrow.schema.valueRecord import Circumstance, HeldValue
from openfurrow.service.entryPages import limitsText
from openfurrow.workspace import NotFoundError, ObservationImportError, ReasonNeeded, StoreError, ValueConflict, Workspace

mostAtOnce = 200
_unnamed = {None, ActorKind.everyone.value, ActorKind.operator.value}
_words = ("allSaved", "undecided", "waiting", "waitingOffline", "progress", "subsample", "block", "place", "check", "save", "next", "conflict", "nothing",
          "notNumber", "outside", "photoKept", "photosWaiting")


class CollectedValue(BaseModel):
  """A value as the phone sends it, with what the plot held when it was given."""

  model_config = ConfigDict(extra="forbid")

  plot: int
  subsample: int | None = None
  value: float | str | None
  confirmed: bool = False
  opened: float | str | None
  observedAt: datetime.datetime | None = None
  observedBy: str | None = None
  reason: str | None = None


class CollectedValues(BaseModel):
  model_config = ConfigDict(extra="forbid")

  values: list[CollectedValue]


def walkingOrder(layout: TrialLayout) -> list[dict]:
  """The plots as someone walks them: along the rows of the field and back, or by number where no places are known; a check after its plot."""
  checksOf: dict[int, list] = {}
  for check in layout.checkPlots:
    checksOf.setdefault(max(check.pairedPlots), []).append(check)
  placed = layout.plots[0].row is not None
  ordered = sorted(layout.plots, key=lambda plot: (
    (plot.row, plot.column if plot.row % 2 else -plot.column) if placed else (plot.plotNumber, 0)))
  walked = []
  for plot in ordered:
    walked.append({"plot": plot.plotNumber, "block": plot.block, "row": plot.row, "column": plot.column, "treatment": plot.treatmentCode, "check": False})
    walked += [{"plot": check.plotNumber, "block": check.block, "row": check.row, "column": check.column, "treatment": None, "check": True}
               for check in checksOf.get(plot.plotNumber, [])]
  return walked


def registerCollectPages(blueprint: Blueprint, workspace: Workspace, translatorOf: Callable, contextOf: Callable) -> None:
  @blueprint.get("/collectWorker.js")
  def collectWorker() -> Response:
    """The worker from the site's root, so that it may answer for the collection pages."""
    response = send_file(Path(__file__).parent / "static" / "collectWorker.js", mimetype="text/javascript")
    response.headers["Cache-Control"] = "no-cache"
    return response

  def ratedIn(trialCode: str):
    package = workspace.loadPackage(trialCode)
    code = request.args.get("assessment") or package.assessments[0].assessmentCode
    if code not in {one.assessmentCode for one in package.assessments}:
      raise NotFoundError(f"no assessment '{code}' in trial '{trialCode}'")
    return package, package.assessmentFor(code), package.ratingFor(code)

  @blueprint.get("/trials/<trialCode>/collect")
  def collect(trialCode: str) -> Response:
    """One assessment, plot after plot in walking order, on a phone and without a connection."""
    translator = translatorOf()
    workspace.require(Permission.enterValues, f"trial:{trialCode}")
    package, assessment, rating = ratedIn(trialCode)
    signedIn = workspace.account() if contextOf(translator)["signedIn"] else None
    chosen = {"trialCode": trialCode, "assessment": assessment.assessmentCode}
    return Response(render_template(
      "collect.html", package=package, assessment=assessment, rating=rating, limits=limitsText(rating, translator) or "", observer=signedIn.displayName if signedIn else "",
      words=json.dumps({word: translator.template(f"web.collect.{word}") for word in _words}),
      dataAddress=url_for("web.collectData", **chosen, blind=request.args.get("blind")), valuesAddress=url_for("web.collectValues", **chosen),
      photoAddress=url_for("web.collectPhoto", trialCode=trialCode), plot=request.args.get("plot", type=int), **contextOf(translator)))

  @blueprint.get("/trials/<trialCode>/collect/data")
  def collectData(trialCode: str) -> Response:
    """What the page needs to go on without a connection: the rating's rules, and the plots with their values."""
    workspace.require(Permission.enterValues, f"trial:{trialCode}")
    _, assessment, rating = ratedIn(trialCode)
    code = assessment.assessmentCode
    layout = workspace.layoutFor(trialCode)
    held = {(one.plotNumber, one.subsample): one.value for one in workspace.loadObservations(trialCode) if one.assessmentCode == code}
    try:
      excluded = set(workspace.excludedPlots(trialCode, code))
    except StoreError:
      excluded = set()
    numbers = [None] if assessment.subsamples is None else range(1, assessment.subsamples.count + 1)
    plots = walkingOrder(layout)
    for plot in plots:
      plot["values"] = [held.get((plot["plot"], number)) for number in numbers]
      plot["excluded"] = plot["plot"] in excluded
      if request.args.get("blind"):
        plot["treatment"], plot["check"] = None, False
    return Response(json.dumps({
      "trialCode": trialCode, "plots": plots,
      "assessment": {"code": code, "name": rating.name, "unit": rating.unit, "allowedValues": rating.allowedValues, "minimum": rating.minValue,
                     "maximum": rating.maxValue, "subsamples": None if assessment.subsamples is None else assessment.subsamples.count}}), mimetype="application/json")

  @blueprint.post("/trials/<trialCode>/collect/values")
  def collectValues(trialCode: str) -> Response:
    """Record each value on its own, so that one that is refused holds up no other; sending one again changes nothing."""
    _, assessment, rating = ratedIn(trialCode)
    code = assessment.assessmentCode
    try:
      given = CollectedValues.model_validate_json(request.get_data()).values
    except ValidationError as error:
      return Response(json.dumps({"error": error.errors()[0]["msg"]}), 400, mimetype="application/json")
    if len(given) > mostAtOnce:
      return Response(json.dumps({"error": f"at most {mostAtOnce} values at once"}), 400, mimetype="application/json")

    def recorded(one: CollectedValue) -> dict:
      key = (one.plot, one.subsample)
      outside = isinstance(one.value, float) and isOutOfRange(rating, one.value)
      try:
        workspace.recordValues(
          trialCode, code, [Observation(plotNumber=one.plot, assessmentCode=code, value=one.value, subsample=one.subsample,
                                        outOfRangeConfirmed=outside and one.confirmed)],
          one.reason, {key: HeldValue(value=one.opened)},
          {key: Circumstance(observedAt=None if one.observedAt is None else one.observedAt.isoformat(timespec="seconds"), observedBy=one.observedBy)})
      except ValueConflict as conflict:
        [found] = conflict.conflicts
        return {"status": "conflict", "stored": found.stored, "at": found.changedAt,
                "who": translatorOf().text("web.collect.someone") if found.changedBy in _unnamed else found.changedBy}
      except ReasonNeeded:
        return {"status": "reason", "message": translatorOf().text("web.entry.reasonNeeded")}
      except EditRefused as refused:
        return {"status": "refused", "message": refused.phrase.said(translatorOf())}
      except (ObservationImportError, ValidationError) as error:
        return {"status": "refused", "message": str(error)}
      return {"status": "saved"}

    return Response(json.dumps({"results": [recorded(one) for one in given]}), mimetype="application/json")

  @blueprint.post("/trials/<trialCode>/collect/photo")
  def collectPhoto(trialCode: str) -> Response:
    """A photograph of a plot, taken on the page."""
    try:
      takenOn = datetime.date.fromisoformat(request.args.get("takenOn", ""))
    except ValueError:
      takenOn = None
    added = workspace.addAttachment(trialCode, request.args.get("name") or "photo.jpg", request.get_data(), "", takenOn, request.args.get("plot", type=int))
    return Response(json.dumps({"attachment": added.attachmentID}), 201, mimetype="application/json")

  @blueprint.get("/trials/<trialCode>/labels")
  def labels(trialCode: str) -> Response:
    """Labels to print and put on the plots, each with a code that opens its plot on the collection page."""
    translator = translatorOf()
    package = workspace.loadPackage(trialCode)
    site = current_app.extensions["openfurrowSite"]
    names = {treatment.treatmentCode: treatment.name for treatment in package.treatments}
    plots = walkingOrder(workspace.layoutFor(trialCode))
    for plot in plots:
      address = site.origin(request) + url_for("web.collect", trialCode=trialCode, plot=plot["plot"])
      plot["code"] = qrSVG(address, translator.text("web.labels.opens", plot=str(plot["plot"])))
      plot["treatmentName"] = names.get(plot["treatment"], "")
    return Response(render_template("labels.html", package=package, plots=plots, shown=request.args.get("treatments") == "shown",
                                    reachable=site.reachable, **contextOf(translator)))

