# SPDX-License-Identifier: Apache-2.0
"""What a trial weighs follows its values without weighing it whole, and a batch from a phone is one change."""

import json
import random

import pytest
from sqlalchemy.orm import Session

from analysisDocuments import codes, documentOf
from openfurrow.identity import Actor
from openfurrow.schema import Observation
from openfurrow.service import createApp
from openfurrow.store.database import TrialRow
from openfurrow.store.repository import weighedBytes
from openfurrow.workspace import ObservationImportError, Workspace
from storeHelpers import standardStudy

ratings = [{"ratingCode": "SEV", "name": "Severity", "dataType": "numeric", "unit": "%", "minValue": 0, "maxValue": 100},
           {"ratingCode": "VIG", "name": "Vigour", "dataType": "ordinal", "allowedValues": ["poor", "good, or \"better\""]}]


@pytest.fixture
def store(newStore):
  workspace = Workspace.create(newStore("weighing"), Actor.operator("test"))
  document = documentOf({"designType": "rcbd", "replications": 3}, treatments=codes, without=range(99), ratings=ratings, assessments=[
    {"assessmentCode": "SEV", "ratingCode": "SEV"}, {"assessmentCode": "VIG", "ratingCode": "VIG"}, {"assessmentCode": "SEV3", "ratingCode": "SEV", "subsamples": {"count": 3, "rule": "mean"}}])
  workspace.addDocument(document, standardStudy(workspace))
  yield workspace
  workspace.close()


def weights(workspace):
  with Session(workspace._engine) as session:
    return session.get(TrialRow, "KIT-1").documentBytes, weighedBytes(session, "KIT-1")


def testTheWeightIsRightAfterEveryKindOfChange(store):
  chance, plots = random.Random(7), [plot.plotNumber for plot in store.layoutFor("KIT-1").plots]
  value = {"SEV": lambda: round(chance.uniform(0, 100), chance.randrange(4)), "SEV3": lambda: float(chance.randrange(101)), "VIG": lambda: chance.choice(ratings[1]["allowedValues"])}
  for _ in range(40):
    code = chance.choice(["SEV", "VIG", "SEV3"])
    given = {(plot, chance.choice([1, 2, 3]) if code == "SEV3" else None): None if chance.random() < 0.35 else value[code]() for plot in chance.sample(plots, chance.randint(1, 6))}
    store.recordValues("KIT-1", code, [Observation(plotNumber=plot, assessmentCode=code, subsample=subsample, value=one) for (plot, subsample), one in given.items()])
    kept, afresh = weights(store)
    assert kept == afresh
  for code in ("SEV", "VIG", "SEV3"):
    store.recordValues("KIT-1", code, [one.model_copy(update={"value": None}) for one in store.loadObservations("KIT-1") if one.assessmentCode == code])
    assert len(set(weights(store))) == 1
  assert store.loadObservations("KIT-1") == []


def testARefusedChangeLeavesTheWeightAsItWas(store):
  store.recordValues("KIT-1", "SEV", [Observation(plotNumber=101, assessmentCode="SEV", value=5.0)])
  before = weights(store)
  with pytest.raises(ObservationImportError):
    store.recordValues("KIT-1", "SEV", [Observation(plotNumber=101, assessmentCode="SEV", value=6.0), Observation(plotNumber=102, assessmentCode="SEV", value=600.0)])
  assert weights(store) == before and before[0] == before[1]


def testABatchIsRecordedAtOnceAndOneThatIsRefusedHoldsUpNoOther(store, newStore):
  client = createApp(newStore("weighing")).test_client()

  def send(*values):
    return [one["status"] for one in client.post("/trials/KIT-1/collect/values", data=json.dumps({"values": [
      {"assessment": code, "plot": plot, "subsample": subsample, "value": value, "opened": opened} for code, plot, subsample, value, opened in values]})).get_json()["results"]]
  assert send(("SEV3", 101, 1, 4.0, None), ("SEV3", 101, 2, 5.0, None), ("VIG", 101, None, "poor", None), ("SEV", 102, None, 7.0, None)) == ["saved"] * 4
  assert len([event for event in store.auditEvents("trial:KIT-1") if event.action == "values.record"]) == 3
  assert send(("SEV", 103, None, 8.0, None), ("SEV", 102, None, 9.0, 3.0), ("SEV", 104, None, 900.0, None)) == ["saved", "conflict", "refused"]
  assert {one.plotNumber: one.value for one in store.loadObservations("KIT-1") if one.assessmentCode == "SEV"} == {102: 7.0, 103: 8.0}
  assert len(set(weights(store))) == 1
