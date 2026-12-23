# SPDX-License-Identifier: Apache-2.0
"""The pages of the batches a trial's substances come from: what each was found to be, where it went, and what was mixed from it."""

from __future__ import annotations

from collections.abc import Callable

from flask import Blueprint, Response, redirect, render_template, request, url_for
from pydantic import ValidationError

from openfurrow.identity.model import Permission
from openfurrow.schema.batch import Batch, BatchMovement, MixAnalysis, MovementKind, recoveryPercent
from openfurrow.service.modelForm import FieldGroup, FieldKind, enumerationOf, formItems, modelsIn, postedForm, shapeOf, startingText, storedText, valuesFrom
from openfurrow.service.recordPages import problemText
from openfurrow.service.recordWords import choiceKey, helpKey, labelKey
from openfurrow.workspace import NotFoundError, StoreError, Workspace

batchModels = modelsIn(Batch) | modelsIn(BatchMovement) | modelsIn(MixAnalysis)
_known = ("product", "batchCode")


class _BatchPart:
  """What the record's field macros ask of the page they are on."""

  name = "batch"
  tables = frozenset()


def _said(error: Exception, translator) -> str:
  if isinstance(error, ValidationError):
    found = error.errors()[0]
    where = ".".join(str(step) for step in found["loc"])
    return f"{where}: {problemText(found, translator)}" if where else problemText(found, translator)
  return str(error)


def registerBatchPages(blueprint: Blueprint, workspace: Workspace, translatorOf: Callable, contextOf: Callable, localized: Callable) -> None:
  def mayManage() -> bool:
    return bool(workspace.scopesGranting(Permission.manageRegistry))

  def fieldWords(translator) -> dict:
    return {
      "labelOf": lambda item: translator.text(labelKey(item.model, item.setting)),
      "choiceLabel": lambda item, choice: translator.text(choiceKey(enumerationOf(batchModels[item.model], item.setting), choice)) if item.kind is FieldKind.choice else choice,
      "helpOf": lambda item: translator.text(helpKey(item.model, item.setting)) if helpKey(item.model, item.setting) else None,
      "picks": lambda item: [], "shapeOf": shapeOf, "isGroup": lambda item: isinstance(item, FieldGroup), "isFilled": lambda group: True,
      "suggestions": {}, "part": _BatchPart, "readOnly": not mayManage(),
    }

  def named() -> tuple[str, str]:
    product, batchCode = request.args.get("product", ""), request.args.get("batch", "")
    if not product or not batchCode:
      raise NotFoundError("a batch is named by its product and its lot")
    return product, batchCode

  def _addRecord(model, kind: str, product: str, batchCode: str, record: Callable) -> Response:
    """A page whose one form records something of a batch: a movement, or an analysis of a mixture."""
    translator = translatorOf()
    chosen = lambda shape: shape not in _known and shape not in ("movementID", "analysisID")
    items, typed = formItems(model, chosen=chosen), None
    problemsOf: dict[str, list[str]] = {}
    status = 200
    if request.method == "POST":
      workspace.require(Permission.manageRegistry, "server")
      items, typed = postedForm(model, request.form, chosen=chosen)
      reading = valuesFrom(items, typed, translator.decimalSeparator)
      problemsOf = {problem.name: [translator.text(f"web.record.problem.{problem.reason}")] for problem in reading.problems}
      if not problemsOf:
        try:
          record(model.model_validate(reading.values | {"product": product, "batchCode": batchCode}))
          return redirect(localized(url_for("web.batch", product=product, batch=batchCode), translator))
        except (ValidationError, StoreError, NotFoundError) as error:
          problemsOf[""] = [_said(error, translator)]
      status = 400
    if typed is None:
      typed = startingText(items, translator.decimalSeparator)
    return Response(render_template("batchRecordForm.html", batch=workspace.batch(product, batchCode), kind=kind, items=items, typed=typed,
                                    problemsOf=problemsOf, **fieldWords(translator), **contextOf(translator)), status=status)

  @blueprint.get("/batches")
  def batches() -> Response:
    """Every batch, what it was found to be, and how much of it is out."""
    translator = translatorOf()
    wanted = request.args.get("find", "").strip().casefold()
    movements = workspace.batchMovements()
    shown = []
    for batch in workspace.batches():
      if wanted and wanted not in f"{batch.product} {batch.batchCode}".casefold():
        continue
      own = [one for one in movements if one.batchCode == batch.batchCode and one.product.casefold() == batch.product.casefold()]
      shown.append({"batch": batch, "movements": len(own),
                    "reserved": sum(1 for one in own if one.kind is MovementKind.reserved),
                    "analyses": len(workspace.mixAnalyses(batch.product, batch.batchCode))})
    return Response(render_template("batches.html", shown=shown, mayManage=mayManage(), find=request.args.get("find", ""), **contextOf(translator)))

  @blueprint.route("/batches/edit", methods=["GET", "POST"])
  def batchForm() -> Response:
    """A batch's form: a new one, or the one named by `product` and `batch`."""
    translator = translatorOf()
    product, batchCode = request.args.get("product"), request.args.get("batch")
    was = None if product is None or batchCode is None else (product, batchCode)
    problemsOf: dict[str, list[str]] = {}
    status = 200
    if request.method == "POST":
      items, typed = postedForm(Batch, request.form)
      if request.form.get("delete") == "yes" and was is not None:
        workspace.deleteBatch(*was)
        return redirect(localized(url_for("web.batches"), translator))
      reading = valuesFrom(items, typed, translator.decimalSeparator)
      problemsOf = {problem.name: [translator.text(f"web.record.problem.{problem.reason}")] for problem in reading.problems}
      if not problemsOf:
        try:
          workspace.saveBatch(Batch.model_validate(reading.values))
          return redirect(localized(url_for("web.batches"), translator))
        except (ValidationError, StoreError, NotFoundError) as error:
          problemsOf[""] = [_said(error, translator)]
      status = 400
    else:
      items = formItems(Batch)
      typed = (storedText(items, workspace.batch(*was).model_dump(mode="json"), translator.decimalSeparator) if was is not None
               else startingText(items, translator.decimalSeparator))
    return Response(render_template("batchForm.html", was=was, products=[one.name for one in workspace.products()], items=items, typed=typed,
                                    problemsOf=problemsOf, **fieldWords(translator), **contextOf(translator)), status=status)

  @blueprint.get("/batch")
  def batch() -> Response:
    """One batch: what it was found to be, where its amounts went, and what mixtures made from it were found to be."""
    translator = translatorOf()
    product, batchCode = named()
    analyses = workspace.mixAnalyses(product, batchCode)
    return Response(render_template(
      "batch.html", batch=workspace.batch(product, batchCode), movements=workspace.batchMovements(product, batchCode), analyses=analyses,
      recovery={one.analysisID: recoveryPercent(one) for one in analyses}, mayManage=mayManage(), **contextOf(translator)))

  @blueprint.route("/batch/movement", methods=["GET", "POST"])
  def batchMovementForm() -> Response:
    """Record an amount of a batch received, given out, returned, disposed of, or held back as a reserve sample."""
    product, batchCode = named()
    return _addRecord(BatchMovement, "movement", product, batchCode, workspace.recordMovement)

  @blueprint.route("/batch/analysis", methods=["GET", "POST"])
  def batchAnalysisForm() -> Response:
    """Record what a mixture made from a batch was found to be."""
    product, batchCode = named()
    return _addRecord(MixAnalysis, "analysis", product, batchCode, workspace.recordMixAnalysis)
