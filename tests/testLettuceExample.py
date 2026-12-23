# SPDX-License-Identifier: Apache-2.0
"""The demonstration store is made whole, says its numbers are invented, and shows what its guide promises."""

import importlib.util
from pathlib import Path

import pytest

from openfurrow.identity import Actor, RoleAssignment
from openfurrow.service import createApp
from openfurrow.workspace import Workspace

script = Path(__file__).parent.parent / "examples" / "lettuceFusarium" / "makeStore.py"


@pytest.fixture
def location(newStore):
  specification = importlib.util.spec_from_file_location("lettuceDemonstration", script)
  module = importlib.util.module_from_spec(specification)
  specification.loader.exec_module(module)
  module.makeStore(newStore("lettuce"))
  return newStore("lettuce")


def testTheDemonstrationShowsWhatItsGuidePromises(location):
  workspace = Workspace.open(location, Actor.operator("test"))
  assert [code for code, _ in workspace.listTrials()] == ["LFW-2025", "LFW-2026"]
  assert all("invented numbers" in title for _, title in workspace.listTrials())
  observations = workspace.loadObservations("LFW-2025")
  numbers = {plot.plotNumber for plot in workspace.layoutFor("LFW-2025").plots}
  # 47 plots rated plant by plant and at harvest, and a soil sample of every plot, 307 among them: it was taken before the flood.
  assert len(observations) == 47 * 51 + len(numbers)
  assert {one.plotNumber for one in observations} == numbers
  assert {one.plotNumber for one in observations if one.assessmentCode != "SOIL0"} == numbers - {307}
  report = workspace.buildReport("LFW-2025")
  assert "Scores of Disease severity: 0 = No symptoms;" in report and "plot 307 (treatment V09, block 3), excluded by deviation 1" in report
  assert "| Error | 32 | 1.2422 | 0.0388 |" in report and "| V12 | Variety 12 | 3.055 | 4 | 0.099 | a |" in report
  assert workspace.loadObservations("LFW-2026") == [] and workspace.protocolDifferences("LFW-2026") == []
  layouts = [[plot.treatmentCode for plot in workspace.layoutFor(code).plots] for code in ("LFW-2025", "LFW-2026")]
  assert layouts[0] != layouts[1] and sorted(layouts[0]) == sorted(layouts[1])
  assert [run.note for run in workspace.analysisRuns("LFW-2025")] == ["For the field day"]
  workspace.close()


def testNextSeasonsTrialOpensReadyToRatePlantByPlant(location):
  client = createApp(location).test_client()
  told = client.get("/trials/LFW-2026/collect/data").get_json()
  [wilt] = told["assessments"]
  assert (wilt["code"], wilt["subsamples"], [score["value"] for score in wilt["scores"]]) == ("WILT75", 50, [0, 1, 2, 3, 4])
  assert len(told["plots"]) == 48 and set(told["plots"][0]["values"]) == {None}


def testAnEmptyStoreOffersTheDemonstrationOnceToWhoeverMayManageIt(newStore):
  workspace = Workspace.create(newStore("empty"), Actor.operator("test"))
  client, origin = createApp(newStore("empty")).test_client(), {"Origin": "http://localhost"}
  assert 'action="/demonstration"' in client.get("/").get_data(as_text=True)
  added = client.post("/demonstration", headers=origin)
  assert added.status_code == 302 and added.headers["Location"] == "/trials/LFW-2025"
  assert [code for code, _ in workspace.listTrials()] == ["LFW-2025", "LFW-2026"] and workspace.placeOf("LFW-2026") == "demonstration/lettuce/wilt"
  assert 'action="/demonstration"' not in client.get("/").get_data(as_text=True)
  assert client.post("/demonstration", headers=origin).headers["Location"] == "/" and len(workspace.listTrials()) == 2
  for code in ("LFW-2025", "LFW-2026"):
    workspace.deleteTrial(code)
  workspace.createAccount("vic", "Vic", None, "a long enough password")
  workspace.assignRole(RoleAssignment(roleCode="viewer", scope="server", userName="vic"))
  workspace.createAccount("ada", "Ada", None, "a long enough password")
  workspace.assignRole(RoleAssignment(roleCode="administrator", scope="server", userName="ada"))
  workspace.setSetting("server", "identity.signInMode", "accounts")
  client.post("/signin", data={"userName": "vic", "password": "a long enough password"}, headers=origin)
  assert 'action="/demonstration"' not in client.get("/").get_data(as_text=True) and client.post("/demonstration", headers=origin).status_code == 403
  workspace.close()


def testTheDemonstrationSendsASoilSampleOfEveryPlotToALaboratory(location):
  workspace = Workspace.open(location, Actor.operator("test"))
  numbers = sorted(plot.plotNumber for plot in workspace.layoutFor("LFW-2025").plots)
  samples = workspace.samples("LFW-2025")
  assert [one.sampleCode for one in samples] == [f"S{number}" for number in numbers]
  assert {one.assessmentCodes[0] for one in samples} == {"SOIL0"}
  [sent] = workspace.submissions("LFW-2025")
  assert sent.laboratory == "Demonstration plant pathology laboratory" and sent.reportReference == "DPPL-2025-0917"
  assert len(sent.sampleCodes) == len(numbers) and sent.isReported
  counted = [one for one in workspace.loadObservations("LFW-2025") if one.assessmentCode == "SOIL0"]
  assert sorted(one.plotNumber for one in counted) == numbers
  report = workspace.buildReport("LFW-2025")
  assert "| S101 | 101 | Soil, 0 to 12 inches, five cores bulked |" in report
  # The point of the pre-sowing count: the infested soil was the same under every variety.
  assert "## Assessment: Fusarium in the soil (SOIL0)" in report and "(P = 0.4811)" in report
  workspace.close()


def testEveryPageOfTheDemonstrationOpens(location):
  """What an evaluator opens first must open: every page of a trial, for the finished one and for next season's."""
  client = createApp(location).test_client()
  pages = ["", "/report", "/entry", "/samples", "/samples/labels", "/submissions/SOIL-2025", "/map", "/signs",
           "/tour", "/values", "/labels", "/deviations", "/approvals", "/inspections", "/attachments", "/analyses",
           "/quality", "/field-sheet", "/dataset", "/record/details", "/record/ratings", "/protocol", "/archive",
           "/history", "/transfer", "/invitations"]
  for code in ("LFW-2025", "LFW-2026"):
    for page in pages:
      if page == "/submissions/SOIL-2025" and code == "LFW-2026":
        continue
      answer = client.get(f"/trials/{code}{page}")
      assert answer.status_code == 200, f"/trials/{code}{page} answered {answer.status_code}"
  for page in ("/", "/places", "/protocols", "/products", "/trait-dictionaries", "/across-trials", "/calendar", "/tasks"):
    assert client.get(page).status_code == 200, page
