# SPDX-License-Identifier: Apache-2.0
"""Where one person's OpenFurrow shows the code a phone scans, and what the phone sees when the link has ended."""

from __future__ import annotations

from collections.abc import Callable

from flask import Blueprint, Response, current_app, redirect, render_template, request, url_for

from openfurrow.identity.model import Permission
from openfurrow.reports.qrCode import qrSVG
from openfurrow.service.phones import PhoneError, Phones, hotspotAddress, linkDays
from openfurrow.store import NotFoundError
from openfurrow.workspace import Workspace


def registerPhonePages(blueprint: Blueprint, workspace: Workspace, translatorOf: Callable, contextOf: Callable, localized: Callable) -> None:
  def phones() -> Phones:
    found = current_app.extensions.get("openfurrowPhones")
    if found is None:
      raise NotFoundError("phones are let in by a link only while OpenFurrow runs for one person (openfurrow desktop)")
    return found

  def page(trialCode: str, translator, status: int = 200, problem: str | None = None) -> Response:
    held, link = phones(), phones().linkTo(trialCode)
    said = lambda moment: None if moment is None else f"{translator.date(moment.astimezone().date())} {translator.time(moment.astimezone().time().replace(microsecond=0))}"
    ways = [] if link is None or held.problem else [
      {"address": address, "code": qrSVG(address, translator.text("web.phone.scan")), "hotspot": f"//{hotspotAddress}:" in address} for address in held.addressesOf(link)]
    return Response(render_template(
      "phone.html", package=workspace.loadPackage(trialCode), link=link, ways=ways, problem=problem or held.problem, linkDays=linkDays, port=held.port,
      endsAt=said(link and link.endsAt), seenAt=said(link and link.seenAt), **contextOf(translator)), status=status)

  @blueprint.route("/trials/<trialCode>/phone", methods=["GET", "POST"])
  def phone(trialCode: str) -> Response:
    """A trial's link for phones on this computer's network; a POST opens it or closes it."""
    translator = translatorOf()
    workspace.require(Permission.manageTrials, f"trial:{trialCode}")
    if request.method == "GET":
      return page(trialCode, translator)
    if request.form.get("close"):
      phones().close(trialCode)
    else:
      try:
        phones().open(trialCode, request.form.get("days", type=int))
      except (PhoneError, ValueError) as error:
        return page(trialCode, translator, 400, str(error))
    return redirect(localized(url_for("web.phone", trialCode=trialCode), translator))

  @blueprint.get("/phoneEnded")
  def phoneEnded() -> Response:
    return Response(render_template("phoneEnded.html", **contextOf(translatorOf())), 403)
