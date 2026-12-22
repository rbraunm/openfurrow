# SPDX-License-Identifier: Apache-2.0
"""The last account that may manage access."""

import json

import pytest

from openfurrow import Workspace
from openfurrow.identity import Actor, IdentityError, Permission, RoleAssignment, RoleDefinition
from openfurrow.identity.providers import ProvidedIdentity, Provider
from openfurrow.service import createApp
from openfurrow.store.database import createDatabase
from openfurrow.store.providers import completeSignIn
from sqlalchemy.orm import Session

from storeHelpers import standardStudy

password = "correct horse battery"
administrator = RoleAssignment(roleCode="administrator", scope="server", userName="ana")
wouldLeaveNone = "it would leave the server without an active account that holds manageAccess there"


@pytest.fixture
def location(newStore):
  return newStore("last")


@pytest.fixture
def store(location):
  operator = Workspace.create(location)
  standardStudy(operator)
  for userName in ("ana", "ben", "chen"):
    operator.createAccount(userName, userName.title(), None, password)
  operator.assignRole(administrator)
  operator.setSetting("server", "identity.signInMode", "accounts")
  return operator


def acting(store, userName):
  _, token = store.signIn(userName, password, "web")
  return store.actingAs(store.actorForSession(token, "web"))


def everythingOf(store):
  return (store.accounts(), store.groups(), store.roles(), store.assignments(), len(store.auditEvents(limit=10000)))


def refused(store, attempt, what):
  before = everythingOf(store)
  with pytest.raises(IdentityError) as refusal:
    attempt()
  assert str(refusal.value).startswith(f"{what} is refused: {wouldLeaveNone}"), str(refusal.value)
  assert everythingOf(store) == before


def testTheOnlyAccountThatManagesAccessCannotGiveItUpOrBeSwitchedOff(store):
  ana = acting(store, "ana")
  refused(store, lambda: ana.unassignRole(administrator), "taking role 'administrator' back at server")
  refused(store, lambda: ana.setAccountActive("ana", False), "deactivating 'ana'")
  assert ana.permissionsAt("server") == frozenset(Permission)

  ana.assignRole(RoleAssignment(roleCode="administrator", scope="place:station", userName="ben"))
  refused(store, lambda: ana.unassignRole(administrator), "taking role 'administrator' back at server")

  ana.assignRole(RoleAssignment(roleCode="administrator", scope="server", userName="ben"))
  ana.unassignRole(administrator)
  assert store.assignments() == [RoleAssignment(roleCode="administrator", scope="place:station", userName="ben"),
                                 RoleAssignment(roleCode="administrator", scope="server", userName="ben")]
  with pytest.raises(Exception, match="ana may not manageAccess at server"):
    ana.assignRole(administrator)


def testAnInactiveAccountDoesNotCountAsOneThatManagesAccess(store):
  ana = acting(store, "ana")
  ana.assignRole(RoleAssignment(roleCode="administrator", scope="server", userName="ben"))
  ana.setAccountActive("ben", False)
  refused(store, lambda: ana.unassignRole(administrator), "taking role 'administrator' back at server")
  ana.setAccountActive("ben", True)
  ana.setAccountActive("ana", False)
  assert [(account.userName, account.active) for account in store.accounts()] == [
    ("ana", False), ("ben", True), ("chen", True)]


def testAccessHeldThroughAGroupCountsAndIsNotLostThroughTheGroup(store):
  ana = acting(store, "ana")
  ana.createGroup("admins")
  ana.setMembership("admins", "ben", True)
  group = RoleAssignment(roleCode="administrator", scope="server", groupName="admins")
  ana.assignRole(group)
  ana.unassignRole(administrator)

  ben = acting(store, "ben")
  refused(store, lambda: ben.setMembership("admins", "ben", False), "taking 'ben' out of group 'admins'")
  refused(store, lambda: ben.deleteGroup("admins"), "deleting group 'admins'")
  refused(store, lambda: ben.unassignRole(group), "taking role 'administrator' back at server")
  refused(store, lambda: ben.setAccountActive("ben", False), "deactivating 'ben'")

  ben.setMembership("admins", "chen", True)
  ben.setMembership("admins", "ben", False)
  chen = acting(store, "chen")
  refused(store, lambda: chen.deleteGroup("admins"), "deleting group 'admins'")
  chen.assignRole(administrator)
  chen.deleteGroup("admins")
  assert store.groups() == [] and store.assignments() == [administrator]


def testARoleThatCarriesTheAccessIsNotChangedToLoseIt(store):
  ana = acting(store, "ana")
  ana.defineRole(RoleDefinition(roleCode="keeper", name="Keeper", permissions=[Permission.view, Permission.manageAccess]))
  ana.assignRole(RoleAssignment(roleCode="keeper", scope="server", userName="ben"))
  ana.unassignRole(administrator)
  ben = acting(store, "ben")
  refused(store, lambda: ben.defineRole(RoleDefinition(roleCode="keeper", name="Keeper", permissions=[Permission.view])),
          "changing role 'keeper'")
  refused(store, lambda: ben.unassignRole(RoleAssignment(roleCode="keeper", scope="server", userName="ben")),
          "taking role 'keeper' back at server")
  with pytest.raises(IdentityError, match="role 'keeper' is still given to someone"):
    ben.deleteRole("keeper")
  ben.defineRole(RoleDefinition(roleCode="keeper", name="Keeper of access", permissions=[Permission.manageAccess]))
  assert store.roles()["keeper"].name == "Keeper of access"
  ben.assignRole(administrator)
  ben.defineRole(RoleDefinition(roleCode="keeper", name="Keeper", permissions=[Permission.view]))
  assert acting(store, "ana").permissionsAt("server") == frozenset(Permission)
  assert ben.permissionsAt("server") == frozenset({Permission.view})


def testAWorkloadIsHeldToItAndTheOperatorAndTheOpenModeAreNot(store):
  store.setSetting("server", "identity.workloadAudience", "https://openfurrow.example.org")
  store.addWorkloadRule("nightly", "githubActions", {"repository_id": "1"})
  store.assignRole(RoleAssignment(roleCode="administrator", scope="server", ruleName="nightly"))
  workload = store.actingAs(Actor.workload("nightly", {"sub": "job"}, "api"))
  refused(store, lambda: workload.unassignRole(administrator), "taking role 'administrator' back at server")
  refused(store, lambda: workload.setAccountActive("ana", False), "deactivating 'ana'")

  store.unassignRole(administrator)
  assert [given.ruleName for given in store.assignments()] == ["nightly"]
  store.setAccountActive("ana", False)
  workload.setAccountActive("ana", True)
  workload.assignRole(administrator)
  store.setSetting("server", "identity.signInMode", "open")
  workload.unassignRole(administrator)
  with pytest.raises(IdentityError, match="needs an active account that holds manageAccess at the server first"):
    store.setSetting("server", "identity.signInMode", "accounts")


def testADirectoryThatProvisionsIsNotHeldToIt(store, location):
  store.addProvider(Provider.of("entra", "scim", {"baseURL": "https://openfurrow.example.org/scim/entra/v2"}))
  token = store.issueProvisioningToken("entra")
  client = createApp(location).test_client()

  def call(method, path, body=None):
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/scim+json"}
    response = client.open(f"/scim/entra/v2{path}", method=method, headers=headers,
                           data=None if body is None else json.dumps(body))
    return response.status_code, (json.loads(response.data) if response.data else None)

  status, dana = call("POST", "/Users", {"schemas": ["urn:ietf:params:scim:schemas:core:2.0:User"], "userName": "dana"})
  assert status == 201
  store.assignRole(RoleAssignment(roleCode="administrator", scope="server", userName="dana"))
  store.unassignRole(administrator)
  assert call("DELETE", f"/Users/{dana['id']}")[0] == 204
  assert {account.userName: account.active for account in store.accounts()}["dana"] is False
  assert store.auditEvents()[0].action == "provision"


def testAProvidersWordOnItsGroupsAtSignInIsNotHeldToIt(store, location):
  provider = Provider.of("idp", "openIDConnect", {
    "issuer": "https://idp.example.org", "clientID": "openfurrow", "clientSecretVariable": "OPENFURROW_TEST_SECRET",
    "returnURL": "https://openfurrow.example.org/signin/with/idp/return", "newAccounts": "linkByUserName",
    "groups": "mirror"})
  store.addProvider(provider)

  def signIn(groups):
    with Session(createDatabase(location, create=False)) as session:
      completeSignIn(session, provider, ProvidedIdentity(subject="sub-ben", userName="ben", displayName="Ben",
                                                         email=None, groups=tuple(groups)))
      session.commit()

  signIn(["admins"])
  store.assignRole(RoleAssignment(roleCode="administrator", scope="server", groupName="idp/admins"))
  store.unassignRole(administrator)
  ben = acting(store, "ben")
  assert ben.permissionsAt("server") == frozenset(Permission)
  refused(store, lambda: ben.removeProvider("idp"), "removing provider 'idp'")
  signIn([])
  assert ben.permissionsAt("server") == frozenset()
  assert [group.members for group in store.groups()] == [[]]
