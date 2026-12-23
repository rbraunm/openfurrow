# SPDX-License-Identifier: Apache-2.0
"""A link gives one role on one trial, for as long and to as many as its maker said, and is taken back whole."""

import datetime
import json
import re

import pytest

from analysisDocuments import kinds
from openfurrow.identity import Actor, IdentityError, Permission, RoleAssignment
from openfurrow.schema import TrialDocument
from openfurrow.service import createApp
from openfurrow.store.database import NotFoundError
from openfurrow.workspace import NotPermitted, Workspace
from storeHelpers import standardStudy

password = "a long enough password"
origin = {"Origin": "http://localhost"}


class Clock:
  def __init__(self):
    self.moment = datetime.datetime.now(datetime.UTC)

  def __call__(self):
    return self.moment


@pytest.fixture
def clock():
  return Clock()


@pytest.fixture
def location(newStore):
  return newStore("invited")


@pytest.fixture
def store(location, clock):
  workspace = Workspace.create(location, Actor.operator("test"), clock)
  place = standardStudy(workspace)
  document = kinds["blocks"]()
  workspace.addDocument(document, place)
  other = document.package.model_copy(update={"trial": document.package.trial.model_copy(update={"trialCode": "OTHER"})})
  workspace.addDocument(TrialDocument(package=other, layout=document.layout), place)
  for userName, role in (("max", "trialManager"), ("ada", "administrator")):
    workspace.createAccount(userName, userName.title(), None, password)
    workspace.assignRole(RoleAssignment(roleCode=role, scope="trial:KIT-1" if userName == "max" else "server", userName=userName))
  workspace.createAccount("sam", "Sam", None, password)
  workspace.setSetting("server", "identity.signInMode", "accounts")
  yield workspace
  workspace.close()


def acting(store, userName):
  return store.actingAs(store.actorForSession(store.signIn(userName, password, "web")[1], "web"))


def testAnAccountTakesTheRoleOnThatTrialAndNoOther(store):
  made, token = acting(store, "max").invite("KIT-1", "dataCollector", 14, note=" Stand count ")
  assert (made.note, made.usesAllowed, made.guests, made.createdByName) == ("Stand count", 1, False, "max")
  sam = acting(store, "sam")
  assert sam.permissionsAt("trial:KIT-1") == frozenset()
  assert sam.invitationFor(token)[1] == store.loadPackage("KIT-1").trial.title
  assert sam.acceptInvitation(token) == "KIT-1"
  assert sam.permissionsAt("trial:KIT-1") == {Permission.view, Permission.enterValues} and sam.permissionsAt("trial:OTHER") == frozenset()
  assert sam.acceptInvitation(token) == "KIT-1" and len(store.invitations("KIT-1")[0].uses) == 1
  with pytest.raises(IdentityError, match="not open any more"):
    acting(store, "ada").acceptInvitation(token)
  events = [(event.action, event.actorName) for event in store.auditEvents("trial:KIT-1") if event.action.startswith("invitation")]
  assert events[-2:] == [("invitation.use", "sam"), ("invitation.create", "max")]


def testNoTokenIsStoredAndAWrongOneOpensNothing(store):
  _, token = store.invite("KIT-1", "viewer", 1)
  held = json.dumps([one.model_dump(mode="json") for one in store.invitations("KIT-1")]) + json.dumps([event.detail for event in store.auditEvents()])
  assert token not in held
  with pytest.raises(IdentityError, match="not open any more"):
    store.invitationFor(token[:-1] + ("A" if token[-1] != "A" else "B"))


@pytest.mark.parametrize("arguments, message", [
  (("administrator", 3), "carries what you do not hold on this trial: inspectQuality, manageAccess, manageArchive, manageRetention, manageStructure, manageTasks, viewAudit"), (("nobody", 3), "no role 'nobody'"),
  (("viewer", 0), "open 1 to 366 days"), (("viewer", 3, 201), "for 1 to 200 people"), (("viewer", 3, 1, True), "this server takes no guests"),
])
def testAnInvitationGivesNoMoreThanItsMakerHolds(store, arguments, message):
  with pytest.raises(IdentityError, match=message):
    acting(store, "max").invite("KIT-1", *arguments)
  assert store.invitations("KIT-1") == []


def testOnlyATrialsManagersInviteToIt(store):
  with pytest.raises(NotFoundError):
    acting(store, "max").invite("OTHER", "viewer", 3)
  sam = acting(store, "sam")
  sam.acceptInvitation(store.invite("KIT-1", "viewer", 3)[1])
  with pytest.raises(NotPermitted):
    sam.invitations("KIT-1")


def testAGuestComesInUnderANameUntilTheInvitationEnds(store, clock):
  store.setSetting("server", "identity.inviteGuests", True)
  with pytest.raises(IdentityError, match="may look at a trial and enter values, no more"):
    store.invite("KIT-1", "analyst", 7, guests=True)
  made, token = store.invite("KIT-1", "dataCollector", 7, uses=2, guests=True)
  with pytest.raises(IdentityError, match="give the name"):
    store.acceptAsGuest(token, "  ", "web")
  trialCode, session = store.acceptAsGuest(token, " Ana Ruiz ", "web")
  guest = store.actingAs(store.actorForSession(session, "web"))
  assert trialCode == "KIT-1" and guest.account().displayName == "Ana Ruiz" and guest.permissionsAt("trial:KIT-1") == {Permission.view, Permission.enterValues}
  assert guest.listTrials() == [("KIT-1", store.loadPackage("KIT-1").trial.title)]
  store.acceptAsGuest(token, "Ben", "web")
  with pytest.raises(IdentityError, match="not open any more"):
    store.acceptAsGuest(token, "Cleo", "web")
  assert [use.displayName for use in store.invitations("KIT-1")[0].uses] == ["Ana Ruiz", "Ben"]
  store.withdrawInvitation("KIT-1", made.invitationID)
  with pytest.raises(IdentityError):
    store.actorForSession(session, "web")
  assert not next(account for account in store.accounts() if account.displayName == "Ana Ruiz").active
  with pytest.raises(IdentityError, match="is withdrawn already"):
    store.withdrawInvitation("KIT-1", made.invitationID)


def testAnInvitationEndsOnItsDay(store, clock):
  _, token = store.invite("KIT-1", "viewer", 3)
  clock.moment += datetime.timedelta(days=3, seconds=-1)
  assert store.invitationFor(token)
  clock.moment += datetime.timedelta(seconds=1)
  with pytest.raises(IdentityError, match="not open any more"):
    store.invitationFor(token)


def testWithdrawingTakesTheRoleBackButNotOneGivenByHand(store):
  made, token = store.invite("KIT-1", "dataCollector", 3)
  sam = acting(store, "sam")
  sam.acceptInvitation(token)
  store.assignRole(RoleAssignment(roleCode="viewer", scope="trial:KIT-1", userName="sam"))
  store.withdrawInvitation("KIT-1", made.invitationID)
  assert sam.permissionsAt("trial:KIT-1") == {Permission.view, Permission.seeAllocation}


def testAManagerMakesALinkOnThePageAndAGuestStartsRatingWithIt(store, location):
  store.setSetting("server", "identity.inviteGuests", True)
  application = createApp(location)
  manager = application.test_client()
  manager.post("/signin", data={"userName": "max", "password": password}, headers=origin)
  sent = manager.post("/trials/KIT-1/invitations", data={"role": "dataCollector", "days": "7", "uses": "1", "guests": "yes", "note": "Rate <SEV>"}, headers=origin)
  page = sent.get_data(as_text=True)
  link = re.search(r'href="(http://localhost/invite/[\w-]+)"', page).group(1)
  assert sent.status_code == 200 and "Rate &lt;SEV&gt;" in page and 'class="qr-code"' in page
  assert link not in manager.get("/trials/KIT-1/invitations").get_data(as_text=True)
  assert manager.post("/trials/KIT-1/invitations", data={"role": "viewer", "days": "x", "uses": "1"}, headers=origin).status_code == 400

  guest = application.test_client()
  path = link.removeprefix("http://localhost")
  opened = guest.get(path).get_data(as_text=True)
  assert "You are invited" in opened and "Your name" in opened
  started = guest.post(path, data={"name": "Ana"}, headers=origin)
  assert started.location == "/trials/KIT-1/collect" and guest.get(started.location).status_code == 200
  assert guest.get("/trials/OTHER").status_code in (403, 404)
  assert guest.post("/trials/KIT-1/collect/values", data=json.dumps({"values": [{"assessment": "YIELD", "plot": 101, "value": 3, "opened": 14}]}), headers=origin).status_code == 200
  late = application.test_client().get(path)
  assert late.status_code == 404 and "not open any more" in late.get_data(as_text=True)
  assert manager.post("/trials/KIT-1/invitations", data={"withdraw": "1"}, headers=origin).status_code == 302
  assert guest.get("/trials/KIT-1/collect").status_code == 302
  for locale in ("en-GB", "es", "fr", "ar"):
    assert manager.get(f"/trials/KIT-1/invitations?locale={locale}").status_code == 200


def testSomeoneWithAnAccountSignsInAndAccepts(store, location):
  _, token = store.invite("KIT-1", "viewer", 3)
  client = createApp(location).test_client()
  page = client.get(f"/invite/{token}").get_data(as_text=True)
  assert f"/signin?next=/invite/{token}" in page and "Your name" not in page
  assert client.post(f"/invite/{token}", data={"name": "Eve"}, headers=origin).status_code == 400
  signed = client.post(f"/signin?next=/invite/{token}", data={"userName": "sam", "password": password}, headers=origin)
  assert signed.location == f"/invite/{token}" and "You are signed in as" in client.get(f"/invite/{token}").get_data(as_text=True)
  assert client.post(f"/invite/{token}", headers=origin).location == "/trials/KIT-1"
  assert client.get("/trials/KIT-1").status_code == 200
