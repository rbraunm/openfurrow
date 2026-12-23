# SPDX-License-Identifier: Apache-2.0
"""Finding trials across the whole store: the question, the page, the file and the API."""

import csv
import io
import json
from pathlib import Path

import pytest

from analysisDocuments import codes, documentOf
from openfurrow.identity import Actor
from openfurrow.schema import TrialPackage
from openfurrow.service import createApp
from openfurrow.workspace import Workspace
from storeHelpers import standardStudy


def trialOf(workspace, place, code, **changed):
  document = documentOf({"designType": "rcbd", "replications": 3}, treatments=codes)
  package = document.package.model_dump(mode="json")
  package["trial"] |= {"trialCode": code} | changed
  workspace.addDocument(document.model_copy(update={"package": TrialPackage.model_validate(package)}), place)


@pytest.fixture
def store(newStore):
  workspace = Workspace.create(newStore("findTrials"), Actor.operator("t"))
  place = standardStudy(workspace)
  trialOf(workspace, place, "WHEAT-1", crop="Wheat", site="North Field", season="2025 Spring", year=2025)
  trialOf(workspace, place, "WHEAT-2", crop="Wheat", site="Yuma Valley", season="2026 Spring", year=2026)
  trialOf(workspace, place, "LETTUCE-1", crop="Lettuce", site="Yuma Valley", season="2026 Winter", year=2026)
  yield workspace, place
  workspace.close()


def testAQuestionIsAnsweredByEveryPartOfIt(store):
  workspace, _ = store
  assert [one.trialCode for one in workspace.findTrials({"crop": "wheat"})] == ["WHEAT-2", "WHEAT-1"], "the latest year first"
  assert [one.trialCode for one in workspace.findTrials({"site": "yuma"})] == ["LETTUCE-1", "WHEAT-2"]
  assert [one.trialCode for one in workspace.findTrials({"crop": "wheat", "site": "yuma"})] == ["WHEAT-2"], "every part must fit"
  assert [one.trialCode for one in workspace.findTrials({"season": "2026"})] == ["LETTUCE-1", "WHEAT-2"]
  assert workspace.findTrials({"crop": "wheat", "site": "nowhere"}) == []
  assert workspace.findTrials({}) == [], "a question with nothing in it answers nothing"
  assert workspace.findTrials({"crop": "   "}) == []


def testTheAnswerSaysWhatInTheTrialAnsweredIt(store):
  workspace, _ = store
  [held] = workspace.findTrials({"crop": "lettuce", "rating": "yield"})
  assert held.matched["crop"] == ["Lettuce"] and held.matched["rating"] == ["Grain yield"]
  assert held.matched["rated"] == ["YIELD"], "and what the trial rates, whether it was asked for or not"
  assert (held.site, held.season, held.year) == ("Yuma Valley", "2026 Winter", 2026)


def testTheProductAndTheTreatmentAreAsked(newStore):
  workspace = Workspace.create(newStore("findByProduct"), Actor.operator("t"))
  place = standardStudy(workspace)
  data = json.loads((Path(__file__).parent / "fixtures" / "factorialEfficacyTrial.json").read_text(encoding="utf-8"))
  workspace.addPackage(TrialPackage.model_validate(data), place)
  trialOf(workspace, place, "OTHER-1", crop="Lettuce", site="Yuma Valley", season="2026 Winter", year=2026)
  package = workspace.loadPackage(data["trial"]["trialCode"])
  product = sorted({line.product for treatment in package.treatments for line in treatment.lines})[0]
  [found] = workspace.findTrials({"product": product[:4]})
  assert found.trialCode == data["trial"]["trialCode"] and found.matched["product"] == [product]
  named = next(one for one in package.treatments if one.lines)
  [byTreatment] = workspace.findTrials({"treatment": named.treatmentCode})
  assert byTreatment.trialCode == found.trialCode and byTreatment.matched["treatment"] == [named.name]
  assert workspace.findTrials({"product": "nothing of the kind"}) == []
  workspace.close()


def testThePageAndTheFileAndTheAPIAnswerTheSame(newStore):
  location = newStore("findTrialsPages")
  workspace = Workspace.create(location, Actor.operator("t"))
  place = standardStudy(workspace)
  trialOf(workspace, place, "WHEAT-1", crop="Wheat", site="North Field", season="2025 Spring", year=2025)
  trialOf(workspace, place, "LETTUCE-1", crop="Lettuce", site="Yuma Valley", season="2026 Winter", year=2026)
  client = createApp(location).test_client()
  page = client.get("/trials/find").text
  assert "Fill in at least one field." in page and "WHEAT-1" not in page
  page = client.get("/trials/find?crop=wheat").text
  assert "Trials found: 1" in page and "WHEAT-1" in page and "LETTUCE-1" not in page
  assert "Crop: Wheat" in page, "the answer says what answered"
  assert "No trial in this store answers all of that." in client.get("/trials/find?crop=rice").text
  assert '/trials/find' in client.get("/").text

  answer = client.get("/trials/find?crop=wheat&file=csv")
  assert answer.mimetype == "text/csv" and answer.headers["Content-Disposition"] == "attachment; filename=trialsFound.csv"
  rows = list(csv.reader(io.StringIO(answer.get_data(as_text=True).lstrip("\ufeff"))))
  assert rows[0][:7] == ["trialCode", "title", "crop", "season", "year", "site", "closedOn"]
  assert [row[0] for row in rows[1:]] == ["WHEAT-1"] and "Wheat" in rows[1]
  assert [one["trialCode"] for one in client.get("/api/v1/trials/find?crop=wheat").json] == ["WHEAT-1"]
  assert client.get("/api/v1/trials/find").json == []
  workspace.close()
