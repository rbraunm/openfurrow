# SPDX-License-Identifier: Apache-2.0
"""What the facade gained to close the access follow-ups."""

import datetime
import json

import pytest
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from openIDConnectStandIn import loopbackCertificates
from openfurrow import Workspace
from openfurrow.identity import IdentityError, Permission, RoleAssignment
from openfurrow.identity.providers import ProvidedIdentity, Provider
from openfurrow.service import createApp
from openfurrow.store.database import AuthTokenRow, createDatabase
from openfurrow.store.identity import issueToken
from openfurrow.store.providers import completeSignIn, recordProviderSession
from openfurrow.tasks.model import RunState
from openfurrow.workspace import NotFoundError, NotPermitted

from administrationHelpers import audited, held, password, seededStore, trialCode
from storeHelpers import standardPath

placeScope = f"place:{standardPath}"
trialScope = f"trial:{trialCode}"
openIDConnect = {
  "issuer": "https://idp.example.org", "clientID": "openfurrow", "clientSecretVariable": "OPENFURROW_TEST_SECRET",
  "returnURL": "https://openfurrow.example.org/signin/with/idp/return",
}
scimBase = "https://openfurrow.example.org/scim/campus/v2"


@pytest.fixture
def location(newStore, validPackageDict):
  return seededStore(newStore, validPackageDict)


def acting(operator: Workspace, userName: str) -> Workspace:
  _, token = operator.signIn(userName, password, "web")
  return operator.actingAs(operator.actorForSession(token, "web"))


def signInThrough(location, provider, subject, userName, groups=()):
  identity = ProvidedIdentity(subject=subject, userName=userName, displayName=userName.title(), email=None,
                              groups=tuple(groups), sessionID=f"sid-{subject}")
  with Session(createDatabase(location, create=False)) as session:
    account = completeSignIn(session, provider, identity)
    token = issueToken(session, account.userName, "session", datetime.timedelta(hours=1), None)
    recordProviderSession(session, token, provider.name, identity)
    session.commit()
  return token


def sessionsIn(location) -> int:
  with Session(createDatabase(location, create=False)) as session:
    return session.execute(select(func.count()).select_from(AuthTokenRow).where(AuthTokenRow.kind == "session")).scalar_one()


def providerNamed(operator, name):
  [found] = [provider for provider in operator.providers() if provider.name == name]
  return found


def testAProvidersSettingsAreChangedCheckedAsWhenItWasAddedAndTheChangeIsAudited(location):
  operator = Workspace.open(location)
  operator.addProvider(Provider.of("idp", "openIDConnect", openIDConnect))
  admin = acting(operator, "admin")
  changed = admin.setProviderSettings("idp", openIDConnect | {"clientID": "openfurrow-2", "newAccounts": "create"})
  assert (changed.settings.clientID, changed.settings.newAccounts.value) == ("openfurrow-2", "create")
  assert providerNamed(operator, "idp") == changed and changed.enabled
  assert audited(operator, "provider.settings") == [("admin", "provider.settings", {"provider": "idp", "changed": {
    "clientID": {"before": "openfurrow", "after": "openfurrow-2"},
    "newAccounts": {"before": "refuse", "after": "create"}}})]

  operator.setProviderEnabled("idp", False)
  admin.setProviderSettings("idp", openIDConnect | {"issuer": "https://other.example.org"})
  assert providerNamed(operator, "idp").settings.issuer == "https://other.example.org"
  assert providerNamed(operator, "idp").enabled is False and providerNamed(operator, "idp").settings.clientID == "openfurrow"

  viewer = acting(operator, "viewer")
  before = (operator.providers(), len(operator.auditEvents(limit=1000)))
  with pytest.raises(ValidationError, match="must be an https address"):
    admin.setProviderSettings("idp", openIDConnect | {"issuer": "http://idp.example.org"})
  with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
    admin.setProviderSettings("idp", openIDConnect | {"baseURL": scimBase})
  with pytest.raises(ValidationError, match="Field required"):
    admin.setProviderSettings("idp", {"baseURL": scimBase})
  with pytest.raises(IdentityError, match="^provider 'idp' has these settings already; nothing is changed$"):
    admin.setProviderSettings("idp", openIDConnect | {"issuer": "https://other.example.org"})
  with pytest.raises(IdentityError, match="^no identity provider 'nobody'$"):
    admin.setProviderSettings("nobody", openIDConnect)
  with pytest.raises(NotPermitted, match="^viewer may not manageAccess at server$"):
    viewer.setProviderSettings("idp", openIDConnect)
  assert (operator.providers(), len(operator.auditEvents(limit=1000))) == before


def testWhoseIdentitiesTheLinksHoldIsNotChangedWhileAnyIsLinked(location):
  operator = Workspace.open(location)
  operator.addProvider(Provider.of("idp", "openIDConnect", openIDConnect))
  operator.addProvider(Provider.of("campus-directory", "ldap", {
    "host": "ldap.example.org", "baseDN": "dc=example,dc=org", "serviceName": "cn=openfurrow",
    "servicePasswordVariable": "OPENFURROW_TEST_SECRET"}))
  operator.linkIdentity("idp", "sub-1", "viewer")
  operator.linkIdentity("campus-directory", "viewer", "viewer")
  moved = openIDConnect | {"issuer": "https://other.example.org"}
  with pytest.raises(IdentityError, match="^'issuer' of provider 'idp' is not changed while identities are linked to it \\(1\\)"):
    operator.setProviderSettings("idp", moved)
  directory = providerNamed(operator, "campus-directory").settings.model_dump(mode="json")
  with pytest.raises(IdentityError, match="^'userAttribute' of provider 'campus-directory' is not changed while identities are linked"):
    operator.setProviderSettings("campus-directory", directory | {"userAttribute": "uid"})
  operator.setProviderSettings("idp", openIDConnect | {"returnURL": "https://furrow.example.org/signin/with/idp/return"})
  operator.setProviderSettings("campus-directory", directory | {"host": "ldap2.example.org"})

  operator.unlinkIdentity("idp", "sub-1")
  operator.setProviderSettings("idp", moved)
  assert providerNamed(operator, "idp").settings.issuer == "https://other.example.org"


def testTheGroupPolicyIsNotChangedUnderGroupsThatStandOnIt(location):
  operator = Workspace.open(location)
  mirroring = Provider.of("idp", "openIDConnect", openIDConnect | {"groups": "mirror", "newAccounts": "linkByUserName"})
  operator.addProvider(mirroring)
  operator.setProviderSettings("idp", openIDConnect | {"newAccounts": "linkByUserName"})
  operator.setProviderSettings("idp", openIDConnect | {"groups": "mirror", "newAccounts": "linkByUserName"})
  signInThrough(location, mirroring, "sub-1", "viewer", ["field", "analysts"])
  with pytest.raises(IdentityError, match="^'groups' of provider 'idp' is not changed to ignore while it mirrors groups here \\(2\\)"):
    operator.setProviderSettings("idp", openIDConnect | {"newAccounts": "linkByUserName"})

  operator.addProvider(Provider.of("campus", "scim", {"baseURL": scimBase}))
  token = operator.issueProvisioningToken("campus")
  answer = createApp(location).test_client().post(
    "/scim/campus/v2/Groups", headers={"Authorization": f"Bearer {token}", "Content-Type": "application/scim+json"},
    data=json.dumps({"schemas": ["urn:ietf:params:scim:schemas:core:2.0:Group"], "displayName": "Field"}))
  assert answer.status_code == 201 and [group.name for group in operator.groups()] == ["idp/analysts", "idp/field"]
  with pytest.raises(IdentityError, match="^'groups' of provider 'campus' is not changed to mirror while it has provisioned groups"):
    operator.setProviderSettings("campus", {"baseURL": scimBase, "groups": "mirror"})
  operator.setProviderSettings("campus", {"baseURL": "https://furrow.example.org/scim/campus/v2"})


def testAFederationsDiscoveryAggregateTakesItsListAndItsTaskWithIt(location, tmp_path):
  operator = Workspace.open(location)
  certificate = loopbackCertificates(tmp_path)[0].read_text(encoding="ascii")
  named = {
    "mdqURL": "https://mdq.federation.example.org", "signingCertificate": certificate,
    "institutions": ["https://idp.one.example.org"], "entityID": "https://openfurrow.example.org/saml",
    "returnURL": "https://openfurrow.example.org/signin/with/fed/return", "subjectAttribute": "pairwiseID",
    "organizationName": "Research Station", "informationURL": "https://openfurrow.example.org/about",
    "privacyStatementURL": "https://openfurrow.example.org/privacy", "technicalContact": "it@example.org",
  }

  def fromAggregate(address):
    return named | {"institutions": [], "discoveryAggregate": {"url": address, "signingCertificate": certificate}}

  def taskNames():
    return [task.name for task in operator.tasks() if task.ownerProvider == "fed"]

  operator.addProvider(Provider.of("fed", "samlFederation", named))
  assert taskNames() == []
  admin = acting(operator, "admin")
  admin.setProviderSettings("fed", fromAggregate("https://federation.example.org/aggregate.xml"))
  assert taskNames() == ["federationRefresh-fed"]
  [first] = operator.taskRuns("federationRefresh-fed")
  assert (first.state, first.requestedBy) == (RunState.requested, "admin")

  admin.setProviderSettings("fed", fromAggregate("https://federation.example.org/other.xml"))
  assert operator.taskRuns("federationRefresh-fed") == [first]
  admin.setProviderSettings("fed", fromAggregate("https://federation.example.org/other.xml") | {"organizationName": "Station"})
  admin.setProviderSettings("fed", named)
  assert taskNames() == [] and providerNamed(operator, "fed").settings.discoveryAggregate is None
  assert [(who, action, detail.get("task")) for who, action, detail in audited(operator, "task.")
          if detail.get("ownerProvider") == "fed" or action == "task.run"] == [
    ("admin", "task.delete", "federationRefresh-fed"), ("admin", "task.run", "federationRefresh-fed"),
    ("admin", "task.create", "federationRefresh-fed")]


def testRemovingAProviderTakesWhatItKeepsWithItAndSaysWhatWent(location, tmp_path):
  operator = Workspace.open(location)
  provider = Provider.of("idp", "openIDConnect", openIDConnect | {"groups": "mirror", "newAccounts": "create"})
  operator.addProvider(provider)
  operator.addProvider(Provider.of("other", "openIDConnect", openIDConnect))
  operator.linkIdentity("other", "sub-9", "viewer")
  tokens = [signInThrough(location, provider, "sub-1", "viewer2", ["field"]),
            signInThrough(location, provider, "sub-2", "analyst2", ["field", "analysts"])]
  operator.signIn("viewer", password, "web")
  operator.assignRole(RoleAssignment(roleCode="analyst", scope=placeScope, groupName="idp/field"))
  operator.assignRole(RoleAssignment(roleCode="viewer", scope="server", groupName="idp/field"))
  provisioning = Provider.of("campus", "scim", {"baseURL": scimBase, "groups": "mirror"})
  operator.addProvider(provisioning)
  bearer = {"Authorization": f"Bearer {operator.issueProvisioningToken('campus')}", "Content-Type": "application/scim+json"}
  client = createApp(location).test_client()
  for path, body in (("Users", {"schemas": ["urn:ietf:params:scim:schemas:core:2.0:User"], "userName": "dana"}),
                     ("Groups", {"schemas": ["urn:ietf:params:scim:schemas:core:2.0:Group"], "displayName": "Staff"})):
    assert client.post(f"/scim/campus/v2/{path}", headers=bearer, data=json.dumps(body)).status_code == 201

  admin = acting(operator, "admin")
  holdings = admin.providerHoldings("idp")
  assert (holdings.linkedIdentities, holdings.sessions, holdings.pendingSignIns, holdings.provisionedUsers,
          holdings.provisionedGroups, holdings.discoveredInstitutions, holdings.tasks) == (2, 2, 0, 0, 0, 0, [])
  assert [(group.name, group.members, group.roles) for group in holdings.mirroredGroups] == [
    ("idp/analysts", 1, []),
    ("idp/field", 2, [{"roleCode": "analyst", "scope": placeScope}, {"roleCode": "viewer", "scope": "server"}])]
  campus = admin.providerHoldings("campus")
  assert (campus.provisionedUsers, campus.provisionedGroups, [group.name for group in campus.mirroredGroups]) == (
    1, 1, ["campus/Staff"])
  for attempt in (lambda: acting(operator, "viewer").providerHoldings("idp"), lambda: acting(operator, "viewer").removeProvider("idp")):
    with pytest.raises(NotPermitted, match="^viewer may not manageAccess at server$"):
      attempt()

  sessionsBefore = sessionsIn(location)
  assert admin.removeProvider("idp") == holdings
  assert [provider.name for provider in operator.providers()] == ["campus", "other"]
  assert [group.name for group in operator.groups()] == ["campus/Staff"]
  assert [given for given in held(operator) if given[3] is not None] == []
  assert sessionsIn(location) == sessionsBefore - 2
  for token in tokens:
    with pytest.raises(IdentityError, match="the token is not valid"):
      operator.actorForSession(token, "web")
  accounts = {account.userName: account.active for account in operator.accounts()}
  assert accounts["viewer2"] is True and accounts["analyst2"] is True
  assert operator.linkedIdentities("viewer2") == []
  assert [(linked.providerName, linked.subject) for linked in operator.linkedIdentities("viewer")] == [("other", "sub-9")]
  [(who, _, detail)] = audited(operator, "provider.remove")
  assert who == "admin" and detail == {
    "provider": "idp", "kind": "openIDConnect", "linkedIdentities": 2, "sessions": 2, "pendingSignIns": 0,
    "provisionedUsers": 0, "provisionedGroups": 0, "discoveredInstitutions": 0, "tasks": [], "mirroredGroups": [
      {"name": "idp/analysts", "members": 1, "roles": []},
      {"name": "idp/field", "members": 2, "roles": [{"roleCode": "analyst", "scope": placeScope},
                                                   {"roleCode": "viewer", "scope": "server"}]}]}

  admin.removeProvider("campus")
  assert operator.groups() == [] and {account.userName for account in operator.accounts()} >= {"dana"}
  with pytest.raises(IdentityError, match="^no identity provider 'idp'$"):
    admin.removeProvider("idp")

  certificate = loopbackCertificates(tmp_path)[0].read_text(encoding="ascii")
  operator.addProvider(Provider.of("fed", "samlFederation", {
    "mdqURL": "https://mdq.federation.example.org", "signingCertificate": certificate,
    "discoveryAggregate": {"url": "https://federation.example.org/aggregate.xml", "signingCertificate": certificate},
    "entityID": "https://openfurrow.example.org/saml", "returnURL": "https://openfurrow.example.org/signin/with/fed/return",
    "subjectAttribute": "pairwiseID", "organizationName": "Research Station",
    "informationURL": "https://openfurrow.example.org/about", "privacyStatementURL": "https://openfurrow.example.org/privacy",
    "technicalContact": "it@example.org"}))
  assert admin.providerHoldings("fed").tasks == ["federationRefresh-fed"]
  assert admin.removeProvider("fed").tasks == ["federationRefresh-fed"]
  assert "federationRefresh-fed" not in [task.name for task in operator.tasks()]


def testAnIdentityIsUnlinkedAndTheSessionsItStartedEnd(location):
  operator = Workspace.open(location)
  provider = Provider.of("idp", "openIDConnect", openIDConnect | {"newAccounts": "linkByUserName"})
  operator.addProvider(provider)
  mine = signInThrough(location, provider, "sub-1", "viewer")
  _, byPassword = operator.signIn("viewer", password, "web")
  admin = acting(operator, "admin")
  with pytest.raises(IdentityError, match="^no idp identity 'sub-2' is linked to an account here$"):
    admin.unlinkIdentity("idp", "sub-2")
  with pytest.raises(IdentityError, match="^no identity provider 'nobody'$"):
    admin.unlinkIdentity("nobody", "sub-1")
  with pytest.raises(NotPermitted, match="^viewer may not manageAccess at server$"):
    acting(operator, "viewer").unlinkIdentity("idp", "sub-1")
  assert [linked.subject for linked in operator.linkedIdentities("viewer")] == ["sub-1"]

  admin.unlinkIdentity("idp", "sub-1")
  assert operator.linkedIdentities("viewer") == []
  with pytest.raises(IdentityError, match="the token is not valid"):
    operator.actorForSession(mine, "web")
  assert operator.actorForSession(byPassword, "web").userName == "viewer"
  assert audited(operator, "provider.unlink") == [("admin", "provider.unlink", {
    "provider": "idp", "subject": "sub-1", "userName": "viewer", "sessionsEnded": 1})]
  operator.linkIdentity("idp", "sub-1", "admin")
  assert [linked.subject for linked in operator.linkedIdentities("admin")] == ["sub-1"]


def testAnAccountsDisplayNameAndEmailAreChangedByAnAccessManager(location):
  operator = Workspace.open(location)
  admin, viewer = acting(operator, "admin"), acting(operator, "viewer")
  changed = admin.setAccountDetails("Viewer", "  Vera Viewer ", " vera@example.org ")
  assert (changed.userName, changed.displayName, changed.email) == ("viewer", "Vera Viewer", "vera@example.org")
  assert admin.setAccountDetails("viewer", "Vera Viewer", "").email is None
  assert [(account.displayName, account.email) for account in operator.accounts() if account.userName == "viewer"] == [
    ("Vera Viewer", None)]
  assert audited(operator, "account.details") == [
    ("admin", "account.details", {"userName": "viewer", "before": {"displayName": "Vera Viewer", "email": "vera@example.org"},
                                  "after": {"displayName": "Vera Viewer", "email": None}}),
    ("admin", "account.details", {"userName": "viewer", "before": {"displayName": "Viewer", "email": None},
                                  "after": {"displayName": "Vera Viewer", "email": "vera@example.org"}})]
  with pytest.raises(IdentityError, match="^an account needs a display name$"):
    admin.setAccountDetails("viewer", "  ", None)
  with pytest.raises(IdentityError, match="^no account 'nobody'$"):
    admin.setAccountDetails("nobody", "Nobody", None)
  with pytest.raises(NotPermitted, match="^viewer may not manageAccess at server$"):
    viewer.setAccountDetails("viewer", "Myself", None)
  assert len(audited(operator, "account.details")) == 2


def testAnAccountsAPITokensAreListedByNameAndRevokedByItselfOrAnAccessManager(location):
  operator = Workspace.open(location)
  admin, viewer = acting(operator, "admin"), acting(operator, "viewer")
  assert viewer.apiTokens("viewer") == []
  first = viewer.issueAPIToken("pipeline", 30)
  second = viewer.issueAPIToken(" notebook ", None)
  adminsOwn = admin.issueAPIToken("pipeline", None)
  with pytest.raises(IdentityError, match="^account 'viewer' has an API token named 'pipeline' already"):
    viewer.issueAPIToken("pipeline", None)
  with pytest.raises(IdentityError, match="^an API token needs a name"):
    viewer.issueAPIToken("  ", None)

  listed = viewer.apiTokens("viewer")
  assert [token.name for token in listed] == ["notebook", "pipeline"] and admin.apiTokens("Viewer") == listed
  assert listed[0].expiresAt - listed[0].createdAt == datetime.timedelta(days=365) and listed[1].expiresAt - listed[1].createdAt == datetime.timedelta(days=30)
  assert abs((datetime.datetime.now(datetime.UTC) - listed[1].createdAt).total_seconds()) < 60
  assert set(type(listed[0]).model_fields) == {"name", "createdAt", "expiresAt"}
  for token in (first, second, adminsOwn):
    assert token not in listed[0].model_dump_json() + listed[1].model_dump_json()
  with pytest.raises(NotPermitted, match="^viewer may not manageAccess at server$"):
    viewer.apiTokens("admin")
  with pytest.raises(NotPermitted, match="^viewer may not manageAccess at server$"):
    viewer.revokeAPIToken("admin", "pipeline")

  viewer.revokeAPIToken("viewer", "pipeline")
  with pytest.raises(IdentityError, match="the token is not valid"):
    operator.actorForAPIToken(first, "api")
  assert operator.actorForAPIToken(second, "api").userName == "viewer"
  assert operator.actorForAPIToken(adminsOwn, "api").userName == "admin"
  with pytest.raises(IdentityError, match="^account 'viewer' has no API token named 'pipeline'$"):
    viewer.revokeAPIToken("viewer", "pipeline")
  admin.revokeAPIToken("viewer", "notebook")
  with pytest.raises(IdentityError, match="the token is not valid"):
    operator.actorForAPIToken(second, "api")
  assert viewer.apiTokens("viewer") == [] and [token.name for token in admin.apiTokens("admin")] == ["pipeline"]
  assert viewer.permissionsAt("server") == frozenset({Permission.view, Permission.seeAllocation})
  assert audited(operator, "token.revoke") == [
    ("admin", "token.revoke", {"userName": "viewer", "name": "notebook"}),
    ("viewer", "token.revoke", {"userName": "viewer", "name": "pipeline"})]
  viewer.issueAPIToken("pipeline", None)
  assert [token.name for token in viewer.apiTokens("viewer")] == ["pipeline"]


def testTheRolesGivenWithinAPlaceAreReadByWhoeverManagesAccessThere(location):
  operator = Workspace.open(location)
  operator.addPlace("station", "second", "Second project")
  operator.createAccount("lead", "Lead", None, password)
  operator.createGroup("team")
  given = [RoleAssignment(roleCode="administrator", scope="place:station/trials", userName="lead"),
           RoleAssignment(roleCode="analyst", scope=placeScope, groupName="team"),
           RoleAssignment(roleCode="dataCollector", scope=trialScope, userName="viewer"),
           RoleAssignment(roleCode="analyst", scope="place:station/second", userName="viewer"),
           RoleAssignment(roleCode="viewer", scope="place:station", groupName="team")]
  for one in given:
    operator.assignRole(one)
  lead = acting(operator, "lead")
  assert lead.assignmentsWithin("place:station/trials") == given[:3]
  assert lead.assignmentsWithin(placeScope) == given[1:3] and lead.assignmentsWithin(trialScope) == [given[2]]
  for attempt in (lead.assignments, lambda: lead.assignmentsWithin("server")):
    with pytest.raises(NotPermitted, match="^lead may not manageAccess at server$"):
      attempt()
  for unseen in ("station", "station/second"):
    with pytest.raises(NotFoundError, match=f"^place '{unseen}' not found$"):
      lead.assignmentsWithin(f"place:{unseen}")
  with pytest.raises(NotFoundError, match="no place 'nowhere'"):
    operator.assignmentsWithin("place:nowhere")
  assert operator.assignmentsWithin("server") == operator.assignments()
  assert operator.assignmentsWithin("place:station") == given
  assert len(operator.assignments()) == len(given) + 2

  operator.setMembership("team", "viewer", True)
  told = [(one.userName, one.roleCode, one.scope, one.groupName, one.above) for one in lead.accessWithin(trialScope)]
  assert told == [("admin", "administrator", "server", None, True), ("lead", "administrator", "place:station/trials", None, True), ("viewer", "dataCollector", trialScope, None, False),
                  ("viewer", "viewer", "place:station", "team", True), ("viewer", "analyst", placeScope, "team", True), ("viewer", "viewer", "server", None, True)]
  assert not any("second" in one.scope for one in lead.accessWithin("place:station/trials")), "what is given beside the place is not told"
  assert [one.scope for one in operator.accessWithin("place:station/second")] == ["server", "place:station/second", "place:station", "server"]
  with pytest.raises(NotFoundError):
    lead.accessWithin("place:station/second")

  extra = RoleAssignment(roleCode="viewer", scope=trialScope, userName="admin")
  lead.assignRole(extra)
  assert lead.assignmentsWithin(trialScope) == [given[2], extra]
  lead.unassignRole(extra)
  with pytest.raises(NotFoundError, match="^place 'station/second' not found$"):
    lead.assignRole(RoleAssignment(roleCode="viewer", scope="place:station/second", userName="admin"))
