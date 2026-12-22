# SPDX-License-Identifier: Apache-2.0
"""Who each request acts as."""

from __future__ import annotations

import json

from flask import Flask, Response, g, redirect, request, url_for

from openfurrow.identity.model import Actor, SignInMode
from openfurrow.store.audit import Origin, origin
from openfurrow.service.site import SignInThrottle, Site
from openfurrow.workspace import IdentityError, Workspace

sessionCookie = "openfurrowSession"
localeCookie = "openfurrowLocale"
pendingCookie = "openfurrowPending"
_open = {"openAPIDocument", "brapiServerInfo", "web.static", "web.manifest", "web.signIn", "web.providerStart", "web.providerReturn", "web.providerMetadata",
         "web.providerSignOut", "web.backChannelLogout", "web.invite", "web.fieldBookMetadata", "web.fieldBookKeys", "web.fieldBookToken"}
# A provider's messages arrive from the provider's site (SAML by POST) or its server (back-channel and CAS logout); the
# signature, or for CAS the ticket only its server and this one know, is their proof, not their origin. An app that
# trades its code for a token is no page at all; the code and the secret it was asked for with are its proof.
_crossSite = {"web.providerReturn", "web.providerSignOut", "web.backChannelLogout", "web.fieldBookToken"}


class RequestWorkspace:
  """The Workspace of the request being served; routes hold this and reach the request's actor through it."""

  def __getattr__(self, name):
    return getattr(g.workspace, name)


_openWarning = ("refused: this store has no sign-in, so everyone who reaches this address could change everything. Switch on "
                "sign-in by accounts (setting identity.signInMode), serve on 127.0.0.1, or set service.openToNetwork.")


def _unauthorized(why: str) -> Response:
  return Response(json.dumps({"error": why}), 401, mimetype="application/json", headers={"WWW-Authenticate": "Bearer"})


def installSignIn(application: Flask, base: Workspace, site: Site) -> None:
  application.config["openfurrowSecureCookies"] = site.secure
  application.extensions["openfurrowSite"] = site
  application.extensions["openfurrowThrottle"] = SignInThrottle()

  @application.teardown_request
  def forgetTheRequester(error) -> None:
    origin.set(None)

  @application.before_request
  def actAsTheRequester():
    if request.endpoint in ("health", "ready"):
      g.workspace, g.signedIn, g.signInMode = base, None, None
      origin.set(None)
      return None
    surface = "api" if request.path.startswith(("/api/", "/brapi/v2/")) else "web"
    g.signInMode, addressDays = base.requestRules()
    origin.set(None if addressDays is None else Origin(site.clientAddress(request), addressDays))
    g.signedIn = None
    openMode = g.signInMode is SignInMode.open
    if openMode and site.reachable and not site.settings.openToNetwork:
      return Response(_openWarning, 503, mimetype="text/plain")
    if not site.isOwnHost(request, openMode):
      return Response(f"refused: '{request.host}' is not this site's name (service.publicAddress)", 421, mimetype="text/plain")
    changes = request.method not in ("GET", "HEAD", "OPTIONS")
    own = site.isOwnOrigin(request)
    if changes and own is False and request.endpoint not in _crossSite and request.endpoint != "provisioning":
      return Response("refused: a change must come from this site's own pages", 403)
    if request.endpoint == "provisioning":
      g.workspace = base
      return None
    if openMode:
      g.workspace = base.actingAs(Actor.everyone(surface))
      return None
    if surface == "api":
      authorization = request.headers.get("Authorization", "")
      if request.endpoint in _open:
        g.workspace = base.actingAs(Actor.everyone(surface))
        return None
      if not authorization.startswith("Bearer "):
        return _unauthorized("send an API token or a trusted workload's token (Authorization: Bearer <token>)")
      try:
        actor = base.actorForBearerToken(authorization.removeprefix("Bearer ").strip(), surface)
      except IdentityError as error:
        return _unauthorized(str(error))
      g.workspace = base.actingAs(actor)
      return None
    if changes and request.endpoint not in _crossSite and not own:
      return Response("refused: a change must come from this site's own pages", 403)
    if request.endpoint in _open:
      g.workspace = base.actingAs(Actor.everyone(surface))
      return None
    token = request.cookies.get(sessionCookie)
    try:
      if not token:
        raise IdentityError("not signed in")
      actor = base.actorForSession(token, surface)
    except IdentityError:
      return redirect(url_for("web.signIn", next=request.full_path.rstrip("?")))
    g.workspace = base.actingAs(actor)
    g.signedIn = actor
    return None
