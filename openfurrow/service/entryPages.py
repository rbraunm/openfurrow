# SPDX-License-Identifier: Apache-2.0
"""Typing an assessment's values plot by plot, and the history of each value."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable

from flask import Blueprint, Response, redirect, render_template, request, url_for

from openfurrow.importers.entry import EntryRefused, NothingToRecord, readEntry, writeEntry
from openfurrow.schema.assessment import AssessmentDataType, Rating
from openfurrow.schema.document import isOutOfRange
from openfurrow.schema.observation import Observation
from openfurrow.schema.valueRecord import HeldValue
from openfurrow.service.deviationPages import entryExclusions
from openfurrow.workspace import ReasonNeeded, ValueConflict, Workspace


def limitsText(rating: Rating, translator) -> str | None:
  """A numeric rating's limits in the reader's words; None when it has none."""
  if rating.dataType is not AssessmentDataType.numeric:
    return None
  low, high = rating.minValue, rating.maxValue

  def number(value: float) -> str:
    return writeEntry(value, translator.decimalSeparator)

  if low is not None and high is not None:
    return translator.text("report.ratings.range", low=number(low), high=number(high))
  if low is not None:
    return translator.text("report.ratings.atLeast", low=number(low))
  if high is not None:
    return translator.text("report.ratings.atMost", high=number(high))
  return None


def cellName(plotNumber: int, subsample: int | None) -> str:
  return str(plotNumber) if subsample is None else f"{plotNumber}-{subsample}"


def _rows(layout, shows: bool = True) -> list[dict]:
  rows = [
    {"plotNumber": p.plotNumber, "block": p.block, "treatmentCode": p.treatmentCode if shows else None, "checkOf": None}
    for p in layout.plots
  ] + [
    {"plotNumber": c.plotNumber, "block": c.block, "treatmentCode": None,
     "checkOf": ", ".join(str(number) for number in c.pairedPlots) if shows else None}
    for c in layout.checkPlots
  ]
  return sorted(rows, key=lambda row: row["plotNumber"])


# A table of more plots than this is typed block by block: a page of two thousand rows is slow to open and hard to keep a place in.
atATime = 240


def registerEntryPages(
  blueprint: Blueprint, workspace: Workspace, translatorOf: Callable, contextOf: Callable, localized: Callable,
) -> None:
  @blueprint.route("/trials/<trialCode>/entry", methods=["GET", "POST"])
  def entry(trialCode: str) -> Response:
    """Type one assessment's values plot by plot; only what was changed is saved, over the value it was changed from."""
    translator = translatorOf()
    package = workspace.loadPackage(trialCode)
    context = {
      "package": package,
      "assessments": [
        {"code": a.assessmentCode, "name": package.ratingFor(a.assessmentCode).name} for a in package.recordedAssessments
      ],
      "assessment": None,
    }
    assessmentCode = request.args.get("assessment")
    if assessmentCode is None:
      return Response(render_template("entry.html", **context, **contextOf(translator)))
    if assessmentCode not in {a.assessmentCode for a in package.recordedAssessments}:
      return Response(f"no assessment '{assessmentCode}' in trial '{trialCode}'", status=404)
    rating = package.ratingFor(assessmentCode)
    subsamples = package.assessmentFor(assessmentCode).subsamples
    separator = translator.decimalSeparator
    stored = {
      (o.plotNumber, o.subsample): o for o in workspace.loadObservations(trialCode) if o.assessmentCode == assessmentCode
    }
    changes = Counter(
      one.plotNumber for one in workspace.valueHistory(trialCode, assessmentCode) if one.revision > 1)
    excludedBy, exclusionUnknown = entryExclusions(workspace, trialCode, assessmentCode)
    noted = workspace.notesByPlot(trialCode)
    numbers = [None] if subsamples is None else list(range(1, subsamples.count + 1))
    every = _rows(workspace.layoutFor(trialCode), workspace.showsAllocation(trialCode))
    blocks = sorted({row["block"] for row in every})
    asked = request.args.get("block", type=int)
    everyPlot = request.args.get("plots") == "all" or len(blocks) < 2
    chosen = None if everyPlot else (asked if asked in blocks else (blocks[0] if len(every) > atATime else None))
    rows = every if chosen is None else [row for row in every if row["block"] == chosen]
    for row in rows:
      row["excludedBy"] = excludedBy.get(row["plotNumber"])
      written = noted.get(row["plotNumber"], [])
      row["noted"] = written[-1].text if written else None
      row["changes"] = changes.get(row["plotNumber"], 0)
      row["cells"] = []
      for subsample in numbers:
        observation = stored.get((row["plotNumber"], subsample))
        text = writeEntry(observation.value if observation else None, separator, bool(observation and observation.notAvailable))
        row["cells"].append({
          "name": cellName(row["plotNumber"], subsample), "subsample": subsample, "text": text, "opened": text,
          "confirmed": bool(observation and observation.outOfRangeConfirmed), "problem": None, "flagged": False, "conflict": None,
        })

    refused = flagged = conflicting = False
    failure = None
    reason = ""
    if request.method == "POST":
      reason = request.form.get("reason", "").strip()
      entered: list[Observation] = []
      opened: dict[tuple[int, int | None], HeldValue] = {}
      for row in rows:
        for cell in row["cells"]:
          key = (row["plotNumber"], cell["subsample"])
          asOpened = request.form.get(f"opened-{cell['name']}", cell["text"])
          typed = request.form.get(f"value-{cell['name']}", asOpened)
          ticked = request.form.get(f"confirm-{cell['name']}") == "yes"
          if typed.strip() == asOpened and ticked == cell["confirmed"]:
            continue
          cell["text"], cell["opened"] = typed, asOpened
          try:
            value = readEntry(typed, rating, separator)
            before = readEntry(asOpened, rating, separator)
          except EntryRefused as refusal:
            cell["problem"] = translator.text(refusal.reasonKey, **refusal.placeholders)
            refused = True
            continue
          absent = isinstance(value, NothingToRecord)
          value = None if absent else value
          outside = isinstance(value, float) and isOutOfRange(rating, value)
          cell["confirmed"] = outside and ticked
          if outside and not ticked:
            cell["flagged"] = flagged = True
          opened[key] = HeldValue(value=None if isinstance(before, NothingToRecord) else before)
          entered.append(Observation(
            plotNumber=key[0], assessmentCode=assessmentCode, value=value, outOfRangeConfirmed=outside, subsample=key[1], notAvailable=absent))
      if not refused and not flagged:
        try:
          count = workspace.recordValues(trialCode, assessmentCode, entered, reason, opened)
          return redirect(localized(url_for(
            "web.entry", trialCode=trialCode, assessment=assessmentCode, saved=count,
            block=chosen, plots="all" if chosen is None and len(blocks) > 1 else None), translator))
        except ReasonNeeded:
          failure = translator.text("web.entry.reasonNeeded")
        except ValueConflict as conflict:
          conflicting = True
          cells = {(row["plotNumber"], cell["subsample"]): cell for row in rows for cell in row["cells"]}
          for one in conflict.conflicts:
            cell = cells[(one.plotNumber, one.subsample)]
            now = writeEntry(one.stored, separator)
            cell["opened"] = now
            cell["conflict"] = translator.text(
              "web.entry.conflict", stored=now or translator.text("web.entry.noValue"), who=one.changedBy or "?",
              when=translator.text("web.entry.moment", date=(one.changedAt or "?")[:10], time=(one.changedAt or "")[11:16]))
    saved = request.args.get("saved", type=int) if request.method == "GET" else None
    context |= {
      "assessment": package.assessmentFor(assessmentCode), "rating": rating,
      "numeric": rating.dataType is AssessmentDataType.numeric, "limits": limitsText(rating, translator), "rows": rows,
      "days": rating.dataType is AssessmentDataType.date,
      "subsampleNumbers": [number for number in numbers if number is not None],
      "entered": sum(1 for row in every if any((stored.get((row["plotNumber"], number)) or Observation(
        plotNumber=row["plotNumber"], assessmentCode=assessmentCode, value=None)).value is not None for number in numbers)),
      "total": len(every),
      "saved": saved, "refused": refused, "flagged": flagged, "conflicting": conflicting, "failure": failure, "reason": reason,
      "holdsValues": any(cell["opened"] for row in rows for cell in row["cells"]), "exclusionUnknown": exclusionUnknown,
      "blocks": blocks, "block": chosen, "plotsInAll": len(every), "paging": len(every) > atATime or chosen is not None,
    }
    status = 409 if conflicting else 400 if refused or failure else 200
    return Response(render_template("entry.html", **context, **contextOf(translator)), status=status)

  @blueprint.get("/trials/<trialCode>/history")
  def valueHistory(trialCode: str) -> Response:
    """Every state a plot's values have had, or an assessment's."""
    translator = translatorOf()
    package = workspace.loadPackage(trialCode)
    assessmentCode = request.args.get("assessment") or None
    plotNumber = request.args.get("plot", type=int)
    revisions = workspace.valueHistory(trialCode, assessmentCode, plotNumber)
    return Response(render_template(
      "valueHistory.html", package=package, assessmentCode=assessmentCode, plotNumber=plotNumber,
      revisions=[one.model_dump() | {"shown": writeEntry(one.value, translator.decimalSeparator)} for one in revisions],
      **contextOf(translator)))
