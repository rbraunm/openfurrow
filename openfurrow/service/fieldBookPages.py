# SPDX-License-Identifier: Apache-2.0
"""Signing Field Book in to this server: the code it scans, and the OAuth 2 authorization code flow with PKCE (RFC 6749, RFC 7636) it signs in by."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from urllib.parse import urlencode

from flask import Blueprint, Response, current_app, g, redirect, render_template, request, url_for

from openfurrow.identity.model import SignInMode
from openfurrow.reports.qrCode import qrSVG
from openfurrow.workspace import IdentityError, Workspace

clientID = "fieldbook"
returnAddress = "fieldbook://app/auth"
# What a server without accounts hands out: the app insists on a code and a token, and neither opens anything.
_noAccounts = "this-server-has-no-sign-in"


def registerFieldBookPages(blueprint: Blueprint, workspace: Workspace, translatorOf: Callable, contextOf: Callable) -> None:
  def origin() -> str:
    return current_app.extensions["openfurrowSite"].origin(request)

  def answered(payload: dict, status: int = 200) -> Response:
    return Response(json.dumps(payload), status, mimetype="application/json", headers={"Cache-Control": "no-store"})

  @blueprint.get("/field-book")
  def fieldBook() -> Response:
    """The code Field Book scans to know this server."""
    translator = translatorOf()
    settings = {"url": origin(), "name": "OpenFurrow", "v": "v2", "flow": "code", "oidc": origin() + url_for("web.fieldBookMetadata"), "clientId": clientID}
    return Response(render_template("fieldBook.html", settings=settings, code=qrSVG(json.dumps(settings, separators=(",", ":")), translator.text("web.fieldBook.scan")), **contextOf(translator)))

  @blueprint.get("/.well-known/openid-configuration")
  def fieldBookMetadata() -> Response:
    """Where the app asks for permission and for its token. No ID token is ever issued, so there are no keys."""
    here = origin()
    return answered({
      "issuer": here, "authorization_endpoint": here + url_for("web.fieldBookAuthorize"), "token_endpoint": here + url_for("web.fieldBookToken"),
      "jwks_uri": here + url_for("web.fieldBookKeys"), "response_types_supported": ["code"], "grant_types_supported": ["authorization_code"],
      "code_challenge_methods_supported": ["S256"], "token_endpoint_auth_methods_supported": ["none"], "subject_types_supported": ["public"],
      "id_token_signing_alg_values_supported": ["RS256"], "scopes_supported": ["openid"]})

  @blueprint.get("/brapi/keys")
  def fieldBookKeys() -> Response:
    return answered({"keys": []})

  @blueprint.route("/brapi/authorize", methods=["GET", "POST"])
  def fieldBookAuthorize() -> Response:
    """Ask the signed-in person whether the app may act as them, and send it back with a code if so."""
    translator, asked = translatorOf(), request.args
    if asked.get("client_id") == clientID and asked.get("response_type") == "token":
      return Response(render_template("fieldBookAuthorize.html", problem=translator.text("web.fieldBook.otherFlow"), **contextOf(translator)), 400)
    known = asked.get("client_id") == clientID and asked.get("redirect_uri") == returnAddress
    sound = asked.get("response_type") == "code" and asked.get("code_challenge_method") == "S256" and re.fullmatch(r"[A-Za-z0-9_-]{43}", asked.get("code_challenge", ""))
    if not known or not sound:
      return Response(render_template("fieldBookAuthorize.html", problem=translator.text("web.fieldBook.notUnderstood"), **contextOf(translator)), 400)
    if request.method == "GET":
      return Response(render_template("fieldBookAuthorize.html", problem=None, **contextOf(translator)))
    if request.form.get("answer") != "allow":
      outcome = {"error": "access_denied"}
    elif g.signInMode is SignInMode.open:
      outcome = {"code": _noAccounts}
    else:
      outcome = {"code": workspace.authorizeApp(asked["code_challenge"])}
    return redirect(f"{returnAddress}?{urlencode(outcome | ({'state': asked['state']} if 'state' in asked else {}))}", 303)

  @blueprint.post("/brapi/token")
  def fieldBookToken() -> Response:
    """Give the app its token for a code, once, if it can show the secret the code was asked for with."""
    given = request.form
    if given.get("grant_type") != "authorization_code":
      return answered({"error": "unsupported_grant_type"}, 400)
    if given.get("client_id") != clientID or given.get("redirect_uri") != returnAddress:
      return answered({"error": "invalid_client"}, 400)
    if g.signInMode is SignInMode.open and given.get("code") == _noAccounts:
      return answered({"access_token": _noAccounts, "token_type": "Bearer"})
    try:
      token, seconds = workspace.tokenForApp(given.get("code", ""), given.get("code_verifier", ""), "Field Book")
    except IdentityError as error:
      return answered({"error": "invalid_grant", "error_description": str(error)}, 400)
    return answered({"access_token": token, "token_type": "Bearer", "expires_in": seconds})
