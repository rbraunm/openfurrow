# SPDX-License-Identifier: Apache-2.0
"""An institution's sign-in policy: several factors where they are required, and passwords of this server's own for emergencies alone."""

import urllib.parse

import pytest
from carnelian.cas import CASIdentity
from carnelian.fetching import secureContext
from carnelian.saml import SAMLIdentity
from pydantic import ValidationError

import testProviders
from openfurrow import Workspace
from openfurrow.identity import RoleAssignment
from openfurrow.identity.model import IdentityError
from openfurrow.identity.providers import Provider, ProviderFailure, fromCAS, multiFactorContexts, settingsModels
from openfurrow.service import createApp
from testProviders import Browser, addStandIn, auditOf, origin, password, signedIn

location = testProviders.location
refeds = "https://refeds.org/profile/mfa"


def through(location, standIn, **told):
  """A sign-in at the stand-in, which says `told` of it: the browser, the answer, and what was asked for."""
  client = createApp(location).test_client()
  standIn.nextPerson = {"sub": "ada", "preferred_username": "ada", **told}
  address = client.get("/signin/with/standin").headers["Location"]
  back, _ = Browser(secureContext(str(standIn.certificateAuthority))).open(address)
  answer = client.get("/signin/with/standin/return", query_string=urllib.parse.urlsplit(back).query)
  return client, answer, urllib.parse.parse_qs(urllib.parse.urlsplit(address).query)


@pytest.mark.parametrize(("told", "evidence"), [({"amr": ["pwd", "mfa"]}, "mfa"), ({"acr": refeds}, refeds), ({"acr": "phrh", "amr": "mfa"}, "phrh")])
def testSeveralFactorsAreAskedForCheckedAndRecorded(location, standIn, monkeypatch, told, evidence):
  addStandIn(location, standIn, monkeypatch, requireMultiFactor=True)
  client, _, asked = through(location, standIn, **told)
  assert asked["acr_values"] == [" ".join(multiFactorContexts)] and signedIn(client)
  assert auditOf(location, "signIn")[0] == {"provider": "standin", "multiFactor": evidence}


@pytest.mark.parametrize("told", [{}, {"amr": ["pwd"]}, {"acr": "urn:mace:incommon:iap:silver"}, {"amr": "mfa"}, {"acr": ["mfa"]}])
def testOnePasswordIsNotEnoughWhereSeveralFactorsAreRequired(location, standIn, monkeypatch, told):
  addStandIn(location, standIn, monkeypatch, requireMultiFactor=True)
  client, answer, _ = through(location, standIn, **told)
  assert answer.status_code == 401 and "several factors" in answer.get_data(as_text=True) and not signedIn(client)
  assert "several factors" in auditOf(location, "signIn.refused")[0]["why"]


def testWhereTheyAreNotRequiredWhatTheProviderSaysIsRecordedOnly(location, standIn, monkeypatch):
  addStandIn(location, standIn, monkeypatch, multiFactorContexts=["duo"])
  client, _, asked = through(location, standIn, acr="duo")
  assert "acr_values" not in asked and signedIn(client) and auditOf(location, "signIn")[0]["multiFactor"] == "duo"
  through(location, standIn, acr=refeds)
  assert auditOf(location, "signIn")[0]["multiFactor"] is None


def testACASServerSaysItInAnAttribute():
  settings = {"serverURL": "https://cas.example.org/cas", "returnURL": "https://openfurrow.example.org/back", "requireMultiFactor": True, "multiFactorContexts": ["mfa-duo"]}
  cas = Provider.of("netid", "cas", settings).settings
  assert fromCAS(cas, CASIdentity("ada", {"authnContextClass": ("mfa-duo",)}, "ST-1")).multiFactor == "mfa-duo"
  with pytest.raises(ProviderFailure, match="several factors"):
    fromCAS(cas, CASIdentity("ada", {}, "ST-1"))


def testADirectoryCannotSayItAndIsNotAskedTo():
  assert "requireMultiFactor" not in settingsModels[Provider.of("dir", "ldap", {
    "host": "dc", "baseDN": "dc=x", "serviceName": "s", "servicePasswordVariable": "V"}).kind].model_fields


@pytest.mark.skipif("authenticationContext" in SAMLIdentity.__dataclass_fields__, reason="this Carnelian tells it")
def testOverSAMLItIsRefusedUntilTheLibraryTellsIt():
  from testAdministrationProviders import samlSettings
  with pytest.raises(ValidationError, match="needs Carnelian 0.5"):
    Provider.of("idp", "saml", samlSettings | {"requireMultiFactor": True})


@pytest.mark.skipif("authenticationContext" not in SAMLIdentity.__dataclass_fields__, reason="needs Carnelian 0.5")
def testOverSAMLTheAssertionSaysIt():
  from openfurrow.identity.providers import fromSAML
  from testAdministrationProviders import samlSettings
  saml = Provider.of("idp", "saml", samlSettings | {"requireMultiFactor": True}).settings
  identity = SAMLIdentity("idp", "ada", None, None, {}, authenticationContext=refeds)
  assert fromSAML(saml, identity).multiFactor == refeds
  with pytest.raises(ProviderFailure, match="several factors"):
    fromSAML(saml, SAMLIdentity("idp", "ada", None, None, {}, authenticationContext="urn:oasis:names:tc:SAML:2.0:ac:classes:PasswordProtectedTransport"))


def testOnlyTheEmergencyAccountHasAPasswordHere(location, standIn, monkeypatch):
  operator = Workspace.open(location)
  operator.createAccount("ada", "Ada", None, password)
  with pytest.raises(IdentityError, match="name with identity.emergencyAccount an active account"):
    operator.setSetting("server", "identity.passwordSignIn", "emergencyOnly")
  operator.setSetting("server", "identity.emergencyAccount", "Admin")
  operator.setSetting("server", "identity.passwordSignIn", "emergencyOnly")
  for change in (lambda: operator.setSetting("server", "identity.emergencyAccount", "ada"), lambda: operator.clearSetting("server", "identity.emergencyAccount")):
    with pytest.raises(IdentityError, match="the one way in when the provider cannot be reached"):
      change()
  client = createApp(location).test_client()
  assert client.post("/signin", data={"userName": "ada", "password": password}, headers=origin).status_code == 401
  assert auditOf(location, "signIn.refused")[0]["userName"] == "ada"
  assert client.post("/signin", data={"userName": "admin", "password": password, "emergency": "1"}, headers=origin).status_code == 302 and signedIn(client)
  assert auditOf(location, "signIn")[0] == {"emergency": True}

  addStandIn(location, standIn, monkeypatch)
  page = createApp(location).test_client().get("/signin").get_data(as_text=True)
  assert "Emergency sign-in" in page and 'name="password"' not in page and "standin" in page
  assert 'name="password"' in createApp(location).test_client().get("/signin?emergency=1").get_data(as_text=True)


def testTheEmergencyAccountCannotBeSwitchedOffOrLoseItsRole(location):
  operator = Workspace.open(location)
  operator.setSetting("server", "identity.emergencyAccount", "admin")
  operator.setSetting("server", "identity.passwordSignIn", "emergencyOnly")
  operator.createAccount("ada", "Ada", None, password)
  operator.assignRole(RoleAssignment(roleCode="administrator", scope="server", userName="ada"))
  for change in (lambda: operator.setAccountActive("admin", False), lambda: operator.unassignRole(RoleAssignment(roleCode="administrator", scope="server", userName="admin"))):
    with pytest.raises(IdentityError, match="emergency"):
      change()
  assert "admin" in [account.userName for account in operator.accounts() if account.active]
