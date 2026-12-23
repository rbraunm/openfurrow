# SPDX-License-Identifier: Apache-2.0
"""Nothing to record: a plot somebody looked at where there was no plant, no sample, nothing to score."""

import pytest
from pydantic import ValidationError

from analysisDocuments import codes, documentOf
from openfurrow.fieldWork import recordedPlots, workDue
from openfurrow.identity import Actor
from openfurrow.schema import Observation
from openfurrow.workspace import Workspace
from storeHelpers import standardStudy


@pytest.fixture
def store(newStore):
  workspace = Workspace.create(newStore("notAvailable"), Actor.operator("t"))
  document = documentOf({"designType": "rcbd", "replications": 3}, treatments=codes)
  workspace.addDocument(document, standardStudy(workspace))
  yield workspace, document
  workspace.close()


def valuesOf(workspace):
  return {one.plotNumber: one for one in workspace.loadObservations("KIT-1") if one.assessmentCode == "YIELD"}


def testAValueAndNothingToRecordAreNotBothTrue():
  with pytest.raises(ValidationError, match="a value and 'nothing to record' are not both true"):
    Observation(plotNumber=101, assessmentCode="YIELD", value=5.0, notAvailable=True)
  held = Observation(plotNumber=101, assessmentCode="YIELD", value=None, notAvailable=True)
  assert (held.value, held.notAvailable) == (None, True)
  assert Observation(plotNumber=101, assessmentCode="YIELD", value=None).notAvailable is False


def testTheMarkIsKeptWhereAnEmptyValueIsTakenOut(store):
  workspace, document = store
  plot = document.layout[0].plotNumber
  before = len(valuesOf(workspace))
  workspace.recordValues("KIT-1", "YIELD", [Observation(plotNumber=plot, assessmentCode="YIELD", value=None, notAvailable=True)], "nothing to weigh")
  held = valuesOf(workspace)
  assert held[plot].notAvailable and held[plot].value is None
  assert len(held) == before, "the plot keeps its row"

  workspace.recordValues("KIT-1", "YIELD", [Observation(plotNumber=plot, assessmentCode="YIELD", value=5.0)], "weighed after all")
  assert valuesOf(workspace)[plot].value == 5.0 and not valuesOf(workspace)[plot].notAvailable
  workspace.recordValues("KIT-1", "YIELD", [Observation(plotNumber=plot, assessmentCode="YIELD", value=None)], "taken out")
  assert plot not in valuesOf(workspace), "an empty value with no mark takes the row away"


def testAMarkedPlotIsWorkDoneAndNoValue(store):
  workspace, document = store
  plots = [plot.plotNumber for plot in document.layout]
  workspace.recordValues("KIT-1", "YIELD", [Observation(plotNumber=number, assessmentCode="YIELD", value=None) for number in plots], "start again")
  layout = workspace.layoutFor("KIT-1")
  assert recordedPlots(layout, workspace.loadObservations("KIT-1"))[1].get("YIELD", 0) == 0
  workspace.recordValues("KIT-1", "YIELD", [
    Observation(plotNumber=number, assessmentCode="YIELD", value=None, notAvailable=True) for number in plots], "the field was grazed")
  count, done = recordedPlots(layout, workspace.loadObservations("KIT-1"))
  assert done["YIELD"] == len(plots) == count, "every plot is done, and none holds a value"
  assert all(one.value is None for one in valuesOf(workspace).values())
  package = workspace.loadPackage("KIT-1")
  assert [one for one in workDue(package, count, done) if one.code == "YIELD"] == [], "the calendar asks for it no more"


def testTheAnalysisTreatsAMarkedPlotAsMissing(store):
  workspace, document = store
  plot = document.layout[0].plotNumber
  workspace.recordValues("KIT-1", "YIELD", [Observation(plotNumber=plot, assessmentCode="YIELD", value=None, notAvailable=True)], "nothing to weigh")
  with pytest.raises(Exception, match="missing"):
    workspace.analyze("KIT-1", "YIELD")
  workspace.setSetting("server", "analysis.missingPlots", "leastSquares")
  held = workspace.analyze("KIT-1", "YIELD")
  assert [one.plotNumber for one in held.missingCells] == [plot], "it is a missing plot, left out as any other"


def testTheReportSaysWhichPlotsWereLookedAt(store):
  workspace, document = store
  plot = document.layout[0].plotNumber
  workspace.setSetting("server", "analysis.missingPlots", "leastSquares")
  assert "nothing to record" not in workspace.buildReport("KIT-1")
  workspace.recordValues("KIT-1", "YIELD", [Observation(plotNumber=plot, assessmentCode="YIELD", value=None, notAvailable=True)], "grazed")
  report = workspace.buildReport("KIT-1")
  assert f"somebody looked at these and found nothing to record: {plot}." in report
  assert f"plot {plot}" in report.lower(), "and it is named among the missing plots too"
