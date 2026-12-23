# SPDX-License-Identifier: Apache-2.0
"""The pages of what trials draw on and carry: protocols, the product catalog, photographs and documents."""

from __future__ import annotations

import datetime
import io
import tempfile
from collections.abc import Callable
from pathlib import Path

from flask import Blueprint, Response, redirect, render_template, request, send_file, url_for
from pydantic import ValidationError

from openfurrow.attachments import heardTypes, shownTypes
from openfurrow.editing import EditRefused
from openfurrow.importers.traitDictionary import TraitDictionaryError
from openfurrow.identity.model import Permission
from openfurrow.reports import planMarkdown
from openfurrow.schema.product import Product
from openfurrow.schema.protocol import Protocol
from openfurrow.schema.trialPackage import TrialMetadata
from openfurrow.service.modelForm import (
  FieldGroup, FieldKind, enumerationOf, formItems, modelsIn, postedForm, shapeOf, startingText, storedText, valuesFrom,
)
from openfurrow.service.recordPages import problemText
from openfurrow.service.recordWords import choiceKey, helpKey, labelKey
from openfurrow.store.registry import productsAsJSON
from openfurrow.workspace import NotFoundError, StoreError, Workspace

productModels = modelsIn(Product)
trialFacts = ("trialCode", "title", "season", "year", "site", "investigator", "organization")


class _ProductPart:
  """What the record's field macros ask of the page they are on."""

  name = "product"
  tables = frozenset({"activeSubstances"})


def _said(error: Exception, translator) -> str:
  if isinstance(error, ValidationError):
    found = error.errors()[0]
    where = ".".join(str(step) for step in found["loc"])
    return f"{where}: {problemText(found, translator)}" if where else problemText(found, translator)
  return str(error)


def _day(text: str) -> datetime.date | None:
  return datetime.date.fromisoformat(text) if text.strip() else None


def registerRegistryPages(blueprint: Blueprint, workspace: Workspace, translatorOf: Callable, contextOf: Callable, localized: Callable,
                          momentOf: Callable, zoneOf: Callable, markdownOf: Callable, placeChoicesOf: Callable) -> None:
  def show(template: str, translator, status: int = 200, **context) -> Response:
    return Response(render_template(template, **context, **contextOf(translator)), status=status)

  def back(endpoint: str, translator, **values) -> Response:
    return redirect(localized(url_for(endpoint, **values), translator))

  def mayManage() -> bool:
    return bool(workspace.scopesGranting(Permission.manageRegistry))

  # --- photographs and documents

  def attachmentsPage(trialCode: str, translator, status: int = 200, **changed) -> Response:
    held = workspace.permissionsAt(f"trial:{trialCode}")
    package = workspace.loadPackage(trialCode)
    context = {
      "trialCode": trialCode, "package": package, "plots": sorted(plot.plotNumber for plot in workspace.layoutFor(trialCode).plots),
      "attachments": [{"file": one, "added": momentOf(one.addedAt, zoneOf(), translator)} for one in workspace.attachments(trialCode)],
      "zone": zoneOf(), "mayAdd": Permission.enterValues in held, "mayRemove": Permission.editRecord in held, "problem": None, "typed": {},
    } | changed
    return show("attachments.html", translator, status, **context)

  @blueprint.route("/trials/<trialCode>/attachments", methods=["GET", "POST"])
  def attachments(trialCode: str) -> Response:
    """The trial's photographs and documents; a POST adds the files chosen, or removes one."""
    translator = translatorOf()
    if request.method == "GET":
      return attachmentsPage(trialCode, translator)
    typed = {name: request.form.get(name, "") for name in ("caption", "takenOn", "plotNumber", "assessmentCode", "score")}
    try:
      if request.form.get("remove"):
        workspace.removeAttachment(trialCode, int(request.form["remove"]), request.form.get("reason", ""))
      else:
        chosen = [upload for upload in request.files.getlist("files") if upload.filename]
        if not chosen:
          raise StoreError(translator.text("web.attachments.chooseFile"))
        for upload in chosen:
          workspace.addAttachment(trialCode, upload.filename, upload.read(), typed["caption"], _day(typed["takenOn"]),
                                  int(typed["plotNumber"]) if typed["plotNumber"].strip() else None, typed["assessmentCode"] or None,
                                  int(typed["score"]) if typed["score"].strip() else None)
    except (StoreError, ValueError) as error:
      return attachmentsPage(trialCode, translator, 400, problem=str(error), typed=typed)
    return back("web.attachments", translator, trialCode=trialCode)

  @blueprint.get("/trials/<trialCode>/attachments/<int:attachmentID>")
  def attachment(trialCode: str, attachmentID: int) -> Response:
    """An attachment's bytes: a picture to look at, a recording to listen to, anything else to save."""
    held, content = workspace.attachment(trialCode, attachmentID)
    shown = held.mediaType in (shownTypes | heardTypes) and request.args.get("save") != "yes"
    response = send_file(io.BytesIO(content), mimetype=held.mediaType if shown else "application/octet-stream", as_attachment=not shown,
                         download_name=held.fileName)
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response

  # --- protocols

  @blueprint.get("/protocols")
  def protocols() -> Response:
    return show("protocols.html", translatorOf(), protocols=workspace.protocols())

  def protocolPage(protocolCode: str, translator, status: int = 200, **changed) -> Response:
    versions = workspace.protocolVersions(protocolCode)
    chosen = request.args.get("version", type=int) or versions[0].version
    shown = next((one for one in versions if one.version == chosen), None)
    if shown is None:
      raise NotFoundError(f"protocol '{protocolCode}' has no version {chosen}")
    sample = shown.protocol.packageFor(TrialMetadata(trialCode="-", title=shown.protocol.title, crop=shown.protocol.crop, season="-", site="-",
                                                     objective=shown.protocol.objective), shown.version, 1)
    context = {
      "protocolCode": protocolCode, "shown": shown, "plan": markdownOf(planMarkdown(sample, translator.locale)),
      "versions": [{"held": one, "added": momentOf(one.addedAt, zoneOf(), translator)} for one in versions], "zone": zoneOf(),
      "trials": workspace.trialsOfProtocol(protocolCode), "mayAddTrials": bool(workspace.scopesGranting(Permission.manageTrials)),
      "placeChoices": placeChoicesOf(translator), "selectedPlace": request.form.get("place"), "problem": None, "facts": trialFacts,
      "typed": {name: "" for name in (*trialFacts, "seed")} | {"title": shown.protocol.title},
    } | changed
    return show("protocol.html", translator, status, **context)

  @blueprint.route("/protocols/<protocolCode>", methods=["GET", "POST"])
  def protocol(protocolCode: str) -> Response:
    """A protocol's versions and what one of them plans; a POST makes a trial from it."""
    translator = translatorOf()
    if request.method == "GET":
      return protocolPage(protocolCode, translator)
    typed = {name: request.form.get(name, "").strip() for name in (*trialFacts, "seed")}
    try:
      version = int(request.form["version"])
      held = workspace.protocolVersion(protocolCode, version).protocol
      if typed["seed"] and not typed["seed"].isdigit():
        raise StoreError(translator.text("web.form.problem.seed"))
      trial = TrialMetadata.model_validate({name: typed[name] or None for name in trialFacts} | {"crop": held.crop, "objective": held.objective})
      workspace.addTrialFromProtocol(protocolCode, version, trial, request.form.get("place") or None, int(typed["seed"]) if typed["seed"] else None)
    except (ValidationError, StoreError) as error:
      return protocolPage(protocolCode, translator, 400, problem=_said(error, translator), typed=typed)
    return back("web.trial", translator, trialCode=trial.trialCode)

  @blueprint.get("/protocols/<protocolCode>/<int:version>.json")
  def protocolFile(protocolCode: str, version: int) -> Response:
    """A version of a protocol to save, or to hand to another server."""
    held = workspace.protocolVersion(protocolCode, version).protocol
    return Response(held.model_dump_json(indent=2) + "\n", mimetype="application/json", headers={
      "Content-Disposition": f'attachment; filename="protocol-{version}.json"'})

  @blueprint.post("/protocols")
  def addProtocol() -> Response:
    """Add a protocol from the file another server saved."""
    translator = translatorOf()
    upload = request.files.get("file")
    try:
      if not upload or not upload.filename:
        raise StoreError(translator.text("web.attachments.chooseFile"))
      added = workspace.addProtocol(Protocol.model_validate_json(upload.read()), request.form.get("note", ""))
    except (ValidationError, StoreError) as error:
      return show("protocols.html", translator, 400, protocols=workspace.protocols(), problem=_said(error, translator))
    return back("web.protocol", translator, protocolCode=added.protocol.protocolCode)

  @blueprint.route("/trials/<trialCode>/protocol", methods=["GET", "POST"])
  def trialProtocol(trialCode: str) -> Response:
    """The protocol a trial was made from and where it differs; a POST keeps what the trial plans as a protocol."""
    translator = translatorOf()
    package = workspace.loadPackage(trialCode)
    problem = None
    typed = {"protocolCode": request.form.get("protocolCode", package.trial.protocol.protocolCode if package.trial.protocol else ""),
             "note": request.form.get("note", "")}
    if request.method == "POST":
      try:
        added = workspace.protocolFromTrial(trialCode, typed["protocolCode"], typed["note"])
        return back("web.protocol", translator, protocolCode=added.protocol.protocolCode)
      except (ValidationError, StoreError) as error:
        problem = _said(error, translator)
    return show("trialProtocol.html", translator, 400 if problem else 200, trialCode=trialCode, package=package, typed=typed, problem=problem,
                differences=workspace.protocolDifferences(trialCode), mayManage=mayManage())

  # --- the crops' trait dictionaries

  @blueprint.route("/trait-dictionaries", methods=["GET", "POST"])
  def traitDictionaries() -> Response:
    """The crops a trait dictionary is held for, the variables of one, and the form a dictionary is read in with."""
    translator = translatorOf()
    problem, kept, status = None, None, 200
    if request.method == "POST":
      workspace.require(Permission.manageRegistry, "server")
      upload = request.files.get("file")
      try:
        if not upload or not upload.filename:
          raise StoreError(translator.text("web.attachments.chooseFile"))
        with tempfile.TemporaryDirectory() as folder:
          path = Path(folder) / Path(upload.filename).name
          path.write_bytes(upload.read())
          kept = workspace.importTraitDictionary(path)
      except (TraitDictionaryError, StoreError) as error:
        problem, status = _said(error, translator), 400
    crop, find = request.args.get("crop", "").strip(), request.args.get("find", "").strip()
    return show("traitDictionaries.html", translator, status, crops=workspace.traitCrops(), crop=crop, find=find, kept=kept, problem=problem,
                mayManage=mayManage(), variables=workspace.traitVariables(crop or None, find) if crop or find else [])

  @blueprint.route("/trials/<trialCode>/ratings/from-dictionary", methods=["GET", "POST"])
  def ratingFromDictionary(trialCode: str) -> Response:
    """The variables of the trial's crop, and adding a rating to the trial from the one chosen."""
    translator = translatorOf()
    package = workspace.loadPackage(trialCode)
    find = request.args.get("find", "").strip()
    problem, status = None, 200
    if request.method == "POST":
      try:
        workspace.addRatingFromVariable(trialCode, request.form.get("variable", ""), frozenset(request.form.getlist("confirm")))
        return back("web.recordPart", translator, trialCode=trialCode, part="ratings")
      except (ValidationError, StoreError, EditRefused, ValueError) as error:
        problem, status = _said(error, translator), 400
    ownCrop = workspace.traitVariables(package.trial.crop, find)
    held = ownCrop or workspace.traitVariables(None, find)
    return show("ratingFromDictionary.html", translator, status, trialCode=trialCode, package=package, variables=held, find=find, problem=problem,
                ownCrop=bool(ownCrop), mayEdit=Permission.editRecord in workspace.permissionsAt(f"trial:{trialCode}"))

  # --- the product catalog

  @blueprint.get("/products")
  def products() -> Response:
    """The catalog, or the products whose name, registration or substances hold what is looked for."""
    wanted = request.args.get("find", "").strip().casefold()

    def holds(product: Product) -> bool:
      told = [product.name, product.registrationNumber or "", *(substance.name for substance in product.activeSubstances)]
      return any(wanted in text.casefold() for text in told)

    return show("products.html", translatorOf(), products=[product for product in workspace.products() if holds(product)], mayManage=mayManage(),
                find=request.args.get("find", ""))

  @blueprint.get("/products.json")
  def productsFile() -> Response:
    return Response(productsAsJSON(workspace.products()), mimetype="application/json", headers={
      "Content-Disposition": 'attachment; filename="products.json"'})

  @blueprint.route("/products/edit", methods=["GET", "POST"])
  def productForm() -> Response:
    """A product's form: a new one, or the one named by `name`."""
    translator = translatorOf()
    was = request.args.get("name")
    held = Product(name="-") if was is None else workspace.product(was)
    problemsOf: dict[str, list[str]] = {}
    status = 200
    if request.method == "POST":
      items, typed = postedForm(Product, request.form, startingRows=lambda name: 1)
      if request.form.get("delete") == "yes" and was is not None:
        workspace.deleteProduct(was)
        return back("web.products", translator)
      if "more" not in request.form:
        reading = valuesFrom(items, typed, translator.decimalSeparator)
        for problem in reading.problems:
          problemsOf.setdefault(problem.name, []).append(translator.text(f"web.record.problem.{problem.reason}"))
        if not problemsOf:
          try:
            workspace.saveProduct(Product.model_validate(reading.values), was)
            return back("web.products", translator)
          except ValidationError as error:
            for found in error.errors():
              problemsOf.setdefault(reading.fieldOf(tuple(found["loc"])) or "", []).append(problemText(found, translator))
          except StoreError as error:
            problemsOf[""] = [str(error)]
        status = 400
    else:
      data = held.model_dump(mode="json") if was is not None else {}
      items = formItems(Product, rowsOf=lambda name: max(1, len(data.get(name) or [])))
      typed = storedText(items, data, translator.decimalSeparator) if data else startingText(items, translator.decimalSeparator)
    return show(
      "productForm.html", translator, status, was=was, items=items, typed=typed, problemsOf=problemsOf, readOnly=not mayManage(), part=_ProductPart,
      suggestions={}, labelOf=lambda item: translator.text(labelKey(item.model, item.setting)),
      choiceLabel=lambda item, choice: (translator.text(choiceKey(enumerationOf(productModels[item.model], item.setting), choice))
                                        if item.kind is FieldKind.choice else choice),
      picks=lambda item: [], shapeOf=shapeOf, isGroup=lambda item: isinstance(item, FieldGroup),
      helpOf=lambda item: translator.text(helpKey(item.model, item.setting)) if helpKey(item.model, item.setting) else None)

  @blueprint.post("/trials/<trialCode>/record/products/from-catalog")
  def fillFromCatalog(trialCode: str) -> Response:
    """Fill a trial's product lines with what the catalog knows wherever they say nothing."""
    workspace.editPackage(trialCode, workspace.filledFromCatalog(trialCode))
    return back("web.recordPart", translatorOf(), trialCode=trialCode, part="products")
