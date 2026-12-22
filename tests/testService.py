# SPDX-License-Identifier: Apache-2.0
"""Tests for the HTTP service (B1)."""

import csv
import json

import pytest

from openfurrow import Workspace, defaultConfig, schemaVersion
from openfurrow.config import OpenFurrowConfig, TLSSettings
from openfurrow.service import ServiceError, createApp, serviceUrl
from openfurrow.service.runner import certificateFor
from storeHelpers import standardPath, standardStudy, standardStudyAt

_packageDict = {
  "schemaVersion": schemaVersion,
  "trial": {"trialCode": "API-1", "title": "Service trial", "crop": "Barley",
            "season": "2025", "site": "Field A", "objective": "Compare treatments"},
  "treatments": [{"treatmentCode": code, "name": code} for code in ["A", "B", "C", "D"]],
  "design": {"designType": "rcbd", "replications": 3, "randomizationMethod": "sha256FisherYates1", "randomizationSeed": 7},
  "ratings": [
    {"ratingCode": "YIELD", "name": "Yield", "dataType": "numeric", "unit": "kg/ha", "minValue": 0}
  ],
  "assessments": [
    {"assessmentCode": "YIELD", "ratingCode": "YIELD"}
  ],
}
_values = {
  ("A", 1): 106, ("A", 2): 99, ("A", 3): 95, ("B", 1): 103, ("B", 2): 100, ("B", 3): 94,
  ("C", 1): 86, ("C", 2): 79, ("C", 3): 75, ("D", 1): 83, ("D", 2): 80, ("D", 3): 74,
}


@pytest.fixture
def databasePath(tmp_path, newStore):
  path = newStore("trials")
  standardStudy(Workspace.create(path))
  return path


@pytest.fixture
def client(databasePath):
  return createApp(databasePath).test_client()


@pytest.fixture
def workspace(databasePath):
  return Workspace.open(databasePath)


def _observationCsv(workspace, tmp_path) -> bytes:
  layout = workspace.layoutFor("API-1")
  path = tmp_path / "obs.csv"
  with path.open("w", newline="", encoding="utf-8") as handle:
    writer = csv.writer(handle)
    writer.writerow(["plotNumber", "assessmentCode", "value"])
    for plot in sorted(layout.plots, key=lambda plot: plot.plotNumber):
      writer.writerow([plot.plotNumber, "YIELD", _values[(plot.treatmentCode, plot.block)]])
  return path.read_bytes()


def _populate(client, workspace, tmp_path):
  client.post(f"/api/v1/trials?place={standardPath}", data=json.dumps(_packageDict))
  client.post("/api/v1/trials/API-1/observations", data=_observationCsv(workspace, tmp_path))


def testHealth(client):
  response = client.get("/health")
  assert response.status_code == 200
  assert response.get_json()["status"] == "ok"


def testFullLoopOverHttp(client, workspace, tmp_path):
  created = client.post(f"/api/v1/trials?place={standardPath}", data=json.dumps(_packageDict))
  assert created.status_code == 201
  assert created.get_json()["trialCode"] == "API-1"

  assert client.get("/api/v1/trials").get_json() == [{"trialCode": "API-1", "title": "Service trial"}]

  layout = client.get("/api/v1/trials/API-1/layout").get_json()
  assert len(layout["plots"]) == len(workspace.layoutFor("API-1").plots)

  imported = client.post("/api/v1/trials/API-1/observations", data=_observationCsv(workspace, tmp_path))
  assert imported.status_code == 201
  assert imported.get_json()["imported"] == 12
  assert len(client.get("/api/v1/trials/API-1/observations").get_json()) == 12

  anova = client.get("/api/v1/trials/API-1/analysis/YIELD").get_json()
  assert anova == workspace.analyze("API-1", "YIELD").model_dump(mode="json")

  means = client.get("/api/v1/trials/API-1/means/YIELD").get_json()
  assert means == workspace.separateMeans("API-1", "YIELD").model_dump(mode="json")
  assert means["treatmentSignificant"] is True

  assumptions = client.get("/api/v1/trials/API-1/assumptions/YIELD").get_json()
  assert assumptions == workspace.assessAssumptions("API-1", "YIELD").model_dump(mode="json")

  report = client.get("/api/v1/trials/API-1/report")
  assert report.status_code == 200
  assert report.mimetype == "text/markdown"
  assert report.get_data(as_text=True) == workspace.buildReport("API-1")

  assert client.get("/api/v1/trials/API-1/hash").get_json()["contentHash"] == workspace.contentHashFor("API-1")
  verify = client.get("/api/v1/trials/API-1/verify")
  assert verify.status_code == 200
  assert verify.get_json()["matches"] is True

  assert client.delete("/api/v1/trials/API-1").status_code == 200
  assert client.get("/api/v1/trials").get_json() == []


def testDocumentRoundTripOverHttp(client, workspace, tmp_path, newStore):
  _populate(client, workspace, tmp_path)
  exported = client.get("/api/v1/trials/API-1/document")
  assert exported.status_code == 200
  sourceHash = workspace.contentHashFor("API-1")

  freshPath = newStore("fresh")
  Workspace.create(freshPath)
  freshClient = createApp(freshPath).test_client()
  imported = freshClient.post(f"/api/v1/documents?place={standardStudyAt(freshPath)}", data=exported.get_data())
  assert imported.status_code == 201
  assert imported.get_json()["contentHash"] == sourceHash


def testDocumentThatIsNotJsonIsABadRequest(client):
  response = client.post(f"/api/v1/documents?place={standardPath}", data=b"plotNumber,assessmentCode,value\n101,YIELD,1\n")
  assert response.status_code == 400
  assert "not valid JSON" in response.get_json()["error"]


def testDocumentWithAChangedLayoutIsABadRequest(client, workspace, tmp_path, newStore):
  _populate(client, workspace, tmp_path)
  document = client.get("/api/v1/trials/API-1/document").get_json()
  first, second = document["layout"][0], document["layout"][1]
  first["treatmentCode"], second["treatmentCode"] = second["treatmentCode"], first["treatmentCode"]
  freshPath = newStore("fresh")
  Workspace.create(freshPath)
  response = createApp(freshPath).test_client().post(f"/api/v1/documents?place={standardStudyAt(freshPath)}", data=json.dumps(document))
  assert response.status_code == 400
  assert "is not the one method 'sha256FisherYates1' produces from seed 7" in response.get_json()["error"]


def testReportLocaleIsDisplayOnly(client, workspace, tmp_path):
  _populate(client, workspace, tmp_path)
  before = workspace.contentHashFor("API-1")
  british = client.get("/api/v1/trials/API-1/report?locale=en-GB").get_data(as_text=True)
  assert "Randomisation seed" in british
  assert workspace.contentHashFor("API-1") == before


def testUnknownTrialIs404(client):
  assert client.get("/api/v1/trials/NOPE").status_code == 404
  assert client.get("/api/v1/trials/NOPE/layout").status_code == 404
  assert client.delete("/api/v1/trials/NOPE").status_code == 404


def testDuplicateTrialIs409(client):
  assert client.post(f"/api/v1/trials?place={standardPath}", data=json.dumps(_packageDict)).status_code == 201
  conflict = client.post(f"/api/v1/trials?place={standardPath}", data=json.dumps(_packageDict))
  assert conflict.status_code == 409
  assert "already exists" in conflict.get_json()["error"]


def testInvalidPackageIs400(client):
  broken = dict(_packageDict, treatments=[])
  response = client.post(f"/api/v1/trials?place={standardPath}", data=json.dumps(broken))
  assert response.status_code == 400


def testMalformedJsonIs400(client):
  assert client.post(f"/api/v1/trials?place={standardPath}", data=b"{not json").status_code == 400


def testEmptyBodyIs400(client):
  assert client.post(f"/api/v1/trials?place={standardPath}", data=b"").status_code == 400


def testAnalyzeWithoutObservationsIs400(client):
  client.post(f"/api/v1/trials?place={standardPath}", data=json.dumps(_packageDict))
  assert client.get("/api/v1/trials/API-1/analysis/YIELD").status_code == 400


def testUnknownLocaleIs400(client, workspace, tmp_path):
  _populate(client, workspace, tmp_path)
  assert client.get("/api/v1/trials/API-1/report?locale=xx-XX").status_code == 400


def testEmptyCsvIs400(client):
  client.post(f"/api/v1/trials?place={standardPath}", data=json.dumps(_packageDict))
  assert client.post("/api/v1/trials/API-1/observations", data=b"").status_code == 400


# ---- Field Book interop over HTTP -----------------------------------------

def testFieldBookImportOverHttp(client, workspace, tmp_path):
  client.post(f"/api/v1/trials?place={standardPath}", data=json.dumps(_packageDict))
  layout = workspace.layoutFor("API-1")
  path = tmp_path / "fb.csv"
  with path.open("w", newline="", encoding="utf-8") as handle:
    writer = csv.writer(handle)
    writer.writerow(["plotNumber", "trait", "value", "timestamp", "person", "device_name"])
    for plot in sorted(layout.plots, key=lambda plot: plot.plotNumber):
      writer.writerow([plot.plotNumber, "YIELD", _values[(plot.treatmentCode, plot.block)],
                       "2025-06-01 10:00:00-05:00", "Field Tech", "Pixel-7"])
  response = client.post("/api/v1/trials/API-1/observations/fieldbook", data=path.read_bytes())
  assert response.status_code == 201
  assert response.get_json()["imported"] == 12


def testTlsOffByDefault():
  config = defaultConfig()
  assert config.service.tls.enabled is False
  assert certificateFor(config.service.tls) is None
  assert serviceUrl(config) == "http://127.0.0.1:8420"


def testTlsEnabledWithoutCertificateIsRejectedAtConstruction():
  with pytest.raises(ValueError):
    TLSSettings(enabled=True)


def testTlsEnabledWithMissingFileFailsLoud(tmp_path):
  config = OpenFurrowConfig.model_validate({
    "service": {"tls": {"enabled": True,
                        "certificateFile": str(tmp_path / "absent.pem"),
                        "privateKeyFile": str(tmp_path / "absent.key")}},
  })
  with pytest.raises(ServiceError):
    certificateFor(config.service.tls)


def testThePublicAddressIsWhatPeopleAreTold():
  config = OpenFurrowConfig.model_validate({"service": {"host": "0.0.0.0", "publicAddress": "https://trials.example.edu/"}})
  assert serviceUrl(config) == "https://trials.example.edu"
  assert serviceUrl(OpenFurrowConfig.model_validate({"service": {"host": "::1"}})) == "http://[::1]:8420"
  for wrong in ("trials.example.edu", "https://trials.example.edu/openfurrow", "ftp://trials.example.edu"):
    with pytest.raises(ValueError, match="a public address is a scheme and a host"):
      OpenFurrowConfig.model_validate({"service": {"publicAddress": wrong}})


def testOversizeRequestIsRejectedWith413(databasePath):
  from openfurrow.config import OpenFurrowConfig
  config = OpenFurrowConfig.model_validate({"service": {"maxUploadBytes": 1024}})
  client = createApp(databasePath, config).test_client()
  response = client.post(f"/api/v1/trials?place={standardPath}", data=b"x" * 2048)
  assert response.status_code == 413
  assert response.get_json()["error"]


def testDefaultUploadCapIsSet(databasePath):
  app = createApp(databasePath)
  assert app.config["MAX_CONTENT_LENGTH"] == 16 * 1024 * 1024
