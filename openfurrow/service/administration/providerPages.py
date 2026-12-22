# SPDX-License-Identifier: Apache-2.0
"""Identity providers, for holders of manageAccess."""

from __future__ import annotations

from flask import Blueprint, Response, request, url_for

from openfurrow.identity.model import Permission, RoleAssignment
from openfurrow.identity.providers import Provider, ProviderKind, settingsModels
from openfurrow.service.administration.pages import Pages, refusals
from openfurrow.service.modelForm import formItems, postedForm, rowsHeld, startingText, storedText, valuesFrom
from openfurrow.workspace import IdentityError, Workspace

longTextSettings = frozenset({"signingCertificate"})


def registerProviderPages(blueprint: Blueprint, workspace: Workspace, pages: Pages) -> None:
  def providerNamed(name: str, translator) -> Provider:
    found = [provider for provider in workspace.providers() if provider.name == name]
    if not found:
      raise pages.unknown(translator, "provider", name)
    return found[0]

  def toRegister(provider: Provider) -> list[tuple[str, str | None]]:
    """What the provider's own administrator is given, by the catalog's name for each."""
    settings, name = provider.settings, provider.name
    if provider.kind in (ProviderKind.saml, ProviderKind.samlFederation):
      return [("entityID", settings.entityID), ("signInAddress", settings.returnURL),
              ("signOutAddress", settings.singleLogoutURL),
              ("metadata", url_for("web.providerMetadata", name=name, _external=True))]
    if provider.kind is ProviderKind.openIDConnect:
      return [("signInAddress", settings.returnURL),
              ("backChannelSignOut", url_for("web.backChannelLogout", name=name, _external=True))]
    if provider.kind is ProviderKind.cas:
      return [("signInAddress", settings.returnURL)]
    if provider.kind is ProviderKind.scim:
      return [("provisioningAddress", settings.baseURL)]
    return []

  @blueprint.get("/administration/providers")
  def administrationProviders() -> Response:
    translator = pages.translator()
    return pages.render("administrationProviders.html", translator, providers=workspace.providers(),
                        kinds=[kind.value for kind in ProviderKind])

  @blueprint.route("/administration/providers/add/<kind>", methods=["GET", "POST"])
  def administrationProviderAdd(kind: str) -> Response:
    """Add a provider of one kind: its name, and a field for every setting of the kind."""
    translator = pages.translator()
    workspace.require(Permission.manageAccess, "server")
    if kind not in [known.value for known in ProviderKind]:
      raise pages.unknown(translator, "providerKind", kind)
    model = settingsModels[ProviderKind(kind)]
    items = formItems(model, longTextSettings)
    typed = startingText(items, translator.decimalSeparator)
    name = ""
    problems: list[str] = []
    if request.method == "POST":
      name = request.form.get("name", "").strip()
      items, typed = postedForm(model, request.form, longTextSettings)
      if "more" not in request.form:
        reading = valuesFrom(items, typed, translator.decimalSeparator)
        problems = [translator.text(f"web.administration.form.{problem.reason}", field=problem.name)
                    for problem in reading.problems]
        if not problems:
          try:
            workspace.addProvider(Provider.of(name, kind, reading.values))
            return pages.back("web.administrationProvider", translator, name=name, done="added")
          except refusals as error:
            problems = pages.reasons(error)
    context = {"kind": kind, "items": items, "typed": typed, "name": name,
               "helpOf": lambda setting: translator.text(f"web.administration.provider.help.{setting}")}
    return pages.render("administrationProviderAdd.html", translator, problems, **context)

  @blueprint.route("/administration/providers/<name>", methods=["GET", "POST"])
  def administrationProvider(name: str) -> Response:
    """One provider: its settings, whether it is enabled, what to register at the provider."""
    translator = pages.translator()
    provider = providerNamed(name, translator)
    newToken = None
    problems: list[str] = []
    if request.method == "POST":
      action = request.form.get("action")
      try:
        if action in ("enable", "disable"):
          workspace.setProviderEnabled(name, action == "enable")
          return pages.back("web.administrationProvider", translator, name=name, done=f"{action}d")
        if action != "token":
          raise IdentityError(f"unknown action '{action}'")
        newToken = workspace.issueProvisioningToken(name)
      except refusals as error:
        problems = pages.reasons(error)
    context = {"provider": provider, "settings": provider.settings.model_dump(mode="json"), "newToken": newToken,
               "toRegister": toRegister(provider), "isSCIM": provider.kind is ProviderKind.scim}
    response = pages.render("administrationProvider.html", translator, problems, **context)
    if newToken is not None:
      response.headers["Cache-Control"] = "no-store"
    return response

  @blueprint.route("/administration/providers/<name>/settings", methods=["GET", "POST"])
  def administrationProviderSettings(name: str) -> Response:
    """Change a provider's settings: the form of its kind, holding what it has."""
    translator = pages.translator()
    provider = providerNamed(name, translator)
    model = settingsModels[provider.kind]
    held = provider.settings.model_dump(mode="json")
    items = formItems(model, longTextSettings, lambda setting: max(1, rowsHeld(held, setting)))
    typed = storedText(items, held, translator.decimalSeparator)
    problems: list[str] = []
    if request.method == "POST":
      items, typed = postedForm(model, request.form, longTextSettings)
      if "more" not in request.form:
        reading = valuesFrom(items, typed, translator.decimalSeparator)
        problems = [translator.text(f"web.administration.form.{problem.reason}", field=problem.name)
                    for problem in reading.problems]
        if not problems:
          try:
            workspace.setProviderSettings(name, reading.values)
            return pages.back("web.administrationProvider", translator, name=name, done="saved")
          except refusals as error:
            problems = pages.reasons(error)
    context = {"provider": provider, "items": items, "typed": typed,
               "helpOf": lambda setting: translator.text(f"web.administration.provider.help.{setting}")}
    return pages.render("administrationProviderSettings.html", translator, problems, **context)

  def whatGoes(holdings, translator) -> list[str]:
    """A line for each kind of thing a provider keeps here, in the reader's words."""
    counted = [(fact, getattr(holdings, fact)) for fact in ("linkedIdentities", "sessions", "pendingSignIns",
                                                           "provisionedUsers", "provisionedGroups",
                                                           "discoveredInstitutions")]
    lines = [translator.text(f"web.administration.provider.goes.{fact}", count=translator.integer(count))
             for fact, count in counted if count]
    lines += [translator.text("web.administration.provider.goes.mirroredGroup", name=group.name,
                              count=translator.integer(group.members)) for group in holdings.mirroredGroups]
    lines += [translator.text("web.administration.provider.goes.task", name=task) for task in holdings.tasks]
    return lines or [translator.text("web.administration.provider.goes.nothing")]

  @blueprint.route("/administration/providers/<name>/remove", methods=["GET", "POST"])
  def administrationProviderRemove(name: str) -> Response:
    """Removing a provider takes what it keeps here with it, so it is asked twice."""
    translator = pages.translator()
    provider = providerNamed(name, translator)
    problems: list[str] = []
    if request.method == "POST":
      try:
        workspace.removeProvider(name)
        return pages.back("web.administrationProviders", translator, done="removed")
      except refusals as error:
        problems = pages.reasons(error)
    holdings = workspace.providerHoldings(name)
    given = [RoleAssignment(roleCode=role["roleCode"], scope=role["scope"], groupName=group.name)
             for group in holdings.mirroredGroups for role in group.roles]
    return pages.confirm(translator, problems, "provider", "providers", provider.name,
                         pages.addressOf("web.administrationProviderRemove", translator, name=name),
                         pages.addressOf("web.administrationProvider", translator, name=name),
                         pages.assignmentRows(given, translator), lost=whatGoes(holdings, translator), showHolder=True)
