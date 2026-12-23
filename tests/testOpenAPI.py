# SPDX-License-Identifier: Apache-2.0
"""The API describes itself, whole and truly: every route, and answers that are what it says they are."""

import json
import re
from pathlib import Path

import pytest
from pydantic import BaseModel, TypeAdapter

from openfurrow.config import ImportProfile
from openfurrow.identity import Actor, RoleAssignment
from openfurrow.schema import TrialPackage
from openfurrow.service import createApp
from openfurrow.service.openapi import openAPIOf, operations, prefix
from openfurrow.workspace import Workspace
from openfurrow.schema.deviation import DeviationFacts
from openfurrow.schema.product import Product
from storeHelpers import standardStudy


@pytest.fixture
def application(newStore):
  location = newStore("api")
  workspace = Workspace.create(location, Actor.operator("test"))
  place = standardStudy(workspace)
  package = TrialPackage.model_validate_json((Path(__file__).parent.parent / "examples" / "yatesOats" / "trial.json").read_bytes())
  workspace.addPackage(package, place)
  code = package.trial.trialCode
  workspace.importObservationFile(code, "oats.csv", (Path(__file__).parent.parent / "examples" / "yatesOats" / "observations.csv").read_bytes(), ImportProfile())
  workspace.keepAnalysis(code)
  workspace.recordDeviation(code, DeviationFacts(kind="other", noticedOn="2026-05-01", noticedBy="Ana", description="Hail", extent="trial", consequence="none"))
  workspace.addAttachment(code, "note.txt", b"text", "A note")
  workspace.protocolFromTrial(code, "OATS")
  workspace.saveProduct(Product(name="Fungicide X"))
  workspace.close()
  return createApp(location)


def testEveryRouteIsDescribedAndNothingElse(application):
  routes = {rule.endpoint: rule for rule in application.url_map.iter_rules() if rule.rule.startswith("/api/")}
  assert set(routes) == set(operations) and all(rule.rule.startswith(prefix + "/") for rule in routes.values())
  document = application.test_client().get(f"{prefix}/openapi.json").get_json()
  assert document == json.loads(json.dumps(openAPIOf(application))) and document["openapi"] == "3.1.0"
  calls = [(path, method, call) for path, methods in document["paths"].items() for method, call in methods.items()]
  assert sorted(call["operationId"] for _, _, call in calls) == sorted(operations)
  for path, _, call in calls:
    assert [one["name"] for one in call.get("parameters", []) if one["in"] == "path"] == re.findall(r"{(\w+)}", path) and call["summary"].endswith(".")
  references = set(re.findall(r'"\$ref": "#/components/schemas/([^"]+)"', json.dumps(document)))
  assert references <= set(document["components"]["schemas"]) and {"TrialPackage", "Observation", "AnovaResult"} <= references


def testTheAnswersAreWhatTheDocumentSays(application):
  client = application.test_client()
  placed = {"trialCode": "yatesOats1935", "assessmentCode": "yield", "protocolCode": "OATS", "number": "1", "fileID": "1", "attachmentID": "1", "factor": "N"}
  asked = {"analyzeAcrossTrials", "analyzeOverTime", "planReplications", "analyzeDoseResponse", "analyzeGeneralized", "analyzeQuantal", "stabilityAcrossTrials", "analyzeSpatially", "analyzeFieldError",
           "compareWithControl", "analyzeFactorial", "separateFactorMeans"}
  checked = 0
  for rule in application.url_map.iter_rules():
    if not rule.rule.startswith(prefix) or "GET" not in rule.methods or rule.endpoint in asked:
      continue
    answer = client.get(re.sub(r"<(?:\w+:)?(\w+)>", lambda found: placed[found.group(1)], rule.rule))
    operation = operations[rule.endpoint]
    assert answer.status_code == operation.status, (rule.rule, answer.get_data(as_text=True)[:300])
    if isinstance(operation.answers, str):
      assert answer.mimetype == operation.answers, rule.rule
      continue
    if isinstance(operation.answers, dict):
      told = answer.get_json()
      if "properties" in operation.answers:
        assert set(told) == set(operation.answers["properties"]), rule.rule
        for name, kind in operation.answers["properties"].items():
          if isinstance(kind, type) and issubclass(kind, BaseModel):
            kind.model_validate(told[name])
    else:
      TypeAdapter(operation.answers).validate_json(answer.get_data())
    checked += 1
  assert checked > 20


def testTheGuideListsEveryCallAndNeedsNoTokenWhereTheDocumentDoesNot(application, newStore):
  page = application.test_client().get("/api-guide").get_data(as_text=True)
  assert page.count('class="api-call"') == len(operations) and "/api/v1/trials/{trialCode}/observations" in page
  workspace = Workspace.open(newStore("api"), Actor.operator("test"))
  workspace.createAccount("ada", "Ada", None, "a long enough password")
  workspace.assignRole(RoleAssignment(roleCode="administrator", scope="server", userName="ada"))
  workspace.setSetting("server", "identity.signInMode", "accounts")
  workspace.close()
  client = application.test_client()
  assert client.get(f"{prefix}/openapi.json").status_code == 200 and client.get(f"{prefix}/trials").status_code == 401
