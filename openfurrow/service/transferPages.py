# SPDX-License-Identifier: Apache-2.0
"""Moving one trial between this store and another OpenFurrow: sending it, fetching it, or merging its values."""

from __future__ import annotations

from collections.abc import Callable

from flask import Blueprint, Response, render_template, request

from openfurrow.identity.model import Permission
from openfurrow.merge import MergeReport
from openfurrow.transfer import Moved, Server, fetchTrial, mergeFrom, needsAToken, sendTrial
from openfurrow.workspace import NotPermitted, StoreError, Workspace

asked = ("send", "fetch", "merge")


def registerTransferPages(blueprint: Blueprint, workspace: Workspace, translatorOf: Callable, contextOf: Callable, maximumFileBytes: int) -> None:
  def serverFor(address: str, token: str) -> Server:
    if not address.strip():
      raise StoreError("a server is named by its address, such as https://trials.example.edu")
    if needsAToken(address) and not token:
      raise StoreError("another machine's OpenFurrow takes an API token; make one on the page of your account there")
    return Server(address.strip(), token or None)

  @blueprint.route("/trials/<trialCode>/transfer", methods=["GET", "POST"])
  def transferTrial(trialCode: str) -> Response:
    """Send the trial to another OpenFurrow, fetch it back, or merge the values of the copy kept there."""
    translator = translatorOf()
    typed = {"server": request.form.get("server", "").strip(), "place": request.form.get("place", "").strip()}
    moved: Moved | None = None
    merged: MergeReport | None = None
    problem = None
    if request.method == "POST":
      doing = request.form.get("asked", "")
      try:
        if doing not in asked:
          raise StoreError(f"'{doing}' is not something this page does")
        workspace.require(Permission.manageTrials if doing in ("send", "fetch") else Permission.enterValues, f"trial:{trialCode}")
        upload = request.files.get("bundle")
        if doing == "merge" and upload is not None and upload.filename:
          content = upload.read(maximumFileBytes + 1)
          if len(content) > maximumFileBytes:
            raise StoreError(f"the bundle is larger than this server takes ({maximumFileBytes} bytes)")
          merged = mergeFrom(workspace, trialCode, content, upload.filename)
        else:
          server = serverFor(typed["server"], request.form.get("token", ""))
          if doing == "send":
            moved = sendTrial(workspace, trialCode, server, typed["place"] or None)
          elif doing == "fetch":
            moved = fetchTrial(workspace, trialCode, server, typed["place"] or None)
          else:
            merged = mergeFrom(workspace, trialCode, server.bundleOf(trialCode), server.address)
      except NotPermitted:
        raise
      except StoreError as error:
        problem = str(error)
    return Response(render_template(
      "transferTrial.html", package=workspace.loadPackage(trialCode), contentHash=workspace.contentHashFor(trialCode),
      places=[place.path for place in workspace.places()], moved=moved, merged=merged, typed=typed, problem=problem,
      mayManage=Permission.manageTrials in workspace.permissionsAt(f"trial:{trialCode}"),
      mayEnter=Permission.enterValues in workspace.permissionsAt(f"trial:{trialCode}"),
      **contextOf(translator)), 400 if problem else 200)
