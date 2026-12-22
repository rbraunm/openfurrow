# SPDX-License-Identifier: Apache-2.0
"""Field Book signs in by the authorization code flow with PKCE, as its library AppAuth asks for it, and its token opens the BrAPI server."""

import base64
import datetime
import hashlib
import json
from urllib.parse import parse_qs, urlsplit

import pytest

from openfurrow.config import defaultConfig
from openfurrow.identity import Actor, RoleAssignment
from openfurrow.schema import TrialPackage
from openfurrow.service import createApp
from openfurrow.service.signIn import sessionCookie
from openfurrow.workspace import IdentityError, Workspace
from storeHelpers import standardStudy
from testPersistenceCompleteness import _maximalPackage

password = "correct horse battery"
# The pair of RFC 7636, appendix B.
verifier, challenge = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk", "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"
asked = {"response_type": "code", "client_id": "fieldbook", "redirect_uri": "fieldbook://app/auth", "scope": "openid", "state": "s-1", "prompt": "login", "nonce": "n",
         "code_challenge": challenge, "code_challenge_method": "S256"}


@pytest.fixture
def location(newStore):
  place = newStore("fieldBook")
  workspace = Workspace.create(place, Actor.operator("t"))
  workspace.addPackage(TrialPackage.model_validate(_maximalPackage), standardStudy(workspace))
  for name, role in (("boss", "administrator"), ("tech", "dataCollector")):
    workspace.createAccount(name, name, password=password)
    workspace.assignRole(RoleAssignment(userName=name, roleCode=role, scope="server"))
  workspace.setSetting("server", "identity.signInMode", "accounts")
  workspace.close()
  return place


@pytest.fixture
def client(location):
  found = createApp(location).test_client()
  answer = found.post("/signin", data={"userName": "tech", "password": password}, headers={"Origin": "http://localhost"})
  assert answer.status_code in (200, 302, 303) and found.get_cookie(sessionCookie) is not None
  return found


def allow(client, answer="allow", **changed):
  given = client.post("/brapi/authorize", query_string=asked | changed, data={"answer": answer}, headers={"Origin": "http://localhost"})
  assert given.status_code == 303 and given.headers["Location"].startswith("fieldbook://app/auth?"), given.text
  return {name: value for name, [value] in parse_qs(urlsplit(given.headers["Location"]).query).items()}


def exchange(client, given, **changed):
  form = {"grant_type": "authorization_code", "code": given, "redirect_uri": "fieldbook://app/auth", "client_id": "fieldbook", "code_verifier": verifier} | changed
  return client.application.test_client().post("/brapi/token", data={name: value for name, value in form.items() if value is not None})


def testTheChallengeIsTheVerifiersHash():
  assert base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=") == challenge


def testTheAppSignsInAndItsTokenOpensTheTrials(client):
  metadata = client.application.test_client().get("/.well-known/openid-configuration").json
  assert {name: urlsplit(metadata[name]).path for name in ("authorization_endpoint", "token_endpoint", "jwks_uri")} == {
    "authorization_endpoint": "/brapi/authorize", "token_endpoint": "/brapi/token", "jwks_uri": "/brapi/keys"}
  assert {"issuer", "response_types_supported", "subject_types_supported", "id_token_signing_alg_values_supported"} <= set(metadata)
  page = client.get("/brapi/authorize", query_string=asked)
  assert page.status_code == 200 and "record values as tech" in page.text
  back = allow(client)
  assert back["state"] == "s-1"
  answer = exchange(client, back["code"])
  assert (answer.status_code, answer.json["token_type"], answer.headers["Cache-Control"]) == (200, "Bearer", "no-store")
  app = client.application.test_client()
  studies = app.get("/brapi/v2/studies", headers={"Authorization": f"Bearer {answer.json['access_token']}"})
  assert [one["studyDbId"] for one in studies.json["result"]["data"]] == ["MAX-1"]


def testACodeServesOnce(client):
  code = allow(client)["code"]
  assert exchange(client, code).status_code == 200
  again = exchange(client, code)
  assert (again.status_code, again.json["error"]) == (400, "invalid_grant")


@pytest.mark.parametrize("changed, error", [
  ({"code_verifier": "x" * 43}, "invalid_grant"), ({"code_verifier": None}, "invalid_grant"), ({"code": "other"}, "invalid_grant"), ({"client_id": "other"}, "invalid_client"),
  ({"redirect_uri": "https://example.org"}, "invalid_client"), ({"grant_type": "password"}, "unsupported_grant_type")])
def testATokenIsNotGivenWithoutTheProof(client, location, changed, error):
  code = allow(client)["code"]
  answer = exchange(client, code, **changed)
  assert (answer.status_code, answer.json["error"]) == (400, error)
  workspace = Workspace.open(location, Actor.operator("t"))
  assert workspace.apiTokens("tech") == []
  workspace.close()
  if "code_verifier" in changed:
    assert exchange(client, code).status_code == 400


@pytest.mark.parametrize("changed", [{"redirect_uri": "https://example.org/take"}, {"client_id": "other"}, {"response_type": "token"}, {"code_challenge_method": "plain"}, {"code_challenge": "short"}])
def testARequestThatIsNotFieldBooksIsNeverAnsweredElsewhere(client, changed):
  for answer in (client.get("/brapi/authorize", query_string=asked | changed),
                 client.post("/brapi/authorize", query_string=asked | changed, data={"answer": "allow"}, headers={"Origin": "http://localhost"})):
    assert answer.status_code == 400 and "Location" not in answer.headers


def testTheAppsOtherFlowIsExplained(client):
  answer = client.get("/brapi/authorize", query_string={"response_type": "token", "client_id": "fieldbook", "redirect_uri": "https://phenoapps.org/field-book", "state": "s"})
  assert answer.status_code == 400 and "OAuth2 Authorization Code" in answer.text


def testRefusingSendsTheAppBackWithNothing(client):
  assert allow(client, "refuse") == {"error": "access_denied", "state": "s-1"}


def testNobodyIsLetInWithoutSigningInOrFromAnotherSite(client):
  stranger = client.application.test_client().get("/brapi/authorize", query_string=asked)
  assert stranger.status_code == 302 and "/signin" in stranger.headers["Location"] and "code_challenge" in stranger.headers["Location"]
  forged = client.post("/brapi/authorize", query_string=asked, data={"answer": "allow"}, headers={"Origin": "https://example.org"})
  assert forged.status_code == 403


def testWhoIsNotSignedInSeesNoWayIntoTheSite(client):
  stranger, ways = client.application.test_client().get("/signin").text, ('href="/places"', 'href="/protocols"', 'href="/add"')
  assert not [way for way in ways if way in stranger] and 'name="locale"' in stranger
  assert [way for way in ways if way in client.get("/").text][:2] == list(ways[:2])


def testACodeEndsWithItsTimeOrItsAccount(location):
  operator = Workspace.open(location, Actor.operator("t"))
  tech = operator.actingAs(operator.actorForSession(operator.signIn("tech", password, "web")[1], "web"))
  code = tech.authorizeApp(challenge)
  operator.setAccountActive("tech", False)
  with pytest.raises(IdentityError):
    operator.tokenForApp(code, verifier, "Field Book")
  with pytest.raises(IdentityError, match="acts for an account"):
    operator.authorizeApp(challenge)
  operator.close()


def testTheTokenLivesNoLongerThanTheServerAllows(client, location):
  workspace = Workspace.open(location, Actor.operator("t"))
  workspace.setSetting("server", "identity.longestTokenDays", 30)
  answer = exchange(client, allow(client)["code"]).json
  [token] = workspace.apiTokens("tech")
  assert answer["expires_in"] == 30 * 86400 and token.name.startswith("Field Book ") and token.expiresAt - token.createdAt == datetime.timedelta(days=30)
  assert [event.detail["name"] for event in workspace.auditEvents() if event.action == "token.issue"] == [token.name]
  workspace.close()


def testAServerWithoutSignInLetsTheAppThroughWithNothingOfWorth(newStore):
  place = newStore("open")
  workspace = Workspace.create(place, Actor.operator("t"))
  workspace.addPackage(TrialPackage.model_validate(_maximalPackage), standardStudy(workspace))
  workspace.close()
  client = createApp(place).test_client()
  answer = exchange(client, allow(client)["code"])
  assert answer.status_code == 200
  assert client.get("/brapi/v2/studies", headers={"Authorization": f"Bearer {answer.json['access_token']}"}).status_code == 200


def testTheCodeToScanHoldsWhatFieldBookReads(client):
  page = client.get("/field-book")
  assert page.status_code == 200 and "http://localhost" in page.text and "<svg" in page.text
  assert "web.fieldBook" not in page.text
  assert json.dumps(defaultConfig().service.host) not in page.text
