# SPDX-License-Identifier: Apache-2.0
"""A trial's field page for phones on this computer's network, behind a link, while OpenFurrow runs for one person."""

from __future__ import annotations

import contextlib
import datetime
import json
import logging
import os
import re
import secrets
import socket
import threading
from dataclasses import dataclass
from ipaddress import ip_address
from pathlib import Path

from flask import Flask, Request, redirect

from openfurrow.service.runner import ServiceError, WebServer, listen
from openfurrow.service.site import phoneMark

ports = range(8440, 8450)
listenAddress = "0.0.0.0"
hotspotAddress = "192.168.137.1"
linkDays = (1, 7, 30)
_cookie = "openfurrowPhone"
_fieldPage = re.compile(r"/trials/([^/]+)/collect(/data|/values|/photo|/note)?")
log = logging.getLogger("openfurrow.phones")


class PhoneError(RuntimeError):
  """The field page cannot be shown to phones."""


@dataclass
class PhoneLink:
  """The way in for phones to one trial's field page, and when one was last there."""

  trialCode: str
  token: str
  endsAt: datetime.datetime
  seenAt: datetime.datetime | None = None


def networkAddresses() -> list[str]:
  """This computer's IPv4 addresses on its networks: that of its own hotspot first, then the one its traffic leaves by."""
  found = []
  with contextlib.suppress(OSError), socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
    # Connecting a datagram socket sends nothing; it asks which way a packet would go.
    probe.connect(("192.0.2.1", 9))
    found.append(probe.getsockname()[0])
  with contextlib.suppress(OSError):
    found += [one[4][0] for one in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)]
  usable = [one for one in dict.fromkeys(found) if not (ip_address(one).is_loopback or ip_address(one).is_link_local)]
  return sorted(usable, key=lambda one: one != hotspotAddress)


class Phones:
  """The links that are open, kept in a file so that they outlast a restart, and the server that answers them and nothing else."""

  def __init__(self, folder: Path, application: Flask, clock=lambda: datetime.datetime.now(datetime.UTC)) -> None:
    self.path, self.application, self._clock = folder / "phones.json", application, clock
    self._lock = threading.RLock()
    self._server: WebServer | None = None
    self.port: int | None = None
    self.problem: str | None = None
    self._links: dict[str, PhoneLink] = {}
    if self.path.exists():
      told = json.loads(self.path.read_text(encoding="utf-8"))
      self.port = told["port"]
      self._links = {one["trialCode"]: PhoneLink(one["trialCode"], one["token"], datetime.datetime.fromisoformat(one["endsAt"])) for one in told["links"]}

  def resume(self) -> None:
    """Answer again on the links a run before this one left open."""
    with self._lock:
      self.tidy()
      if self._links:
        try:
          self._serve()
        except PhoneError as error:
          self.problem = str(error)
          log.error("the field page is not shown to phones: %s", error)

  def linkTo(self, trialCode: str) -> PhoneLink | None:
    with self._lock:
      self.tidy()
      return self._links.get(trialCode)

  def open(self, trialCode: str, days: int) -> PhoneLink:
    """Let phones in to one trial's field page for some days; a link that is open already goes on with its code."""
    if days not in linkDays:
      raise ValueError(f"a link for phones is open {', '.join(map(str, linkDays))} days, not {days}")
    with self._lock:
      self._serve()
      held = self._links.get(trialCode)
      link = PhoneLink(trialCode, held.token if held else secrets.token_urlsafe(18), self._clock() + datetime.timedelta(days=days))
      self._links[trialCode] = link
      self._write()
      return link

  def close(self, trialCode: str) -> None:
    with self._lock:
      if self._links.pop(trialCode, None) is not None:
        self._write()
      self.tidy()

  def tidy(self) -> bool:
    """Drop the links that have ended, stop answering when none is left, and say whether any is."""
    with self._lock:
      now = self._clock()
      ended = [code for code, link in self._links.items() if link.endsAt <= now]
      for code in ended:
        del self._links[code]
      if ended:
        self._write()
      if not self._links:
        self.stop()
      return bool(self._links)

  def stop(self) -> None:
    with self._lock:
      server, self._server = self._server, None
    if server is not None:
      server.stop()

  def addressesOf(self, link: PhoneLink) -> list[str]:
    return [f"http://{address}:{self.port}/phone/{link.token}" for address in networkAddresses()]

  def _serve(self) -> None:
    if self._server is not None:
      return
    # A phone keeps its values under the address it opened, so the port once used is the only one tried.
    for port in ports if self.port is None else [self.port]:
      try:
        listener = listen(listenAddress, port)
        break
      except ServiceError as error:
        refused = error
    else:
      raise PhoneError(str(refused))
    self.port, self.problem = port, None
    self._server = WebServer(listener, self._answer, 6, None)
    threading.Thread(target=self._server.run, daemon=True).start()
    log.info("the field page is open to phones on port %s", port)

  def _write(self) -> None:
    text = json.dumps({"port": self.port, "links": [
      {"trialCode": one.trialCode, "token": one.token, "endsAt": one.endsAt.isoformat()} for one in self._links.values()]})
    fresh = self.path.with_suffix(".new")
    with open(os.open(fresh, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as handle:
      handle.write(text)
    fresh.replace(self.path)

  def _linkFor(self, token: str | None) -> PhoneLink | None:
    with self._lock:
      now = self._clock()
      return next((one for one in self._links.values() if one.endsAt > now and secrets.compare_digest(one.token.encode(), (token or "").encode())), None)

  def _answer(self, environ, startResponse):
    """Pass on what the field page of a link's trial is made of; everything else ends at the page that says so."""
    request, link = Request(environ), None
    reading = request.method in ("GET", "HEAD")
    if reading and (request.path.startswith("/static/") or request.path == "/collectWorker.js"):
      environ[phoneMark] = True
      return self.application(environ, startResponse)
    if reading and request.path.startswith("/phone/"):
      link = self._linkFor(request.path.removeprefix("/phone/"))
      if link is not None:
        return self._letIn(link)(environ, startResponse)
    asked = _fieldPage.fullmatch(request.path)
    if asked and reading == (asked[2] in (None, "/data")):
      link = self._linkFor(request.cookies.get(_cookie))
      if link is not None and link.trialCode == asked[1]:
        link.seenAt = self._clock()
        environ[phoneMark] = True
        return self.application(environ, startResponse)
    environ |= {"PATH_INFO": "/phoneEnded", "REQUEST_METHOD": "GET", "QUERY_STRING": "", phoneMark: True}
    return self.application(environ, startResponse)

  def _letIn(self, link: PhoneLink):
    trial = self.application.url_map.bind("").build("web.trial", {"trialCode": link.trialCode})
    # Each scan opens an address of its own, so that it never shows the page as a browser kept it.
    response = redirect(f"{trial}/collect?opened={secrets.token_hex(4)}")
    response.set_cookie(_cookie, link.token, max_age=int((link.endsAt - self._clock()).total_seconds()), path=trial, httponly=True, samesite="Lax")
    response.headers["Cache-Control"] = "no-store"
    return response
