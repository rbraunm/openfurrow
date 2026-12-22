# SPDX-License-Identifier: Apache-2.0
"""The administration pages for what the facade gained with the access follow-ups."""

import datetime

import pytest
from markupsafe import escape
from sqlalchemy.orm import Session

from openfurrow import Workspace
from openfurrow.i18n import translatorFor
from openfurrow.identity import RoleAssignment
from openfurrow.identity.providers import ProvidedIdentity, Provider
from openfurrow.store.database import createDatabase
from openfurrow.store.identity import issueToken
from openfurrow.store.providers import completeSignIn, recordProviderSession

from administrationHelpers import audited, formWith, held, origin, password, seededStore, signedIn, text, trialCode
from storeHelpers import standardPath

english = translatorFor("en-US")
placeScope = f"place:{standardPath}"
trialScope = f"trial:{trialCode}"
openIDConnect = {
  "issuer": "https://idp.example.org", "clientID": "openfurrow", "clientSecretVariable": "OPENFURROW_TEST_SECRET",
  "returnURL": "https://openfurrow.example.org/signin/with/idp/return",
}


@pytest.fixture
def location(newStore, validPackageDict):
  return seededStore(newStore, validPackageDict)


def shown(written: str) -> str:
  return str(escape(written))


def accountNamed(operator: Workspace, userName: str):
  return next(account for account in operator.accounts() if account.userName == userName)


def providerNamed(operator: Workspace, name: str):
  return next(provider for provider in operator.providers() if provider.name == name)


def signInThrough(location, provider, subject, userName, groups=()):
  identity = ProvidedIdentity(subject=subject, userName=userName, displayName=userName.title(), email=None,
                              groups=tuple(groups), sessionID=f"sid-{subject}")
  with Session(createDatabase(location, create=False)) as session:
    account = completeSignIn(session, provider, identity)
    token = issueToken(session, account.userName, "session", datetime.timedelta(hours=1), None)
    recordProviderSession(session, token, provider.name, identity)
    session.commit()


def testAnAccountsNameEmailLinksAndTokensAreChangedOnItsPage(location):
  operator = Workspace.open(location)
  operator.addProvider(Provider.of("idp", "openIDConnect", openIDConnect))
  operator.linkIdentity("idp", "sub-1", "viewer")
  admin, viewer = signedIn(location, "admin"), signedIn(location, "viewer")
  assert viewer.post("/account", data={"action": "token", "tokenName": "pipeline"}, headers=origin).status_code == 200

  def post(**data):
    return admin.post("/administration/accounts/viewer", data=data, headers=origin)

  page = text(admin.get("/administration/accounts/viewer"))
  assert formWith(page, "displayName") == {"action": "details", "displayName": "Viewer", "email": ""}
  saved = post(action="details", displayName="Vera Viewer", email="vera@example.org")
  assert saved.status_code == 302 and english.text("web.administration.done.saved") in text(admin.get(saved.headers["Location"]))
  account = accountNamed(operator, "viewer")
  assert (account.displayName, account.email) == ("Vera Viewer", "vera@example.org")
  nameless = post(action="details", displayName=" ", email="other@example.org")
  assert nameless.status_code == 400 and "an account needs a display name" in text(nameless)
  assert 'value="other@example.org"' in text(nameless) and accountNamed(operator, "viewer").email == "vera@example.org"

  page = text(admin.get("/administration/accounts/viewer"))
  assert ">pipeline</td>" in page and english.text("web.administration.tokens.never") in page
  assert english.text("web.administration.tokens.revokeNamed", name="pipeline") in page
  assert english.text("web.administration.account.unlinkNamed", subject="sub-1", provider="idp") in page
  revoked = post(action="revokeToken", tokenName="pipeline")
  assert revoked.status_code == 302 and english.text("web.administration.done.revoked") in text(admin.get(revoked.headers["Location"]))
  assert operator.apiTokens("viewer") == []
  again = post(action="revokeToken", tokenName="pipeline")
  assert again.status_code == 400 and shown("account 'viewer' has no API token named 'pipeline'") in text(again)
  assert english.text("web.administration.account.noTokens") in text(again)

  unlinked = post(action="unlink", provider="idp", subject="sub-1")
  assert unlinked.status_code == 302 and english.text("web.administration.done.unlinked") in text(admin.get(unlinked.headers["Location"]))
  assert operator.linkedIdentities("viewer") == []
  gone = post(action="unlink", provider="idp", subject="sub-1")
  assert gone.status_code == 400 and shown("no idp identity 'sub-1' is linked to an account here") in text(gone)

  byAdmin = [(action, detail) for who, action, detail in reversed(audited(operator, "")) if who == "admin" and action != "signIn"]
  assert byAdmin == [
    ("account.details", {"userName": "viewer", "before": {"displayName": "Viewer", "email": None},
                         "after": {"displayName": "Vera Viewer", "email": "vera@example.org"}}),
    ("token.revoke", {"userName": "viewer", "name": "pipeline"}),
    ("provider.unlink", {"provider": "idp", "subject": "sub-1", "userName": "viewer", "sessionsEnded": 0}),
  ]


def testAPersonListsAndRevokesTheirOwnAPITokensOnTheAccountPage(location):
  operator = Workspace.open(location)
  viewer = signedIn(location, "viewer")
  empty = text(viewer.get("/account"))
  assert english.text("web.account.noTokens") in empty

  made = viewer.post("/account", data={"action": "token", "tokenName": "pipeline"}, headers=origin)
  token = text(made).split('<code class="code">')[1].split("</code>")[0]
  assert operator.actorForAPIToken(token, "api").userName == "viewer"
  twice = viewer.post("/account", data={"action": "token", "tokenName": "pipeline"}, headers=origin)
  assert twice.status_code == 400 and shown("account 'viewer' has an API token named 'pipeline' already") in text(twice)
  viewer.post("/account", data={"action": "token", "tokenName": "notebook"}, headers=origin)

  page = text(viewer.get("/account"))
  rows = page[page.index('<table class="trials tokens">'):page.index("</table>")]
  assert [row.split("</td>")[0].split(">")[-1] for row in rows.split("<tr>")[2:]] == ["notebook", "pipeline"]
  assert token not in page and english.text("web.account.noTokens") not in page
  revoked = viewer.post("/account", data={"action": "revokeToken", "tokenName": "pipeline"}, headers=origin)
  assert revoked.status_code == 200 and english.text("web.account.tokenRevoked") in text(revoked)
  assert ">pipeline</td>" not in text(revoked) and ">notebook</td>" in text(revoked)
  assert [listed.name for listed in operator.apiTokens("viewer")] == ["notebook"]
  with pytest.raises(Exception, match="the token is not valid"):
    operator.actorForAPIToken(token, "api")
  missing = viewer.post("/account", data={"action": "revokeToken", "tokenName": "pipeline"}, headers=origin)
  assert missing.status_code == 400 and shown("account 'viewer' has no API token named 'pipeline'") in text(missing)
  assert audited(operator, "token.revoke") == [("viewer", "token.revoke", {"userName": "viewer", "name": "pipeline"})]
  arabic = text(viewer.get("/account?locale=ar"))
  assert translatorFor("ar").text("web.administration.tokens.revokeNamed", name="notebook") in arabic


def testAProvidersSettingsAreChangedOnAPageThatHoldsWhatItHas(location):
  operator = Workspace.open(location)
  saml = {"metadataURL": "https://idp.example.org/metadata", "entityID": "https://openfurrow.example.org/saml",
          "returnURL": "https://openfurrow.example.org/signin/with/campus/return", "groups": "mirror",
          "signingKey": {"keyFile": "/srv/keys/signing.key", "certificateFile": "/srv/keys/signing.crt"},
          "singleLogoutURL": "https://openfurrow.example.org/signin/with/campus/signout",
          "decryptionKeys": [{"keyFile": "/srv/keys/new.key", "certificateFile": "/srv/keys/new.crt"},
                             {"keyFile": "/srv/keys/old.key", "certificateFile": "/srv/keys/old.crt",
                              "passwordVariable": "OLD_KEY_PASSWORD"}]}
  operator.addProvider(Provider.of("campus", "saml", saml))
  before = providerNamed(operator, "campus").settings
  admin = signedIn(location, "admin")
  address = "/administration/providers/campus/settings"
  assert f'href="{address}"' in text(admin.get("/administration/providers/campus"))

  page = text(admin.get(address))
  form = formWith(page, "metadataURL")
  assert form["metadataURL"] == "https://idp.example.org/metadata" and form["groups"] == "mirror"
  assert form["signingKey.keyFile"] == "/srv/keys/signing.key" and form["decryptionKeys.rows"] == "2"
  assert (form["decryptionKeys.1.keyFile"], form["decryptionKeys.1.passwordVariable"]) == ("/srv/keys/old.key", "OLD_KEY_PASSWORD")
  assert form["newAccounts"] == "refuse" and "allowCBC" not in form and form["userNameAttribute"] == ""

  unchanged = admin.post(address, data=form, headers=origin)
  assert unchanged.status_code == 400 and shown("provider 'campus' has these settings already; nothing is changed") in text(unchanged)
  form |= {"metadataURL": "https://idp2.example.org/metadata", "newAccounts": "create", "decryptionKeys.1.keyFile": "",
           "decryptionKeys.1.certificateFile": "", "decryptionKeys.1.passwordVariable": "", "allowCBC": "yes"}
  saved = admin.post(address, data=form, headers=origin)
  assert saved.status_code == 302 and saved.headers["Location"] == "/administration/providers/campus?done=saved"
  after = providerNamed(operator, "campus").settings
  assert after == before.model_copy(update={
    "metadataURL": "https://idp2.example.org/metadata", "newAccounts": type(before.newAccounts)("create"),
    "decryptionKeys": before.decryptionKeys[:1], "allowCBC": True})
  [(who, _, detail)] = audited(operator, "provider.settings")
  assert who == "admin" and sorted(detail["changed"]) == ["allowCBC", "decryptionKeys", "metadataURL", "newAccounts"]
  assert detail["changed"]["metadataURL"] == {"before": "https://idp.example.org/metadata", "after": "https://idp2.example.org/metadata"}

  bad = admin.post(address, data=form | {"returnURL": "http://openfurrow.example.org/return", "entityID": ""}, headers=origin)
  page = text(bad)
  assert bad.status_code == 400 and 'value="http://openfurrow.example.org/return"' in page
  assert english.text("web.administration.form.needsValue", field="entityID") in page
  unsafe = admin.post(address, data=form | {"returnURL": "http://openfurrow.example.org/return"}, headers=origin)
  assert unsafe.status_code == 400 and "must be an https address" in text(unsafe)
  more = admin.post(address, data=form | {"more": "decryptionKeys"}, headers=origin)
  assert more.status_code == 200 and 'name="decryptionKeys.rows" value="3"' in text(more)
  assert providerNamed(operator, "campus").settings == after

  operator.linkIdentity("campus", "name-id-1", "viewer")
  signInThrough(location, providerNamed(operator, "campus"), "name-id-1", "viewer", ["staff"])
  mirrored = admin.post(address, data=form | {"groups": "ignore"}, headers=origin)
  assert mirrored.status_code == 400
  assert shown("'groups' of provider 'campus' is not changed to ignore while it mirrors groups here (1)") in text(mirrored)
  french = text(admin.get(address + "?locale=fr"))
  assert shown(translatorFor("fr").text("web.administration.provider.changeIntro")) in french
  assert admin.get("/administration/providers/nobody/settings").status_code == 404


def testAProviderIsRemovedAfterAPageThatSaysWhatGoes(location):
  operator = Workspace.open(location)
  provider = Provider.of("idp", "openIDConnect", openIDConnect | {"groups": "mirror", "newAccounts": "create"})
  operator.addProvider(provider)
  signInThrough(location, provider, "sub-1", "fieldhand", ["field"])
  signInThrough(location, provider, "sub-2", "analyst2", ["field"])
  operator.assignRole(RoleAssignment(roleCode="analyst", scope=placeScope, groupName="idp/field"))
  admin = signedIn(location, "admin")
  address = "/administration/providers/idp/remove"
  assert f'href="{address}"' in text(admin.get("/administration/providers/idp"))

  asked = admin.get(address)
  page = text(asked)
  assert asked.status_code == 200 and english.text("web.administration.confirm.provider.heading") in page
  for line in (english.text("web.administration.provider.goes.linkedIdentities", count="2"),
               english.text("web.administration.provider.goes.sessions", count="2"),
               english.text("web.administration.provider.goes.mirroredGroup", name="idp/field", count="2")):
    assert shown(line) in page
  assert english.text("web.administration.provider.goes.provisionedUsers", count="0") not in page
  assert english.text("web.administration.role.analyst") in page and "idp/field" in page
  assert english.text("web.administration.scope.named.place", name=standardPath) in page
  assert [provider.name for provider in operator.providers()] == ["idp"] and len(operator.groups()) == 1

  removed = admin.post(address, data={}, headers=origin)
  assert removed.status_code == 302 and removed.headers["Location"] == "/administration/providers?done=removed"
  assert english.text("web.administration.done.removed") in text(admin.get(removed.headers["Location"]))
  assert operator.providers() == [] and operator.groups() == []
  assert [given for given in held(operator) if given[3] is not None] == []
  assert {account.userName for account in operator.accounts()} >= {"fieldhand", "analyst2"}
  [(who, _, detail)] = audited(operator, "provider.remove")
  assert who == "admin" and (detail["linkedIdentities"], detail["sessions"]) == (2, 2)
  assert detail["mirroredGroups"] == [{"name": "idp/field", "members": 2, "roles": [{"roleCode": "analyst", "scope": placeScope}]}]
  assert admin.get(address).status_code == 404

  operator.addProvider(Provider.of("bare", "openIDConnect", openIDConnect))
  bare = text(admin.get("/administration/providers/bare/remove?locale=es"))
  assert shown(translatorFor("es").text("web.administration.provider.goes.nothing")) in bare


def testSomeoneWhoManagesAccessAtAPlaceOnlyGetsTheRolesGivenWithinIt(location):
  operator = Workspace.open(location)
  operator.addPlace("station", "second", "Second project")
  operator.createAccount("lead", "Lead", None, password)
  operator.createGroup("team")
  operator.assignRole(RoleAssignment(roleCode="administrator", scope="place:station/trials", userName="lead"))
  operator.assignRole(RoleAssignment(roleCode="analyst", scope="place:station/second", userName="viewer"))
  operator.assignRole(RoleAssignment(roleCode="dataCollector", scope=trialScope, groupName="team"))
  lead = signedIn(location, "lead")
  index = text(lead.get("/administration"))
  assert 'href="/administration/assignments"' in index and 'href="/administration/accounts"' not in index

  page = text(lead.get("/administration/assignments"))
  within = english.text("web.administration.scope.named.place", name="station/trials")
  assert shown(english.text("web.administration.assignments.within", scope=within)) in page
  assert shown(english.text("web.administration.assignments.withinIntro")) in page
  rows = page[page.index("<tbody>"):page.index("</tbody>")]
  assert rows.count("<tr>") == 2 and "dataCollector" in rows and "administrator" in rows and "analyst" not in rows
  scopes = page[page.index('<select id="giveScope"'):]
  scopes = scopes[:scopes.index("</select>")]
  assert [option.split('"')[1] for option in scopes.split("<option value=")[1:]] == [
    "", "place:station/trials", placeScope, trialScope]
  assert 'name="holderName"' in page and '<select id="giveHolder"' not in page
  people = page[page.index('id="accessHeading"'):page.index('id="giveRoleHeading"')]
  assert people.count("(given above this)") == 2 and ">admin<" in people and "second" not in people

  def post(**data):
    return lead.post("/administration/assignments", data=data, headers=origin)

  given = post(action="give", holderKind="user", holderName="viewer", roleCode="viewer", scope=trialScope)
  assert given.status_code == 302 and given.headers["Location"].startswith("/administration/assignments?within=place")
  assert english.text("web.administration.done.given") in text(lead.get(given.headers["Location"]))
  assert ("viewer", trialScope, "viewer", None, None) in held(operator)
  assert post(action="give", holderKind="group", holderName="team", roleCode="analyst", scope=placeScope).status_code == 302
  assert ("analyst", placeScope, None, "team", None) in held(operator)
  unknown = post(action="give", holderKind="user", holderName="nobody", roleCode="viewer", scope=trialScope)
  assert unknown.status_code == 400 and shown("no account 'nobody'") in text(unknown) and 'value="nobody"' in text(unknown)
  nameless = post(action="give", holderKind="user", holderName="", roleCode="viewer", scope=trialScope)
  assert nameless.status_code == 400 and english.text("web.administration.assignments.chooseHolder") in text(nameless)
  before = held(operator)
  for scope, status in (("server", 403), ("place:station/second", 400), ("place:station", 400)):
    refused = post(action="give", holderKind="user", holderName="viewer", roleCode="viewer", scope=scope)
    assert refused.status_code == status, scope
  assert held(operator) == before

  takenBack = post(action="takeBack", holder="group:team", roleCode="dataCollector", scope=trialScope)
  assert takenBack.status_code == 302 and ("dataCollector", trialScope, None, "team", None) not in held(operator)
  assert lead.get(f"/administration/assignments?within={trialScope}").status_code == 404
  assert lead.get("/administration/accounts").status_code == 403 and lead.get("/administration/groups").status_code == 403
  byLead = [(action, detail["roleCode"], detail["scope"]) for who, action, detail in reversed(audited(operator, "role.")) if who == "lead"]
  assert byLead == [("role.assign", "viewer", trialScope), ("role.assign", "analyst", placeScope),
                    ("role.unassign", "dataCollector", trialScope)]

  operator.assignRole(RoleAssignment(roleCode="administrator", scope="place:station/second", userName="lead"))
  both = text(lead.get("/administration/assignments?within=place:station/second&locale=ar"))
  assert '<select id="within" name="within">' in both and '<option value="place:station/second" selected>' in both
  assert both[both.index("<tbody>"):both.index("</tbody>")].count("<tr>") == 2
  admin = text(signedIn(location, "admin").get("/administration/assignments"))
  assert '<select id="giveHolder"' in admin and 'name="holderName"' not in admin
  one = text(signedIn(location, "admin").get("/administration/assignments?within=place:station/second"))
  assert shown(english.text("web.administration.access.heading")) in one and ">lead<" in one


def testThePagesRefuseToLoseTheLastAccountThatManagesAccess(location):
  operator = Workspace.open(location)
  admin = signedIn(location, "admin")
  refusal = shown("it would leave the server without an active account that holds manageAccess there")
  for address, data, what in (
    ("/administration/accounts/admin", {"action": "deactivate", "confirm": "yes"}, "deactivating 'admin'"),
    ("/administration/accounts/admin", {"action": "takeBack", "roleCode": "administrator", "scope": "server"},
     "taking role 'administrator' back at server"),
    ("/administration/assignments", {"action": "takeBack", "holder": "user:admin", "roleCode": "administrator", "scope": "server"},
     "taking role 'administrator' back at server"),
  ):
    refused = admin.post(address, data=data, headers=origin)
    assert refused.status_code == 400 and shown(f"{what} is refused: ") + refusal in text(refused), address
  assert accountNamed(operator, "admin").active and ("administrator", "server", "admin", None, None) in held(operator)
  assert admin.get("/administration/accounts").status_code == 200

  operator.assignRole(RoleAssignment(roleCode="administrator", scope="server", userName="viewer"))
  assert admin.post("/administration/accounts/admin", data={"action": "takeBack", "roleCode": "administrator", "scope": "server"},
                    headers=origin).status_code == 302
  assert admin.get("/administration/accounts").status_code == 403
