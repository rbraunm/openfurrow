# SPDX-License-Identifier: Apache-2.0
"""The demonstration store is made whole, says its numbers are invented, and shows what its guide promises."""

import importlib.util
from pathlib import Path

import pytest

from openfurrow.identity import Actor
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
  assert len(observations) == 47 * 51 and {one.plotNumber for one in observations} == {plot.plotNumber for plot in workspace.layoutFor("LFW-2025").plots} - {307}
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
