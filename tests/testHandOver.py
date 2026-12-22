# SPDX-License-Identifier: Apache-2.0
"""A trial has one person who answers for it, is handed over when they leave, and its readers are kept where a setting asks for it."""

import datetime
import json

import pytest

from analysisDocuments import kinds
from openfurrow.cli.main import main
from openfurrow.identity import IdentityError, Permission
from openfurrow.service import createApp
from openfurrow.workspace import NotFoundError, NotPermitted
import testInvitations
from testInvitations import acting, password

clock, location, store = testInvitations.clock, testInvitations.location, testInvitations.store

origin = {"Origin": "http://localhost"}


def browserOf(location, userName):
  client = createApp(location).test_client()
  assert client.post("/signin", data={"userName": userName, "password": password}, headers=origin).status_code == 302
  return client


def testWhoeverAddsATrialAnswersForItUntilItIsHandedOver(store):
  assert store.responsibleFor("KIT-1") is None, "a trial added at the command line has nobody yet"
  ada = acting(store, "ada")
  document = kinds["blocks"]()
  own = document.package.model_copy(update={"trial": document.package.trial.model_copy(update={"trialCode": "ADAS"})})
  ada.addPackage(own, store.placeOf("KIT-1"))
  assert ada.responsibleFor("ADAS").userName == "ada" and ada.trialsAnsweredFor("ADA") == ["ADAS"]
  handed = ada.handOver("ADAS", "Sam", "Ada moves to Yuma", "trialManager")
  assert (handed.previous, handed.responsible) == ("ada", "sam") and ada.trialsAnsweredFor("ada") == []
  assert Permission.manageTrials in acting(store, "sam").permissionsAt("trial:ADAS") and acting(store, "sam").permissionsAt("trial:KIT-1") == frozenset()
  event = store.auditEvents("trial:ADAS")[0]
  assert (event.action, event.actorName, event.detail) == ("trial.handOver", "ada", {"from": "ada", "to": "sam", "role": "trialManager", "note": "Ada moves to Yuma"})
  assert next(one for one in store.auditEvents("trial:ADAS") if one.action == "trial.add").actorName == "ada", "who did what stays"


def testOnlyAManagerHandsOverAndGivesNoMoreThanTheyHold(store):
  max_ = acting(store, "max")
  with pytest.raises(NotFoundError):
    acting(store, "sam").handOver("KIT-1", "sam")
  with pytest.raises(IdentityError, match="carries what you do not hold on trial 'KIT-1': .*manageAccess"):
    max_.handOver("KIT-1", "sam", roleCode="administrator")
  assert store.responsibleFor("KIT-1") is None, "what is refused changes nothing"
  store.setAccountActive("sam", False)
  with pytest.raises(IdentityError, match="'sam' is not active"):
    max_.handOver("KIT-1", "sam")
  with pytest.raises(IdentityError, match="nobody"):
    max_.handOver("KIT-1", "nobody")
  max_.handOver("KIT-1", "max")
  store.handOver("OTHER", "max")
  with pytest.raises(NotFoundError):
    max_.handOverAll("max", "ada")
  assert store.trialsAnsweredFor("max") == ["KIT-1", "OTHER"] and max_.trialsAnsweredFor("max") == ["KIT-1"], "all or none"


def testEveryTrialOfSomebodyWhoLeavesGoesToAnotherOnThePageAndAtTheCommandLine(store, location, capsys):
  for trialCode in ("KIT-1", "OTHER"):
    store.handOver(trialCode, "max")
  client = browserOf(location, "ada")
  page = client.get("/administration/accounts/max").get_data(as_text=True)
  assert 'href="/trials/KIT-1"' in page and "Hand all of them over" in page
  answer = client.post("/administration/accounts/max", data={"action": "handOver", "successor": "sam", "handOverNote": "leaves", "withRole": "yes"}, headers=origin, follow_redirects=True)
  assert "The trials were handed over." in answer.get_data(as_text=True) and "answers for no trial" in answer.get_data(as_text=True)
  assert store.trialsAnsweredFor("sam") == ["KIT-1", "OTHER"] and Permission.manageTrials in acting(store, "sam").permissionsAt("trial:OTHER")
  assert main(["hand-over", location, "max", "--all-of", "sam", "--note", "back again"]) == 0
  assert capsys.readouterr().out == "KIT-1\tsam\tmax\nOTHER\tsam\tmax\n2 trials handed over\n"
  assert main(["hand-over", location, "ada", "--trial", "OTHER"]) == 0 and store.responsibleFor("OTHER").userName == "ada"


def testTheTrialsPageNamesThePersonAndLeadsToTheForm(store, location):
  client = browserOf(location, "max")
  assert "Nobody yet" in client.get("/trials/KIT-1").get_data(as_text=True)
  assert "Leave their roles as they are" in client.get("/trials/KIT-1/hand-over").get_data(as_text=True)
  refused = client.post("/trials/KIT-1/hand-over", data={"userName": "nobody", "note": "x"}, headers=origin)
  assert refused.status_code == 400 and 'value="nobody"' in refused.get_data(as_text=True)
  assert client.post("/trials/KIT-1/hand-over", data={"userName": "sam", "roleCode": "", "note": "on leave"}, headers=origin).status_code == 302
  assert ">Sam<" in client.get("/trials/KIT-1").get_data(as_text=True) and acting(store, "sam").permissionsAt("trial:KIT-1") == frozenset()
  token = acting(store, "max").issueAPIToken("script", 5)
  headers = {"Authorization": f"Bearer {token}"}
  assert client.get("/api/v1/trials/KIT-1/responsible", headers=headers).get_json() == {"trialCode": "KIT-1", "responsible": "sam"}
  told = client.post("/api/v1/trials/KIT-1/responsible", data=json.dumps({"userName": "max"}), headers=headers).get_json()
  assert told == {"trialCode": "KIT-1", "previous": "sam", "responsible": "max"}


def testReadersAreKeptOnceADayForEachPartWhereTheSettingAsks(store, location, clock):
  read = lambda: [(event.action, event.actorName, event.detail["what"]) for event in reversed(store.auditEvents("trial:KIT-1")) if event.action in ("trial.read", "trial.export")]
  client = browserOf(location, "max")
  client.get("/trials/KIT-1")
  client.get("/trials/KIT-1/report.docx")
  assert read() == [], "not unless a setting says so"
  store.setSetting("trial:KIT-1", "audit.reads", True)
  for _ in range(3):
    client.get("/trials/KIT-1")
    client.get("/trials/KIT-1/report")
  client.get("/trials/KIT-1/report.docx")
  client.get("/trials/KIT-1/workbook")
  client.get("/trials/OTHER")
  assert read() == [("trial.read", "max", "record"), ("trial.read", "max", "report"), ("trial.export", "max", "report"), ("trial.export", "max", "workbook")]
  store.recordReading("KIT-1", "record", False)
  assert read()[-1] == ("trial.read", None, "record"), "another reader is another event"
  clock.moment += datetime.timedelta(days=1)
  store.recordReading("KIT-1", "record", False)
  assert len(read()) == 6 and all(event.action != "trial.read" for event in store.auditEvents("trial:OTHER"))


def testAManagersPageIsNoSecondWayIn(store, location):
  client = browserOf(location, "sam")
  assert client.get("/trials/KIT-1/hand-over").status_code == 404
  store.handOver("KIT-1", "sam", roleCode="viewer")
  assert client.get("/trials/KIT-1/hand-over").status_code == 403
  with pytest.raises(NotPermitted):
    acting(store, "sam").handOver("KIT-1", "sam")
