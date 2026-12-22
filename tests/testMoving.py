# SPDX-License-Identifier: Apache-2.0
"""A trial is moved on its page after the page says what changes, and an empty place is deleted on the places' page."""

import pytest

from analysisDocuments import codes, documentOf
from openfurrow.identity import Actor
from openfurrow.service import createApp
from openfurrow.workspace import Workspace
from storeHelpers import standardPath, standardStudy

origin = {"Origin": "http://localhost"}


@pytest.fixture
def store(newStore):
  workspace = Workspace.create(newStore("moving"), Actor.operator("test"))
  workspace.addDocument(documentOf({"designType": "rcbd", "replications": 3}, treatments=codes), standardStudy(workspace))
  workspace.addPlace("station/trials", "other", "Other study")
  workspace.setSetting(f"place:{standardPath}", "analysis.significanceLevel", 0.1)
  workspace.setSetting("place:station/trials/other", "analysis.meanComparison", "tukeyHSD")
  workspace.setSetting("trial:KIT-1", "analysis.missingPlots", "estimate")
  yield workspace
  workspace.close()


def testThePageSaysWhatChangesBeforeATrialIsMoved(store, newStore):
  client = createApp(newStore("moving")).test_client()
  assert '<option value="station/trials/other"' in client.get("/trials/KIT-1/move").get_data(as_text=True)
  page = client.get("/trials/KIT-1/move?place=station/trials/other").get_data(as_text=True)
  changed = [line for line in page.splitlines() if '<li><span class="code">' in line]
  assert len(changed) == 2 and any("analysis.significanceLevel" in line and ">0.1<" in line and ">0.05<" in line for line in changed)
  assert any("analysis.meanComparison" in line and ">protectedLSD<" in line and ">tukeyHSD<" in line for line in changed) and "missingPlots" not in "".join(changed)
  assert store.placeOf("KIT-1") == standardPath
  before = store.contentHashFor("KIT-1")
  assert client.post("/trials/KIT-1/move", data={"place": "station/trials/other"}, headers=origin).status_code == 302
  assert (store.placeOf("KIT-1"), store.contentHashFor("KIT-1")) == ("station/trials/other", before)
  assert "analysis.meanComparison" not in client.get("/trials/KIT-1/move?place=station/trials/other").get_data(as_text=True)


def testOnlyAnEmptyPlaceIsDeleted(store, newStore):
  client = createApp(newStore("moving")).test_client()
  page = client.get("/places").get_data(as_text=True)
  assert page.count('name="action" value="delete"') == 1 and 'name="path" value="station/trials/other"' in page
  refused = client.post("/places", data={"action": "delete", "path": standardPath}, headers=origin)
  assert refused.status_code == 400 and "The place was not deleted:" in refused.get_data(as_text=True)
  assert client.post("/places", data={"action": "delete", "path": "station/trials/other"}, headers=origin).status_code == 302
  assert [place.path for place in store.places()] == ["station", "station/trials", standardPath]
