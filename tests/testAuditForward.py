# SPDX-License-Identifier: Apache-2.0
"""Where a change came from, for as long as a setting says, and the audit log sent on to the institution's own."""

import datetime
import json
import logging
import socket
import ssl
import threading

import pytest
from pydantic import ValidationError

import testInvitations
from openfurrow.identity import Actor
from openfurrow.service import createApp
from openfurrow.store.audit import AuditEvent
from openfurrow.tasks.auditForward import AuditForwardParameters, auditForward, syslogMessage
from openfurrow.tasks.model import RunContext
from openIDConnectStandIn import loopbackCertificates
from testHandOver import browserOf, origin
from testInvitations import acting, password

clock, location, store = testInvitations.clock, testInvitations.location, testInvitations.store


def addressesIn(store, scope="server"):
  return {(event.action, event.actorName or event.detail.get("userName")): event.address for event in reversed(store.auditEvents(scope))}


def testAddressesAreKeptOnlyWhereASettingSaysSoAndGoWithIt(store, location):
  browserOf(location, "max")
  assert set(addressesIn(store).values()) == {None}
  store.setSetting("server", "audit.addresses", True)
  client = createApp(location).test_client()
  client.post("/signin", data={"userName": "max", "password": "wrong"}, headers=origin, environ_base={"REMOTE_ADDR": "203.0.113.7"})
  client.post("/signin", data={"userName": "max", "password": password}, headers=origin, environ_base={"REMOTE_ADDR": "203.0.113.8"})
  client.post("/trials/KIT-1/hand-over", data={"userName": "sam", "roleCode": ""}, headers=origin, environ_base={"REMOTE_ADDR": "203.0.113.8"})
  held = addressesIn(store)
  assert (held["signIn.refused", "max"], held["signIn", "max"], held["trial.handOver", "max"]) == ("203.0.113.7", "203.0.113.8", "203.0.113.8")
  assert held["setting.set", None] is None, "the command line has no address"
  assert set(addressesIn(store, "trial:KIT-1").values()) == {None}, "whoever looks after one trial does not see where people are"
  page = browserOf(location, "ada").get("/administration/audit").get_data(as_text=True)
  assert "203.0.113.7" in page and ">Address<" in page
  store.setSetting("server", "audit.addresses", False)
  assert set(addressesIn(store).values()) == {None} and "signIn.refused" in {event.action for event in store.auditEvents()}, "the events stay"


def testAnAddressGoesAfterItsDays(store, location, clock):
  store.setSetting("server", "audit.addresses", True)
  store.setSetting("server", "audit.addressDays", 30)
  from openfurrow.store.audit import Origin, origin as from_
  token = from_.set(Origin("198.51.100.4", 30))
  try:
    acting(store, "max").handOver("KIT-1", "max")
    clock.moment += datetime.timedelta(days=29)
    acting(store, "ada").handOver("KIT-1", "ada")
    assert {event.address for event in store.auditEvents() if event.action == "trial.handOver"} == {"198.51.100.4"}
    clock.moment += datetime.timedelta(days=2)
    store.handOver("OTHER", "ada")
  finally:
    from_.reset(token)
  told = [event.address for event in store.auditEvents() if event.action == "trial.handOver"]
  assert told == ["198.51.100.4", "198.51.100.4", None]


def ran(store, name, **parameters):
  if name not in {task.name for task in store.tasks()}:
    store.createTask(name, "auditForward", parameters)
  context = RunContext(runID=1, taskName=name, workspace=store.actingAs(Actor.scheduler(name)), logger=logging.getLogger("test"))
  return auditForward.run(context, AuditForwardParameters(**parameters))


def testEveryEventGoesToTheFileOnceInOrder(store, tmp_path):
  file = str(tmp_path / "audit.jsonl")
  first = ran(store, "toFile", to="file", file=file)
  lines = [json.loads(line) for line in open(file, encoding="utf-8")]
  assert first == f"{len(lines)} events sent to {file}" and [line["eventID"] for line in lines] == sorted(event.eventID for event in store.auditEvents())
  assert lines[-1]["action"] == "task.create" and AuditEvent.model_validate(lines[-1]) == store.auditEvents(limit=1)[0]
  assert ran(store, "toFile", to="file", file=file) == f"0 events sent to {file}"
  store.handOver("KIT-1", "max", 'He said "go"\nand went')
  ran(store, "toFile", to="file", file=file)
  more = open(file, encoding="utf-8").read().splitlines()
  assert len(more) == len(lines) + 1 and json.loads(more[-1])["detail"]["note"] == 'He said "go"\nand went'


def testAMessageIsAsTheStandardHasIt():
  event = AuditEvent(eventID=7, at="2026-05-04T08:00:00Z", actorKind="everyone", actorName=None, surface="web", action="signIn.refused", scope="server", detail={"userName": "ñandú"})
  head, _, body = syslogMessage(event, "host").partition(b" - \xef\xbb\xbf")
  assert head == b"<108>1 2026-05-04T08:00:00Z host openfurrow - signIn.refused" and json.loads(body)["detail"] == {"userName": "ñandú"}
  assert syslogMessage(event.model_copy(update={"action": "trial.add"}), "host").startswith(b"<110>1 ")


def framed(data):
  found = []
  while data:
    length, _, rest = data.partition(b" ")
    found.append(rest[:int(length)])
    data = rest[int(length):]
  return found


def listening(context=None):
  """A server of one connection on this machine: its port, and what it was sent."""
  listener, held = socket.create_server(("127.0.0.1", 0)), []

  def serve():
    connection, _ = listener.accept()
    with (context.wrap_socket(connection, server_side=True) if context else connection) as one:
      while part := one.recv(65536):
        held.append(part)
  thread = threading.Thread(target=serve, daemon=True)
  thread.start()
  # The wait is long because it is only there to stop a hung test: the thread ends as soon as the forwarder closes,
  # and a short wait makes the test fail on a machine that is merely busy.
  return listener.getsockname()[1], lambda: (thread.join(60), listener.close(), b"".join(held))[2]


def testOverTCPAndTLSNothingIsLostOrRunTogether(store, tmp_path):
  authority, certificate, key = loopbackCertificates(tmp_path)
  secure = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
  secure.load_cert_chain(certificate, key)
  for name, context, more in (("overTCP", None, {"to": "tcp", "host": "127.0.0.1"}), ("overTLS", secure, {"to": "tls", "host": "127.0.0.1", "certificateAuthority": str(authority)})):
    port, received = listening(context)
    ran(store, name, port=port, **more)
    messages = framed(received())
    identifiers = [json.loads(message.partition(b"\xef\xbb\xbf")[2])["eventID"] for message in messages]
    assert identifiers == sorted(event.eventID for event in store.auditEvents())


def testWhatCouldNotBeSentIsSentTheNextTime(store):
  with socket.socket() as closed:
    closed.bind(("127.0.0.1", 0))
    port = closed.getsockname()[1]
  store.createTask("overTCP", "auditForward", {"to": "tcp", "host": "127.0.0.1", "port": port})
  with pytest.raises(OSError):
    ran(store, "overTCP", to="tcp", host="127.0.0.1", port=port)
  assert len(store.eventsToForward("overTCP", 1000)) == len(store.auditEvents(limit=1000))


def testOverUDPAnEventTooLargeForADatagramSaysSo(store):
  with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as receiver:
    receiver.bind(("127.0.0.1", 0))
    receiver.settimeout(10)
    store.handOver("KIT-1", "max", "x" * 20000)
    ran(store, "overUDP", to="udp", host="127.0.0.1", port=receiver.getsockname()[1])
    messages = [receiver.recv(65536) for _ in store.auditEvents(limit=1000)]
  assert all(len(message) < 8192 for message in messages) and sum(b"do not fit a datagram" in message for message in messages) == 1


@pytest.mark.parametrize("given", [{"to": "file"}, {"to": "file", "file": "a", "host": "b"}, {"to": "tcp"}, {"to": "udp", "host": "a", "certificateAuthority": "b"}, {"to": "mail"}])
def testParametersThatDoNotGoTogetherAreRefused(given):
  with pytest.raises(ValidationError):
    AuditForwardParameters(**given)
