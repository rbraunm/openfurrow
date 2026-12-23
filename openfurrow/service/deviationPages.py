# SPDX-License-Identifier: Apache-2.0
"""The pages of a trial's deviations: what happened to a plot that the plan did not foresee."""

from __future__ import annotations

from collections.abc import Callable

from flask import Blueprint, Response, redirect, render_template, request, url_for

from openfurrow.identity.model import Permission
from openfurrow.schema import AnalysisConsequence, Deviation, DeviationExtent, DeviationKind, PlotNote
from openfurrow.schema.plotNote import notesByPlot
from openfurrow.schema.deviation import factsFrom, withdrawalFrom
from openfurrow.workspace import DeviationError, NotFoundError, Workspace

_done = ("recorded", "changed", "withdrawn")


def statedFromNote(note: PlotNote) -> dict:
  """A deviation as a note leaves it: what was seen, where and by whom, with the kind and the consequence still to say."""
  return _blank | {
    "noticedOn": note.writtenOn.isoformat(), "noticedBy": note.writtenBy, "description": note.text,
    "extent": DeviationExtent.plots.value, "numbers": str(note.plotNumber), "assessmentCode": note.assessmentCode or "",
  }


def deviationContext(workspace: Workspace, trialCode: str, held: frozenset | None = None) -> dict:
  """What the trial page shows of the trial's deviations: the list, and the mark each plot of the map carries."""
  marks = {}
  for plotNumber, concerning in workspace.plotDeviations(trialCode).items():
    marks[plotNumber] = {
      "numbers": ", ".join(str(deviation.number) for deviation in concerning),
      "excluding": any(deviation.consequence is AnalysisConsequence.valuesExcluded for deviation in concerning),
    }
  written = workspace.plotNotes(trialCode)
  return {
    "deviations": workspace.deviations(trialCode),
    "plotNotes": written,
    "plotNoteMarks": {plotNumber: ", ".join(str(note.number) for note in notes) for plotNumber, notes in notesByPlot(written).items()},
    "plotDeviations": marks,
    "mayRecordDeviations": Permission.editRecord in (workspace.permissionsAt(f"trial:{trialCode}") if held is None else held),
  }


def entryExclusions(workspace: Workspace, trialCode: str, assessmentCode: str) -> tuple[dict[int, str], str | None]:
  """The numbers of the deviations that exclude each plot's values from an assessment's analysis, or why that is not known yet."""
  try:
    excluded = workspace.excludedPlots(trialCode, assessmentCode)
  except DeviationError as error:
    return {}, str(error)
  return {
    plotNumber: ", ".join(str(deviation.number) for deviation in excluding) for plotNumber, excluding in excluded.items()
  }, None


def _numbers(text: str) -> list[int] | None:
  """The numbers typed in a box, separated by commas, semicolons or spaces."""
  words = text.replace(",", " ").replace(";", " ").replace("\u060c", " ").split()
  if not all(word.isdecimal() for word in words):
    return None
  return [int(word) for word in words]


def _typed(form) -> dict:
  return {
    "kind": form.get("kind", ""),
    "noticedOn": form.get("noticedOn", "").strip(),
    "noticedBy": form.get("noticedBy", "").strip(),
    "description": form.get("description", "").strip(),
    "extent": form.get("extent", ""),
    "numbers": form.get("numbers", "").strip(),
    "applicationCode": form.get("applicationCode", ""),
    "assessmentCode": form.get("assessmentCode", ""),
    "appliedTreatmentCode": form.get("appliedTreatmentCode", ""),
    "consequence": form.get("consequence", ""),
    "excludedFrom": form.get("excludedFrom", "").strip(),
    "excludedAssessmentCodes": form.getlist("excludedAssessmentCodes"),
  }


def _typedFrom(deviation: Deviation) -> dict:
  return {
    "kind": deviation.kind.value,
    "noticedOn": deviation.noticedOn.isoformat(),
    "noticedBy": deviation.noticedBy,
    "description": deviation.description,
    "extent": deviation.extent.value,
    "numbers": ", ".join(str(number) for number in deviation.blocks + deviation.plotNumbers),
    "applicationCode": deviation.applicationCode or "",
    "assessmentCode": deviation.assessmentCode or "",
    "appliedTreatmentCode": deviation.appliedTreatmentCode or "",
    "consequence": deviation.consequence.value,
    "excludedFrom": "" if deviation.excludedFrom is None else deviation.excludedFrom.isoformat(),
    "excludedAssessmentCodes": list(deviation.excludedAssessmentCodes),
  }


_blank = {
  "kind": "", "noticedOn": "", "noticedBy": "", "description": "", "extent": "", "numbers": "", "applicationCode": "",
  "assessmentCode": "", "appliedTreatmentCode": "", "consequence": "", "excludedFrom": "", "excludedAssessmentCodes": [],
}


class _NotNumbers(Exception):
  """The box of block or plot numbers holds something that is not a number."""


def _stated(typed: dict) -> dict:
  """What the form states, as the facts of a deviation are written."""
  numbers = _numbers(typed["numbers"])
  if numbers is None:
    raise _NotNumbers()
  blocks = typed["extent"] == DeviationExtent.blocks.value
  return {
    "kind": typed["kind"],
    "noticedOn": typed["noticedOn"],
    "noticedBy": typed["noticedBy"],
    "description": typed["description"],
    "extent": typed["extent"],
    "blocks": numbers if blocks else [],
    "plotNumbers": [] if blocks else numbers,
    "applicationCode": typed["applicationCode"] or None,
    "assessmentCode": typed["assessmentCode"] or None,
    "appliedTreatmentCode": typed["appliedTreatmentCode"] or None,
    "consequence": typed["consequence"],
    "excludedFrom": typed["excludedFrom"] or None,
    "excludedAssessmentCodes": typed["excludedAssessmentCodes"],
  }


def registerDeviationPages(blueprint: Blueprint, workspace: Workspace, translatorOf: Callable, contextOf: Callable,
                           localized: Callable) -> None:
  """Add the deviation pages to the web interface's blueprint."""

  def choices(trialCode: str) -> dict:
    package = workspace.loadPackage(trialCode)
    return {
      "package": package,
      "kinds": [kind.value for kind in DeviationKind],
      "extents": [extent.value for extent in DeviationExtent],
      "consequences": [consequence.value for consequence in AnalysisConsequence],
      "mayRecordDeviations": Permission.editRecord in workspace.permissionsAt(f"trial:{trialCode}"),
      "plotNotes": workspace.plotNotes(trialCode),
      "fromNote": None,
    }

  def facts(typed: dict, translator):
    try:
      return factsFrom(_stated(typed))
    except _NotNumbers:
      raise DeviationError(translator.text("web.deviations.problem.numbers", text=typed["numbers"])) from None

  @blueprint.route("/trials/<trialCode>/deviations", methods=["GET", "POST"])
  def deviations(trialCode: str) -> Response:
    """A trial's deviations, and the form that records one."""
    translator = translatorOf()
    context = choices(trialCode) | {"typed": _blank, "problem": None, "notice": None}
    asked = request.args.get("fromNote", type=int)
    if asked is not None and request.method == "GET":
      note = next((one for one in context["plotNotes"] if one.number == asked), None)
      if note is None:
        raise NotFoundError(f"trial '{trialCode}' has no note {asked}")
      context |= {"typed": statedFromNote(note), "fromNote": asked}
    if request.method == "POST":
      context["typed"] = _typed(request.form)
      try:
        workspace.recordDeviation(trialCode, facts(context["typed"], translator))
      except DeviationError as error:
        context["problem"] = translator.text("web.deviations.problem", reason=str(error))
      else:
        return redirect(localized(url_for("web.deviations", trialCode=trialCode, done="recorded"), translator))
    done = request.args.get("done")
    if done in _done:
      context["notice"] = translator.text(f"web.deviations.done.{done}")
    context["deviations"] = workspace.deviations(trialCode)
    return Response(render_template("deviations.html", **context, **contextOf(translator)),
                    status=400 if context["problem"] else 200)

  @blueprint.route("/trials/<trialCode>/deviations/<int:number>", methods=["GET", "POST"])
  def deviation(trialCode: str, number: int) -> Response:
    """One deviation: its facts stated anew, or its withdrawal."""
    translator = translatorOf()
    current = next((found for found in workspace.deviations(trialCode) if found.number == number), None)
    if current is None:
      raise NotFoundError(f"trial '{trialCode}' has no deviation {number}")
    context = choices(trialCode) | {
      "typed": _typedFrom(current), "problem": None,
      "withdrawal": {"withdrawnOn": "", "withdrawnBy": "", "reason": ""},
    }
    if request.method == "POST":
      action = request.form.get("action")
      try:
        if action == "change":
          context["typed"] = _typed(request.form)
          workspace.changeDeviation(trialCode, number, facts(context["typed"], translator))
          done = "changed"
        elif action == "withdraw":
          context["withdrawal"] = {
            name: request.form.get(name, "").strip() for name in ("withdrawnOn", "withdrawnBy", "reason")
          }
          workspace.withdrawDeviation(trialCode, number, withdrawalFrom(context["withdrawal"]))
          done = "withdrawn"
        else:
          raise DeviationError(f"unknown action '{action}'")
      except DeviationError as error:
        context["problem"] = translator.text("web.deviations.problem", reason=str(error))
      else:
        return redirect(localized(url_for("web.deviations", trialCode=trialCode, done=done), translator))
    context["deviation"] = current
    return Response(render_template("deviation.html", **context, **contextOf(translator)),
                    status=400 if context["problem"] else 200)
