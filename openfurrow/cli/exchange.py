# SPDX-License-Identifier: Apache-2.0
"""`openfurrow send` and `openfurrow fetch`: a trial from this store to a server's, or back, whole and checked by its content hash."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from urllib.parse import quote, urlencode, urlparse

from openfurrow.cli.setup import secretFromInput
from openfurrow.exchange import readBundle
from openfurrow.identity import Actor
from openfurrow.store.database import StoreError
from openfurrow.workspace import Workspace

tokenVariable = "OPENFURROW_TOKEN"
_prefix = "/api/v1"


def addExchangeCommands(sub) -> None:
  told = f"The server's API token is taken from {tokenVariable}, or asked for; make one on the page of your account there."
  send = sub.add_parser("send", help="send a trial of this store to a server, with its files, history and kept analyses", epilog=told)
  send.add_argument("database")
  send.add_argument("trialCode")
  send.add_argument("server", help="the server's address, such as https://trials.example.edu")
  send.add_argument("--place", help="the place it goes in there")
  send.set_defaults(handler=_commandSend)
  fetch = sub.add_parser("fetch", help="fetch a trial from a server into this store, with its files, history and kept analyses", epilog=told)
  fetch.add_argument("database")
  fetch.add_argument("trialCode")
  fetch.add_argument("server", help="the server's address, such as https://trials.example.edu")
  fetch.add_argument("--place", help="the place it goes in here")
  fetch.set_defaults(handler=_commandFetch)
  merge = sub.add_parser("merge", help="bring in the values of the same trial from a server's store: those this one lacks", epilog=told)
  merge.add_argument("database")
  merge.add_argument("trialCode")
  merge.add_argument("server", nargs="?", help="the server's address, such as https://trials.example.edu")
  merge.add_argument("--bundle", help="a bundle written by 'openfurrow export --bundle' instead of a server, for a store with no network")
  merge.set_defaults(handler=_commandMerge)


class _StaysHere(urllib.request.HTTPRedirectHandler):
  """A redirect would carry the token to wherever it points."""

  def redirect_request(self, request, stream, code, message, headers, newAddress):
    return None


_opener = urllib.request.build_opener(_StaysHere)


class Server:
  """Another OpenFurrow, spoken to through its API."""

  def __init__(self, address: str, token: str | None) -> None:
    parsed = urlparse(address)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
      raise StoreError(f"'{address}' is not a server's address, such as https://trials.example.edu")
    if parsed.scheme == "http" and token and parsed.hostname not in ("localhost", "127.0.0.1", "::1"):
      raise StoreError("a token is not sent over plain HTTP, where others can read it; use the server's https address")
    self.address, self.token = f"{parsed.scheme}://{parsed.netloc}", token

  def ask(self, method: str, path: str, body: bytes | None = None, mediaType: str = "application/json") -> tuple[int, bytes]:
    headers = {"Content-Type": mediaType} | ({"Authorization": f"Bearer {self.token}"} if self.token else {})
    try:
      with _opener.open(urllib.request.Request(self.address + _prefix + path, body, headers, method=method), timeout=300) as answer:
        return answer.status, answer.read()
    except urllib.error.HTTPError as error:
      return error.code, error.read()
    except OSError as error:
      raise StoreError(f"{self.address} cannot be reached: {getattr(error, 'reason', error)}") from error

  def refuse(self, status: int, content: bytes) -> StoreError:
    try:
      reason = json.loads(content)["error"]
    except (ValueError, KeyError, TypeError):
      reason = f"status {status}"
    return StoreError(f"{self.address} refused: {reason}")

  def hashOf(self, trialCode: str) -> str | None:
    """The content hash of a trial there; None when it has none of that code, or none you may see."""
    status, content = self.ask("GET", f"/trials/{quote(trialCode, safe='')}/hash")
    if status == 404:
      return None
    if status != 200:
      raise self.refuse(status, content)
    return json.loads(content)["contentHash"]


def _serverFor(address: str) -> Server:
  # A server without sign-in, which answers on this machine only, takes no token.
  if urlparse(address).hostname in ("localhost", "127.0.0.1", "::1") and not os.environ.get(tokenVariable):
    return Server(address, None)
  return Server(address, os.environ.get(tokenVariable) or secretFromInput("Token: "))


def _commandSend(args) -> int:
  workspace = Workspace.open(args.database, Actor.operator("cli"))
  own = workspace.contentHashFor(args.trialCode)
  server = _serverFor(args.server)
  there = server.hashOf(args.trialCode)
  if there == own:
    print(f"{server.address} has '{args.trialCode}' as it is here already ({own[:12]})")
    return 0
  if there is not None:
    raise StoreError(f"{server.address} has another '{args.trialCode}' ({there[:12]}, here {own[:12]}); nothing was sent. Fetch it into another store and compare, or give "
                     "one of them another code")
  status, content = server.ask("POST", "/bundles" + (f"?{urlencode({'place': args.place})}" if args.place else ""), workspace.bundleFor(args.trialCode), "application/zip")
  if status != 201:
    raise server.refuse(status, content)
  if json.loads(content)["contentHash"] != own:
    raise StoreError(f"{server.address} took the trial and has another content hash for it; compare before you rely on it")
  print(f"Sent '{args.trialCode}' to {server.address}; its content hash there is the one here ({own[:12]})")
  return 0


def _commandMerge(args) -> int:
  workspace = Workspace.open(args.database, Actor.operator("cli"))
  if (args.server is None) == (args.bundle is None):
    raise StoreError("merge takes a server's address or --bundle, not both and not neither")
  if args.bundle is not None:
    with open(args.bundle, "rb") as handle:
      content, fromWhere = handle.read(), os.path.basename(args.bundle)
  else:
    server = _serverFor(args.server)
    if server.hashOf(args.trialCode) is None:
      raise StoreError(f"{server.address} has no trial '{args.trialCode}' that you may see")
    status, content = server.ask("GET", f"/trials/{quote(args.trialCode, safe='')}/bundle")
    if status != 200:
      raise server.refuse(status, content)
    fromWhere = server.address
  document, _, _, _ = readBundle(content, workspace.maximumFileBytes)
  report = workspace.mergeValues(args.trialCode, document, fromWhere)
  print(f"Merged '{args.trialCode}' from {fromWhere}: {report.added} values added, {report.same} already the same, {len(report.disagreements)} disagreed about")
  for one in report.disagreements:
    print(f"  plot {one.plotNumber} {one.assessmentCode}{'' if one.subsample is None else f' subsample {one.subsample}'}: here {one.here!r}, there {one.there!r}")
  if report.deviationsDiffer:
    print("  the two stores record different deviations; those are not merged")
  print(f"Content hash here is now {workspace.contentHashFor(args.trialCode)[:12]}")
  return 0 if report.settled else 1


def _commandFetch(args) -> int:
  workspace = Workspace.create(args.database, Actor.operator("cli"))
  server = _serverFor(args.server)
  there = server.hashOf(args.trialCode)
  if there is None:
    raise StoreError(f"{server.address} has no trial '{args.trialCode}' that you may see")
  if args.trialCode in {code for code, _ in workspace.listTrials()}:
    own = workspace.contentHashFor(args.trialCode)
    if own != there:
      raise StoreError(f"this store has another '{args.trialCode}' ({own[:12]}, there {there[:12]}); nothing was fetched")
    print(f"This store has '{args.trialCode}' as it is there already ({own[:12]})")
    return 0
  status, content = server.ask("GET", f"/trials/{quote(args.trialCode, safe='')}/bundle")
  if status != 200:
    raise server.refuse(status, content)
  workspace.addBundle(content, args.place)
  if workspace.contentHashFor(args.trialCode) != there:
    raise StoreError("the trial was fetched and has another content hash here; compare before you rely on it")
  print(f"Fetched '{args.trialCode}' from {server.address}; its content hash here is the one there ({there[:12]})")
  return 0
