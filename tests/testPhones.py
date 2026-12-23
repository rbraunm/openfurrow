# SPDX-License-Identifier: Apache-2.0
"""Phones on the network of one person's computer: what a link opens, what it does not, and how long it lasts."""

import datetime
import http.client
import json
import re
import socket
import threading
import time
import urllib.parse
import urllib.request

import pytest

from analysisDocuments import codes, documentOf
from openfurrow import desktop
from openfurrow.desktop import Running, openDesktop, stopDesktop
from openfurrow.identity import Actor
from openfurrow.service import createApp, phones
from openfurrow.service.phones import PhoneError, Phones
from openfurrow.workspace import Workspace
from ports import freePort
from storeHelpers import standardStudy


@pytest.fixture(autouse=True)
def onThisComputerOnly(monkeypatch):
  monkeypatch.setattr(phones, "ports", [freePort()])
  monkeypatch.setattr(phones, "listenAddress", "127.0.0.1")
  monkeypatch.setattr(phones, "networkAddresses", lambda: ["192.168.137.1", "10.1.2.3"])


def trialNamed(trialCode):
  document = documentOf({"designType": "rcbd", "replications": 2}, treatments=codes, without=range(10 ** 6))
  return document.model_copy(update={"package": document.package.model_copy(update={"trial": document.package.trial.model_copy(update={"trialCode": trialCode})})})


@pytest.fixture
def store(tmp_path):
  path = str(tmp_path / "trials.db")
  workspace = Workspace.create(path, Actor.operator("test"))
  place = standardStudy(workspace)
  for trialCode in ("NORTH 1", "SOUTH-1"):
    workspace.addDocument(trialNamed(trialCode), place)
  yield workspace, path
  workspace.close()


class Phone:
  """A browser as far as it matters here: one cookie, kept for its path."""

  def __init__(self, port):
    self.port, self.cookie = port, None

  def ask(self, path, body=None, method=None, **headers):
    connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
    if self.cookie and path.startswith(self.cookie[1]):
      headers["Cookie"] = self.cookie[0]
    connection.request(method or ("GET" if body is None else "POST"), path, body, {"Host": f"10.1.2.3:{self.port}"} | headers)
    answer = connection.getresponse()
    text = answer.read()
    if answer.headers.get("Set-Cookie", "").startswith("openfurrowPhone="):
      parts = dict(part.strip().partition("=")[::2] for part in answer.headers["Set-Cookie"].split(";"))
      assert "HttpOnly" in parts and parts["SameSite"] == "Lax"
      self.cookie = (f"openfurrowPhone={parts['openfurrowPhone']}", parts["Path"])
    connection.close()
    return answer, text


def testALinkOpensOneFieldPageAndNothingElse(tmp_path, store):
  workspace, path = store
  letIn = Phones(tmp_path, createApp(path))
  link = letIn.open("NORTH 1", 1)
  assert letIn.addressesOf(link) == [f"http://{one}:{letIn.port}/phone/{link.token}" for one in ("192.168.137.1", "10.1.2.3")] and len(link.token) == 24
  phone = Phone(letIn.port)
  answer, text = phone.ask("/trials/NORTH%201/collect")
  assert answer.status == 403 and b"This link is not open" in text
  # A token is url-safe base64, so "x" is a letter it may itself end with; the character put in its place has to differ from the one taken out.
  tampered = link.token[:-1] + ("-" if link.token[-1] != "-" else "_")
  assert phone.ask(f"/phone/{tampered}")[0].status == 403
  answer, _ = phone.ask(f"/phone/{link.token}")
  assert answer.status == 302 and answer.headers["Cache-Control"] == "no-store" and phone.cookie[1] == "/trials/NORTH%201"
  target = answer.headers["Location"]
  assert re.fullmatch(r"/trials/NORTH%201/collect\?opened=[0-9a-f]{8}", target) and phone.ask(f"/phone/{link.token}")[0].headers["Location"] != target
  answer, text = phone.ask(target)
  assert answer.status == 200 and answer.headers["Cache-Control"] == "private, max-age=43200" and b"data-desktop" not in text and b"manifest" not in text
  linked = set(re.findall(rb'(?:href|src|action|data-[a-z]+)="(/[^"?]*)', text))
  for address in sorted(linked):
    status = phone.ask(address.decode())[0].status
    assert status == (403 if address.endswith((b"/values", b"/photo", b"/note")) else 200), address
  values = json.loads(phone.ask("/trials/NORTH%201/collect/data")[1])
  number, code = values["plots"][0]["plot"], values["assessments"][0]["code"]
  body = json.dumps({"values": [{"assessment": code, "plot": number, "value": 7.5, "opened": None}]})
  assert json.loads(phone.ask("/trials/NORTH%201/collect/values", body)[1]) == {"results": [{"status": "saved"}]}
  assert [(one.plotNumber, one.value) for one in workspace.loadObservations("NORTH 1")] == [(number, 7.5)]
  assert phone.ask("/trials/NORTH%201/collect/values", body, Origin="http://elsewhere.example")[0].status == 403

  note = json.dumps({"plot": number, "assessment": code, "text": "Flooded; the water stood over half the plot",
                     "writtenOn": "2026-05-11", "writtenBy": "R. Ortiz"})
  assert json.loads(phone.ask("/trials/NORTH%201/collect/note", note)[1]) == {"note": 1}
  assert [one.text for one in workspace.plotNotes("NORTH 1")] == ["Flooded; the water stood over half the plot"]

  phone.cookie = (phone.cookie[0], "/")
  for address in ("/", "/trials/NORTH%201", "/trials/NORTH%201/report", "/trials/NORTH%201/phone", "/trials/SOUTH-1/collect", "/trials/SOUTH-1/collect/data",
                  "/api/v1/trials", "/administration", "/health", "/trials/NORTH%201/collect/../delete", "/phoneEnded"):
    answer, text = phone.ask(address)
    assert answer.status == 403 and b"This link is not open" in text, address
  for method in ("PUT", "DELETE", "OPTIONS"):
    assert phone.ask("/trials/NORTH%201/collect", method=method)[0].status == 403
  assert phone.ask("/trials/NORTH%201/delete", "")[0].status == 403 and len(workspace.listTrials()) == 2
  letIn.stop()


def testALinkOutlastsARestartAndEndsWhenItsTimeIsUp(tmp_path, store):
  _, path = store
  now = [datetime.datetime(2026, 5, 1, 8, tzinfo=datetime.UTC)]
  letIn = Phones(tmp_path, createApp(path), clock=lambda: now[0])
  link = letIn.open("NORTH 1", 7)
  phone = Phone(letIn.port)
  phone.ask(f"/phone/{link.token}")
  letIn.stop()
  with pytest.raises(OSError):
    phone.ask("/trials/NORTH%201/collect")

  again = Phones(tmp_path, createApp(path), clock=lambda: now[0])
  again.resume()
  assert again.port == letIn.port and phone.ask("/trials/NORTH%201/collect")[0].status == 200
  assert again.linkTo("NORTH 1").seenAt == now[0] and again.linkTo("SOUTH-1") is None
  now[0] += datetime.timedelta(days=1)
  assert again.open("NORTH 1", 30).token == link.token
  now[0] += datetime.timedelta(days=29)
  assert phone.ask("/trials/NORTH%201/collect")[0].status == 200 and again.tidy()
  now[0] += datetime.timedelta(days=1)
  assert phone.ask("/trials/NORTH%201/collect")[0].status == 403 and not again.tidy()
  with pytest.raises(OSError):
    phone.ask("/trials/NORTH%201/collect")
  assert json.loads((tmp_path / "phones.json").read_text(encoding="utf-8")) == {"port": letIn.port, "links": []}
  with pytest.raises(ValueError, match="1, 7, 30 days, not 365"):
    again.open("NORTH 1", 365)


def testAPortTakenByAnotherProgramIsSaidAndNotExchanged(tmp_path, store):
  _, path = store
  letIn = Phones(tmp_path, createApp(path))
  letIn.open("NORTH 1", 7)
  letIn.stop()
  with socket.socket() as other:
    other.bind(("127.0.0.1", letIn.port))
    other.listen()
    again = Phones(tmp_path, createApp(path))
    again.resume()
    assert str(letIn.port) in again.problem
    with pytest.raises(PhoneError, match=str(letIn.port)):
      again.open("SOUTH-1", 1)
  again.open("SOUTH-1", 1)
  assert again.problem is None and again.linkTo("NORTH 1") is not None
  again.stop()


def testTheComputersPageShowsTheCodeAndOpenFurrowStaysWhileALinkIsOpen(tmp_path, store, monkeypatch):
  _, path = store
  monkeypatch.setattr(desktop.webbrowser, "open", lambda address: None)
  folder = tmp_path / "state"
  thread = threading.Thread(target=openDesktop, args=(tmp_path / "trials.db", folder), kwargs={"showPage": False, "idle": 2})
  thread.start()
  while (told := Running(folder).read()) is None:
    assert thread.is_alive()
    time.sleep(0.05)
  base = f"http://127.0.0.1:{told['port']}"
  page = lambda address, data=None: urllib.request.urlopen(base + address, None if data is None else urllib.parse.urlencode(data).encode()).read().decode("utf-8")
  assert 'href="/trials/SOUTH-1/phone"' in page("/trials/SOUTH-1")
  assert "Let phones in" in page("/trials/SOUTH-1/phone") and "<svg" not in page("/trials/SOUTH-1/phone")
  opened = page("/trials/SOUTH-1/phone", {"days": 1})
  [port] = set(re.findall(r"http://192\.168\.137\.1:(\d+)/phone/", opened))
  token = re.search(r"/phone/([\w-]{24})", opened)[1]
  assert opened.count("<svg") == 2 and opened.index("192.168.137.1") < opened.index("10.1.2.3") and "No phone has come yet" in opened
  phone = Phone(int(port))
  phone.ask(phone.ask(f"/phone/{token}")[0].headers["Location"])
  assert "A phone was last here" in page("/trials/SOUTH-1/phone")
  time.sleep(4)
  assert thread.is_alive()
  page("/trials/SOUTH-1/phone", {"close": "yes"})
  thread.join(15)
  assert not thread.is_alive() and not stopDesktop(folder)


def testServedForMoreThanOnePersonThereAreNoPhoneLinks(store):
  _, path = store
  client = createApp(path).test_client()
  assert client.get("/trials/NORTH 1/phone").status_code == 404 and "/phone" not in client.get("/trials/NORTH 1").get_data(as_text=True)
