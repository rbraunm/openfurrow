# SPDX-License-Identifier: Apache-2.0
"""The BrAPI 2.1 server, against the specification's own schemas and what Field Book asks and sends."""

import datetime
import itertools
import json
from pathlib import Path

import pytest

from openfurrow.design.walking import walkingOrder
from openfurrow.identity import Actor, RoleAssignment, SignInMode
from openfurrow.interop.brapi import identifier, partsOf
from openfurrow.schema import TrialPackage
from openfurrow.schema.deviation import DeviationFacts
from openfurrow.service import createApp
from openfurrow.workspace import Workspace
from storeHelpers import standardStudy
from testPersistenceCompleteness import _maximalPackage, _splitPlot

specified = json.loads((Path(__file__).parent / "fixtures" / "brapi21.json").read_text(encoding="utf-8"))
kinds = ("programs", "trials", "studies", "locations", "germplasm", "seasons", "variables", "observationunits", "observations")
types = {"object": dict, "array": list, "string": str, "boolean": bool, "null": type(None)}


@pytest.fixture
def location(newStore):
  place = newStore("brapi")
  workspace = Workspace.create(place, Actor.operator("t"))
  study = standardStudy(workspace)
  pages = json.loads((Path(__file__).parent / "fixtures" / "factorialEfficacyTrial.json").read_text(encoding="utf-8"))
  workspace.addPackage(TrialPackage.model_validate(pages), study)
  workspace.addPackage(TrialPackage.model_validate(_maximalPackage), study)
  workspace.addPackage(_splitPlot(), study)
  workspace.recordDeviation("PAGES-1", DeviationFacts(kind="other", noticedOn="2025-05-20", noticedBy="X", description="Hail", extent="plots", plotNumbers=[102], consequence="none"))
  workspace.close()
  return place


@pytest.fixture
def client(location):
  return createApp(location).test_client()


def get(client, call, **asked):
  answer = client.get(f"/brapi/v2/{call}", query_string=asked)
  assert answer.status_code == 200, answer.text
  return answer.json


def rows(client, call, **asked):
  return get(client, call, **asked)["result"]["data"]


def fits(value, schema, where):
  """Every name the answer has is the specification's, of its type, and none it requires is absent."""
  if "oneOf" in schema:
    return any(_fits(value, one, where) for one in schema["oneOf"])
  wanted = schema.get("type")
  wanted = [wanted] if isinstance(wanted, str) else wanted or (["object"] if "properties" in schema else [])
  number = isinstance(value, (int, float)) and not isinstance(value, bool)
  assert not wanted or any(number and (one == "number" or isinstance(value, int)) if one in ("number", "integer") else isinstance(value, types[one]) for one in wanted), (where, value, wanted)
  if value is None:
    return True
  assert "enum" not in schema or value in schema["enum"], (where, value)
  if schema.get("format") == "date-time":
    assert datetime.datetime.fromisoformat(value).tzinfo is not None, (where, value)
  if isinstance(value, dict) and "properties" in schema:
    assert set(value) <= set(schema["properties"]) and set(schema.get("required", [])) <= set(value), (where, set(value) ^ set(schema["properties"]))
    for name, held in value.items():
      fits(held, schema["properties"][name], f"{where}.{name}")
  if isinstance(value, list) and "items" in schema:
    for one in value:
      fits(one, schema["items"], f"{where}[]")
  return True


def _fits(value, schema, where):
  try:
    return fits(value, schema, where)
  except AssertionError:
    return False


def fieldBookObservation(unit, variable, value, number, collector="Ana ", observationDbId=None, **more):
  """An observation in the shape Field Book 7 sends it in (BrAPIServiceV2.convertToBrAPIObservation)."""
  references = [{"referenceId": str(number), "referenceID": str(number), "referenceSource": "Field Book Upload"},
                {"referenceId": "device-1", "referenceID": "device-1", "referenceSource": "Field Book Device"}]
  return {"collector": collector, "observationDbId": observationDbId, "observationTimeStamp": "2025-05-20T08:01:02-07:00", "observationUnitDbId": unit["observationUnitDbId"],
          "studyDbId": unit["studyDbId"], "observationVariableDbId": variable["observationVariableDbId"], "observationVariableName": variable["observationVariableName"],
          "value": value, "externalReferences": references} | more


def yieldPlots(client, study="PAGES-1"):
  """What Field Book reads of a study: its plots, and the variables rated on plots, here the yield."""
  units = rows(client, "observationunits", studyDbId=study, observationUnitLevelName="plot")
  [variable] = [one for one in rows(client, "variables", studyDbId=study) if one["observationVariableName"] == "YIELD"]
  assert variable["additionalInfo"]["observationLevelNames"] == ["plot"]
  return units, variable


def testEveryAnswerIsTheSpecifications(client):
  units, variable = yieldPlots(client)
  sent = client.post("/brapi/v2/observations", json=[fieldBookObservation(unit, variable, "7.5", number) for number, unit in enumerate(units)])
  assert sent.status_code == 200, sent.text
  fits(sent.json, specified["observations"]["answer"], "POST observations")
  for call in (*kinds, "commoncropnames", "studytypes", "serverinfo"):
    answer = get(client, call)
    fits(answer, specified[call]["answer"], call)
    if call != "serverinfo":
      assert answer["result"]["data"], call
  for kind in kinds:
    [first, *_] = rows(client, kind, pageSize=1)
    name = next(iter(first))
    assert get(client, f"{kind}/{first[name]}")["result"] == first
    assert client.get(f"/brapi/v2/{kind}/none-such").status_code == 404


def testTheServerNamesItsOrganizationThoughItKnowsNone(client):
  """Field Book 7.3.5 closes with a NullPointerException where the name is not there (BrapiServerInfoViewModel.handleServerInfoSuccess)."""
  assert get(client, "serverinfo")["result"]["organizationName"] == ""


def testTheCallsStatedAreTheCallsServed(client):
  stated = {(one["service"], method) for one in get(client, "serverinfo")["result"]["calls"] for method in one["methods"]}
  served = set()
  for rule in client.application.url_map.iter_rules():
    if rule.rule.startswith("/brapi/v2/"):
      path = rule.rule.removeprefix("/brapi/v2/")
      of = kinds if "search/" not in path else [kind for kind in kinds if kind != "seasons"]
      for kind in of if "<any" in path else [None]:
        own = path if kind is None else path.split("<any")[0] + kind + path.split(":kind>")[1]
        served |= {(own.split("<")[0], method) for method in rule.methods - {"HEAD", "OPTIONS"}}
  assert {(service.split("{")[0], method) for service, method in stated} == served
  assert {"studies/{studyDbId}", "variables/{observationVariableDbId}", "search/observationunits"} <= {service for service, _ in stated}


def testEveryParameterOfTheSpecificationIsAnsweredOrRefused(client):
  units, variable = yieldPlots(client)
  client.post("/brapi/v2/observations", json=[fieldBookObservation(units[0], variable, "7.5", 1)])
  refused = set()
  for kind in kinds:
    everything = get(client, kind)["metadata"]["pagination"]["totalCount"]
    for name in specified[kind]["parameters"]:
      value = {"page": "0", "pageSize": "3", "sortBy": "studyDbId", "sortOrder": "asc"}.get(name, "2030-01-01T00:00:00Z" if "Range" in name else "none-such")
      answer = client.get(f"/brapi/v2/{kind}", query_string={name: value})
      if answer.status_code != 200:
        refused.add((kind, name, answer.status_code))
      elif name in ("page", "pageSize", "sortBy", "sortOrder"):
        assert answer.json["metadata"]["pagination"]["totalCount"] == everything
      elif name == "observationTimeStampRangeEnd":
        assert len(answer.json["result"]["data"]) == 1
      else:
        assert answer.json["result"]["data"] == [], (kind, name)
        assert "PUI" not in name or name == "germplasmPUI" or "records no" in answer.json["metadata"]["status"][0]["message"]
  assert refused == {("trials", "searchDateRangeStart", 400), ("trials", "searchDateRangeEnd", 400), ("locations", "locationType", 400), ("observationunits", "includeObservations", 400)}
  answer = client.get("/brapi/v2/studies", query_string={"crop": "Wheat"})
  assert (answer.status_code, answer.mimetype, answer.text) == (400, "text/plain", "studies cannot be asked for by 'crop' here")
  assert client.get("/brapi/v2/studies", query_string={"pageSize": "many"}).status_code == 400


@pytest.mark.parametrize("kind, name, of", [
  ("studies", "trialDbId", "studies"), ("studies", "commonCropName", "studies"), ("studies", "studyCode", "studies"),
  ("trials", "programDbId", "trials"), ("observationunits", "studyDbId", "studies"), ("observationunits", "germplasmDbId", "germplasm"), ("germplasm", "germplasmName", "germplasm"), ("variables", "observationVariableName", "variables"), ("observationunits", "observationUnitName", "observationunits")])
def testAFilterFindsWhatHasTheValueAndNothingElse(client, kind, name, of):
  everything = rows(client, kind)
  value = rows(client, of)[-1][name]
  found = rows(client, kind, **{name: value})
  assert found == [one for one in everything if one[name] == value] != []
  if name + "s" in specified[kind].get("search", []):
    assert client.post(f"/brapi/v2/search/{kind}", json={name + "s": [value, "none-such"]}).json["result"]["data"] == found


def testAProgramLeadsToItsStudies(client, location):
  workspace = Workspace.open(location, Actor.operator("t"))
  place = workspace.addPlace("station/trials", "other", "Other / else")
  workspace.moveTrial("MAX-1", place.path)
  workspace.close()
  programs = {one["programName"]: one["programDbId"] for one in rows(client, "programs")}
  assert programs == {"Research station / Trials / Study": "station.trials.study", "Research station / Trials / Other / else": "station.trials.other"}
  assert [one["studyDbId"] for one in rows(client, "studies", programDbId="station.trials.other")] == ["MAX-1"]
  [trial] = rows(client, "trials", programDbId="station.trials.other")
  assert (trial["trialDbId"], trial["trialName"]) == ("station.trials.other~P-7", "P-7"), "the trial came with a protocol this store does not hold"
  assert [one["studyDbId"] for one in rows(client, "studies", trialDbId=trial["trialDbId"])] == ["MAX-1"]


def testEverySearchOfTheSpecificationIsAnsweredOrRefused(client):
  refused = set()
  for kind in kinds:
    for name in specified[kind].get("search", []):
      value = {"page": 0, "pageSize": 3, "sortBy": "studyDbId", "sortOrder": "asc", "active": False, "includeObservations": False}.get(name, "2030-01-01T00:00:00Z" if "Range" in name else ["none-such"])
      if "observationLevel" in name:
        value = [{"levelName": "plot", "levelCode": "0"}]
      answer = client.post(f"/brapi/v2/search/{kind}", json={name: value})
      if answer.status_code != 200:
        assert "cannot be asked for by" in answer.text or "not a" in answer.text, answer.text
        refused.add((kind, name))
      elif isinstance(value, list):
        assert answer.json["result"]["data"] == [], (kind, name)
  assert refused == {
    ("locations", "altitudeMax"), ("locations", "altitudeMin"), ("locations", "coordinates"), ("locations", "instituteAddresses"), ("locations", "locationTypes"),
    ("observationunits", "observationVariableDbIds"), ("observationunits", "observationVariableNames"), ("observationunits", "observationVariablePUIs"),
    ("studies", "observationVariableNames"), ("trials", "searchDateRangeEnd"), ("trials", "searchDateRangeStart"),
    ("variables", "dataTypes"), ("variables", "traitAttributes"), ("variables", "traitClasses"), ("variables", "traitEntities")}


def testAStudysVariablesAndActivity(client, location):
  [study] = rows(client, "studies", studyDbId="PAGES-1")
  assert study["observationVariableDbIds"] == [one["observationVariableDbId"] for one in rows(client, "variables", studyDbId="PAGES-1")]
  assert [one["studyDbId"] for one in rows(client, "studies", observationVariableDbId=study["observationVariableDbIds"][1])] == ["PAGES-1"]
  workspace = Workspace.open(location, Actor.operator("t"))
  workspace.closeTrial("PAGES-1", datetime.date(2025, 9, 1))
  workspace.close()
  assert "PAGES-1" not in [one["studyDbId"] for one in rows(client, "studies", active="true")]
  assert [one["studyDbId"] for one in rows(client, "studies", active="false")] == ["PAGES-1"]


def testStudiesAreSorted(client):
  codes = [one["studyCode"] for one in rows(client, "studies", sortBy="studyCode")]
  assert codes == sorted(codes) and len(codes) == 3
  assert [one["studyCode"] for one in rows(client, "studies", sortBy="studyCode", sortOrder="desc")] == codes[::-1]


def testPagesTogetherAreTheWhole(client):
  whole = get(client, "observationunits")
  count = whole["metadata"]["pagination"]["totalCount"]
  assert count == len(whole["result"]["data"])
  pages = [get(client, "observationunits", page=page, pageSize=50) for page in range(-(-count // 50))]
  assert [one for page in pages for one in page["result"]["data"]] == whole["result"]["data"]
  assert pages[1]["metadata"]["pagination"] == {"currentPage": 1, "pageSize": 50, "totalCount": count, "totalPages": len(pages)}


def testUnitsAreTheLayout(client, location):
  workspace = Workspace.open(location, Actor.operator("t"))
  layout, package = workspace.layoutFor("PAGES-1"), workspace.loadPackage("PAGES-1")
  workspace.close()
  units = {one["observationUnitName"]: one for one in rows(client, "observationunits", studyDbId="PAGES-1", observationUnitLevelName="plot")}
  assert set(units) == {str(plot.plotNumber) for plot in (*layout.plots, *layout.checkPlots)}
  levels = {(factor.name, level.levelCode): level.name for factor in package.factors for level in factor.levels}
  for plot in layout.plots:
    unit, treatment = units[str(plot.plotNumber)], next(one for one in package.treatments if one.treatmentCode == plot.treatmentCode)
    assert unit["treatments"] == [{"factor": factor.name, "modality": levels[factor.name, treatment.factorLevels[factor.factorCode]]} for factor in package.factors]
    position = unit["observationUnitPosition"]
    assert (position["entryType"], position["observationLevelRelationships"][0]) == ("CHECK" if treatment.treatmentCode in package.checkCodes else "TEST", {"levelName": "block", "levelOrder": 0, "levelCode": str(plot.block)})
  assert {units[str(check.plotNumber)]["observationUnitPosition"]["entryType"] for check in layout.checkPlots} == {"CHECK"}
  assert {one["germplasmName"] for one in units.values()} == {package.planting.cultivar} == {one["germplasmName"] for one in rows(client, "germplasm", studyDbId="PAGES-1")}
  assert units["102"]["additionalInfo"]["deviations"] == "1" and "deviations" not in units["101"]["additionalInfo"]
  walked = [str(plot["plot"]) for plot in walkingOrder(layout)]
  assert sorted(units, key=lambda name: units[name]["additionalInfo"]["walkingOrder"]) == walked and len(walked) > 9, "Field Book sorts the numbers as text"
  samples = rows(client, "observationunits", studyDbId="PAGES-1", observationUnitLevelName="sample", observationUnitLevelRelationshipName="plot", observationUnitLevelRelationshipCode="102")
  most = max(one.subsamples.count for one in package.assessments if one.subsamples is not None)
  assert [one["observationUnitDbId"] for one in samples] == [f"PAGES-1.102.{number}" for number in range(1, most + 1)]
  main = rows(client, "observationunits", observationUnitLevelRelationshipName="sub-block", observationUnitLevelRelationshipCode="1")
  assert main and {one["studyDbId"] for one in main} == {identifier(_splitPlot().trial.trialCode)}


def testFieldBookSendsValuesAndTakesThemBack(client, location):
  units, variable = yieldPlots(client)
  sent = [fieldBookObservation(unit, variable, str(5 + number / 10), number) for number, unit in enumerate(units[:3])]
  written = client.post("/brapi/v2/observations", json=sent).json["result"]["data"]
  assert [one["externalReferences"] for one in written] == [one["externalReferences"] for one in sent]
  assert [one["observationUnitDbId"] for one in written] == [one["observationUnitDbId"] for one in sent] and [one["value"] for one in written] == ["5", "5.1", "5.2"]
  assert (written[0]["collector"], written[0]["observationTimeStamp"]) == ("Ana", "2025-05-20T08:01:02-07:00")
  held = {one["observationDbId"]: one for one in rows(client, "observations", studyDbId="PAGES-1")}
  assert held == {one["observationDbId"]: {name: value for name, value in one.items() if name != "externalReferences"} for one in written}
  again = client.post("/brapi/v2/observations", json=sent)
  assert again.status_code == 200 and again.json["result"]["data"] == written
  dbID = written[1]["observationDbId"]
  changed = client.put("/brapi/v2/observations", json={dbID: fieldBookObservation(units[1], variable, "6.25", 1, collector="Ben", observationDbId=dbID)})
  assert (changed.status_code, changed.json["result"]["data"][0]["value"], changed.json["result"]["data"][0]["collector"]) == (200, "6.25", "Ben")
  workspace = Workspace.open(location, Actor.operator("t"))
  states = workspace.valueHistory("PAGES-1", "YIELD", 101 if units[1]["observationUnitName"] == "101" else int(units[1]["observationUnitName"]))
  workspace.close()
  assert [(one.value, one.observedBy, one.surface) for one in states] == [(5.1, "Ana", "api"), (6.25, "Ben", "api")]


def testAValueInAnothersPlaceIsRefusedAndNoneOfTheRequestIsSaved(client):
  units, variable = yieldPlots(client)
  assert client.post("/brapi/v2/observations", json=[fieldBookObservation(units[0], variable, "5", 1)]).status_code == 200
  answer = client.post("/brapi/v2/observations", json=[fieldBookObservation(units[1], variable, "6", 2), fieldBookObservation(units[0], variable, "5.5", 3)])
  assert answer.status_code == 400 and "already holds other values" in answer.text and "has 5.0, given 5.5" in answer.text
  assert [one["value"] for one in rows(client, "observations")] == ["5"]


@pytest.mark.parametrize("change, said", [
  ({"value": "much"}, "'much' for numeric assessment 'YIELD' is not a number"), ({"value": "-1"}, "below the minimum"),
  ({"observationVariableDbId": "YIELD.0000000000"}, "import the trial's variables again"), ({"studyDbId": "MAX-1"}, "is not of study 'MAX-1'"),
  ({"observationUnitDbId": "PAGES-1.999"}, "plots [999] are not in trial"), ({"observationUnitDbId": "PAGES-1"}, "no observationUnitDbId 'PAGES-1'"),
  ({"observationUnitDbId": "PAGES-1.101.1"}, "takes no subsamples"), ({"observationVariableDbId": None}, "names its observationUnitDbId and its observationVariableDbId"),
  ({"observationTimeStamp": 5}, "observationTimeStamp")])
def testAnObservationThatDoesNotFitIsRefused(client, change, said):
  units, variable = yieldPlots(client)
  answer = client.post("/brapi/v2/observations", json=[fieldBookObservation(units[0], variable, "5", 1) | change])
  assert (answer.status_code, answer.mimetype) == (400, "text/plain") and said in answer.text
  assert rows(client, "observations") == []


def testSubsamplesAreUnitsOfTheirOwn(client):
  [severity] = [one for one in rows(client, "variables", studyDbId="PAGES-1") if one["observationVariableName"] == "SEV0"]
  assert severity["additionalInfo"]["observationLevelNames"] == ["sample"]
  samples = rows(client, "observationunits", studyDbId="PAGES-1", observationUnitLevelName="sample", observationUnitLevelRelationshipName="plot", observationUnitLevelRelationshipCode="101")
  written = client.post("/brapi/v2/observations", json=[fieldBookObservation(samples[1], severity, "12", 1)]).json["result"]["data"]
  assert (written[0]["observationDbId"], written[0]["observationUnitName"]) == ("PAGES-1.101.2~SEV0", "101-2")
  assert rows(client, "observations", observationUnitLevelName="sample", observationUnitLevelCode="2")[0]["observationDbId"] == "PAGES-1.101.2~SEV0"
  assert rows(client, "observations", observationUnitLevelName="plot") == []


def testAMissingValueIsKeptAsMissing(client, location):
  units, variable = yieldPlots(client)
  [written] = client.post("/brapi/v2/observations", json=[fieldBookObservation(units[0], variable, "NA", 1)]).json["result"]["data"]
  assert written["value"] == "NA" and rows(client, "observations")[0]["value"] == "NA"
  workspace = Workspace.open(location, Actor.operator("t"))
  assert [one.value for one in workspace.loadObservations("PAGES-1")] == [None]
  workspace.close()


def testObservationsOfATime(client):
  units, variable = yieldPlots(client)
  client.post("/brapi/v2/observations", json=[fieldBookObservation(units[0], variable, "5", 1), fieldBookObservation(units[1], variable, "6", 2, observationTimeStamp="2025-06-01T00:00:00Z")])
  assert [one["value"] for one in rows(client, "observations", observationTimeStampRangeStart="2025-05-31T00:00:00Z")] == ["6"]
  assert [one["value"] for one in rows(client, "observations", observationTimeStampRangeEnd="2025-05-20T15:01:02Z")] == []
  assert [one["value"] for one in rows(client, "observations", observationTimeStampRangeEnd="2025-05-20T15:01:03Z")] == ["5"]


def testAChangeNeedsAReasonWhereOneIsRequired(client, location):
  units, variable = yieldPlots(client)
  [written] = client.post("/brapi/v2/observations", json=[fieldBookObservation(units[0], variable, "5", 1)]).json["result"]["data"]
  workspace = Workspace.open(location, Actor.operator("t"))
  workspace.setSetting("server", "editing.changeReason", "required")
  dbID = written["observationDbId"]
  assert client.put(f"/brapi/v2/observations/{dbID}", json={"value": "6"}).status_code == 400
  answer = client.put(f"/brapi/v2/observations/{dbID}", json={"value": "6", "additionalInfo": {"reason": "misread"}})
  assert (answer.status_code, answer.json["result"]["value"]) == (200, "6")
  assert workspace.valueHistory("PAGES-1", "YIELD")[-1].reason == "misread"
  workspace.close()
  assert client.put("/brapi/v2/observations/PAGES-1", json={"value": "6"}).status_code == 404
  assert client.put(f"/brapi/v2/observations/{dbID}", json={"value": "6", "observationUnitDbId": "PAGES-1.103"}).status_code == 400


def testOneVariableServesTheTrialsThatRateTheSame(client, location):
  workspace = Workspace.open(location, Actor.operator("t"))
  pages = json.loads((Path(__file__).parent / "fixtures" / "factorialEfficacyTrial.json").read_text(encoding="utf-8"))
  for code, unit in (("PAGES-2", "kg/ha"), ("PAGES-3", "t/ha")):
    pages["trial"]["trialCode"] = code
    for rating in pages["ratings"]:
      if rating["ratingCode"] == "YIELD":
        rating["unit"] = unit
    workspace.addPackage(TrialPackage.model_validate(pages), workspace.placeOf("PAGES-1"))
  workspace.close()
  dbIDs = {study: yieldPlots(client, study)[1]["observationVariableDbId"] for study in ("PAGES-1", "PAGES-2", "PAGES-3")}
  assert dbIDs["PAGES-1"] == dbIDs["PAGES-2"] != dbIDs["PAGES-3"]
  units, variable = yieldPlots(client, "PAGES-2")
  assert client.post("/brapi/v2/observations", json=[fieldBookObservation(units[0], variable, "5", 1)]).status_code == 200
  [other] = rows(client, "variables", observationVariableDbId=dbIDs["PAGES-3"])
  assert client.post("/brapi/v2/observations", json=[fieldBookObservation(units[1], other, "5", 1)]).status_code == 400


def testATokenShowsOnlyWhatItsAccountMaySee(location):
  workspace = Workspace.open(location, Actor.operator("t"))
  for name, role, scope in (("tech", "dataCollector", "trial:MAX-1"), ("boss", "administrator", "server")):
    workspace.createAccount(name, name, password="correct horse battery")
    workspace.assignRole(RoleAssignment(userName=name, roleCode=role, scope=scope))
  workspace.setSetting("server", "identity.signInMode", SignInMode.accounts.value)
  token = workspace.actingAs(workspace.actorForSession(workspace.signIn("tech", "correct horse battery", "web")[1], "web")).issueAPIToken("Field Book", 1)
  workspace.close()
  client = createApp(location).test_client()
  assert client.get("/brapi/v2/serverinfo").status_code == 200
  assert client.get("/brapi/v2/studies").status_code == 401
  own = {"Authorization": f"Bearer {token}"}
  assert [one["studyDbId"] for one in client.get("/brapi/v2/studies", headers=own).json["result"]["data"]] == ["MAX-1"]
  assert {one["studyDbId"] for one in client.get("/brapi/v2/observationunits", headers=own).json["result"]["data"]} == {"MAX-1"}
  assert client.get("/brapi/v2/studies/PAGES-1", headers=own).status_code == 404
  refused = client.post("/brapi/v2/observations", headers=own, json=[{"observationUnitDbId": "PAGES-1.101", "observationVariableDbId": "YIELD.x", "value": "1"}])
  assert refused.status_code == 404


@pytest.mark.parametrize("parts", [("ESV-2025-01",), ("SEV 14",), ("a.b", "c_d", "e~f"), ("Weizen für Süd", "12"), ("100 %",)])
def testAnIdentifierIsReadBack(parts):
  dbID = identifier(*parts)
  assert partsOf(dbID) == list(parts) and all(sign.isascii() and (sign.isalnum() or sign in "-_.") for sign in dbID)


def testIdentifiersDoNotCollide():
  parts = ["".join(signs) for length in (1, 2, 3) for signs in itertools.product("a._2 E", repeat=length)]
  assert len({identifier(one) for one in parts}) == len(parts)
  assert [partsOf(one) for one in ("a_2e", "a%20b", "a b", "_FF")] == [None] * 4
