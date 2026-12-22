# SPDX-License-Identifier: Apache-2.0
"""The API's routes for protocols, products and attachments."""

from __future__ import annotations

import datetime
from collections.abc import Callable

from flask import Flask, Response, request

from openfurrow.schema.product import Product
from openfurrow.schema.protocol import Protocol
from openfurrow.schema.trialPackage import TrialMetadata
from openfurrow.workspace import StoreError, Workspace


def registerRegistryRoutes(application: Flask, workspace: Workspace, jsonOf: Callable[..., Response]) -> None:
  """Add the routes to the API; `jsonOf` serializes a payload as the API does."""

  @application.get("/api/v1/protocols")
  def listProtocols() -> Response:
    return jsonOf(workspace.protocols())

  @application.post("/api/v1/protocols")
  def addProtocol() -> Response:
    """Add a protocol, or the next version of one."""
    return jsonOf(workspace.addProtocol(Protocol.model_validate_json(request.get_data()), request.args.get("note", "")), 201)

  @application.get("/api/v1/protocols/<protocolCode>")
  def getProtocol(protocolCode: str) -> Response:
    return jsonOf(workspace.protocolVersions(protocolCode))

  @application.post("/api/v1/protocols/<protocolCode>/<int:version>/trials")
  def addTrialFromProtocol(protocolCode: str, version: int) -> Response:
    """Make a trial from a version of a protocol; the body is the trial's own facts, as in a package."""
    trial = TrialMetadata.model_validate_json(request.get_data())
    package = workspace.addTrialFromProtocol(protocolCode, version, trial, request.args.get("place"), request.args.get("seed", type=int))
    return jsonOf({"trialCode": trial.trialCode, "seed": package.design.randomizationSeed, "contentHash": workspace.contentHashFor(trial.trialCode)}, 201)

  @application.get("/api/v1/trials/<trialCode>/protocol-differences")
  def protocolDifferences(trialCode: str) -> Response:
    return jsonOf({"differences": workspace.protocolDifferences(trialCode)})

  @application.get("/api/v1/products")
  def listProducts() -> Response:
    return jsonOf(workspace.products())

  @application.put("/api/v1/products/<path:name>")
  def saveProduct(name: str) -> Response:
    """Add a product, or change the one of this name."""
    held = {product.name.casefold() for product in workspace.products()}
    workspace.saveProduct(Product.model_validate_json(request.get_data()), name if name.casefold() in held else None)
    return jsonOf(workspace.products())

  @application.delete("/api/v1/products/<path:name>")
  def deleteProduct(name: str) -> Response:
    workspace.deleteProduct(name)
    return jsonOf({"product": name, "deleted": True})

  @application.get("/api/v1/trials/<trialCode>/label-findings")
  def labelFindings(trialCode: str) -> Response:
    return jsonOf({"findings": workspace.labelFindings(trialCode)})

  @application.get("/api/v1/trials/<trialCode>/attachments")
  def listAttachments(trialCode: str) -> Response:
    return jsonOf(workspace.attachments(trialCode))

  @application.post("/api/v1/trials/<trialCode>/attachments")
  def addAttachment(trialCode: str) -> Response:
    """Keep the request's body as a file of the trial, under the name `fileName`."""
    takenOn = request.args.get("takenOn")
    try:
      day = None if takenOn is None else datetime.date.fromisoformat(takenOn)
    except ValueError as error:
      raise StoreError(f"takenOn is a day, YYYY-MM-DD, not '{takenOn}'") from error
    added = workspace.addAttachment(trialCode, request.args.get("fileName", "attachment"), request.get_data(), request.args.get("caption", ""), day,
                                    request.args.get("plot", type=int), request.args.get("assessment"))
    return jsonOf(added, 201)

  @application.get("/api/v1/trials/<trialCode>/attachments/<int:attachmentID>")
  def getAttachment(trialCode: str, attachmentID: int) -> Response:
    held, content = workspace.attachment(trialCode, attachmentID)
    return Response(content, mimetype="application/octet-stream", headers={"X-Content-SHA256": held.sha256})

  @application.delete("/api/v1/trials/<trialCode>/attachments/<int:attachmentID>")
  def removeAttachment(trialCode: str, attachmentID: int) -> Response:
    workspace.removeAttachment(trialCode, attachmentID, request.args.get("reason", ""))
    return jsonOf({"attachment": attachmentID, "removed": True})
