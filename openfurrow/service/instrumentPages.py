# SPDX-License-Identifier: Apache-2.0
"""The pages of the instruments a trial is measured with, and of what says they were fit to measure with."""

from __future__ import annotations

import datetime
from collections.abc import Callable

from flask import Blueprint, Response, redirect, render_template, request, url_for
from pydantic import ValidationError

from openfurrow.identity.model import Permission
from openfurrow.schema.instrument import Instrument, InstrumentKind, ServiceKind, ServiceRecord, lastServiced, nextDue
from openfurrow.service.modelForm import FieldGroup, FieldKind, enumerationOf, formItems, modelsIn, postedForm, shapeOf, startingText, storedText, valuesFrom
from openfurrow.service.recordPages import problemText
from openfurrow.service.recordWords import choiceKey, helpKey, labelKey
from openfurrow.workspace import NotFoundError, StoreError, Workspace

instrumentModels = modelsIn(Instrument) | modelsIn(ServiceRecord)


class _InstrumentPart:
  """What the record's field macros ask of the page they are on."""

  name = "instrument"
  tables = frozenset()


def _said(error: Exception, translator) -> str:
  if isinstance(error, ValidationError):
    found = error.errors()[0]
    where = ".".join(str(step) for step in found["loc"])
    return f"{where}: {problemText(found, translator)}" if where else problemText(found, translator)
  return str(error)


def registerInstrumentPages(blueprint: Blueprint, workspace: Workspace, translatorOf: Callable, contextOf: Callable, localized: Callable) -> None:
  def mayManage() -> bool:
    return bool(workspace.scopesGranting(Permission.manageRegistry))

  def fieldWords(translator, model: type) -> dict:
    return {
      "labelOf": lambda item: translator.text(labelKey(item.model, item.setting)),
      "choiceLabel": lambda item, choice: translator.text(choiceKey(enumerationOf(instrumentModels[item.model], item.setting), choice)) if item.kind is FieldKind.choice else choice,
      "helpOf": lambda item: translator.text(helpKey(item.model, item.setting)) if helpKey(item.model, item.setting) else None,
      "picks": lambda item: [], "shapeOf": shapeOf, "isGroup": lambda item: isinstance(item, FieldGroup), "isFilled": lambda group: True,
      "suggestions": {}, "part": _InstrumentPart, "readOnly": not mayManage(),
    }

  @blueprint.get("/instruments")
  def instruments() -> Response:
    """Every instrument, what it was last calibrated on and when it is due again."""
    translator = translatorOf()
    records = workspace.serviceRecords()
    byInstrument: dict[str, list[ServiceRecord]] = {}
    for one in records:
      byInstrument.setdefault(one.instrumentCode, []).append(one)
    today = datetime.date.today()
    shown = []
    for instrument in workspace.instruments():
      own = byInstrument.get(instrument.instrumentCode, [])
      calibrated = lastServiced(own, ServiceKind.calibration)
      due = nextDue(own)
      shown.append({"instrument": instrument, "calibrated": calibrated, "due": due, "overdue": due is not None and due < today and instrument.retiredOn is None, "records": len(own)})
    return Response(render_template("instruments.html", shown=shown, mayManage=mayManage(), kinds=list(InstrumentKind), **contextOf(translator)))

  @blueprint.route("/instruments/edit", methods=["GET", "POST"])
  def instrumentForm() -> Response:
    """An instrument's form: a new one, or the one named by `instrument`."""
    translator = translatorOf()
    code = request.args.get("instrument")
    held = Instrument(instrumentCode="-", name="-") if code is None else workspace.instrument(code)
    problemsOf: dict[str, list[str]] = {}
    status = 200
    if request.method == "POST":
      items, typed = postedForm(Instrument, request.form)
      if request.form.get("delete") == "yes" and code is not None:
        workspace.deleteInstrument(code)
        return redirect(localized(url_for("web.instruments"), translator))
      reading = valuesFrom(items, typed, translator.decimalSeparator)
      problemsOf = {problem.name: [translator.text(f"web.record.problem.{problem.reason}")] for problem in reading.problems}
      if not problemsOf:
        try:
          workspace.saveInstrument(Instrument.model_validate(reading.values))
          return redirect(localized(url_for("web.instruments"), translator))
        except (ValidationError, StoreError) as error:
          problemsOf[""] = [_said(error, translator)]
      status = 400
    else:
      data = held.model_dump(mode="json")
      items = formItems(Instrument)
      typed = storedText(items, data, translator.decimalSeparator) if code is not None else startingText(items, translator.decimalSeparator)
    return Response(render_template("instrumentForm.html", was=code, items=items, typed=typed, problemsOf=problemsOf, **fieldWords(translator, Instrument),
                                    **contextOf(translator)), status=status)

  @blueprint.route("/instruments/<instrumentCode>", methods=["GET", "POST"])
  def instrument(instrumentCode: str) -> Response:
    """One instrument with its service records, and the form that adds one."""
    translator = translatorOf()
    held = workspace.instrument(instrumentCode)
    problemsOf: dict[str, list[str]] = {}
    status = 200
    items = formItems(ServiceRecord, chosen=lambda shape: shape not in ("recordID", "instrumentCode"))
    typed = startingText(items, translator.decimalSeparator)
    if request.method == "POST":
      if not mayManage():
        workspace.require(Permission.manageRegistry, "server")
      items, typed = postedForm(ServiceRecord, request.form, chosen=lambda shape: shape not in ("recordID", "instrumentCode"))
      reading = valuesFrom(items, typed, translator.decimalSeparator)
      problemsOf = {problem.name: [translator.text(f"web.record.problem.{problem.reason}")] for problem in reading.problems}
      if not problemsOf:
        try:
          workspace.addServiceRecord(ServiceRecord.model_validate(reading.values | {"instrumentCode": instrumentCode}))
          return redirect(localized(url_for("web.instrument", instrumentCode=instrumentCode), translator))
        except (ValidationError, StoreError, NotFoundError) as error:
          problemsOf[""] = [_said(error, translator)]
      status = 400
    records = workspace.serviceRecords(instrumentCode)
    return Response(render_template("instrument.html", instrument=held, records=records, due=nextDue(records), items=items, typed=typed, problemsOf=problemsOf,
                                    **fieldWords(translator, ServiceRecord), **contextOf(translator)), status=status)
