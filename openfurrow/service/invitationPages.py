# SPDX-License-Identifier: Apache-2.0
"""Invitations: a trial manager makes a link, someone opens it and can do the work."""

from __future__ import annotations

from collections.abc import Callable

from flask import Blueprint, Response, current_app, redirect, render_template, request, url_for

from openfurrow.identity.model import IdentityError, SignInMode
from openfurrow.reports.qrCode import qrSVG
from openfurrow.service.signIn import sessionCookie
from openfurrow.workspace import StoreError, Workspace

invitedRoles = ("dataCollector", "viewer", "analyst")


def registerInvitationPages(blueprint: Blueprint, workspace: Workspace, translatorOf: Callable, contextOf: Callable, localized: Callable,
                            momentOf: Callable, zoneOf: Callable, withSession: Callable) -> None:
  def page(trialCode: str, translator, status: int = 200, **changed) -> Response:
    now = workspace._clock()
    context = {
      "trialCode": trialCode, "roles": invitedRoles, "zone": zoneOf(), "link": None, "problem": None, "note": "",
      "open": workspace.signInMode() is SignInMode.open, "reachable": current_app.extensions["openfurrowSite"].reachable,
      "guestsAllowed": {one.key: one.value for one in workspace.effectiveSettings("server")}["identity.inviteGuests"],
      "invitations": [{"held": one, "isOpen": one.isOpenAt(now), "ends": momentOf(one.expiresAt, zoneOf(), translator)} for one in workspace.invitations(trialCode)],
    } | changed
    return Response(render_template("invitations.html", **context, **contextOf(translator)), status=status)

  @blueprint.route("/trials/<trialCode>/invitations", methods=["GET", "POST"])
  def invitations(trialCode: str) -> Response:
    """A trial's invitations; a POST makes one, whose link is shown this once, or withdraws one."""
    translator = translatorOf()
    if request.method == "GET":
      return page(trialCode, translator)
    try:
      if request.form.get("withdraw"):
        workspace.withdrawInvitation(trialCode, int(request.form["withdraw"]))
        return redirect(localized(url_for("web.invitations", trialCode=trialCode), translator))
      _, token = workspace.invite(trialCode, request.form.get("role", ""), int(request.form.get("days", "")), int(request.form.get("uses", "")),
                                  request.form.get("guests") == "yes", request.form.get("note", ""))
    except ValueError as error:
      return page(trialCode, translator, 400, problem=translator.text("web.invitations.numbers") if type(error) is ValueError else str(error),
                  note=request.form.get("note", ""))
    link = current_app.extensions["openfurrowSite"].origin(request) + url_for("web.invite", token=token)
    return page(trialCode, translator, link=link, code=qrSVG(link, translator.text("web.invitations.scan")))

  @blueprint.route("/invite/<token>", methods=["GET", "POST"])
  def invite(token: str) -> Response:
    """Where a link leads: what one is asked to do, and a way in."""
    translator = translatorOf()
    actor = None
    try:
      actor = workspace.actorForSession(request.cookies.get(sessionCookie) or "", "web")
    except IdentityError:
      pass
    own = workspace if actor is None else workspace.actingAs(actor)

    def shown(status: int = 200, **changed) -> Response:
      context = {"token": token, "invitation": None, "title": "", "actor": actor, "problem": None, "name": ""} | changed
      return Response(render_template("invite.html", **context, **contextOf(translator)), status=status)

    try:
      found, title = own.invitationFor(token)
    except IdentityError:
      return shown(404, problem=translator.text("web.invite.closed"))
    if request.method == "GET":
      return shown(invitation=found, title=title)
    try:
      if actor is not None:
        trialCode = own.acceptInvitation(token)
        return redirect(localized(_firstPage(trialCode, found.roleCode), translator))
      trialCode, session = workspace.acceptAsGuest(token, request.form.get("name", ""), "web")
    except (IdentityError, StoreError) as error:
      return shown(400, invitation=found, title=title, problem=str(error), name=request.form.get("name", ""))
    hours = max(1, int((found.expiresAt - workspace._clock()).total_seconds() // 3600))
    return withSession(redirect(localized(_firstPage(trialCode, found.roleCode), translator)), session, hours)


def _firstPage(trialCode: str, roleCode: str) -> str:
  return url_for("web.collect" if roleCode == "dataCollector" else "web.trial", trialCode=trialCode)
