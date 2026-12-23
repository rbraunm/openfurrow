# SPDX-License-Identifier: Apache-2.0
"""Depositing a trial's dataset with a repository that gives it a DOI.

Zenodo's API, which Zenodo's own sandbox answers the same way, takes a deposition in four steps: open one, put the archive in its bucket, say what it is, and
publish it. What comes back is a DOI and the address of the record, and those are kept with the trial beside the archive's own checksum, so that the deposit
can be shown afterwards to be of exactly the bytes the store held. Nothing here holds a token: it is read from the environment when a deposit is made, as the
secrets of an identity provider are.
"""

from __future__ import annotations

import datetime
import json
import ssl
import urllib.error
import urllib.request
from enum import Enum
from typing import Any, Protocol

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from openfurrow.interop.dataset import DatasetFacts
from openfurrow.received import Importer

tokenVariable = "OPENFURROW_DEPOSIT_TOKEN"
_timeoutSeconds = 60.0


class DepositError(ValueError):
  """A deposit that could not be made, or an answer that cannot be believed."""


class DepositTarget(str, Enum):
  """Where a dataset is deposited; the sandbox answers as the live repository does, for a trial run of the whole thing."""

  zenodo = "zenodo"
  zenodoSandbox = "zenodoSandbox"

  @property
  def address(self) -> str:
    return "https://zenodo.org" if self is DepositTarget.zenodo else "https://sandbox.zenodo.org"


class DepositRecord(BaseModel):
  """What a repository gave back, kept with the trial: the DOI, where the record is, and the checksum of what was sent."""

  model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

  target: DepositTarget
  depositionID: str = Field(min_length=1)
  doi: str = Field(min_length=1)
  recordURL: str = Field(min_length=1)
  archiveSha256: str = Field(pattern=r"[0-9a-f]{64}")
  sizeBytes: int = Field(gt=0)
  depositedBy: Importer
  depositedAt: AwareDatetime


class Exchange(Protocol):
  """One request and its answer; the live one speaks to the repository, and a test's speaks to itself."""

  def send(self, method: str, url: str, body: bytes | None, headers: dict[str, str]) -> tuple[int, bytes]: ...


class HTTPSExchange:
  """Requests over HTTPS, with the certificate and host checks a secure context makes."""

  def __init__(self, context: ssl.SSLContext | None = None, timeoutSeconds: float = _timeoutSeconds) -> None:
    self.context = context or ssl.create_default_context()
    self.timeoutSeconds = timeoutSeconds

  def send(self, method: str, url: str, body: bytes | None, headers: dict[str, str]) -> tuple[int, bytes]:
    request = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
      with urllib.request.urlopen(request, timeout=self.timeoutSeconds, context=self.context) as answer:
        return answer.status, answer.read()
    except urllib.error.HTTPError as failure:
      return failure.code, failure.read()
    except (urllib.error.URLError, TimeoutError, ssl.SSLError) as failure:
      raise DepositError(f"{url} could not be reached: {failure}") from failure


def zenodoMetadata(facts: DatasetFacts, trialCode: str, title: str | None = None) -> dict[str, Any]:
  """What the dataset is, in the words Zenodo's deposition metadata uses."""
  creators = [{"name": one.name} | ({"orcid": one.orcid} if one.orcid else {}) | ({"affiliation": one.affiliation} if one.affiliation else {})
              for one in facts.creators]
  held: dict[str, Any] = {
    "upload_type": "dataset",
    "title": title or facts.title,
    "description": facts.description,
    "creators": creators,
    "publication_date": facts.publishedOn.isoformat(),
    "license": facts.licence.value.lower(),
    "keywords": [*facts.keywords, trialCode],
    "access_right": "open",
  }
  if facts.funding:
    held["notes"] = facts.funding
  return held


def _answered(status: int, body: bytes, what: str) -> dict[str, Any]:
  if status not in (200, 201, 202):
    raise DepositError(f"{what}: the repository answered {status} with {body[:400].decode('utf-8', 'replace')}")
  try:
    held = json.loads(body)
  except json.JSONDecodeError as error:
    raise DepositError(f"{what}: the repository's answer is no JSON ({body[:200].decode('utf-8', 'replace')})") from error
  if not isinstance(held, dict):
    raise DepositError(f"{what}: the repository answered with {type(held).__name__}, not a record")
  return held


def depositDataset(
  target: DepositTarget, token: str, fileName: str, archive: bytes, metadata: dict[str, Any], exchange: Exchange, address: str | None = None,
) -> tuple[str, str, str]:
  """Open a deposition, put the archive in it, say what it is and publish it; the deposition's number, the DOI and the record's address."""
  base = (address or target.address).rstrip("/")
  authorization = {"Authorization": f"Bearer {token}"}
  opened = _answered(*exchange.send("POST", f"{base}/api/deposit/depositions", b"{}", authorization | {"Content-Type": "application/json"}),
                     "opening a deposition")
  number = str(opened.get("id") or "")
  bucket = (opened.get("links") or {}).get("bucket")
  if not number or not bucket:
    raise DepositError(f"opening a deposition: the repository gave no number and bucket, only {sorted(opened)}")
  _answered(*exchange.send("PUT", f"{bucket}/{fileName}", archive, authorization | {"Content-Type": "application/octet-stream"}), "sending the archive")
  _answered(*exchange.send("PUT", f"{base}/api/deposit/depositions/{number}", json.dumps({"metadata": metadata}).encode("utf-8"),
                           authorization | {"Content-Type": "application/json"}), "saying what the dataset is")
  published = _answered(*exchange.send("POST", f"{base}/api/deposit/depositions/{number}/actions/publish", None, authorization), "publishing the deposition")
  doi = published.get("doi") or (published.get("metadata") or {}).get("doi")
  record = (published.get("links") or {}).get("record_html") or (published.get("links") or {}).get("record")
  if not doi or not record:
    raise DepositError(f"publishing the deposition: the repository gave no DOI and record, only {sorted(published)}")
  return number, str(doi), str(record)


def depositedToday(target: DepositTarget, number: str, doi: str, record: str, archiveSha256: str, sizeBytes: int, by: Importer,
                   at: datetime.datetime) -> DepositRecord:
  """The deposit as it is kept."""
  return DepositRecord(target=target, depositionID=number, doi=doi, recordURL=record, archiveSha256=archiveSha256, sizeBytes=sizeBytes,
                       depositedBy=by, depositedAt=at)
