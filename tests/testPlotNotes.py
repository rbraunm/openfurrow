# SPDX-License-Identifier: Apache-2.0
"""Notes about plots: what a field worker says about one plot, and where it goes."""

import pytest
from pydantic import ValidationError

from analysisDocuments import codes, documentOf
from openfurrow import PlotNote, PlotNoteError, PlotNoteFacts, TrialDocument, Workspace, contentHash
from openfurrow.workspace import NotPermitted
from openfurrow.identity import Actor, RoleAssignment
from openfurrow.identity.model import ActorKind
from openfurrow.merge import notesToMerge
from openfurrow.schema.plotNote import notesByPlot
from storeHelpers import standardStudy


def noteOf(plotNumber=101, text="Flooded; the water stood over half the plot", **more):
  return PlotNoteFacts(plotNumber=plotNumber, text=text, writtenOn=more.pop("writtenOn", "2026-05-11"),
                       writtenBy=more.pop("writtenBy", "R. Ortiz"), **more)


def trialIn(workspace, trialCode="KIT-1"):
  document = documentOf({"designType": "rcbd", "replications": 3}, treatments=codes)
  package = document.package.model_dump(mode="json")
  package["trial"]["trialCode"] = trialCode
  workspace.addDocument(document.model_copy(update={"package": document.package.model_validate(package)}),
                        standardStudy(workspace))
  return document


def testANoteSaysWhatWasSeenAtOnePlot():
  note = PlotNote(number=1, **noteOf().model_dump())
  assert note.number == 1 and note.plotNumber == 101 and note.assessmentCode is None
  assert note.facts() == noteOf()
  with pytest.raises(ValidationError):
    noteOf(text="")
  with pytest.raises(ValidationError):
    noteOf(plotNumber=0)
  with pytest.raises(ValidationError):
    PlotNoteFacts(plotNumber=101, text="Flooded", writtenOn="2026-05-11", writtenBy=" ")


def testANoteNamesAPlotAndAnAssessmentOfItsTrial():
  document = documentOf({"designType": "rcbd", "replications": 3}, treatments=codes)
  plot = document.layout[0].plotNumber
  whole = document.model_copy(update={"plotNotes": [PlotNote(number=1, **noteOf(plot, assessmentCode="YIELD").model_dump())]})
  assert TrialDocument.model_validate(whole.model_dump(mode="json")).plotNotes[0].plotNumber == plot
  for broken, said in ((noteOf(10 ** 6), "plot 1000000, which this trial does not have"),
                       (noteOf(plot, assessmentCode="NOPE"), "assessment 'NOPE', which this trial does not have")):
    with pytest.raises(ValidationError, match=said):
      TrialDocument(package=document.package, layout=document.layout, checkPlots=document.checkPlots,
                    observations=document.observations, plotNotes=[PlotNote(number=1, **broken.model_dump())])
  with pytest.raises(ValidationError, match="note 1 is given twice"):
    TrialDocument(package=document.package, layout=document.layout, checkPlots=document.checkPlots,
                  observations=document.observations,
                  plotNotes=[PlotNote(number=1, **noteOf(plot).model_dump()), PlotNote(number=1, **noteOf(plot).model_dump())])


def testANoteIsNoPartOfTheContentHash():
  document = documentOf({"designType": "rcbd", "replications": 3}, treatments=codes)
  plot = document.layout[0].plotNumber
  withNote = document.model_copy(update={"plotNotes": [PlotNote(number=1, **noteOf(plot).model_dump())]})
  assert contentHash(withNote) == contentHash(document)


def testWhoeverEntersAValueMaySayWhatTheySaw(newStore):
  location = newStore("plotNotes")
  workspace = Workspace.create(location, Actor.operator("t"))
  document = trialIn(workspace)
  plot = document.layout[0].plotNumber
  account = workspace.createAccount("fieldWorker", "A field worker", password="aLongEnoughPassword1")
  workspace.assignRole(RoleAssignment(userName="fieldWorker", roleCode="dataCollector", scope="server"))
  collector = Workspace.open(location).actingAs(
    Actor(kind=ActorKind.account, accountID=account.accountID, userName=account.userName, surface="web"))
  written = collector.recordPlotNote("KIT-1", noteOf(plot, assessmentCode="YIELD"))
  assert written.number == 1 and written.writtenBy == "R. Ortiz"
  again = collector.recordPlotNote("KIT-1", noteOf(plot, text="Still under water a week later", writtenOn="2026-05-18"))
  assert again.number == 2
  assert [one.text for one in workspace.plotNotes("KIT-1")] == [noteOf().text, "Still under water a week later"]
  assert sorted(workspace.notesByPlot("KIT-1")) == [plot]
  assert len(workspace.notesByPlot("KIT-1")[plot]) == 2
  with pytest.raises(PlotNoteError):
    collector.recordPlotNote("KIT-1", noteOf(10 ** 6))
  workspace.close()
  collector.close()


def testAViewerMayNotWriteOne(newStore):
  location = newStore("plotNotesViewer")
  workspace = Workspace.create(location, Actor.operator("t"))
  document = trialIn(workspace)
  account = workspace.createAccount("looker", "A looker", password="aLongEnoughPassword1")
  workspace.assignRole(RoleAssignment(userName="looker", roleCode="viewer", scope="server"))
  viewer = Workspace.open(location).actingAs(
    Actor(kind=ActorKind.account, accountID=account.accountID, userName=account.userName, surface="web"))
  with pytest.raises(NotPermitted):
    viewer.recordPlotNote("KIT-1", noteOf(document.layout[0].plotNumber))
  workspace.close()
  viewer.close()


def testNotesTravelWithTheTrial(newStore, tmp_path):
  location = newStore("plotNotesTravel")
  workspace = Workspace.create(location, Actor.operator("t"))
  document = trialIn(workspace)
  plot = document.layout[0].plotNumber
  workspace.recordPlotNote("KIT-1", noteOf(plot))
  path = str(tmp_path / "trial.json")
  workspace.exportDocument("KIT-1", path)
  workspace.close()
  elsewhere = Workspace.create(newStore("plotNotesTravelTo"), Actor.operator("t"))
  standardStudy(elsewhere)
  elsewhere.importDocument(path, "station/trials/study")
  assert [one.text for one in elsewhere.plotNotes("KIT-1")] == [noteOf().text]
  elsewhere.close()


def testNotesOfTwoStoresAreBroughtTogetherWithoutDisagreeing():
  here = [PlotNote(number=1, **noteOf(101).model_dump())]
  there = [PlotNote(number=1, **noteOf(101).model_dump()), PlotNote(number=2, **noteOf(102, text="Sprayer missed the end").model_dump())]
  added, same = notesToMerge(here, there)
  assert [one.plotNumber for one in added] == [102] and same == 1
  assert notesToMerge(there, here) == ([], 1)


def testTheNotesOfEachPlotKeepTheOrderTheyWereWritten():
  notes = [PlotNote(number=3, **noteOf(101, text="third").model_dump()),
           PlotNote(number=1, **noteOf(101, text="first").model_dump()),
           PlotNote(number=2, **noteOf(202, text="other plot").model_dump())]
  assert [one.text for one in notesByPlot(notes)[101]] == ["first", "third"]
  assert [one.text for one in notesByPlot(notes)[202]] == ["other plot"]


def testTheReportSaysWhatWasSeenAtEachNotedPlot(newStore):
  location = newStore("plotNotesReport")
  workspace = Workspace.create(location, Actor.operator("t"))
  document = trialIn(workspace)
  plot = document.layout[0].plotNumber
  assert "No note was written about a plot." in workspace.buildReport("KIT-1")
  workspace.recordPlotNote("KIT-1", noteOf(plot, assessmentCode="YIELD"))
  workspace.recordPlotNote("KIT-1", noteOf(document.layout[1].plotNumber, text="Sprayer missed the south end"))
  report = workspace.buildReport("KIT-1")
  section = report.split("## Notes from the field")[1].split("## ")[0]
  assert "No note was written" not in section
  assert noteOf().text in section and "Sprayer missed the south end" in section
  assert "YIELD" in section and "R. Ortiz" in section
  assert f"| 1 | {plot} |" in section.replace("  ", " ")
  workspace.close()
