# SPDX-License-Identifier: Apache-2.0
"""Depositing a trial's dataset with a repository that gives it a DOI: the four calls Zenodo's API takes, what is kept of them, and what is refused."""

import hashlib
import io
import json
import zipfile

import pytest

from analysisDocuments import kinds
from openfurrow.identity import Actor
from openfurrow.retention import RetentionError
from openfurrow.interop.dataset import DatasetFacts
from openfurrow.interop.deposit import DepositError, DepositTarget, depositDataset, tokenVariable, zenodoMetadata
from openfurrow.service import createApp
from openfurrow.workspace import Workspace
from storeHelpers import standardStudy

facts = DatasetFacts.model_validate({
  "title": "Seed treatments of wheat, 2026", "description": "Four seed treatments in four blocks, yield and severity.",
  "creators": [{"name": "Director, A", "orcid": "0000-0002-1825-0097", "affiliation": "A university"}],
  "licence": "CC-BY-4.0", "keywords": ["wheat", "seed treatment"], "publishedOn": "2026-09-01", "funding": "Nobody"})


class Repository:
  """A repository that answers as Zenodo's API does, and remembers what it was sent."""

  def __init__(self, failAt: str | None = None, answer: dict | None = None) -> None:
    self.failAt, self.answer, self.sent = failAt, answer, []

  def send(self, method, url, body, headers):
    self.sent.append((method, url, body, headers))
    if self.failAt and self.failAt in url and not (self.failAt == "depositions" and url.endswith("publish")):
      return 403, b'{"message": "no token of mine"}'
    if method == "POST" and url.endswith("/api/deposit/depositions"):
      return 201, json.dumps({"id": 4711, "links": {"bucket": "https://files.example/bucket/abc"}}).encode()
    if method == "PUT" and "/bucket/" in url:
      return 201, json.dumps({"checksum": "md5:whatever", "size": len(body)}).encode()
    if method == "PUT" and "/api/deposit/depositions/" in url:
      return 200, json.dumps({"id": 4711, "metadata": json.loads(body)["metadata"]}).encode()
    if method == "POST" and url.endswith("/actions/publish"):
      return 202, json.dumps(self.answer if self.answer is not None else {
        "id": 4711, "doi": "10.5072/zenodo.4711", "links": {"record_html": "https://sandbox.zenodo.org/record/4711"}}).encode()
    return 404, b'{"message": "no such thing"}'


def study(location):
  store = Workspace.create(location, Actor.operator("test"))
  trialCode = store.addDocument(kinds["blocks"](), standardStudy(store))
  return store, trialCode


def testTheFourCallsAreMadeInOrderAndWhatComesBackIsKept(newStore):
  store, trialCode = study(newStore("deposit"))
  repository = Repository()
  held = store.depositDataset(trialCode, facts, DepositTarget.zenodoSandbox, repository, token="aToken")
  assert [(method, url.split("sandbox.zenodo.org")[-1] if "zenodo" in url else url) for method, url, _, _ in repository.sent] == [
    ("POST", "/api/deposit/depositions"),
    ("PUT", "https://files.example/bucket/abc/KIT-1.zip"),
    ("PUT", "/api/deposit/depositions/4711"),
    ("POST", "/api/deposit/depositions/4711/actions/publish")]
  assert all(one[3]["Authorization"] == "Bearer aToken" for one in repository.sent), "every call carries the token and nothing else does"
  archive = repository.sent[1][2]
  assert held.archiveSha256 == hashlib.sha256(archive).hexdigest() and held.sizeBytes == len(archive)
  assert held.doi == "10.5072/zenodo.4711" and held.recordURL.endswith("/record/4711") and held.depositionID == "4711"
  assert (held.depositedBy.kind.value, held.target) == ("operator", DepositTarget.zenodoSandbox)
  with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
    assert "SHA256SUMS" in bundle.namelist() and any(name.endswith("ro-crate-metadata.json") for name in bundle.namelist())
  assert [one.doi for one in store.deposits(trialCode)] == ["10.5072/zenodo.4711"]
  [event] = [one for one in store.auditEvents(limit=100) if one.action == "dataset.deposit"]
  assert event.detail["doi"] == held.doi and event.detail["sha256"] == held.archiveSha256
  store.close()


def testWhatTheDatasetSaysOfItselfIsWhatTheRepositoryIsTold():
  held = zenodoMetadata(facts, "KIT-1")
  assert held["upload_type"] == "dataset" and held["access_right"] == "open" and held["license"] == "cc-by-4.0"
  assert held["title"] == facts.title and held["publication_date"] == "2026-09-01" and held["notes"] == "Nobody"
  assert held["creators"] == [{"name": "Director, A", "orcid": "0000-0002-1825-0097", "affiliation": "A university"}]
  assert held["keywords"] == ["wheat", "seed treatment", "KIT-1"], "the trial's code is a keyword, so the record can be found by it"


@pytest.mark.parametrize(("failAt", "message"), [
  ("api/deposit/depositions", "opening a deposition: the repository answered 403"),
  ("bucket", "sending the archive: the repository answered 403"),
])
def testARepositoryThatRefusesIsSaidPlainly(failAt, message, newStore):
  store, trialCode = study(newStore("deposit"))
  with pytest.raises(DepositError, match=message):
    store.depositDataset(trialCode, facts, DepositTarget.zenodoSandbox, Repository(failAt=failAt), token="aToken")
  assert store.deposits(trialCode) == [], "nothing is kept of a deposit that was not made"
  store.close()


def testAnAnswerWithoutADOIIsNoDeposit(newStore):
  store, trialCode = study(newStore("deposit"))
  with pytest.raises(DepositError, match="gave no DOI and record"):
    store.depositDataset(trialCode, facts, DepositTarget.zenodoSandbox, Repository(answer={"id": 4711, "links": {}}), token="aToken")
  store.close()


def testWithoutATokenNothingIsSent(newStore, monkeypatch):
  store, trialCode = study(newStore("deposit"))
  monkeypatch.delenv(tokenVariable, raising=False)
  repository = Repository()
  with pytest.raises(DepositError, match=f"the environment variable {tokenVariable}"):
    store.depositDataset(trialCode, facts, DepositTarget.zenodoSandbox, repository)
  assert repository.sent == []
  monkeypatch.setenv(tokenVariable, "fromTheEnvironment")
  held = store.depositDataset(trialCode, facts, DepositTarget.zenodoSandbox, repository)
  assert held.doi and repository.sent[0][3]["Authorization"] == "Bearer fromTheEnvironment"
  store.close()


def testTheLiveRepositoryAndItsSandboxAreTheSameAPIAtTwoAddresses():
  assert DepositTarget.zenodo.address == "https://zenodo.org" and DepositTarget.zenodoSandbox.address == "https://sandbox.zenodo.org"
  repository = Repository()
  depositDataset(DepositTarget.zenodo, "t", "a.zip", b"bytes", {}, repository)
  assert repository.sent[0][1] == "https://zenodo.org/api/deposit/depositions"
  other = Repository()
  depositDataset(DepositTarget.zenodo, "t", "a.zip", b"bytes", {}, other, address="https://repository.example/")
  assert other.sent[0][1] == "https://repository.example/api/deposit/depositions", "another repository that answers the same way is given by its address"


def testTheReportAndThePageNameTheDOI(newStore):
  location = newStore("deposit")
  store, trialCode = study(location)
  store.depositDataset(trialCode, facts, DepositTarget.zenodoSandbox, Repository(), token="aToken")
  report = store.buildReport(trialCode)
  assert "- Deposited as: 10.5072/zenodo.4711 (https://sandbox.zenodo.org/record/4711)" in report
  client = createApp(location).test_client()
  page = client.get(f"/trials/{trialCode}/dataset").get_data(as_text=True)
  assert "10.5072/zenodo.4711" in page and "Deposit it and get a DOI" in page and tokenVariable in page
  store.close()


def testADepositedTrialIsNotDeleted(newStore):
  """A DOI names the trial for good; deleting it would leave the record it points at empty."""
  store, trialCode = study(newStore("deposit"))
  store.depositDataset(trialCode, facts, DepositTarget.zenodoSandbox, Repository(), token="aToken")
  with pytest.raises(RetentionError, match="is deposited under 10.5072/zenodo.4711, which names it for good"):
    store.deleteTrial(trialCode)
  assert [code for code, _ in store.listTrials()] == [trialCode]
  store.close()
