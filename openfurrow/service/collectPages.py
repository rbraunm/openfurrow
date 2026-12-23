# SPDX-License-Identifier: Apache-2.0
"""Rating plots on a phone: the page, the trial it carries along, what it sends back, and the labels that lead to it."""

from __future__ import annotations

import datetime
import json
from collections.abc import Callable
from pathlib import Path

from flask import Blueprint, Response, current_app, render_template, request, send_file, url_for
from pydantic import BaseModel, ConfigDict, ValidationError

from openfurrow.design.walking import walkingOrder
from openfurrow.editing import EditRefused
from openfurrow.identity.model import ActorKind, Permission
from openfurrow.reports.qrCode import qrSVG
from openfurrow.schema import TrialPackage
from openfurrow.schema.assessment import AssessmentDataType, MeasurementKind
from openfurrow.schema.trialPackage import DesignType
from openfurrow.schema.document import isOutOfRange
from openfurrow.schema.layout import TrialLayout
from openfurrow.schema.observation import Observation
from openfurrow.schema.plotNote import PlotNoteError, PlotNoteFacts
from openfurrow.schema.valueRecord import Circumstance, HeldValue
from openfurrow.service.entryPages import limitsText
from openfurrow.service.site import phoneMark
from openfurrow.workspace import NotFoundError, ObservationImportError, ReasonNeeded, StoreError, ValueConflict, Workspace

mostAtOnce = 200
pageHours = 12
mostLabelsAtOnce = 500
_unnamed = {None, ActorKind.everyone.value, ActorKind.operator.value}
_words = ("allSaved", "undecided", "waiting", "waitingOffline", "progress", "subsample", "block", "place", "check", "save", "next", "conflict", "nothing",
          "notNumber", "outside", "photoKept", "photosWaiting", "finished", "finishedSaved", "finishedWaiting", "missing", "goThere", "refused", "sample", "samplesDone", "undo", "noteKept", "noteSent", "notesWaiting", "noteNeedsWords", "noteNeedsName", "findNone", "today", "notADay", "countUp", "countDown", "position", "incompleteBlock", "mainPlot", "scan", "scanning", "scanFailed", "record", "recordStop", "recordKept", "recordFailed",
          *(f"fact.{name}" for name in ("block", "place", "position", "incompleteBlock", "mainPlot", "treatment", "treatmentName", "factors")))


class CollectedValue(BaseModel):
  """A value as the phone sends it, with what the plot held when it was given."""

  model_config = ConfigDict(extra="forbid")

  assessment: str
  plot: int
  subsample: int | None = None
  value: float | str | None
  notAvailable: bool = False
  confirmed: bool = False
  opened: float | str | None
  observedAt: datetime.datetime | None = None
  observedBy: str | None = None
  reason: str | None = None


class CollectedNote(BaseModel):
  """A note as the phone sends it."""

  model_config = ConfigDict(extra="forbid")

  plot: int
  assessment: str | None = None
  text: str
  writtenOn: datetime.date
  writtenBy: str


class CollectedValues(BaseModel):
  model_config = ConfigDict(extra="forbid")

  values: list[CollectedValue]


def dueNow(package: TrialPackage, layout: TrialLayout, observations: list[Observation]) -> list[str]:
  """The assessments of the first timing with a value missing, together; the last timing when nothing is missing."""
  plots = {plot.plotNumber for plot in (*layout.plots, *layout.checkPlots)}
  rated: dict[str, set[int]] = {}
  for one in observations:
    rated.setdefault(one.assessmentCode, set()).add(one.plotNumber)
  recorded = package.recordedAssessments
  first = next((one for one in recorded if plots - rated.get(one.assessmentCode, set())), recorded[-1])
  return [one.assessmentCode for one in recorded if one is first or (first.timing is not None and one.timing == first.timing)]


def registerCollectPages(blueprint: Blueprint, workspace: Workspace, translatorOf: Callable, contextOf: Callable) -> None:
  @blueprint.get("/collectWorker.js")
  def collectWorker() -> Response:
    """The worker from the site's root, so that it may answer for the collection pages."""
    response = send_file(Path(__file__).parent / "static" / "collectWorker.js", mimetype="text/javascript")
    response.headers["Cache-Control"] = "no-cache"
    return response

  def ratedIn(trialCode: str) -> tuple:
    """The trial and the assessments to rate: those asked for, else those due at the first timing that is not complete."""
    package = workspace.loadPackage(trialCode)
    known = [one.assessmentCode for one in package.recordedAssessments]
    codes = list(dict.fromkeys(request.args.getlist("assessment")))
    for code in codes:
      if code not in known:
        raise NotFoundError(f"no assessment '{code}' in trial '{trialCode}'")
    return package, [package.assessmentFor(code) for code in codes or dueNow(package, workspace.layoutFor(trialCode), workspace.loadObservations(trialCode))]

  @blueprint.get("/trials/<trialCode>/collect")
  def collect(trialCode: str) -> Response:
    """One or more assessments, plot after plot in walking order, on a phone and without a connection."""
    translator = translatorOf()
    workspace.require(Permission.enterValues, f"trial:{trialCode}")
    package, chosen = ratedIn(trialCode)
    context = contextOf(translator)
    signedIn = workspace.account() if context["signedIn"] else None
    onPhone = bool(request.environ.get(phoneMark))
    asked = {"assessment": [one.assessmentCode for one in chosen], "blind": request.args.get("blind")}
    runBlind = not workspace.showsAllocation(trialCode)
    response = Response(render_template(
      "collect.html", onPhone=onPhone, package=package, runBlind=runBlind, chosen=[one.assessmentCode for one in chosen], ratings=[package.ratingFor(one.assessmentCode) for one in chosen],
      observer=signedIn.displayName if signedIn else "", words=json.dumps({word: translator.template(f"web.collect.{word}") for word in _words}),
      dataAddress=url_for("web.collectData", trialCode=trialCode, **asked, locale=request.args.get("locale")), valuesAddress=url_for("web.collectValues", trialCode=trialCode),
      photoAddress=url_for("web.collectPhoto", trialCode=trialCode), noteAddress=url_for("web.collectNote", trialCode=trialCode),
      pageAddress=url_for("web.collect", trialCode=trialCode, **{**request.args.to_dict(flat=False), "plot": None}), **context))
    if onPhone:
      # Without HTTPS a browser runs no worker; the page then opens out of reach from what the browser itself keeps.
      response.headers["Cache-Control"] = f"private, max-age={pageHours * 3600}"
    return response

  @blueprint.get("/trials/<trialCode>/collect/data")
  def collectData(trialCode: str) -> Response:
    """What the page needs to go on without a connection: each rating's rules, and the plots with their values."""
    workspace.require(Permission.enterValues, f"trial:{trialCode}")
    translator = translatorOf()
    package, chosen = ratedIn(trialCode)
    held = {(one.assessmentCode, one.plotNumber, one.subsample): one for one in workspace.loadObservations(trialCode)}
    excluded: set[int] = set()
    for assessment in chosen:
      try:
        excluded |= set(workspace.excludedPlots(trialCode, assessment.assessmentCode))
      except StoreError:
        continue
    slots = [(one.assessmentCode, number) for one in chosen for number in ([None] if one.subsamples is None else range(1, one.subsamples.count + 1))]
    hidden = not workspace.showsAllocation(trialCode) or bool(request.args.get("blind"))
    plots = walkingOrder(workspace.layoutFor(trialCode))
    for plot in plots:
      found = [held.get((code, plot["plot"], number)) for code, number in slots]
      plot["values"] = [None if one is None else one.value for one in found]
      plot["absent"] = [bool(one is not None and one.notAvailable) for one in found]
      plot["excluded"] = plot["plot"] in excluded
      if hidden:
        plot["treatment"], plot["check"] = None, False
    pictures = {(one.assessmentCode, one.score): url_for("web.attachment", trialCode=trialCode, attachmentID=one.attachmentID)
                for one in workspace.attachments(trialCode) if one.score is not None and one.isPicture}
    levelsOf = {treatment.treatmentCode: treatment.factorLevels for treatment in package.treatments}
    treatments = {treatment.treatmentCode: {"name": treatment.name, "levels": {factor.name: next(
      level.name for level in factor.levels if level.levelCode == levelsOf[treatment.treatmentCode][factor.factorCode])
      for factor in package.factors}} for treatment in package.treatments}
    facts = ["block", *(["place"] if plots and plots[0]["row"] is not None else []), "position",
             *(["incompleteBlock"] if package.design.designType is DesignType.alphaLattice else []),
             *(["mainPlot"] if package.design.designType.hasStrata else []),
             *([] if hidden else ["treatment", "treatmentName", *(["factors"] if package.factors else [])])]
    rules = []
    for assessment in chosen:
      rating = package.ratingFor(assessment.assessmentCode)
      rules.append({
        "code": assessment.assessmentCode, "name": rating.name, "unit": rating.unit, "allowedValues": rating.allowedValues, "minimum": rating.minValue,
        "maximum": rating.maxValue, "limits": limitsText(rating, translator) or "", "how": ". ".join(one for one in (rating.partRated, rating.method) if one),
        "scores": [{"value": score, "meaning": meaning, "picture": pictures.get((assessment.assessmentCode, score))} for score, meaning in rating.scores.items()] or None,
        "subsamples": None if assessment.subsamples is None else assessment.subsamples.count,
        "day": rating.dataType is AssessmentDataType.date,
        "counted": rating.measurementKind is MeasurementKind.count and not rating.scores,
        "written": rating.dataType is AssessmentDataType.text})
    return Response(json.dumps({"trialCode": trialCode, "assessments": rules, "plots": plots, "facts": facts,
                               "treatments": {} if hidden else treatments}), mimetype="application/json")

  @blueprint.post("/trials/<trialCode>/collect/values")
  def collectValues(trialCode: str) -> Response:
    """Record each value on its own, so that one that is refused holds up no other; sending one again changes nothing."""
    workspace.require(Permission.enterValues, f"trial:{trialCode}")
    package = workspace.loadPackage(trialCode)
    known = {one.assessmentCode for one in package.recordedAssessments}
    try:
      given = CollectedValues.model_validate_json(request.get_data()).values
    except ValidationError as error:
      return Response(json.dumps({"error": error.errors()[0]["msg"]}), 400, mimetype="application/json")
    if len(given) > mostAtOnce:
      return Response(json.dumps({"error": f"at most {mostAtOnce} values at once"}), 400, mimetype="application/json")

    def recorded(one: CollectedValue) -> dict:
      code, key = one.assessment, (one.plot, one.subsample)
      if code not in known:
        return {"status": "refused", "message": f"no assessment '{code}' in trial '{trialCode}'"}
      outside = isinstance(one.value, float) and isOutOfRange(package.ratingFor(code), one.value)
      try:
        workspace.recordValues(
          trialCode, code, [Observation(plotNumber=one.plot, assessmentCode=code, value=one.value, subsample=one.subsample,
                                        outOfRangeConfirmed=outside and one.confirmed, notAvailable=one.notAvailable)],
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
      except ObservationImportError as error:
        return {"status": "refused",
                "message": error.phrase.said(translatorOf()) if error.phrase is not None else str(error)}
      except ValidationError as error:
        return {"status": "refused", "message": str(error)}
      return {"status": "saved"}

    def together() -> bool:
      """Whether all of them could be recorded in one go, which is what nearly always happens."""
      if len(given) < 2 or not {one.assessment for one in given} <= known or len({(one.assessment, one.plot, one.subsample) for one in given}) != len(given):
        return False
      grouped: dict[tuple[str, str | None], list[CollectedValue]] = {}
      for one in given:
        grouped.setdefault((one.assessment, one.reason), []).append(one)
      try:
        for (code, reason), values in grouped.items():
          rating = package.ratingFor(code)
          workspace.recordValues(
            trialCode, code, [Observation(plotNumber=one.plot, assessmentCode=code, value=one.value, subsample=one.subsample, notAvailable=one.notAvailable,
                                          outOfRangeConfirmed=(isinstance(one.value, float) and isOutOfRange(rating, one.value) and one.confirmed))
                              for one in values], reason,
            {(one.plot, one.subsample): HeldValue(value=one.opened) for one in values},
            {(one.plot, one.subsample): Circumstance(observedAt=None if one.observedAt is None else one.observedAt.isoformat(timespec="seconds"), observedBy=one.observedBy)
             for one in values})
      except (ValueConflict, ReasonNeeded, EditRefused, ObservationImportError, ValidationError):
        return False
      return True

    results = [{"status": "saved"}] * len(given) if together() else [recorded(one) for one in given]
    return Response(json.dumps({"results": results}), mimetype="application/json")

  @blueprint.post("/trials/<trialCode>/collect/note")
  def collectNote(trialCode: str) -> Response:
    """What a person saw at one plot, written where they stood."""
    try:
      given = CollectedNote.model_validate_json(request.get_data())
    except ValidationError as error:
      return Response(json.dumps({"error": error.errors()[0]["msg"]}), 400, mimetype="application/json")
    try:
      note = workspace.recordPlotNote(trialCode, PlotNoteFacts(
        plotNumber=given.plot, assessmentCode=given.assessment, text=given.text,
        writtenOn=given.writtenOn, writtenBy=given.writtenBy))
    except (PlotNoteError, ValidationError) as error:
      return Response(json.dumps({"error": str(error)}), 400, mimetype="application/json")
    except EditRefused as refused:
      return Response(json.dumps({"error": refused.phrase.said(translatorOf())}), 409, mimetype="application/json")
    return Response(json.dumps({"note": note.number}), 201, mimetype="application/json")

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
    blocks = sorted({plot["block"] for plot in plots})
    shownBlock = request.args.get("block", blocks[0] if len(plots) > mostLabelsAtOnce and "block" not in request.args else None, type=int)
    if shownBlock is not None:
      plots = [plot for plot in plots if plot["block"] == shownBlock]
    for plot in plots:
      address = site.origin(request) + url_for("web.collect", trialCode=trialCode, plot=plot["plot"])
      plot["code"] = qrSVG(address, translator.text("web.labels.opens", plot=str(plot["plot"])))
      plot["treatmentName"] = names.get(plot["treatment"], "")
    return Response(render_template("labels.html", package=package, plots=plots, blocks=blocks, shownBlock=shownBlock,
                                    shown=workspace.showsAllocation(trialCode) and request.args.get("treatments") == "shown",
                                    mayShow=workspace.showsAllocation(trialCode),
                                    paperSize=workspace.paperSizeFor(trialCode).cssSize, **contextOf(translator)))

