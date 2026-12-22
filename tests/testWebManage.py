# SPDX-License-Identifier: Apache-2.0
"""Tests for browsing, verifying, and deleting trials in the web UI (D4)."""


import pytest

from openfurrow import TrialPackage, Workspace, schemaVersion
from openfurrow.service import createApp
from storeHelpers import standardStudyAt

_packageDict = {
  "schemaVersion": schemaVersion,
  "trial": {"trialCode": "D4-1", "title": "Barley trial", "crop": "Barley",
            "season": "2025", "site": "North Field", "objective": "Compare programs"},
  "treatments": [{"treatmentCode": code, "name": f"Treatment {code}"} for code in ["A", "B"]],
  "design": {"designType": "rcbd", "replications": 3, "randomizationMethod": "sha256FisherYates1", "randomizationSeed": 7},
  "ratings": [
    {"ratingCode": "YIELD", "name": "Yield", "dataType": "numeric", "minValue": 0}
  ],
  "assessments": [
    {"assessmentCode": "YIELD", "ratingCode": "YIELD"}
  ],
}


@pytest.fixture
def databasePath(tmp_path, newStore):
  path = newStore("trials")
  Workspace.create(path).addPackage(TrialPackage.model_validate(_packageDict), standardStudyAt(path))
  return path


@pytest.fixture
def client(databasePath):
  return createApp(databasePath).test_client()


@pytest.fixture
def workspace(databasePath):
  return Workspace.open(databasePath)


def _text(response):
  return response.get_data(as_text=True)


def testVerifyShowsPassAndDoesNotChangeHash(client, workspace):
  before = workspace.contentHashFor("D4-1")
  response = client.get("/trials/D4-1/verify")
  assert response.status_code == 200
  assert "Reproducibility check passed" in _text(response)
  assert workspace.contentHashFor("D4-1") == before


def testVerifyUnknownTrialIs404(client):
  assert client.get("/trials/NOPE/verify").status_code == 404


def testDeleteConfirmPageShowsWarning(client):
  response = client.get("/trials/D4-1/delete")
  assert response.status_code == 200
  body = _text(response)
  assert "Delete D4-1?" in body
  assert "cannot be undone" in body
  assert client.get("/trials/D4-1").status_code == 200


def testGetDeleteDoesNotDelete(client, workspace):
  client.get("/trials/D4-1/delete")
  assert workspace.listTrials() == [("D4-1", "Barley trial")]


def testPostDeleteRemovesTrialAndRedirects(client, workspace):
  response = client.post("/trials/D4-1/delete")
  assert response.status_code == 302
  assert response.headers["Location"].endswith("/")
  assert workspace.listTrials() == []


def testDeleteUnknownTrialIs404(client):
  assert client.get("/trials/NOPE/delete").status_code == 404
  assert client.post("/trials/NOPE/delete").status_code == 404


def testDeleteThenTrialGone(client):
  client.post("/trials/D4-1/delete")
  assert client.get("/trials/D4-1").status_code == 404
  assert "No trials yet" in _text(client.get("/"))


def testTrialPageOffersVerifyAndDelete(client):
  body = _text(client.get("/trials/D4-1"))
  assert "Verify reproducibility" in body
  assert "Delete trial" in body


def testDeleteKeepsLocaleAcrossRedirect(client):
  response = client.post("/trials/D4-1/delete?locale=en-GB")
  assert response.status_code == 302
  assert "locale=en-GB" in response.headers["Location"]
