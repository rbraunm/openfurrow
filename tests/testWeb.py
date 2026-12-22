# SPDX-License-Identifier: Apache-2.0
"""Tests for the analyst web UI (B2 entry point + D1 pages)."""

import html
import json
import re

import pytest

from openfurrow import TrialPackage, Workspace, schemaVersion
from openfurrow.service import createApp
from storeHelpers import standardStudy, standardStudyAt
from storeHelpers import standardPath

_packageDict = {
  "schemaVersion": schemaVersion,
  "trial": {"trialCode": "WEB-1", "title": "Barley trial", "crop": "Barley",
            "season": "2025", "site": "North Field", "objective": "Compare programs"},
  "treatments": [{"treatmentCode": code, "name": f"Treatment {code}"} for code in ["A", "B", "C", "D"]],
  "design": {"designType": "rcbd", "replications": 3, "randomizationMethod": "sha256FisherYates1", "randomizationSeed": 7},
  "ratings": [
    {"ratingCode": "YIELD", "name": "Yield", "dataType": "numeric", "unit": "kg/ha", "minValue": 0}
  ],
  "assessments": [
    {"assessmentCode": "YIELD", "ratingCode": "YIELD"}
  ],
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
def populated(databasePath):
  workspace = Workspace.open(databasePath)
  workspace.addPackage(TrialPackage.model_validate(_packageDict), standardStudy(workspace))
  return workspace


def _text(response):
  return response.get_data(as_text=True)


def testIndexEmptyState(client):
  response = client.get("/")
  assert response.status_code == 200
  assert "No trials yet" in _text(response)


def testIndexListsTrials(client, populated):
  body = _text(client.get("/"))
  assert "WEB-1" in body
  assert "Barley trial" in body


def testAddFormShowsExample(client):
  body = _text(client.get("/trials/new"))
  assert "ESV-2025-01" in body
  assert "<textarea" in body


def testTheFormsOwnExampleCreatesATrial(client):
  body = _text(client.get("/trials/new"))
  example = html.unescape(re.search(r"<textarea[^>]*>(.*?)</textarea>", body, re.DOTALL).group(1))
  assert client.post("/trials/new", data={"package": example, "place": standardPath}).status_code == 302
  report = _text(client.get("/trials/ESV-2025-01/report"))
  for cell in ("<td>Reference</td>", "<td>Fungicide B</td>", "<td>0.75 L/ha of product</td>",
               "<th>Application</th>", "<td>Broadcast spray</td>"):
    assert cell in report, cell


def testHtmlDeclaresLangAndDir(client):
  body = _text(client.get("/"))
  assert '<html lang="en-US" dir="ltr">' in body


def testTrialLaidOutElsewhereShowsItsOwnPlotsAndNoSeed(client, databasePath, tmp_path):
  package = json.loads(json.dumps(_packageDict))
  package["trial"]["trialCode"] = "FIELD-7"
  package["treatments"] = package["treatments"][:2]
  package["design"] = {"designType": "rcbd", "replications": 2, "randomizationMethod": "imported"}
  layout = [
    {"plotNumber": 71, "block": 1, "positionInBlock": 1, "treatmentCode": "A"},
    {"plotNumber": 72, "block": 1, "positionInBlock": 2, "treatmentCode": "B"},
    {"plotNumber": 73, "block": 2, "positionInBlock": 1, "treatmentCode": "A"},
    {"plotNumber": 74, "block": 2, "positionInBlock": 2, "treatmentCode": "B"},
  ]
  observations = [
    {"plotNumber": plot["plotNumber"], "assessmentCode": "YIELD", "value": value}
    for plot, value in zip(layout, [10.0, 14.0, 11.0, 16.0])
  ]
  documentPath = tmp_path / "field7.json"
  documentPath.write_text(
    json.dumps({"package": package, "layout": layout, "observations": observations}), encoding="utf-8",
  )
  Workspace.open(databasePath).importDocument(str(documentPath), standardStudyAt(databasePath))

  body = _text(client.get("/trials/FIELD-7"))
  assert re.findall(r'<span class="plot-number code">(\d+)</span>', body) == ["71", "72", "73", "74"]
  assert "This layout was supplied with the trial." in body
  assert "supplied with the trial, not randomized here" in body
  assert "Randomization seed" not in body

  report = _text(client.get("/trials/FIELD-7/report"))
  assert "Layout: supplied with the trial, not randomized here" in report
  assert "Randomization method: imported" in report
  assert "Randomization seed" not in report

  for locale in ("en-GB", "es", "fr", "ar"):
    assert client.get(f"/trials/FIELD-7?locale={locale}").status_code == 200
    assert client.get(f"/trials/FIELD-7/report?locale={locale}").status_code == 200


def testAddTrialFromJsonRedirectsToDetail(client):
  response = client.post("/trials/new", data={"package": json.dumps(_packageDict), "place": standardPath})
  assert response.status_code == 302
  assert response.headers["Location"].endswith("/trials/WEB-1")
  assert _text(client.get("/")).count("WEB-1") >= 1


def testAddTrialFromFileUpload(client):
  from io import BytesIO
  data = {"file": (BytesIO(json.dumps(_packageDict).encode()), "trial.json"), "place": standardPath}
  response = client.post("/trials/new", data=data, content_type="multipart/form-data")
  assert response.status_code == 302
  assert response.headers["Location"].endswith("/trials/WEB-1")


def testAddInvalidJsonRerendersWithErrorAndKeepsInput(client):
  response = client.post("/trials/new", data={"package": "{not valid"})
  assert response.status_code == 400
  body = _text(response)
  assert "Could not create the trial" in body
  assert "{not valid" in body


def testAddInvalidPackageRerendersWithError(client):
  broken = dict(_packageDict, treatments=[])
  response = client.post("/trials/new", data={"package": json.dumps(broken)})
  assert response.status_code == 400
  assert "Could not create the trial" in _text(response)


def testTrialPageShowsEveryPlotWithTreatment(client, populated):
  body = _text(client.get("/trials/WEB-1"))
  layout = populated.layoutFor("WEB-1")
  for plot in layout.plots:
    assert f">{plot.plotNumber}<" in body
  assert body.count("--treatment:") == len(layout.plots)
  assert "7" in body


def testTrialPageShowsContentHash(client, populated):
  body = _text(client.get("/trials/WEB-1"))
  assert populated.contentHashFor("WEB-1") in body


def testTheTrialPagePutsDailyWorkFirstAndOpensAFoldedPartThatHasSomethingToSay(client, populated):
  body = _text(client.get("/trials/WEB-1"))
  places = [body.index(f'aria-label="{name}"') for name in ("Enter data", "Field layout", "Deviations", "Import observations", "Weather log", "Closing and retention", "Manage")]
  assert places == sorted(places)
  opened = {heading: opening for opening, heading in re.findall(r"<details( open)?>\s*<summary><h2>([^<]+)</h2>", body)}
  assert opened == {"Field layout": " open", "Weather log": "", "Files as received": "", "Closing and retention": ""}
  told = _text(client.post("/trials/WEB-1/retention", data={"action": "hold", "reason": "An inspection is announced"}, follow_redirects=True))
  assert re.search(r"<details open>\s*<summary><h2>Closing and retention", told) and "An inspection is announced" in told


def testUnknownTrialIs404(client):
  assert client.get("/trials/NOPE").status_code == 404


def testLocaleSwitchesStringsAndKeepsHash(client, populated):
  before = populated.contentHashFor("WEB-1")
  american = _text(client.get("/trials/WEB-1?locale=en-US"))
  british = _text(client.get("/trials/WEB-1?locale=en-GB"))
  assert "Randomization seed" in american
  assert "Randomisation seed" in british
  assert populated.contentHashFor("WEB-1") == before


def testBritishLocaleSetsHtmlLang(client, populated):
  body = _text(client.get("/trials/WEB-1?locale=en-GB"))
  assert '<html lang="en-GB" dir="ltr">' in body


def testUnknownLocaleFailsLoud(client):
  assert client.get("/?locale=xx-XX").status_code == 400


def testLocalePersistsAcrossNavigation(client, populated):
  body = _text(client.get("/?locale=en-GB"))
  assert "locale=en-GB" in body


def testNoExternalAssetReferences(client, populated):
  for path in ("/", "/trials/new", "/trials/WEB-1"):
    body = _text(client.get(path))
    assert "http://" not in body
    assert "https://" not in body
    assert "cdn" not in body.lower()


def testLocaleSwitchHasNoScriptFallback(client, populated):
  body = _text(client.get("/"))
  assert "<noscript>" in body
  assert "data-submits" in body and "page.js" in body


def testTrialsTableHeadersHaveScope(client, populated):
  body = _text(client.get("/"))
  assert 'scope="col"' in body


def testDraftBannerShowsForDraftLocaleOnly(client, populated):
  spanish = _text(client.get("/?locale=es"))
  english = _text(client.get("/?locale=en-US"))
  assert "borrador automático" in spanish
  assert "draft-banner" in spanish
  assert "draft-banner" not in english


def testArabicLocaleMirrorsTheDocument(client, populated):
  body = _text(client.get("/trials/WEB-1?locale=ar"))
  assert '<html lang="ar" dir="rtl">' in body
  assert "مسودة آلية" in body
  assert "المعاملات" in body
