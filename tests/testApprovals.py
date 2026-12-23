# SPDX-License-Identifier: Apache-2.0
"""Signed approvals: the study director's of the protocol, of a change to it, and of a final report, each bound to the exact text it approved."""

import pytest
from pydantic import ValidationError

from analysisDocuments import kinds
from openfurrow.identity import Actor, Permission, RoleAssignment
from openfurrow.operations.approvals import protocolHash
from openfurrow.schema.protocol import Protocol
from openfurrow.schema.approval import Approval, ApprovalOf, ApprovalRecord
from openfurrow.schema.document import contentHash
from openfurrow.schema.trialPackage import TrialMetadata
from openfurrow.service import createApp
from openfurrow.store.database import StoreError
from openfurrow.workspace import NotPermitted, Workspace
from storeHelpers import standardStudy

password = "aPasswordLongEnough1"


def studyWith(location, protocol=True):
  """A store holding one trial, an administrator, and a study director who may approve it."""
  store = Workspace.create(location, Actor.operator("test"))
  place = standardStudy(store)
  document = kinds["blocks"]()
  if protocol:
    store.addProtocol(Protocol.fromPackage("OATS", document.package), "first")
    trial = TrialMetadata.model_validate(document.package.trial.model_dump(mode="json") | {"protocol": {"protocolCode": "OATS", "version": 1}})
    document = document.model_copy(update={"package": document.package.model_copy(update={"trial": trial})})
  trialCode = store.addDocument(document, place)
  for userName, role, scope in (("ada", "administrator", "server"), ("dee", "trialManager", f"place:{place}"), ("quin", "qualityAssurance", f"place:{place}")):
    store.createAccount(userName, userName.title(), None, password)
    store.assignRole(RoleAssignment(roleCode=role, scope=scope, userName=userName))
  store.setSetting("server", "identity.signInMode", "accounts")

  def acting(userName):
    _, token = store.signIn(userName, password, "web")
    return store.actingAs(store.actorForSession(token, "web"))

  return store, trialCode, acting


def testTheStudyDirectorsApprovalBindsThePersonTheMomentAndTheText(newStore):
  location = newStore("approvals")
  store, trialCode, acting = studyWith(location)
  director = acting("dee")
  held = director.approve(trialCode, ApprovalOf.protocol, "Dee Director", "Study director")
  assert held.approvalID == 1 and held.what is ApprovalOf.protocol and held.trialCode == trialCode
  assert held.contentHash == protocolHash(store.protocolVersion("OATS", 1).protocol), "the hash is the store's own of the protocol's text"
  assert held.protocolCode == "OATS" and held.protocolVersion == 1 and held.runNumber is None
  assert held.approvedBy == "Dee Director" and held.position == "Study director"
  assert (held.signedBy.kind.value, held.signedBy.name) == ("account", "dee"), "the account signed in is part of the record"
  assert held.signedAt.date() == held.approvedOn and held.record().what is ApprovalOf.protocol
  [event] = [one for one in store.auditEvents(limit=200) if one.action == "study.approve"]
  assert event.scope == f"trial:{trialCode}" and event.detail["contentHash"] == held.contentHash and event.detail["approvedBy"] == "Dee Director"
  store.close()


def testOnlyAPersonWhoMayApproveDoesAndNotTheOperator(newStore):
  location = newStore("approvals")
  store, trialCode, acting = studyWith(location)
  assert Permission.approveStudy not in acting("quin").permissionsAt(f"trial:{trialCode}")
  with pytest.raises(NotPermitted, match="quin may not approveStudy"):
    acting("quin").approve(trialCode, ApprovalOf.protocol, "Quin", "Quality assurance")
  with pytest.raises(StoreError, match="not a person signed in as themselves"):
    store.approve(trialCode, ApprovalOf.protocol, "Somebody", "Study director")
  assert store.approvals(trialCode) == []
  store.close()


def testAChangeToTheProtocolNamesWhatItChangesAndWhy(newStore):
  location = newStore("approvals")
  store, trialCode, acting = studyWith(location)
  director = acting("dee")
  package = store.loadPackage(trialCode)
  later = Protocol.fromPackage("OATS", package).model_copy(update={"title": "Oats, with the second assessment a week later"})
  store.addProtocol(later, "a second version")
  with pytest.raises(ValidationError, match="names what it changes and why"):
    director.approve(trialCode, ApprovalOf.protocolChange, "Dee Director", "Study director", protocolVersion=2)
  with pytest.raises(StoreError, match="is the protocol itself, not a change to it"):
    director.approve(trialCode, ApprovalOf.protocolChange, "Dee Director", "Study director", protocolVersion=1, changes="x")
  held = director.approve(trialCode, ApprovalOf.protocolChange, "Dee Director", "Study director", protocolVersion=2,
                          changes="The second assessment moves a week later; the crop was slow.")
  assert held.protocolVersion == 2 and held.changes.startswith("The second assessment")
  assert held.contentHash == protocolHash(store.protocolVersion("OATS", 2).protocol)
  store.close()


def testAFinalReportIsApprovedByItsRunAndTheReportSaysWhetherTheTrialHasChangedSince(newStore):
  location = newStore("approvals")
  store, trialCode, acting = studyWith(location)
  director = acting("dee")
  with pytest.raises(StoreError, match="names the kept analysis"):
    director.approve(trialCode, ApprovalOf.finalReport, "Dee Director", "Study director")
  run = director.keepAnalysis(trialCode, "for approval")
  held = director.approve(trialCode, ApprovalOf.finalReport, "Dee Director", "Study director", runNumber=run.number)
  assert held.runNumber == run.number and held.contentHash == run.runHash and held.protocolCode is None
  report = director.buildReport(trialCode)
  assert "## Approvals" in report and "| The final report (1) | Dee Director | Study director |" in report.replace("\n", " ")
  assert f"`{held.contentHash}`" in report
  store.close()


def testATrialWithAProtocolAndNoApprovalIsToldSoAndOneWithNeitherIsLeftAlone(newStore):
  location = newStore("approvals")
  store, trialCode, _ = studyWith(location)
  report = store.buildReport(trialCode)
  assert "## Approvals" in report and "carries no approval" in report and "160.120(a)(14)" in report
  store.close()
  plain, code, acting = studyWith(newStore("noProtocol"), protocol=False)
  assert "## Approvals" not in plain.buildReport(code), "a trial run under no protocol is asked for no approval of one"
  with pytest.raises(StoreError, match="run under no protocol"):
    acting("dee").approve(code, ApprovalOf.protocol, "Dee Director", "Study director")
  run = acting("dee").keepAnalysis(code, "")
  assert acting("dee").approve(code, ApprovalOf.finalReport, "Dee Director", "Study director", runNumber=run.number).contentHash == run.runHash
  plain.close()


@pytest.mark.parametrize(("given", "message"), [
  ({"contentHash": "nothex"}, "is no content hash"),
  ({"what": "protocol", "protocolCode": None}, "names the protocol and the version"),
  ({"what": "finalReport", "runNumber": 1}, "is of a report, not of a protocol"),
  ({"what": "reportAmendment", "protocolCode": None, "protocolVersion": None, "runNumber": 2}, "names what it changes and why"),
  ({"signedAt": "2026-03-30T10:00:00Z"}, "is recorded on the day it was given or after it"),
])
def testWhatIsNoApprovalIsRefused(given, message):
  base = {"what": "protocol", "contentHash": "a" * 64, "protocolCode": "OATS", "protocolVersion": 1, "approvedOn": "2026-04-01",
          "approvedBy": "A Director", "position": "Study director", "signedBy": {"kind": "account", "name": "dee"}, "signedAt": "2026-04-01T10:00:00Z"}
  with pytest.raises(ValidationError, match=message):
    ApprovalRecord.model_validate(base | given)


def testThePageApprovesAndShowsIt(newStore):
  location = newStore("approvals")
  store, trialCode, acting = studyWith(location)
  director = acting("dee")
  run = director.keepAnalysis(trialCode, "for approval")
  client = createApp(location).test_client()
  assert client.post("/signin", data={"userName": "dee", "password": password}, headers={"Origin": "http://localhost"}).status_code == 302
  page = client.get(f"/trials/{trialCode}/approvals").get_data(as_text=True)
  assert "Nothing is approved for this trial yet." in page and "The name as it is signed" in page
  answer = client.post(f"/trials/{trialCode}/approvals", headers={"Origin": "http://localhost"}, data={
    "what": "protocol", "protocolVersion": "1", "approvedBy": "Dee Director", "position": "Study director", "approvedOn": "2026-05-04", "changes": ""})
  assert answer.status_code == 302, answer.get_data(as_text=True)[-500:]
  [held] = store.approvals(trialCode)
  assert (held.what, held.approvedBy, str(held.approvedOn)) == (ApprovalOf.protocol, "Dee Director", "2026-05-04")
  page = client.get(f"/trials/{trialCode}/approvals").get_data(as_text=True)
  assert held.contentHash in page and "Dee Director" in page and "Study director" in page
  refused = client.post(f"/trials/{trialCode}/approvals", headers={"Origin": "http://localhost"}, data={
    "what": "protocolChange", "protocolVersion": "1", "approvedBy": "Dee Director", "position": "Study director", "approvedOn": "", "changes": ""})
  assert refused.status_code == 400 and "is the protocol itself, not a change to it" in refused.get_data(as_text=True)
  trial = client.get(f"/trials/{trialCode}").get_data(as_text=True)
  assert f'/trials/{trialCode}/approvals">Approvals</a> (1)' in trial
  store.close()
