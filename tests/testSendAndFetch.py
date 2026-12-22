# SPDX-License-Identifier: Apache-2.0
"""A trial goes to a server and comes back whole, or not at all."""

import threading

import pytest

from analysisDocuments import codes, documentOf
from openfurrow.cli.main import main
from openfurrow.config import defaultConfig
from openfurrow.identity import Actor, RoleAssignment
from openfurrow.schema import Observation
from openfurrow.service import createApp
from openfurrow.service.runner import makeServer
from openfurrow.workspace import Workspace
from storeHelpers import standardPath, standardStudy

password = "a long enough password"


@pytest.fixture
def laptop(newStore):
  workspace = Workspace.create(newStore("laptop"), Actor.operator("test"))
  workspace.addDocument(documentOf({"designType": "rcbd", "replications": 3}, treatments=codes), standardStudy(workspace))
  workspace.addAttachment("KIT-1", "leaf.txt", b"a leaf", "A leaf")
  workspace.keepAnalysis("KIT-1", "First")
  yield workspace
  workspace.close()


@pytest.fixture
def server(newStore, monkeypatch):
  location = newStore("server")
  workspace = Workspace.create(location, Actor.operator("test"))
  standardStudy(workspace)
  for name, role in (("mia", "trialManager"), ("vic", "viewer")):
    workspace.createAccount(name, name.title(), None, password)
    workspace.assignRole(RoleAssignment(roleCode=role, scope="server", userName=name))
  workspace.createAccount("ada", "Ada", None, password)
  workspace.assignRole(RoleAssignment(roleCode="administrator", scope="server", userName="ada"))
  workspace.setSetting("server", "identity.signInMode", "accounts")
  tokens = {name: workspace.actingAs(workspace.actorForSession(workspace.signIn(name, password, "web")[1], "web")).issueAPIToken("laptop", 7) for name in ("mia", "vic")}
  config = defaultConfig()
  running = makeServer(createApp(location), config.model_copy(update={"service": config.service.model_copy(update={"port": 0})}))
  threading.Thread(target=running.run, daemon=True).start()
  monkeypatch.setenv("OPENFURROW_TOKEN", tokens["mia"] if isinstance(tokens["mia"], str) else tokens["mia"][1])
  yield workspace, f"http://127.0.0.1:{running.port}", tokens
  running.stop()
  workspace.close()


def said(capsys, *arguments):
  code = main(list(arguments))
  shown = capsys.readouterr()
  return code, shown.out + shown.err


def testATrialArrivesWithItsHistoryFilesAndAnalysesAndIsNotSentTwice(laptop, server, newStore, capsys):
  there, address, _ = server
  code, told = said(capsys, "send", newStore("laptop"), "KIT-1", address, "--place", standardPath)
  assert code == 0 and "its content hash there is the one here" in told
  assert there.contentHashFor("KIT-1") == laptop.contentHashFor("KIT-1") and there.placeOf("KIT-1") == standardPath
  assert [run.note for run in there.analysisRuns("KIT-1")] == ["First"] and [one.caption for one in there.attachments("KIT-1")] == ["A leaf"]
  assert "has 'KIT-1' as it is here already" in said(capsys, "send", newStore("laptop"), "KIT-1", address)[1]
  there.recordValues("KIT-1", "YIELD", [Observation(plotNumber=101, assessmentCode="YIELD", value=99.0)])
  code, told = said(capsys, "send", newStore("laptop"), "KIT-1", address)
  assert code == 1 and "has another 'KIT-1'" in told and there.loadObservations("KIT-1") != laptop.loadObservations("KIT-1")


def testATrialIsFetchedWholeIntoAnotherStore(laptop, server, newStore, capsys):
  there, address, _ = server
  said(capsys, "send", newStore("laptop"), "KIT-1", address, "--place", standardPath)
  another = Workspace.create(newStore("another"), Actor.operator("test"))
  standardStudy(another)
  assert said(capsys, "fetch", newStore("another"), "KIT-1", address, "--place", standardPath)[0] == 0
  assert another.contentHashFor("KIT-1") == laptop.contentHashFor("KIT-1") and len(another.valueHistory("KIT-1")) == len(laptop.valueHistory("KIT-1"))
  code, told = said(capsys, "fetch", newStore("another"), "NOPE", address)
  assert code == 1 and "has no trial 'NOPE' that you may see" in told
  another.close()


def testWhatTheServerDoesNotAllowIsSaid(laptop, server, newStore, capsys, monkeypatch):
  _, address, tokens = server
  monkeypatch.setenv("OPENFURROW_TOKEN", tokens["vic"] if isinstance(tokens["vic"], str) else tokens["vic"][1])
  code, told = said(capsys, "send", newStore("laptop"), "KIT-1", address, "--place", standardPath)
  assert code == 1 and "refused:" in told and "manageTrials" in told
  monkeypatch.setenv("OPENFURROW_TOKEN", "wrong")
  assert "refused:" in said(capsys, "send", newStore("laptop"), "KIT-1", address)[1]
  assert "not sent over plain HTTP" in said(capsys, "send", newStore("laptop"), "KIT-1", "http://trials.example.edu")[1]
  assert "cannot be reached" in said(capsys, "send", newStore("laptop"), "KIT-1", "http://127.0.0.1:9")[1]
  assert "is not a server's address" in said(capsys, "send", newStore("laptop"), "KIT-1", "trials.example.edu")[1]
