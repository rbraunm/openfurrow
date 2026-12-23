# SPDX-License-Identifier: Apache-2.0
"""The pages of a trial's samples: what was taken from a plot, the laboratory it went to, and what came back."""

from __future__ import annotations

import datetime
from collections.abc import Callable

from flask import Blueprint, Response, redirect, render_template, request, url_for
from pydantic import ValidationError

from openfurrow.identity.model import Permission
from openfurrow.reports.qrCode import qrSVG
from openfurrow.schema.sample import SampleError, sampleFrom, samplesHeld, submissionFrom, submissionOfSample
from openfurrow.store.database import StoreError
from openfurrow.workspace import NotFoundError, ObservationImportError, ReasonNeeded, Workspace

_blankSample = {"sampleCode": "", "plotNumber": "", "subsample": "", "material": "", "takenOn": "", "takenBy": "",
                "amountValue": "", "amountUnit": "", "storage": "", "note": ""}
_blankSubmission = {"submissionCode": "", "laboratory": "", "sentOn": "", "sentBy": "", "consignment": ""}
_blankReturn = {"receivedOn": "", "reportedOn": "", "reportReference": "", "reason": ""}
def _statedFrom(sample) -> dict:
  """A sample as the form holds it, so that changing one starts from what it says."""
  return {
    "sampleCode": sample.sampleCode, "plotNumber": str(sample.plotNumber),
    "subsample": "" if sample.subsample is None else str(sample.subsample), "material": sample.material,
    "takenOn": sample.takenOn.isoformat(), "takenBy": sample.takenBy,
    "amountValue": "" if sample.amount is None else str(sample.amount.value),
    "amountUnit": "" if sample.amount is None else sample.amount.unit,
    "storage": sample.storage or "", "note": sample.note or "",
  }


_blankRound = {"prefix": "", "block": "", "material": "", "takenOn": "", "takenBy": "", "amountValue": "",
               "amountUnit": "", "storage": ""}


def _typed(form, blank: dict) -> dict:
  return {name: form.get(name, "").strip() for name in blank}


def _statedSample(typed: dict, assessmentCodes: list[str], said: str = "") -> dict:
  """What the form states, as the facts of a sample are written; `said` is what to answer for half an amount."""
  amount = None
  if typed["amountValue"] or typed["amountUnit"]:
    if not (typed["amountValue"] and typed["amountUnit"]):
      raise SampleError(said or "how much was taken is a number and the unit it is in, e.g. 500 and g")
    amount = {"value": typed["amountValue"], "unit": typed["amountUnit"]}
  return {
    "sampleCode": typed["sampleCode"],
    "plotNumber": typed["plotNumber"],
    "subsample": typed["subsample"] or None,
    "material": typed["material"],
    "takenOn": typed["takenOn"],
    "takenBy": typed["takenBy"],
    "amount": amount,
    "storage": typed["storage"] or None,
    "assessmentCodes": assessmentCodes,
    "note": typed["note"] or None,
  }


def _round(typed: dict, plots: list[int], assessmentCodes: list[str], said: str = "") -> list[dict]:
  """A sample of every plot of the round, each stating what the one form says and taking the plot's number into its code."""
  return [_statedSample(
    {name: typed.get(name, "") for name in _blankSample} | {
      "sampleCode": f"{typed['prefix']}{number}", "plotNumber": str(number), "subsample": "", "note": ""},
    assessmentCodes, said) for number in plots]


def _said(error: Exception, translator) -> str:
  """What went wrong, in the reader's words where the schema is what refused it."""
  if isinstance(error, ValidationError):
    return "; ".join(problem["msg"].removeprefix("Value error, ") for problem in error.errors())
  phrase = getattr(error, "phrase", None)
  return str(error) if phrase is None else phrase.said(translator)


def registerSamplePages(blueprint: Blueprint, workspace: Workspace, translatorOf: Callable, contextOf: Callable,
                        localized: Callable) -> None:
  """Add the sample pages to the web interface's blueprint."""

  def listing(trialCode: str) -> dict:
    package = workspace.loadPackage(trialCode)
    taken, sent = workspace.samples(trialCode), workspace.submissions(trialCode)
    plots = workspace.layoutFor(trialCode).plots
    ofBlock: dict[int, list[int]] = {}
    for plot in plots:
      ofBlock.setdefault(plot.block, []).append(plot.plotNumber)
    return {
      "package": package,
      "samples": taken,
      "submissions": sent,
      "sentIn": {one.sampleCode: submissionOfSample(one.sampleCode, sent) for one in taken},
      "paperSize": workspace.paperSizeFor(trialCode).cssSize,
      "held": samplesHeld(taken, sent),
      "plots": [plot.plotNumber for plot in plots],
      "blocks": sorted(ofBlock),
      "plotsOfBlock": ofBlock,
      "assessments": [one for one in package.assessments if one.calculation is None],
      "maySample": Permission.enterValues in workspace.permissionsAt(f"trial:{trialCode}"),
    }

  @blueprint.route("/trials/<trialCode>/samples", methods=["GET", "POST"])
  def samples(trialCode: str) -> Response:
    """A trial's samples and submissions, the form that takes a sample, and the form that sends a set to a laboratory."""
    translator = translatorOf()
    asked = request.args.get("sample", "")
    held = {one.sampleCode: one for one in listing(trialCode)["samples"]}
    changing = asked if asked in held and listing(trialCode)["sentIn"].get(asked) is None else ""
    context = listing(trialCode) | {
      "changing": changing,
      "typedSample": (_statedFrom(held[changing]) if changing
                      else _blankSample | {"takenOn": datetime.date.today().isoformat()}),
      "typedSubmission": _blankSubmission | {"sentOn": datetime.date.today().isoformat()},
      "typedRound": _blankRound | {"takenOn": datetime.date.today().isoformat()},
      "problem": None, "problemOf": None,
    }
    if request.method == "POST":
      workspace.require(Permission.enterValues, f"trial:{trialCode}")
      action = request.form.get("action")
      try:
        if action in ("take", "change"):
          context["typedSample"] = _typed(request.form, _blankSample)
          chosen = request.form.getlist("assessmentCodes")
          stated = sampleFrom(_statedSample(
            context["typedSample"], chosen, translator.text("web.samples.problem.amount")))
          (workspace.changeSample if action == "change" else workspace.takeSample)(trialCode, stated)
        elif action == "round":
          context["typedRound"] = _typed(request.form, _blankRound)
          chosen = request.form.getlist("assessmentCodes")
          block = context["typedRound"]["block"]
          plots = context["plots"] if not block else context["plotsOfBlock"].get(int(block), [])
          workspace.takeSamples(trialCode, [sampleFrom(one) for one in _round(
            context["typedRound"], plots, chosen, translator.text("web.samples.problem.amount"))])
        elif action == "submit":
          context["typedSubmission"] = _typed(request.form, _blankSubmission)
          stated = dict(context["typedSubmission"])
          stated["consignment"] = stated["consignment"] or None
          stated["sampleCodes"] = request.form.getlist("sampleCodes")
          workspace.submitSamples(trialCode, submissionFrom(stated))
        else:
          raise SampleError(f"unknown action '{action}'")
      except (SampleError, ValidationError, StoreError) as error:
        context["problem"], context["problemOf"] = _said(error, translator), action
      else:
        return redirect(localized(url_for("web.samples", trialCode=trialCode), translator))
    # The page is drawn only where nothing was written: a round, a sample or a consignment that went in redirects.
    return Response(render_template("samples.html", **context, **contextOf(translator)),
                    status=400 if context["problem"] else 200)

  @blueprint.get("/trials/<trialCode>/samples/labels")
  def sampleLabels(trialCode: str) -> Response:
    """A label for each sample's container: its code large, its plot, and that code as a barcode."""
    translator = translatorOf()
    context = listing(trialCode)
    asked = request.args.get("submission")
    carried = context["samples"]
    if asked is not None:
      sent = next((one for one in context["submissions"] if one.submissionCode == asked), None)
      if sent is None:
        raise NotFoundError(f"trial '{trialCode}' has no submission '{asked}'")
      carried = [one for one in carried if one.sampleCode in sent.sampleCodes]
    labels = [{"sample": one, "code": qrSVG(one.sampleCode, translator.text("web.samples.labelOf", sample=one.sampleCode))}
              for one in carried]
    return Response(render_template("sampleLabels.html", **context, labels=labels, shownSubmission=asked,
                                    **contextOf(translator)))

  @blueprint.route("/trials/<trialCode>/submissions/<submissionCode>", methods=["GET", "POST"])
  def submission(trialCode: str, submissionCode: str) -> Response:
    """One submission: what it carried, the day the laboratory had it and reported, and the file it returned."""
    translator = translatorOf()
    context = listing(trialCode) | {"typedReturn": dict(_blankReturn), "problem": None, "notice": None}
    current = next((one for one in context["submissions"] if one.submissionCode == submissionCode), None)
    if current is None:
      raise NotFoundError(f"trial '{trialCode}' has no submission '{submissionCode}'")
    if request.method == "POST":
      workspace.require(Permission.enterValues, f"trial:{trialCode}")
      action = request.form.get("action")
      context["typedReturn"] = _typed(request.form, _blankReturn)
      typed = context["typedReturn"]
      try:
        if action == "received":
          workspace.recordLaboratoryReceipt(trialCode, submissionCode, _day(typed["receivedOn"]))
        elif action == "reported":
          workspace.recordLaboratoryReport(trialCode, submissionCode, _day(typed["reportedOn"]),
                                           typed["reportReference"] or None)
        elif action == "results":
          upload = request.files.get("file")
          if not upload or not upload.filename:
            raise SampleError(translator.text("web.samples.problem.noFile"))
          changed = workspace.importLaboratoryFile(trialCode, submissionCode, upload.filename, upload.read(),
                                                   reason=typed["reason"] or None)
          return redirect(localized(url_for("web.submission", trialCode=trialCode, submissionCode=submissionCode,
                                            values=changed), translator))
        else:
          raise SampleError(f"unknown action '{action}'")
      except (SampleError, ValidationError, StoreError, ObservationImportError, ReasonNeeded) as error:
        context["problem"] = _said(error, translator)
      else:
        return redirect(localized(url_for("web.submission", trialCode=trialCode, submissionCode=submissionCode),
                                  translator))
    written = request.args.get("values", type=int)
    if written is not None:
      context["notice"] = translator.text("web.samples.done.results", values=written)
    context["submission"] = next(one for one in context["submissions"] if one.submissionCode == submissionCode)
    context["carried"] = [one for one in context["samples"] if one.sampleCode in context["submission"].sampleCodes]
    return Response(render_template("submission.html", **context, **contextOf(translator)),
                    status=400 if context["problem"] else 200)


def _day(text: str) -> datetime.date:
  """The day a date box holds."""
  try:
    return datetime.date.fromisoformat(text)
  except ValueError as error:
    raise SampleError(f"'{text}' is no day, which is written as 2026-10-02") from error
