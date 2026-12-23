# SPDX-License-Identifier: Apache-2.0
"""Moving a trial between two OpenFurrow stores through the API: sending it, fetching it, and merging values."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass
from urllib.parse import quote, urlencode, urlparse

from openfurrow.exchange import readBundle
from openfurrow.merge import MergeReport
from openfurrow.store.database import StoreError

tokenVariable = "OPENFURROW_TOKEN"
_prefix = "/api/v1"
_local = ("localhost", "127.0.0.1", "::1")


class _StaysHere(urllib.request.HTTPRedirectHandler):
  """A redirect would carry the token to wherever it points."""

  def redirect_request(self, request, stream, code, message, headers, newAddress):
    return None


_opener = urllib.request.build_opener(_StaysHere)


@dataclass(frozen=True)
class Moved:
  """What a send or a fetch did: the trial, the server, its content hash, and whether anything was carried."""

  trialCode: str
  server: str
  contentHash: str
  carried: bool


class Server:
  """Another OpenFurrow, spoken to through its API."""

  def __init__(self, address: str, token: str | None) -> None:
    parsed = urlparse(address)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
      raise StoreError(f"'{address}' is not a server's address, such as https://trials.example.edu")
    if parsed.scheme == "http" and token and parsed.hostname not in _local:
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

  def bundleOf(self, trialCode: str) -> bytes:
    """The trial's bundle as the server writes it."""
    if self.hashOf(trialCode) is None:
      raise StoreError(f"{self.address} has no trial '{trialCode}' that you may see")
    status, content = self.ask("GET", f"/trials/{quote(trialCode, safe='')}/bundle")
    if status != 200:
      raise self.refuse(status, content)
    return content


def needsAToken(address: str) -> bool:
  """Whether a token has to be given: a server on this machine without sign-in takes none."""
  return urlparse(address).hostname not in _local


def sendTrial(workspace, trialCode: str, server: Server, place: str | None = None) -> Moved:
  """Send a trial of this store to the server, refusing where it holds another trial of the same code."""
  own = workspace.contentHashFor(trialCode)
  there = server.hashOf(trialCode)
  if there == own:
    return Moved(trialCode, server.address, own, False)
  if there is not None:
    raise StoreError(f"{server.address} has another '{trialCode}' ({there[:12]}, here {own[:12]}); nothing was sent. Fetch it into another store and compare, or give "
                     "one of them another code")
  status, content = server.ask("POST", "/bundles" + (f"?{urlencode({'place': place})}" if place else ""), workspace.bundleFor(trialCode), "application/zip")
  if status != 201:
    raise server.refuse(status, content)
  if json.loads(content)["contentHash"] != own:
    raise StoreError(f"{server.address} took the trial and has another content hash for it; compare before you rely on it")
  return Moved(trialCode, server.address, own, True)


def fetchTrial(workspace, trialCode: str, server: Server, place: str | None = None) -> Moved:
  """Fetch a trial from the server into this store, refusing where this store holds another trial of the same code."""
  there = server.hashOf(trialCode)
  if there is None:
    raise StoreError(f"{server.address} has no trial '{trialCode}' that you may see")
  if trialCode in {code for code, _ in workspace.listTrials()}:
    own = workspace.contentHashFor(trialCode)
    if own != there:
      raise StoreError(f"this store has another '{trialCode}' ({own[:12]}, there {there[:12]}); nothing was fetched")
    return Moved(trialCode, server.address, own, False)
  workspace.addBundle(server.bundleOf(trialCode), place)
  if workspace.contentHashFor(trialCode) != there:
    raise StoreError("the trial was fetched and has another content hash here; compare before you rely on it")
  return Moved(trialCode, server.address, there, True)


def mergeFrom(workspace, trialCode: str, content: bytes, fromWhere: str) -> MergeReport:
  """Merge the values of the same trial from a bundle, whether it came from a server or from a file."""
  document, _, _, _ = readBundle(content, workspace.maximumFileBytes)
  return workspace.mergeValues(trialCode, document, fromWhere)
