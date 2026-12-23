# SPDX-License-Identifier: Apache-2.0
"""The analyst web UI: server-rendered pages over the same facade."""

from __future__ import annotations

import datetime
import functools
import hashlib
import csv
import io
import json
import secrets
from pathlib import Path, PurePosixPath
from zoneinfo import ZoneInfo

from flask import Blueprint, Response, current_app, g, redirect, render_template, request, send_file, url_for
from markupsafe import Markup

from openfurrow.config import OpenFurrowConfig, defaultConfig
from openfurrow.demonstration import addDemonstration
from openfurrow.health import schedulerLateSeconds
from openfurrow.interop.dataset import Creator, DatasetFacts, Licence, licenceNames
from openfurrow.interop.deposit import DepositTarget, tokenVariable
from openfurrow.interop.wordDocument import contentType as wordContentType
from openfurrow.i18n import availableLocales, sourceLocale, translatorFor
from openfurrow.reports.rendering import renderMarkdown, reportHTML
from openfurrow.retention import RetentionError, settingKey, trialBoundAreas
from openfurrow.service.trialForm import FormProblem, emptyForm, formFromRequest, packageFromForm
from openfurrow.schema import RandomizationMethod, TrialPackage
from openfurrow.schema.sample import samplesAwaited
from openfurrow.store.trialSearch import asked as searchFields
from openfurrow.version import schemaVersion
from openfurrow.identity.model import PasswordSignIn, Permission, SignInMode
from openfurrow.identity.providers import ProviderKind
from openfurrow.service.administration import registerAdministration
from openfurrow.service.administration.pages import tokenRows
from openfurrow.service.acrossTrialsPages import registerAcrossTrialsPages
from openfurrow.service.analysisPages import registerAnalysisPages
from openfurrow.service.deviationPages import deviationContext, registerDeviationPages
from openfurrow.service.samplePages import registerSamplePages
from openfurrow.service.archivePages import registerArchivePages
from openfurrow.service.batchPages import registerBatchPages
from openfurrow.service.approvalPages import registerApprovalPages
from openfurrow.service.inspectionPages import registerInspectionPages
from openfurrow.service.transferPages import registerTransferPages
from openfurrow.service.calendarPages import registerCalendarPages
from openfurrow.service.collectPages import registerCollectPages
from openfurrow.service.fieldBookPages import registerFieldBookPages
from openfurrow.service.fieldMap import fieldBlocks, fieldRows, legendOf
from openfurrow.service.importPages import registerImportPages
from openfurrow.service.entryPages import registerEntryPages
from openfurrow.service.invitationPages import registerInvitationPages
from openfurrow.service.levelPages import registerLevelPages
from openfurrow.service.openapi import openAPIOf, prefix
from openfurrow.service.planningPages import registerPlanningPages
from openfurrow.service.signPages import registerSignPages
from openfurrow.service.phonePages import registerPhonePages
from openfurrow.service.qualityPages import registerQualityPages
from openfurrow.service.recordPages import registerRecordPages
from openfurrow.service.instrumentPages import registerInstrumentPages
from openfurrow.service.registryPages import registerRegistryPages
from openfurrow.service.refusalPages import registerRefusalPages
from openfurrow.service.responsibilityPages import registerResponsibilityPages
from openfurrow.service.retentionWords import ruleText, sizeText
from openfurrow.service.signIn import localeCookie, pendingCookie, sessionCookie
from openfurrow.workspace import (
  ConfirmationNeeded,
  IdentityError,
  LayoutFileError,
  StoreError,
  TaskError,
  WeatherFileError,
  Workspace,
)
from pydantic import ValidationError

@functools.cache
def assetVersion(name: str) -> str:
  return hashlib.sha256((Path(__file__).parent / "static" / name).read_bytes()).hexdigest()[:12]


def createWebBlueprint(workspace: Workspace, config: OpenFurrowConfig | None = None) -> Blueprint:
  """Build the HTML UI blueprint over `workspace`."""
  settings = config or defaultConfig()
  blueprint = Blueprint(
    "web", __name__,
    template_folder="templates",
    static_folder="static",
    static_url_path="/static",
  )

  def _translator():
    chosen = request.args.get("locale")
    if chosen is None and request.cookies.get(localeCookie) in availableLocales():
      chosen = request.cookies[localeCookie]
    if chosen is None and g.signedIn is not None:
      chosen = workspace.account().locale
    return translatorFor(chosen or request.accept_languages.best_match([sourceLocale, *availableLocales()]) or sourceLocale)

  @blueprint.app_context_processor
  def whereAndWho() -> dict:
    """Whether other machines reach this site, and whether whoever asks may look around in it."""
    return {"reachable": current_app.extensions["openfurrowSite"].reachable, "mayLook": g.get("signedIn") is not None or g.get("signInMode") is SignInMode.open}

  @blueprint.after_request
  def keepLocale(response: Response) -> Response:
    """A language chosen on one page holds on the next ones."""
    if request.args.get("locale") in availableLocales() and request.cookies.get(localeCookie) != request.args["locale"]:
      response.set_cookie(localeCookie, request.args["locale"], max_age=365 * 86400, samesite="Lax", secure=current_app.config["openfurrowSecureCookies"])
    return response

  @blueprint.app_template_global()
  def asset(name: str) -> str:
    """The address of a static file, which changes with its content, so that a browser may keep the file."""
    return url_for("web.static", filename=name, v=assetVersion(name))

  def _localeContext(translator):
    mayManageTasks = ((g.signedIn is not None or g.signInMode is SignInMode.open)
                      and Permission.manageTasks in workspace.permissionsAt("server"))
    return {
      "size": lambda count: sizeText(count, translator),
      "t": translator,
      "locale": translator.locale,
      "direction": translator.direction,
      "locales": availableLocales(),
      "signedIn": g.signedIn,
      "mayManageTasks": mayManageTasks,
    }

  @blueprint.get("/manifest.webmanifest")
  def manifest() -> Response:
    """What a phone needs to put a page on its home screen."""
    start = request.args.get("page", "/")
    name = _translator().text("web.app.name")
    if not start.startswith("/") or start.startswith("//"):
      start = "/"
    title = request.args.get("title")
    return Response(json.dumps({
      "name": f"{title} - {name}" if title else name, "short_name": title or name, "start_url": start, "scope": "/", "display": "minimal-ui",
      "background_color": "#FBFAF7", "theme_color": "#2F6E7E",
      "icons": [{"src": asset(f"icon{size}.png"), "sizes": f"{size}x{size}", "type": "image/png"} for size in (192, 512)],
    }), mimetype="application/manifest+json")

  def _levelName(level, translator) -> str:
    return level.name if level.name is not None else translator.text(f"hierarchy.level.{level.levelCode}")

  def _placeChoices(translator) -> dict:
    """The places a trial may go in: those of the last level."""
    levels = workspace.hierarchyLevels()
    if not levels:
      return {"levels": [], "lastLevel": None, "places": []}
    last = levels[-1]
    return {
      "levels": levels,
      "lastLevel": _levelName(last, translator),
      "places": [place for place in workspace.places() if place.levelCode == last.levelCode],
    }

  def _serverZone() -> str:
    return {setting.key: setting.value for setting in workspace.effectiveSettings("server")}["tasks.timeZone"]

  def _retentionWords(translator, zone: str | None = None) -> dict:
    """What the trial page says rules, sources and moments with."""
    zone = zone or _serverZone()
    return {
      "ruleText": lambda rule: ruleText(rule, translator),
      "sourceText": lambda source: _sourceText(source, translator),
      "moment": lambda moment: _moment(moment, zone, translator),
      "zone": zone,
    }

  def _trialContext(trialCode: str, translator) -> dict:
    package = workspace.loadPackage(trialCode)
    layout = workspace.layoutFor(trialCode)
    held = workspace.permissionsAt(f"trial:{trialCode}")
    rules = {setting.key: setting for setting in workspace.effectiveSettings(f"trial:{trialCode}")}
    shows = workspace.showsAllocation(trialCode)
    legend = legendOf(package, shows)
    batches = workspace.batchesInTheMixtures(trialCode)
    samples = workspace.samples(trialCode)
    underGLP = rules["records.underGLP"].value
    done = request.args.get("done")
    return {
      "package": package,
      "observationCount": workspace.valueCount(trialCode),
      "contentHash": workspace.contentHashFor(trialCode),
      "plotCount": len(layout.plots),
      "blocks": fieldBlocks(layout, package, shows),
      "fieldRows": fieldRows(layout, shows),
      "legend": legend,
      "colorOf": {item["code"]: item["color"] for item in legend},
      "weatherResult": None,
      "weatherError": None,
      "verifyResult": None,
      "receivedFiles": workspace.receivedFiles(trialCode) if Permission.importValues in held else None,
      "mappingText": lambda file: json.dumps(file.mapping, indent=2, sort_keys=True, ensure_ascii=False),
      "closedOn": workspace.closedOn(trialCode), "responsible": workspace.responsibleFor(trialCode),
      "holds": workspace.holdsOn(trialCode),
      "archived": workspace.archiveOf(trialCode),
      "mayArchive": Permission.manageArchive in held,
      "underGLP": underGLP,
      "signInOpen": rules["identity.signInMode"].value.value == "open",
      "mayClose": Permission.manageTrials in held,
      "mayManageRetention": Permission.manageRetention in held,
      "retentionRules": [(area, rules[settingKey(area)]) for area in trialBoundAreas],
      "retentionProblem": None,
      "attachmentCount": len(workspace.attachments(trialCode)),
      "protocolDifferences": workspace.protocolDifferences(trialCode),
      "labelFindings": workspace.labelFindings(trialCode),
      "trialBatches": batches.batches,
      "batchesMissing": batches.missing,
      "reserveSamplesDue": batches.reserveSamplesDue if underGLP else [],
      "inspectionCount": len(workspace.inspections(trialCode)),
      "mayInspect": Permission.inspectQuality in held,
      "approvalCount": len(workspace.approvals(trialCode)),
      "sampleCount": len(samples),
      "awaitedCount": len(samplesAwaited(samples, workspace.submissions(trialCode))) if samples else 0,
      "mayApprove": Permission.approveStudy in held,
      "retentionNotice": translator.text(f"web.retention.done.{done}") if done in _trialActions else None,
      "closeConsequences": [],
      "closeAsked": "",
    } | _retentionWords(translator, rules["tasks.timeZone"].value) | deviationContext(workspace, trialCode, held)

  def _trialPage(trialCode: str, translator, status: int = 200, **changed) -> Response:
    context = _trialContext(trialCode, translator) | changed
    return Response(render_template("trial.html", **context, **_localeContext(translator)), status=status)

  @blueprint.get("/")
  def index() -> Response:
    """The trials, those chosen by what is looked for, the year, the crop and the protocol."""
    translator = _translator()
    chosen = {name: request.args.get(name, "").strip() for name in ("find", "year", "crop", "protocol", "state")}
    listed = workspace.trialList()
    trials = [one for one in listed if one.holds(**chosen)]
    due: dict[str, list] = {}
    for item in workspace.workDue():
      due.setdefault(item.trialCode, []).append(item)
    choices = {
      "year": sorted({str(one.year) for one in listed if one.year is not None}, reverse=True),
      "crop": sorted({one.crop for one in listed}), "protocol": sorted({one.protocolCode for one in listed if one.protocolCode}),
    }
    return Response(render_template("trials.html", trials=trials, total=len(listed), chosen=chosen, choices=choices,
                                    dueCount={code: len(items) for code, items in due.items()},
                                    dueFrom={code: min((item.dueOn for item in items if item.dueOn is not None), default=None) for code, items in due.items()}, mayDemonstrate=not listed and workspace.permissionsAt("server").issuperset(demonstrating),
                                    **_localeContext(translator)))

  @blueprint.get("/trials/find")
  def findTrials() -> Response:
    """The trials that answer what is asked of the whole store, and the same answer as a file."""
    translator = _translator()
    question = {name: request.args.get(name, "").strip() for name in searchFields}
    found = workspace.findTrials(question) if any(question.values()) else []
    if request.args.get("file") == "csv":
      out = io.StringIO()
      writer = csv.writer(out, lineterminator="\r\n")
      writer.writerow(["trialCode", "title", "crop", "season", "year", "site", "closedOn", *searchFields, "rated"])
      for one in found:
        writer.writerow([one.trialCode, one.title, one.crop, one.season, one.year or "", one.site, one.closedOn or "",
                         *("; ".join(one.matched.get(name, [])) for name in searchFields), "; ".join(one.matched.get("rated", []))])
      return Response("﻿" + out.getvalue(), mimetype="text/csv; charset=utf-8",
                      headers={"Content-Disposition": "attachment; filename=trialsFound.csv"})
    return Response(render_template("findTrials.html", question=question, found=found, fields=searchFields,
                                    asked=any(question.values()), **_localeContext(translator)))

  demonstrating = (Permission.manageTrials, Permission.manageStructure, Permission.changeSettings)

  @blueprint.post("/demonstration")
  def demonstration() -> Response:
    """Add the demonstration trials to an empty store."""
    for permission in demonstrating:
      workspace.require(permission, "server")
    if workspace.listTrials():
      return redirect(_localized(url_for("web.index"), _translator()))
    return redirect(_localized(url_for("web.trial", trialCode=addDemonstration(workspace)), _translator()))

  @blueprint.get("/trials/new")
  def newTrial() -> Response:
    translator = _translator()
    return Response(render_template(
      "add.html", example=_examplePackageJson(), error=None, submitted="",
      placeChoices=_placeChoices(translator), selectedPlace=None, **_localeContext(translator),
    ))

  @blueprint.post("/trials/new")
  def createTrial() -> Response:
    translator = _translator()
    raw = _submittedPackage()
    try:
      package = TrialPackage.model_validate(json.loads(raw))
      workspace.addPackage(package, request.form.get("place") or None)
    except (json.JSONDecodeError, ValidationError, StoreError) as error:
      return Response(
        render_template(
          "add.html", example=_examplePackageJson(), error=str(error), submitted=raw,
          placeChoices=_placeChoices(translator), selectedPlace=request.form.get("place"),
          **_localeContext(translator),
        ),
        status=400,
      )
    return redirect(_localized(url_for("web.trial", trialCode=package.trial.trialCode), translator))

  @blueprint.route("/trials/form", methods=["GET", "POST"])
  def trialForm() -> Response:
    """Set up a trial by filling in a form; the layout is generated or uploaded as planted."""
    translator = _translator()
    choices = {"placeChoices": _placeChoices(translator), "selectedPlace": request.form.get("place")}
    if request.method == "GET":
      return Response(render_template(
        "trialForm.html", typed=emptyForm(), error=None, **choices, **_localeContext(translator),
      ))
    typed = formFromRequest(request.form)
    place = request.form.get("place") or None
    if request.form.get("create") != "yes":
      return Response(render_template(
        "trialForm.html", typed=typed, error=None, **choices, **_localeContext(translator),
      ))
    try:
      data = packageFromForm(typed, translator.decimalSeparator)
      package = TrialPackage.model_validate(data)
      if typed["layoutSource"] == "upload":
        upload = request.files.get("layoutFile")
        if not upload or not upload.filename:
          raise FormProblem("web.form.problem.layoutFile")
        workspace.addPackageAsPlanted(package, place, upload.filename, upload.read())
      else:
        workspace.addPackage(package, place)
    except FormProblem as problem:
      message = translator.text(problem.reasonKey, **problem.placeholders)
      return Response(render_template(
        "trialForm.html", typed=typed, error=message, **choices, **_localeContext(translator),
      ), status=400)
    except (ValidationError, StoreError, LayoutFileError) as error:
      return Response(render_template(
        "trialForm.html", typed=typed, error=str(error), **choices, **_localeContext(translator),
      ), status=400)
    return redirect(_localized(url_for("web.trial", trialCode=package.trial.trialCode), translator))

  def _target() -> str:
    target = request.args.get("next") or url_for("web.index")
    if not target.startswith("/") or target.startswith("//"):
      return url_for("web.index")
    return target

  def _withSession(response: Response, token: str, hours: int | None = None) -> Response:
    hours = hours or {s.key: s.value for s in workspace.effectiveSettings("server")}["identity.sessionHours"]
    response.set_cookie(sessionCookie, token, max_age=hours * 3600, httponly=True, samesite="Strict",
                        secure=current_app.config["openfurrowSecureCookies"])
    response.delete_cookie(localeCookie)
    return response

  def _signInPage(translator, problem: str | None = None, userName: str = "", status: int = 200) -> Response:
    providers = workspace.signInProviders()
    context = {"problem": problem, "userName": userName, "next": _target(), "emergencyOnly": workspace.passwordSignIn() is PasswordSignIn.emergencyOnly,
               "emergency": bool(request.values.get("emergency")),
               "redirectProviders": [name for name, kind in providers if kind is not ProviderKind.ldap],
               "directories": [name for name, kind in providers if kind is ProviderKind.ldap]}
    return Response(render_template("signIn.html", **context, **_localeContext(translator)), status=status)

  @blueprint.route("/signin", methods=["GET", "POST"])
  def signIn() -> Response:
    """Sign in with a user name and password, this site's own or a directory's."""
    translator = _translator()
    if request.method == "POST":
      userName, password = request.form.get("userName", ""), request.form.get("password", "")
      directory = request.form.get("provider", "")
      throttle = current_app.extensions["openfurrowThrottle"]
      address = current_app.extensions["openfurrowSite"].clientAddress(request)
      if wait := throttle.waitFor(userName, address):
        minutes = translator.integer((wait + 59) // 60)
        response = _signInPage(translator, translator.text("web.signIn.wait", minutes=minutes), userName, 429)
        response.headers["Retry-After"] = str(wait)
        return response
      try:
        if directory:
          _, token = workspace.signInWithDirectory(directory, userName, password, "web")
        else:
          _, token = workspace.signIn(userName, password, "web")
        throttle.succeeded(userName, address)
      except IdentityError as error:
        throttle.failed(userName, address)
        return _signInPage(translator, translator.text("web.signIn.refused", reason=str(error)), userName, 401)
      return _withSession(redirect(_target()), token)
    return _signInPage(translator)

  @blueprint.get("/signin/with/<name>/metadata")
  def providerMetadata(name: str) -> Response:
    """The service provider's metadata, for a SAML identity provider or a federation to register."""
    return Response(workspace.samlMetadata(name), mimetype="application/samlmetadata+xml")

  @blueprint.get("/signin/with/<name>")
  def providerStart(name: str) -> Response:
    """Send the browser to a provider's own sign-in; a federation first asks which institution."""
    institution = request.args.get("institution")
    try:
      if institution is None and dict(workspace.signInProviders()).get(name) is ProviderKind.samlFederation:
        translator = _translator()
        query = request.args.get("q", "").strip()
        return Response(render_template("chooseInstitution.html", name=name, next=_target(), query=query,
                                        choices=workspace.federationChoices(name, translator.locale, query),
                                        **_localeContext(translator)))
      address, key = workspace.beginProviderSignIn(name, _target(), institution)
    except IdentityError as error:
      return _signInPage(_translator(), _translator().text("web.signIn.refused", reason=str(error)), status=401)
    return _withPending(redirect(address), key)

  def _withPending(response: Response, key: str) -> Response:
    secure = current_app.config["openfurrowSecureCookies"]
    # SAML answers by a cross-site POST, which only a SameSite=None cookie goes with, and browsers take None only when Secure.
    response.set_cookie(pendingCookie, key, max_age=600, httponly=True, secure=secure,
                        samesite="None" if secure else "Lax", path="/signin/with")
    return response

  def _signedOutPage(translator, problem: str | None, status: int = 200) -> Response:
    g.signedIn = None
    return Response(render_template("signedOut.html", problem=problem, **_localeContext(translator)), status=status)

  @blueprint.route("/signin/with/<name>/return", methods=["GET", "POST"])
  def providerReturn(name: str) -> Response:
    """The provider's answer; on success a page of this site moves the browser on."""
    if request.method == "POST" and "logoutRequest" in request.form:
      try:
        workspace.casSignOut(name, request.form["logoutRequest"], "web")
      except IdentityError as error:
        return Response(str(error), status=400, mimetype="text/plain")
      return Response("", status=200)
    translator = _translator()
    key = request.cookies.get(pendingCookie)
    try:
      if not key:
        raise IdentityError("this browser has no sign-in waiting; start again")
      answer = dict(request.form.items()) if request.method == "POST" else dict(request.args.items())
      _, token, target = workspace.finishProviderSignIn(key, answer, "web")
    except IdentityError as error:
      response = _signInPage(translator, translator.text("web.signIn.refused", reason=str(error)), status=401)
      response.delete_cookie(pendingCookie, path="/signin/with")
      return response
    response = Response(render_template("signedIn.html", target=target, **_localeContext(translator)))
    response.delete_cookie(pendingCookie, path="/signin/with")
    return _withSession(response, token)

  @blueprint.post("/signout")
  def signOut() -> Response:
    """End the session here; a provider whose signOutEverywhere is set is visited next."""
    translator = _translator()
    token = request.cookies.get(sessionCookie)
    outcome = workspace.signOut(token, "web") if token else None
    if outcome is not None and outcome.problem is not None:
      response = _signedOutPage(translator, translator.text("web.signOut.atProviderFailed", provider=outcome.provider,
                                                            reason=outcome.problem))
    elif outcome is not None and outcome.address is not None:
      response = redirect(outcome.address)
      if outcome.pendingKey is not None:
        _withPending(response, outcome.pendingKey)
    else:
      response = redirect(url_for("web.signIn"))
    response.delete_cookie(sessionCookie)
    return response

  @blueprint.route("/signin/with/<name>/signout", methods=["GET", "POST"])
  def providerSignOut(name: str) -> Response:
    """A SAML identity provider's logout messages: its LogoutRequest, ending sessions here and answered."""
    translator = _translator()
    query = request.query_string.decode("latin-1") if request.method == "GET" else None
    if "SAMLRequest" in request.values:
      try:
        address = workspace.samlSignOutRequest(name, query, request.form.get("SAMLRequest"),
                                               request.form.get("RelayState"), "web")
      except IdentityError as error:
        return _signedOutPage(translator, translator.text("web.signOut.fromProviderRefused", provider=name,
                                                          reason=str(error)), 400)
      return redirect(address)
    if "SAMLResponse" not in request.values:
      return _signedOutPage(translator, translator.text("web.signOut.notAnswer", provider=name), 400)
    key = request.cookies.get(pendingCookie)
    try:
      if not key:
        raise IdentityError("this browser has no sign-out waiting")
      target, problem = workspace.finishProviderSignOut(name, key, query, request.form.get("SAMLResponse"), "web")
    except IdentityError as error:
      target, problem = None, str(error)
    if problem is not None:
      response = _signedOutPage(translator, translator.text("web.signOut.atProviderFailed", provider=name,
                                                            reason=problem))
    else:
      response = redirect(target or url_for("web.signIn"))
    response.delete_cookie(pendingCookie, path="/signin/with")
    return response

  @blueprint.post("/signin/with/<name>/backchannel-logout")
  def backChannelLogout(name: str) -> Response:
    """An OpenID Connect provider's back-channel logout, server to server (Back-Channel Logout 1.0, section 2.8)."""
    noStore = {"Cache-Control": "no-store"}
    try:
      if "logout_token" not in request.form:
        raise IdentityError("the request carries no logout_token")
      workspace.backChannelSignOut(name, request.form["logout_token"], "web")
    except IdentityError as error:
      return Response(json.dumps({"error": "invalid_request", "error_description": str(error)}), status=400,
                      mimetype="application/json", headers=noStore)
    return Response("", status=200, headers=noStore)

  @blueprint.route("/account", methods=["GET", "POST"])
  def account() -> Response:
    """The signed-in person's language, password and API tokens."""
    translator = _translator()
    me = workspace.account()
    if me is None:
      return redirect(url_for("web.index"))
    context = {"problem": None, "notice": None, "newToken": None}
    if request.method == "POST":
      action = request.form.get("action")
      try:
        if action == "locale":
          workspace.setPreferredLocale(me.userName, request.form.get("preferredLocale") or None)
          changed = redirect(url_for("web.account"))
          changed.delete_cookie(localeCookie)
          return changed
        if action == "password":
          workspace.setPassword(
            me.userName, request.form.get("newPassword", ""), request.form.get("currentPassword", ""),
            request.cookies.get(sessionCookie), request.form.get("revokeTokens") == "yes")
          context["notice"] = translator.text("web.account.passwordChanged")
        elif action == "token":
          name = request.form.get("tokenName", "").strip()
          if not name:
            raise IdentityError(translator.text("web.account.tokenNeedsName"))
          context["newToken"] = workspace.issueAPIToken(name, request.form.get("tokenDays", type=int))
        elif action == "revokeToken":
          workspace.revokeAPIToken(me.userName, request.form.get("tokenName", ""))
          context["notice"] = translator.text("web.account.tokenRevoked")
        else:
          raise IdentityError(f"unknown action '{action}'")
      except IdentityError as error:
        context["problem"] = str(error)
      me = workspace.account()
    context["longestTokenDays"] = workspace.longestTokenDays()
    context["tokens"] = tokenRows(workspace.apiTokens(me.userName), _moment, translator)
    status = 400 if context["problem"] else 200
    return Response(render_template("account.html", account=me, **context, **_localeContext(translator)), status=status)

  def _moment(moment, zone: str, translator) -> str | None:
    if moment is None:
      return None
    return translator.moment(moment.astimezone(ZoneInfo(zone)))

  def _heartbeatContext(translator) -> dict:
    """The schedulers that check in, the one seen last first, and whether that one still does."""
    found = workspace.schedulers()
    if not found:
      return {"schedulers": [], "heartbeatAge": None, "schedulerLate": True}
    zone = _serverZone()
    age = max(0, int((datetime.datetime.now(datetime.UTC) - found[0].lastSeenAt).total_seconds()))
    rows = [{
      "host": one.host, "processID": one.processID, "seen": _moment(one.lastSeenAt, zone, translator),
      "succeeded": _moment(one.lastSucceededAt, zone, translator), "failed": _moment(one.lastFailedAt, zone, translator),
      "failure": one.lastFailure,
      "failing": one.lastFailedAt is not None and (one.lastSucceededAt is None or one.lastFailedAt > one.lastSucceededAt),
    } for one in found]
    return {"schedulers": rows, "schedulerZone": zone, "heartbeatAge": age, "schedulerLate": age > schedulerLateSeconds}

  registerRefusalPages(blueprint, _translator, _localeContext)
  registerDeviationPages(blueprint, workspace, _translator, _localeContext, _localized)
  registerSamplePages(blueprint, workspace, _translator, _localeContext, _localized)
  registerEntryPages(blueprint, workspace, _translator, _localeContext, _localized)
  registerInvitationPages(blueprint, workspace, _translator, _localeContext, _localized, _moment, _serverZone, _withSession)
  registerCollectPages(blueprint, workspace, _translator, _localeContext)
  registerLevelPages(blueprint, workspace, _translator, _localeContext, _localized, _levelName)
  registerResponsibilityPages(blueprint, workspace, _translator, _localeContext, _localized)
  registerPhonePages(blueprint, workspace, _translator, _localeContext, _localized)
  registerImportPages(blueprint, workspace, settings.importProfile, _translator, _localeContext)
  registerAdministration(blueprint, workspace, _translator, _localeContext, _localized, _moment, _levelName,
                         settings.service.tls.certificateFile if settings.service.tls.enabled else None)
  registerAcrossTrialsPages(blueprint, workspace, _translator, _localeContext, _reportHTML)
  registerPlanningPages(blueprint, workspace, _translator, _localeContext)
  registerCalendarPages(blueprint, workspace, _translator, _localeContext, _serverZone)
  registerArchivePages(blueprint, workspace, _translator, _localeContext, _localized, _moment, _serverZone)
  registerSignPages(blueprint, workspace, _translator, _localeContext)
  registerRegistryPages(blueprint, workspace, _translator, _localeContext, _localized, _moment, _serverZone, _renderMarkdown, _placeChoices)
  registerInstrumentPages(blueprint, workspace, _translator, _localeContext, _localized)
  registerBatchPages(blueprint, workspace, _translator, _localeContext, _localized)
  registerInspectionPages(blueprint, workspace, _translator, _localeContext, _localized)
  registerApprovalPages(blueprint, workspace, _translator, _localeContext, _localized)
  registerTransferPages(blueprint, workspace, _translator, _localeContext, settings.service.maxUploadBytes)
  registerQualityPages(blueprint, workspace, _translator, _localeContext, _moment, _serverZone)
  registerFieldBookPages(blueprint, workspace, _translator, _localeContext)
  registerAnalysisPages(blueprint, workspace, _translator, _localeContext, _localized, _moment, _serverZone, _reportHTML)
  registerRecordPages(blueprint, workspace, _translator, _localeContext)

  @blueprint.get("/tasks")
  def tasks() -> Response:
    """Scheduled tasks for holders of manageTasks: schedules, next and last runs, the scheduler."""
    translator = _translator()
    every = workspace.tasks()
    context = {"tasks": every, "moment": lambda moment, zone: _moment(moment, zone, translator)} | _heartbeatContext(translator)
    return Response(render_template("tasks.html", **context, **_localeContext(translator)))

  @blueprint.route("/tasks/<name>", methods=["GET", "POST"])
  def task(name: str) -> Response:
    """One task: change its schedule and time limit, enable or disable it, run it now, and read its runs."""
    translator = _translator()
    current = workspace.task(name)
    problem = notice = None
    typed = {"schedule": current.schedule, "timeLimitMinutes": str(max(1, current.timeLimitSeconds // 60))}
    if request.method == "POST":
      action = request.form.get("action")
      try:
        if action == "save":
          typed = {"schedule": request.form.get("schedule", "").strip(),
                   "timeLimitMinutes": request.form.get("timeLimitMinutes", "").strip()}
          if not typed["timeLimitMinutes"].isascii() or not typed["timeLimitMinutes"].isdigit():
            raise TaskError(translator.text("web.task.problem.minutes"))
          workspace.setTask(name, typed["schedule"], int(typed["timeLimitMinutes"]) * 60)
          return redirect(_localized(url_for("web.task", name=name, done="saved"), translator))
        if action in ("enable", "disable"):
          workspace.setTaskEnabled(name, action == "enable")
          return redirect(_localized(url_for("web.task", name=name, done=action), translator))
        if action == "run":
          workspace.runTaskNow(name)
          return redirect(_localized(url_for("web.task", name=name, done="run"), translator))
        raise TaskError(f"unknown action '{action}'")
      except TaskError as error:
        problem = translator.text("web.task.problem", reason=str(error))
    done = request.args.get("done")
    if done in ("saved", "enable", "disable", "run"):
      notice = translator.text(f"web.task.done.{done}")
    context = {"task": workspace.task(name), "runs": workspace.taskRuns(name), "typed": typed, "problem": problem,
               "notice": notice, "moment": lambda moment, zone: _moment(moment, zone, translator)}
    status = 400 if problem else 200
    return Response(render_template("task.html", **context, **_heartbeatContext(translator), **_localeContext(translator)),
                    status=status)

  @blueprint.get("/tasks/files/<int:fileID>")
  def runFile(fileID: int) -> Response:
    """A file a run of a task wrote, such as a report."""
    file, content = workspace.runFile(fileID)
    return _attachment(content, file.fileName, file.mediaType)

  @blueprint.route("/places", methods=["GET", "POST"])
  def places() -> Response:
    """The hierarchy's places, and a form to add one."""
    translator = _translator()
    problem = None
    typed = {"code": "", "name": ""}
    if request.method == "POST" and request.form.get("action") == "delete":
      try:
        workspace.deletePlace(request.form.get("path", ""))
        return redirect(_localized(url_for("web.places"), translator))
      except (StoreError, ValueError) as error:
        problem = translator.text("web.places.notDeleted", reason=str(error))
    elif request.method == "POST":
      typed = {"code": request.form.get("code", "").strip(), "name": request.form.get("name", "").strip()}
      try:
        workspace.addPlace(request.form.get("parent") or None, typed["code"], typed["name"])
        return redirect(_localized(url_for("web.places"), translator))
      except (StoreError, ValueError) as error:
        problem = translator.text("web.places.problem", reason=str(error))
    levels = workspace.hierarchyLevels()
    every = workspace.places()
    context = {
      "levelNames": [_levelName(level, translator) for level in levels],
      "levelName": {level.levelCode: _levelName(level, translator) for level in levels},
      "places": every,
      "parents": [place for place in every if levels and place.levelCode != levels[-1].levelCode],
      "trialCounts": {place.path: len(workspace.trialsIn(place.path)) for place in every},
      "deletable": {place.path for place in every if not workspace.trialsIn(place.path) and not any(other.path.startswith(place.path + "/") for other in every)
                    and Permission.manageStructure in workspace.permissionsAt(f"place:{place.path}")},
      "problem": problem,
      "typed": typed,
      "mayReshape": Permission.manageStructure in workspace.permissionsAt("server"),
    }
    status = 400 if problem else 200
    return Response(render_template("places.html", **context, **_localeContext(translator)), status=status)

  @blueprint.get("/trials/<trialCode>")
  def trial(trialCode: str) -> Response:
    return _trialPage(trialCode, _translator())

  @blueprint.route("/trials/<trialCode>/move", methods=["GET", "POST"])
  def moveTrial(trialCode: str) -> Response:
    """Put a trial in another place, after saying which settings and whose access change with it."""
    translator = _translator()
    workspace.require(Permission.manageTrials, f"trial:{trialCode}")
    choices, current, problem = _placeChoices(translator), workspace.placeOf(trialCode), None
    chosen = request.values.get("place")
    if request.method == "POST":
      try:
        workspace.moveTrial(trialCode, chosen)
        return redirect(_localized(url_for("web.trial", trialCode=trialCode), translator))
      except StoreError as error:
        problem = str(error)
    changes = []
    if chosen and chosen in {place.path for place in choices["places"]} and chosen != current:
      then = {one.key: one.value for one in workspace.effectiveSettings(f"place:{chosen}")}
      changes = [{"key": one.key, "now": one.value, "then": then[one.key]} for one in workspace.effectiveSettings(f"trial:{trialCode}")
                 if not one.source.startswith("trial") and then[one.key] != one.value]
    else:
      chosen = None
    return Response(render_template("moveTrial.html", package=workspace.loadPackage(trialCode), placeChoices=choices, current=current, chosen=chosen, changes=changes,
                                    problem=problem, valueOf=lambda value: getattr(value, "value", value), **_localeContext(translator)), 400 if problem else 200)

  @blueprint.get("/trials/<trialCode>/verify")
  def verify(trialCode: str) -> Response:
    return _trialPage(trialCode, _translator(), verifyResult=workspace.verifyRoundTrip(trialCode))

  @blueprint.post("/trials/<trialCode>/retention")
  def trialRetention(trialCode: str) -> Response:
    """Record or clear the trial's closed date, or set or release its hold."""
    translator = _translator()
    action = request.form.get("action")
    try:
      if action == "close":
        try:
          closedOn = datetime.date.fromisoformat(request.form.get("closedOn", "").strip())
        except ValueError:
          raise RetentionError(translator.text("web.retention.problem.date")) from None
        workspace.closeTrial(trialCode, closedOn, frozenset(request.form.getlist("confirm")))
      elif action == "reopen":
        workspace.reopenTrial(trialCode)
      elif action == "hold":
        workspace.holdTrial(trialCode, request.form.get("reason", ""))
      elif action == "release":
        workspace.releaseHold(trialCode, request.form.get("reason", ""), request.form.get("holdID", type=int))
      else:
        raise RetentionError(f"unknown action '{action}'")
    except ConfirmationNeeded as needed:
      return _trialPage(trialCode, translator, 400, closeAsked=request.form.get("closedOn", "").strip(),
                        closeConsequences=[(one.token, one.phrase.said(translator)) for one in needed.consequences])
    except RetentionError as error:
      return _trialPage(trialCode, translator, 400,
                        retentionProblem=translator.text("web.retention.problem", reason=str(error)))
    return redirect(_localized(url_for("web.trial", trialCode=trialCode, done=action), translator))

  @blueprint.get("/trials/<trialCode>/received/<int:fileID>")
  def receivedFile(trialCode: str, fileID: int) -> Response:
    """A file as it was received, byte for byte; the facade checks it against its SHA-256 on the way out."""
    file, content = workspace.receivedFile(trialCode, fileID)
    return _attachment(content, file.fileName or f"received-{file.fileID}.csv", "application/octet-stream")

  @blueprint.get("/trials/<trialCode>/bundle")
  def bundle(trialCode: str) -> Response:
    """The trial's document and its files as received, in one archive."""
    return _attachment(workspace.bundleFor(trialCode), f"{trialCode}.openfurrow.zip", "application/zip")

  @blueprint.get("/trials/<trialCode>/analysis-files")
  def analysisFiles(trialCode: str) -> Response:
    """The trial's data and scripts for R, SAS and Excel."""
    return _attachment(workspace.analysisFiles(trialCode), f"{trialCode}-analysis-files.zip", "application/zip")

  @blueprint.get("/trials/<trialCode>/field-book")
  def fieldBookFiles(trialCode: str) -> Response:
    """The field-import CSV and the trait file to load into Field Book."""
    return _attachment(workspace.fieldBookFiles(trialCode), f"{trialCode}-field-book.zip", "application/zip")

  @blueprint.route("/trials/<trialCode>/dataset", methods=["GET", "POST"])
  def dataset(trialCode: str) -> Response:
    """What a dataset to publish says about itself, the dataset, and depositing it with a repository that gives it a DOI."""
    translator = _translator()
    trial = workspace.loadPackage(trialCode).trial
    typed = {"title": trial.title, "description": trial.objective, "creators": trial.investigator or "", "licence": Licence.attribution.value, "keywords": trial.crop,
             "funding": "", "target": DepositTarget.zenodoSandbox.value} | {name: request.form[name] for name in request.form}
    problem = None
    if request.method == "POST":
      try:
        facts = DatasetFacts(
          title=typed["title"], description=typed["description"], creators=[Creator.fromLine(line) for line in typed["creators"].splitlines() if line.strip()],
          licence=typed["licence"], keywords=[word.strip() for word in typed["keywords"].split(",") if word.strip()], funding=typed["funding"].strip() or None,
          publishedOn=datetime.datetime.now(ZoneInfo(_serverZone())).date())
        if request.form.get("what") == "deposit":
          workspace.depositDataset(trialCode, facts, DepositTarget(typed["target"]))
          return redirect(_localized(url_for("web.dataset", trialCode=trialCode), translator))
        return _attachment(workspace.dataset(trialCode, facts), f"{trialCode}-dataset.zip", "application/zip")
      except ValidationError as error:
        problem = translator.text("web.dataset.incomplete", fields=", ".join(sorted({str(one["loc"][0]) if one["loc"] else one["msg"] for one in error.errors()})))
      except ValueError as error:
        problem = str(error)
    return Response(render_template(
      "dataset.html", trialCode=trialCode, typed=typed, problem=problem, licences=licenceNames, targets=list(DepositTarget),
      tokenVariable=tokenVariable, deposits=workspace.deposits(trialCode), **_localeContext(translator)), 400 if problem else 200)

  @blueprint.get("/trials/<trialCode>/miappe")
  def miappe(trialCode: str) -> Response:
    """The trial after MIAPPE, as repositories of plant phenotyping data ask for it."""
    return _attachment(workspace.miappe(trialCode), f"{trialCode}-miappe.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

  @blueprint.get("/trials/<trialCode>/workbook")
  def trialWorkbook(trialCode: str) -> Response:
    return _attachment(workspace.trialWorkbook(trialCode), f"{trialCode}.xlsx",
                       "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

  @blueprint.get("/trials/<trialCode>/delete")
  def confirmDelete(trialCode: str) -> Response:
    return _deletePage(trialCode, _translator())

  @blueprint.post("/trials/<trialCode>/delete")
  def deleteTrial(trialCode: str) -> Response:
    translator = _translator()
    try:
      workspace.deleteTrial(trialCode, request.form.get("reason"))
    except RetentionError as error:
      return _deletePage(trialCode, translator, str(error))
    return redirect(_localized(url_for("web.index"), translator))

  def _deletePage(trialCode: str, translator, problem: str | None = None) -> Response:
    retained = workspace.retainedUntil(trialCode)
    return Response(render_template(
      "delete.html", trialCode=trialCode, title=workspace.loadPackage(trialCode).trial.title, problem=problem, retained=retained,
      mayDespite=Permission.manageRetention in workspace.permissionsAt(f"trial:{trialCode}"),
      ruleText=lambda rule: ruleText(rule, translator), sourceText=lambda source: _sourceText(source, translator),
      **_localeContext(translator)), status=400 if problem else 200)

  @blueprint.post("/trials/<trialCode>/weather")
  def importWeather(trialCode: str) -> Response:
    """Replace the trial's weather log from an uploaded CSV."""
    translator = _translator()
    upload = request.files.get("file")
    weatherResult = weatherError = None
    try:
      if not upload or not upload.filename:
        raise WeatherFileError("choose a CSV file to import")
      weatherResult = workspace.importWeatherFile(trialCode, upload.filename, upload.read())
    except (WeatherFileError, ValidationError) as error:
      weatherError = str(error)
    return _trialPage(trialCode, translator, 400 if weatherError else 200,
                      weatherResult=weatherResult, weatherError=weatherError)

  @blueprint.get("/trials/<trialCode>/report")
  def report(trialCode: str) -> Response:
    translator = _translator()
    built = workspace.buildReportWithCharts(trialCode, secrets.token_hex(12), locale=translator.locale)
    context = {
      "trialCode": trialCode,
      "reportHtml": _reportHTML(built, translator),
      "paperSize": workspace.paperSizeFor(trialCode).cssSize,
    }
    return Response(render_template("report.html", **context, **_localeContext(translator)))

  @blueprint.get("/api-guide")
  def apiGuide() -> Response:
    """The API's calls, read from its own description."""
    document = openAPIOf(current_app._get_current_object())
    calls = [{"method": method.upper(), "path": prefix + path, "tag": call["tags"][0], "summary": call["summary"], "query": [one for one in call.get("parameters", []) if one["in"] == "query"],
              "takes": next(iter(call["requestBody"]["content"])) if "requestBody" in call else None, "answers": next(iter(next(iter(call["responses"].values()))["content"]))}
             for path, methods in document["paths"].items() for method, call in methods.items()]
    return Response(render_template("apiGuide.html", calls=calls, tags=[tag["name"] for tag in document["tags"]], address=url_for("openAPIDocument"), **_localeContext(_translator())))

  @blueprint.get("/trials/<trialCode>/report.md")
  def reportMarkdown(trialCode: str) -> Response:
    return _attachment(workspace.buildReport(trialCode, _translator().locale).encode("utf-8"), f"{trialCode}.md", "text/markdown; charset=utf-8")

  @blueprint.get("/trials/<trialCode>/report.docx")
  def reportInWord(trialCode: str) -> Response:
    return _attachment(workspace.wordReport(trialCode, _translator().locale), f"{trialCode}.docx", wordContentType)

  return blueprint


def _reportHTML(built, translator) -> Markup:
  return Markup(reportHTML(built, translator))


def _renderMarkdown(text: str) -> Markup:
  return Markup(renderMarkdown(text))


def _submittedPackage() -> str:
  """The package JSON from the textarea, or an uploaded file if one was chosen."""
  uploaded = request.files.get("file")
  if uploaded and uploaded.filename:
    return uploaded.read().decode("utf-8")
  return request.form.get("package", "")


def _attachment(content: bytes, fileName: str, mimetype: str) -> Response:
  """Bytes to save, never to show: a received file is whatever was uploaded, and must not open as a page here."""
  response = send_file(io.BytesIO(content), mimetype=mimetype, as_attachment=True,
                       download_name=PurePosixPath(fileName.replace("\\", "/")).name)
  response.headers["X-Content-Type-Options"] = "nosniff"
  return response


_trialActions = ("close", "reopen", "hold", "release")


def _sourceText(source: str, translator) -> str:
  kind, _, name = source.partition(":")
  if kind == "place":
    return translator.text("report.settings.source.place", name=name)
  return translator.text(f"report.settings.source.{kind}")


def _localized(path: str, translator) -> str:
  """Carry the current locale across a redirect so the language does not reset."""
  if translator.locale == sourceLocale:
    return path
  separator = "&" if "?" in path else "?"
  return f"{path}{separator}locale={translator.locale}"


def _examplePackageJson() -> str:
  """A minimal, valid package to seed the add form -- editable, not written from scratch."""
  example = {
    "schemaVersion": schemaVersion,
    "trial": {
      "trialCode": "ESV-2025-01", "title": "Barley fungicide efficacy",
      "crop": "Barley", "season": "2025", "site": "North Field",
      "objective": "Compare fungicide programs for yield",
    },
    "treatments": [
      {"treatmentCode": "UTC", "name": "Untreated control", "role": "untreatedControl"},
      {"treatmentCode": "A", "name": "Program A", "role": "test", "lines": [
        {"product": "Fungicide A", "kind": "fungicide", "rate": {"value": 1.0, "unit": "L/ha"},
         "rateBasis": "formulatedProduct", "applicationCodes": ["A"]},
      ]},
      {"treatmentCode": "B", "name": "Program B", "role": "reference", "lines": [
        {"product": "Fungicide B", "kind": "fungicide", "rate": {"value": 0.75, "unit": "L/ha"},
         "rateBasis": "formulatedProduct", "applicationCodes": ["A"]},
      ]},
    ],
    "applications": [
      {"applicationCode": "A", "timing": "BBCH 31", "method": "Broadcast spray"},
    ],
    "design": {"designType": "rcbd", "replications": 4,
               "randomizationMethod": RandomizationMethod.sha256FisherYates1.value,
               "randomizationSeed": 20250601},
    "ratings": [
      {"ratingCode": "YIELD", "name": "Grain yield", "dataType": "numeric",
       "unit": "kg/ha", "minValue": 0},
    ],
    "assessments": [
      {"assessmentCode": "YIELD", "ratingCode": "YIELD", "timing": "Harvest"},
    ],
  }
  return json.dumps(example, indent=2)
