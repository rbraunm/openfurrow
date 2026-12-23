# SPDX-License-Identifier: Apache-2.0
"""The pages of the quality assurance unit: its master schedule, and the inspections of each trial."""

from __future__ import annotations

import csv
import io
from collections.abc import Callable

from flask import Blueprint, Response, redirect, render_template, request, url_for
from pydantic import ValidationError

from openfurrow.identity.model import Permission
from openfurrow.schema.inspection import Inspection, InspectionKind
from openfurrow.service.modelForm import FieldGroup, FieldKind, enumerationOf, formItems, modelsIn, postedForm, shapeOf, startingText, valuesFrom
from openfurrow.service.recordPages import problemText
from openfurrow.service.recordWords import choiceKey, helpKey, labelKey
from openfurrow.workspace import NotFoundError, StoreError, Workspace

inspectionModels = modelsIn(Inspection)
scheduleColumns = ("substances", "code", "title", "testSystem", "nature", "startedOn", "status", "sponsor", "studyDirector", "inspections", "lastInspectedOn")
_known = ("inspectionID", "trialCode")


class _InspectionPart:
  """What the record's field macros ask of the page they are on."""

  name = "inspection"
  tables = frozenset()


def _said(error: Exception, translator) -> str:
  if isinstance(error, ValidationError):
    found = error.errors()[0]
    where = ".".join(str(step) for step in found["loc"])
    return f"{where}: {problemText(found, translator)}" if where else problemText(found, translator)
  return str(error)


def registerInspectionPages(blueprint: Blueprint, workspace: Workspace, translatorOf: Callable, contextOf: Callable, localized: Callable) -> None:
  def mayInspect(trialCode: str) -> bool:
    return Permission.inspectQuality in workspace.permissionsAt(f"trial:{trialCode}")

  def fieldWords(translator) -> dict:
    return {
      "labelOf": lambda item: translator.text(labelKey(item.model, item.setting)),
      "choiceLabel": lambda item, choice: translator.text(choiceKey(enumerationOf(inspectionModels[item.model], item.setting), choice)) if item.kind is FieldKind.choice else choice,
      "helpOf": lambda item: translator.text(helpKey(item.model, item.setting)) if helpKey(item.model, item.setting) else None,
      "picks": lambda item: [], "shapeOf": shapeOf, "isGroup": lambda item: isinstance(item, FieldGroup), "isFilled": lambda group: True,
      "suggestions": {}, "part": _InspectionPart, "readOnly": False,
    }

  @blueprint.get("/master-schedule")
  def masterSchedule() -> Response:
    """Every study indexed by its test substance, with its system, its nature, its days, its status and its director."""
    translator = translatorOf()
    return Response(render_template("masterSchedule.html", entries=workspace.masterSchedule(), columns=scheduleColumns,
                                    kinds=list(InspectionKind), **contextOf(translator)))

  @blueprint.get("/master-schedule.csv")
  def masterScheduleFile() -> Response:
    """The master schedule as a spreadsheet, as the quality assurance unit keeps it."""
    translator = translatorOf()
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow([translator.text(f"web.schedule.column.{column}") for column in scheduleColumns])
    for entry in workspace.masterSchedule():
      writer.writerow([
        "; ".join(entry.substances), entry.trialCode, entry.title, entry.testSystem, entry.nature, entry.startedOn or "",
        translator.text(f"web.schedule.status.{entry.status.value}"), entry.sponsor or "", entry.studyDirector or "",
        entry.inspections, entry.lastInspectedOn or ""])
    return Response("﻿" + out.getvalue(), mimetype="text/csv; charset=utf-8",
                    headers={"Content-Disposition": "attachment; filename=masterSchedule.csv"})

  @blueprint.route("/trials/<trialCode>/inspections", methods=["GET", "POST"])
  def inspections(trialCode: str) -> Response:
    """A trial's inspections, and the form the quality assurance unit records one with."""
    translator = translatorOf()
    chosen = lambda shape: shape not in _known
    items, typed = formItems(Inspection, chosen=chosen), None
    problemsOf: dict[str, list[str]] = {}
    status = 200
    if request.method == "POST":
      workspace.require(Permission.inspectQuality, f"trial:{trialCode}")
      items, typed = postedForm(Inspection, request.form, chosen=chosen)
      reading = valuesFrom(items, typed, translator.decimalSeparator)
      problemsOf = {problem.name: [translator.text(f"web.record.problem.{problem.reason}")] for problem in reading.problems}
      if not problemsOf:
        try:
          workspace.recordInspection(Inspection.model_validate(reading.values | {"trialCode": trialCode}))
          return redirect(localized(url_for("web.inspections", trialCode=trialCode), translator))
        except (ValidationError, StoreError, NotFoundError) as error:
          problemsOf[""] = [_said(error, translator)]
      status = 400
    if typed is None:
      typed = startingText(items, translator.decimalSeparator)
    return Response(render_template(
      "inspections.html", package=workspace.loadPackage(trialCode), inspections=workspace.inspections(trialCode),
      mayInspect=mayInspect(trialCode), items=items, typed=typed, problemsOf=problemsOf,
      **fieldWords(translator), **contextOf(translator)), status=status)
