# SPDX-License-Identifier: Apache-2.0
"""Samples taken from plots, the laboratories they go to, and the results that come back."""

import datetime

import pytest
from pydantic import ValidationError

from analysisDocuments import codes, documentOf
from openfurrow import Sample, SampleError, Submission, TrialDocument, Workspace, contentHash
from openfurrow.cli.main import main
from openfurrow.identity import Actor, RoleAssignment
from openfurrow.identity.model import ActorKind
from openfurrow.schema.sample import samplesAwaited, samplesHeld, submissionOfSample
from openfurrow.transfer import mergeFrom
from openfurrow.editing import ConfirmationNeeded, EditRefused
from openfurrow.workspace import NotFoundError, NotPermitted
from storeHelpers import standardStudy


def sampleOf(sampleCode="S-001", plotNumber=101, **more):
  return Sample(sampleCode=sampleCode, plotNumber=plotNumber, material=more.pop("material", "grain"),
                takenOn=more.pop("takenOn", "2026-09-14"), takenBy=more.pop("takenBy", "R. Ortiz"),
                assessmentCodes=more.pop("assessmentCodes", ["YIELD"]), **more)


def submissionOf(submissionCode="L-1", sampleCodes=("S-001",), **more):
  return Submission(submissionCode=submissionCode, laboratory=more.pop("laboratory", "State Seed Laboratory"),
                    sentOn=more.pop("sentOn", "2026-09-16"), sentBy=more.pop("sentBy", "R. Ortiz"),
                    sampleCodes=list(sampleCodes), **more)


def trialIn(workspace, trialCode="KIT-1"):
  document = documentOf({"designType": "rcbd", "replications": 3}, treatments=codes)
  package = document.package.model_dump(mode="json")
  package["trial"]["trialCode"] = trialCode
  workspace.addDocument(document.model_copy(update={"package": document.package.model_validate(package)}),
                        standardStudy(workspace))
  return document


def testASampleSaysWhatWasTakenFromWhichPlot():
  sample = sampleOf(amount={"value": 500, "unit": "g"}, storage="frozen at -20 C")
  assert sample.plotNumber == 101 and sample.amount.value == 500 and sample.subsample is None
  with pytest.raises(ValidationError, match="greater than zero"):
    sampleOf(amount={"value": 0, "unit": "g"})
  with pytest.raises(ValidationError, match="names an assessment twice"):
    sampleOf(assessmentCodes=["YIELD", "YIELD"])
  with pytest.raises(ValidationError):
    sampleOf(assessmentCodes=[])
  with pytest.raises(ValidationError):
    sampleOf(plotNumber=0)


def testASubmissionIsReceivedAndReportedAfterItWasSent():
  sent = submissionOf()
  assert not sent.isReported and sent.receivedOn is None
  reported = submissionOf(receivedOn="2026-09-18", reportedOn="2026-10-02", reportReference="SSL-2026-4471")
  assert reported.isReported and reported.reportedOn == datetime.date(2026, 10, 2)
  with pytest.raises(ValidationError, match="cannot have been received before"):
    submissionOf(receivedOn="2026-09-15")
  with pytest.raises(ValidationError, match="before the day it reached the laboratory"):
    submissionOf(receivedOn="2026-09-18", reportedOn="2026-09-17")
  with pytest.raises(ValidationError, match="no day it was reported"):
    submissionOf(reportReference="SSL-2026-4471")
  with pytest.raises(ValidationError, match="names a sample twice"):
    submissionOf(sampleCodes=("S-001", "S-001"))


def testASampleNamesAPlotAndAssessmentsOfItsTrial():
  document = documentOf({"designType": "rcbd", "replications": 3}, treatments=codes)
  plot = document.layout[0].plotNumber
  whole = document.model_copy(update={"samples": [sampleOf(plotNumber=plot)]})
  assert TrialDocument.model_validate(whole.model_dump(mode="json")).samples[0].plotNumber == plot
  for broken, said in ((sampleOf(plotNumber=10 ** 6), "plot 1000000 is not in the trial"),
                       (sampleOf(plotNumber=plot, assessmentCodes=["NOPE"]), "assessment 'NOPE' is not declared")):
    with pytest.raises(ValidationError, match=said):
      document.model_copy(update={"samples": [broken]}).model_validate(
        document.model_copy(update={"samples": [broken]}).model_dump(mode="json"))
  twice = [sampleOf(plotNumber=plot), sampleOf(plotNumber=plot)]
  with pytest.raises(ValidationError, match="is given twice"):
    TrialDocument.model_validate(document.model_copy(update={"samples": twice}).model_dump(mode="json"))


def testASubmissionCarriesSamplesOfTheTrialOnceEach():
  document = documentOf({"designType": "rcbd", "replications": 3}, treatments=codes)
  plot = document.layout[0].plotNumber
  taken = [sampleOf(plotNumber=plot), sampleOf("S-002", plotNumber=plot)]

  def built(samples, submissions):
    whole = document.model_copy(update={"samples": samples, "submissions": submissions})
    return TrialDocument.model_validate(whole.model_dump(mode="json"))

  assert len(built(taken, [submissionOf(sampleCodes=("S-001", "S-002"))]).submissions[0].sampleCodes) == 2
  with pytest.raises(ValidationError, match="is not a sample of this trial"):
    built(taken, [submissionOf(sampleCodes=("S-009",))])
  with pytest.raises(ValidationError, match="a sample is sent once"):
    built(taken, [submissionOf(sampleCodes=("S-001",)), submissionOf("L-2", sampleCodes=("S-001",))])
  with pytest.raises(ValidationError, match="before sample 'S-001' was taken"):
    built(taken, [submissionOf(sentOn="2026-09-13")])
  with pytest.raises(ValidationError, match="is given twice"):
    built(taken, [submissionOf(sampleCodes=("S-001",)), submissionOf(sampleCodes=("S-002",))])


def testNoLaboratoryFillsAnAssessmentWorkedOutFromOthers():
  document = documentOf(
    {"designType": "rcbd", "replications": 3}, treatments=codes,
    ratings=[{"ratingCode": "WT", "name": "Plot weight", "dataType": "numeric", "unit": "kg"},
             {"ratingCode": "YIELD", "name": "Yield", "dataType": "numeric", "unit": "kg/ha"}],
    assessments=[{"assessmentCode": "WT", "ratingCode": "WT"},
                 {"assessmentCode": "YIELD", "ratingCode": "YIELD",
                  "calculation": {"yieldFromPlot": {"weightAssessmentCode": "WT", "harvestedArea": {"value": 12, "unit": "m2"}}}}])
  plot = document.layout[0].plotNumber
  whole = document.model_copy(update={"samples": [sampleOf(plotNumber=plot, assessmentCodes=["YIELD"])]})
  with pytest.raises(ValidationError, match="is worked out from others, so no laboratory fills it"):
    TrialDocument.model_validate(whole.model_dump(mode="json"))
  fine = document.model_copy(update={"samples": [sampleOf(plotNumber=plot, assessmentCodes=["WT"])]})
  assert TrialDocument.model_validate(fine.model_dump(mode="json")).samples[0].assessmentCodes == ["WT"]


def testASampleOfAnAssessmentWithSubsamplesSaysWhichItIs():
  plain = documentOf({"designType": "rcbd", "replications": 3}, treatments=codes)
  stated = plain.package.model_dump(mode="json")
  stated["assessments"][0]["subsamples"] = {"count": 4, "rule": "mean"}
  document = TrialDocument(package=plain.package.model_validate(stated), layout=plain.layout,
                           checkPlots=plain.checkPlots)
  plot = document.layout[0].plotNumber

  def built(sample):
    whole = document.model_copy(update={"samples": [sample]})
    return TrialDocument.model_validate(whole.model_dump(mode="json"))

  assert built(sampleOf(plotNumber=plot, subsample=3)).samples[0].subsample == 3
  with pytest.raises(ValidationError, match="takes subsamples, so the sample says which it is of"):
    built(sampleOf(plotNumber=plot))
  with pytest.raises(ValidationError, match="takes 4 subsamples of a plot"):
    built(sampleOf(plotNumber=plot, subsample=5))


def testASampleIsNoPartOfTheContentHash():
  document = documentOf({"designType": "rcbd", "replications": 3}, treatments=codes)
  plot = document.layout[0].plotNumber
  carried = document.model_copy(update={"samples": [sampleOf(plotNumber=plot)],
                                        "submissions": [submissionOf()]})
  assert contentHash(carried) == contentHash(document)


def testWhatIsHeldAndWhatIsAwaited():
  taken = [sampleOf(), sampleOf("S-002"), sampleOf("S-003")]
  submissions = [submissionOf(sampleCodes=("S-001",), receivedOn="2026-09-18", reportedOn="2026-10-02"),
                 submissionOf("L-2", sampleCodes=("S-002",))]
  assert [one.sampleCode for one in samplesHeld(taken, submissions)] == ["S-003"]
  assert [one.sampleCode for one in samplesAwaited(taken, submissions)] == ["S-002"]
  assert submissionOfSample("S-001", submissions).submissionCode == "L-1"
  assert submissionOfSample("S-003", submissions) is None


def testWhoeverEntersAValueMayTakeASample(newStore):
  location = newStore("samples")
  workspace = Workspace.create(location, Actor.operator("t"))
  document = trialIn(workspace)
  plot = document.layout[0].plotNumber
  account = workspace.createAccount("fieldWorker", "A field worker", password="aLongEnoughPassword1")
  workspace.assignRole(RoleAssignment(userName="fieldWorker", roleCode="dataCollector", scope="server"))
  collector = Workspace.open(location).actingAs(
    Actor(kind=ActorKind.account, accountID=account.accountID, userName=account.userName, surface="web"))
  taken = collector.takeSample("KIT-1", sampleOf(plotNumber=plot, amount={"value": 500, "unit": "g"}))
  assert taken.sampleCode == "S-001" and taken.amount.unit == "g"
  collector.takeSample("KIT-1", sampleOf("S-002", plotNumber=plot))
  assert [one.sampleCode for one in workspace.samples("KIT-1")] == ["S-001", "S-002"]
  with pytest.raises(SampleError, match="plot 1000000 is not in the trial"):
    collector.takeSample("KIT-1", sampleOf("S-003", plotNumber=10 ** 6))
  workspace.close()
  collector.close()


def testAViewerTakesNone(newStore):
  location = newStore("samplesViewer")
  workspace = Workspace.create(location, Actor.operator("t"))
  document = trialIn(workspace)
  account = workspace.createAccount("looker", "A looker", password="aLongEnoughPassword1")
  workspace.assignRole(RoleAssignment(userName="looker", roleCode="viewer", scope="server"))
  viewer = Workspace.open(location).actingAs(
    Actor(kind=ActorKind.account, accountID=account.accountID, userName=account.userName, surface="web"))
  with pytest.raises(NotPermitted):
    viewer.takeSample("KIT-1", sampleOf(plotNumber=document.layout[0].plotNumber))
  workspace.close()
  viewer.close()


def testASampleAlreadySentIsNotChanged(newStore):
  workspace = Workspace.create(newStore("samplesSent"), Actor.operator("t"))
  document = trialIn(workspace)
  plot = document.layout[0].plotNumber
  workspace.takeSample("KIT-1", sampleOf(plotNumber=plot))
  changed = workspace.changeSample("KIT-1", sampleOf(plotNumber=plot, material="grain, cleaned"))
  assert changed.material == "grain, cleaned"
  with pytest.raises(SampleError, match="already says exactly that"):
    workspace.changeSample("KIT-1", sampleOf(plotNumber=plot, material="grain, cleaned"))
  with pytest.raises(NotFoundError, match="no sample 'S-900'"):
    workspace.changeSample("KIT-1", sampleOf("S-900", plotNumber=plot))
  workspace.submitSamples("KIT-1", submissionOf())
  with pytest.raises(SampleError, match="went to State Seed Laboratory in submission 'L-1'"):
    workspace.changeSample("KIT-1", sampleOf(plotNumber=plot, material="grain, dried"))
  workspace.close()


def testAResultComesBackOnToThePlotItsSampleCameFrom(newStore):
  workspace = Workspace.create(newStore("samplesResults"), Actor.operator("t"))
  document = trialIn(workspace)
  first, second = document.layout[0].plotNumber, document.layout[1].plotNumber
  workspace.takeSample("KIT-1", sampleOf(plotNumber=first))
  workspace.takeSample("KIT-1", sampleOf("S-002", plotNumber=second))
  workspace.submitSamples("KIT-1", submissionOf(sampleCodes=("S-001", "S-002")))
  with pytest.raises(SampleError, match="is not recorded as reported"):
    workspace.recordLaboratoryResults("KIT-1", "L-1", {"S-001": {"YIELD": 4.2}})
  workspace.recordLaboratoryReceipt("KIT-1", "L-1", datetime.date(2026, 9, 18))
  reported = workspace.recordLaboratoryReport("KIT-1", "L-1", datetime.date(2026, 10, 2), "SSL-2026-4471")
  assert reported.isReported and reported.receivedOn == datetime.date(2026, 9, 18)
  changed = workspace.recordLaboratoryResults(
    "KIT-1", "L-1", {"S-001": {"YIELD": 4.2}, "S-002": {"YIELD": 5.1}}, reason="State Seed Laboratory SSL-2026-4471")
  assert changed == 2
  values = {one.plotNumber: one.value for one in [one for one in workspace.loadObservations("KIT-1") if one.assessmentCode == "YIELD"]}
  assert values[first] == 4.2 and values[second] == 5.1
  workspace.close()


def testAResultOfSomethingNotSentIsRefused(newStore):
  workspace = Workspace.create(newStore("samplesStray"), Actor.operator("t"))
  document = trialIn(workspace)
  plot = document.layout[0].plotNumber
  workspace.takeSample("KIT-1", sampleOf(plotNumber=plot))
  workspace.takeSample("KIT-1", sampleOf("S-002", plotNumber=document.layout[1].plotNumber))
  workspace.submitSamples("KIT-1", submissionOf(sampleCodes=("S-001",)))
  workspace.recordLaboratoryReport("KIT-1", "L-1", datetime.date(2026, 10, 2))
  with pytest.raises(SampleError, match="'S-002' is not in this submission"):
    workspace.recordLaboratoryResults("KIT-1", "L-1", {"S-002": {"YIELD": 4.2}})
  with pytest.raises(SampleError, match="'S-900' is no sample of this trial"):
    workspace.recordLaboratoryResults("KIT-1", "L-1", {"S-900": {"YIELD": 4.2}})
  with pytest.raises(SampleError, match="the sample was not sent for"):
    workspace.recordLaboratoryResults("KIT-1", "L-1", {"S-001": {"NOPE": 4.2}})
  with pytest.raises(NotFoundError, match="no submission 'L-9'"):
    workspace.recordLaboratoryReport("KIT-1", "L-9", datetime.date(2026, 10, 2))
  workspace.close()


def testSamplesTravelWithTheTrial(newStore, tmp_path):
  location = newStore("samplesTravel")
  workspace = Workspace.create(location, Actor.operator("t"))
  document = trialIn(workspace)
  plot = document.layout[0].plotNumber
  workspace.takeSample("KIT-1", sampleOf(plotNumber=plot, amount={"value": 500, "unit": "g"}, storage="frozen at -20 C"))
  workspace.submitSamples("KIT-1", submissionOf(consignment="1Z999AA10123456784"))
  workspace.recordLaboratoryReport("KIT-1", "L-1", datetime.date(2026, 10, 2), "SSL-2026-4471")
  path = str(tmp_path / "trial.json")
  workspace.exportDocument("KIT-1", path)
  workspace.close()
  elsewhere = Workspace.create(newStore("samplesTravelTo"), Actor.operator("t"))
  standardStudy(elsewhere)
  elsewhere.importDocument(path, "station/trials/study")
  carried = elsewhere.samples("KIT-1")
  assert [one.sampleCode for one in carried] == ["S-001"] and carried[0].storage == "frozen at -20 C"
  sent = elsewhere.submissions("KIT-1")
  assert sent[0].consignment == "1Z999AA10123456784" and sent[0].reportReference == "SSL-2026-4471"
  elsewhere.close()


def laboratoryTrial(workspace):
  """A trial whose first three plots have a sample each, sent in one submission the laboratory has reported on."""
  document = trialIn(workspace)
  plots = [plot.plotNumber for plot in document.layout[:3]]
  for number, plot in enumerate(plots, start=1):
    workspace.takeSample("KIT-1", sampleOf(f"S-{number:03d}", plotNumber=plot))
  workspace.submitSamples("KIT-1", submissionOf(sampleCodes=[f"S-{number:03d}" for number in (1, 2, 3)]))
  workspace.recordLaboratoryReport("KIT-1", "L-1", datetime.date(2026, 10, 2), "SSL-2026-4471")
  return plots


def testTheFileALaboratoryReturnsIsReadOntoThePlots(newStore):
  workspace = Workspace.create(newStore("samplesFile"), Actor.operator("t"))
  plots = laboratoryTrial(workspace)
  changed = workspace.importLaboratoryFile(
    "KIT-1", "L-1", "ssl-2026-4471.csv", b"Sample,YIELD\nS-001,4.20\nS-002,5.10\nS-003,3.95\n",
    reason="State Seed Laboratory SSL-2026-4471")
  assert changed == 3
  values = {one.plotNumber: one.value for one in workspace.loadObservations("KIT-1") if one.assessmentCode == "YIELD"}
  assert [values[plot] for plot in plots] == [4.2, 5.1, 3.95]
  kept = [one for one in workspace.receivedFiles("KIT-1") if one.kind.value == "laboratory"]
  assert len(kept) == 1 and kept[0].produced == {"samples": 3, "values": 3}
  assert kept[0].mapping["submissionCode"] == "L-1" and kept[0].mapping["assessments"] == ["YIELD"]
  workspace.close()


def testAResultFileNamesItsSamplesAndTheAssessmentsItFills(newStore):
  workspace = Workspace.create(newStore("samplesFileBroken"), Actor.operator("t"))
  laboratoryTrial(workspace)

  def read(content):
    workspace.importLaboratoryFile("KIT-1", "L-1", "results.csv", content)

  with pytest.raises(SampleError, match="no column names the sample"):
    read(b"Plot,YIELD\n101,4.2\n")
  with pytest.raises(SampleError, match="is no assessment of the trial"):
    read(b"Sample,Protein\nS-001,13.4\n")
  with pytest.raises(SampleError, match="no column names an assessment of the trial"):
    read(b"Sample\nS-001\n")
  with pytest.raises(SampleError, match="is no sample of this trial"):
    read(b"Sample,YIELD\nS-404,4.2\n")
  with pytest.raises(SampleError, match="is reported twice"):
    read(b"Sample,YIELD\nS-001,4.2\nS-001,4.3\n")
  with pytest.raises(SampleError, match="'about 4' is no number"):
    read(b"Sample,YIELD\nS-001,about 4\n")
  with pytest.raises(SampleError, match="no row reports a result"):
    read(b"Sample,YIELD\n")
  assert [one for one in workspace.receivedFiles("KIT-1") if one.kind.value == "laboratory"] == []
  workspace.close()


def testWhatALaboratoryCouldNotMeasureIsNotGuessedAt(newStore):
  workspace = Workspace.create(newStore("samplesBelowDetection"), Actor.operator("t"))
  laboratoryTrial(workspace)
  for said in (b"ND", b"<0.01", b"below LOQ"):
    with pytest.raises(SampleError, match="found less than it can measure"):
      workspace.importLaboratoryFile("KIT-1", "L-1", "results.csv", b"Sample,YIELD\nS-001," + said + b"\n")
  changed = workspace.importLaboratoryFile("KIT-1", "L-1", "results.csv", b"Sample,YIELD\nS-001,4.2\nS-002,\n")
  assert changed == 1
  workspace.close()


def testOnlyTheSamplesOfThatSubmissionAreReadFromItsFile(newStore):
  workspace = Workspace.create(newStore("samplesOtherBox"), Actor.operator("t"))
  document = trialIn(workspace)
  plots = [plot.plotNumber for plot in document.layout[:2]]
  workspace.takeSample("KIT-1", sampleOf("S-001", plotNumber=plots[0]))
  workspace.takeSample("KIT-1", sampleOf("S-002", plotNumber=plots[1]))
  workspace.submitSamples("KIT-1", submissionOf(sampleCodes=("S-001",)))
  workspace.submitSamples("KIT-1", submissionOf("L-2", sampleCodes=("S-002",)))
  workspace.recordLaboratoryReport("KIT-1", "L-1", datetime.date(2026, 10, 2))
  with pytest.raises(SampleError, match="'S-002' is no sample of this trial"):
    workspace.importLaboratoryFile("KIT-1", "L-1", "results.csv", b"Sample,YIELD\nS-002,5.1\n")
  workspace.close()


def testTheReportSaysWhatWentToALaboratoryAndWhatIsStillOut(newStore):
  workspace = Workspace.create(newStore("samplesReport"), Actor.operator("t"))
  document = trialIn(workspace)
  plots = [one.plotNumber for one in document.layout[:3]]
  for number, plot in enumerate(plots, start=1):
    workspace.takeSample("KIT-1", sampleOf(f"S-{number:03d}", plotNumber=plot, amount={"value": 500, "unit": "g"}))
  workspace.submitSamples("KIT-1", submissionOf(sampleCodes=("S-001", "S-002")))
  report = workspace.buildReport("KIT-1")
  assert "## Samples and laboratories" in report
  assert "| S-001 | 101 | grain |" in report
  assert "At a laboratory that has not reported: S-001, S-002." in report
  assert "Taken and not yet sent to a laboratory: S-003." in report
  workspace.recordLaboratoryReport("KIT-1", "L-1", datetime.date(2026, 10, 2), "SSL-2026-4471")
  reported = workspace.buildReport("KIT-1")
  assert "At a laboratory that has not reported" not in reported
  assert "Consignment L-1 to State Seed Laboratory is reported under SSL-2026-4471." in reported
  workspace.close()


def testATrialWithNoSampleHasNoSuchSection(newStore):
  workspace = Workspace.create(newStore("samplesNoSection"), Actor.operator("t"))
  trialIn(workspace)
  assert "Samples and laboratories" not in workspace.buildReport("KIT-1")
  workspace.close()


def testTheCommandLineTakesSendsAndReadsResults(newStore, tmp_path, capsys):
  location = newStore("samplesCli")
  workspace = Workspace.create(location, Actor.operator("t"))
  document = trialIn(workspace)
  plot = document.layout[0].plotNumber
  workspace.close()
  assert main(["sample", "list", location, "KIT-1"]) == 0
  assert "(no samples)" in capsys.readouterr().out
  assert main(["sample", "take", location, "KIT-1", "S-001", "--plot", str(plot), "--material", "grain",
               "--on", "2026-09-14", "--by", "R. Ortiz", "--amount", "500 g", "--determines", "YIELD"]) == 0
  assert "Took sample 'S-001'" in capsys.readouterr().out
  assert main(["sample", "send", location, "KIT-1", "L-1", "--laboratory", "State Seed Laboratory",
               "--on", "2026-09-16", "--by", "R. Ortiz", "--samples", "S-001"]) == 0
  assert "to State Seed Laboratory as 'L-1'" in capsys.readouterr().out
  assert main(["sample", "received", location, "KIT-1", "L-1", "--on", "2026-09-18"]) == 0
  capsys.readouterr()
  assert main(["sample", "reported", location, "KIT-1", "L-1", "--on", "2026-10-02", "--reference", "SSL-2026-4471"]) == 0
  assert "SSL-2026-4471" in capsys.readouterr().out
  path = tmp_path / "results.csv"
  path.write_text("Sample,YIELD" + chr(10) + "S-001,4.20" + chr(10), encoding="utf-8")
  assert main(["sample", "results", location, "KIT-1", "L-1", str(path), "--reason", "SSL-2026-4471"]) == 0
  assert "Recorded 1 value(s)" in capsys.readouterr().out
  assert main(["sample", "list", location, "KIT-1"]) == 0
  listed = capsys.readouterr().out
  assert "S-001" in listed and "reported 2026-10-02" in listed
  later = Workspace.open(location, Actor.operator("t"))
  values = {one.plotNumber: one.value for one in later.loadObservations("KIT-1") if one.assessmentCode == "YIELD"}
  assert values[plot] == 4.2
  later.close()


def testTheCommandLineRefusesABadDayAndAStrayPlot(newStore, capsys):
  location = newStore("samplesCliRefused")
  workspace = Workspace.create(location, Actor.operator("t"))
  trialIn(workspace)
  workspace.close()
  assert main(["sample", "take", location, "KIT-1", "S-001", "--plot", "999999", "--material", "grain",
               "--on", "2026-09-14", "--by", "R. Ortiz", "--determines", "YIELD"]) == 1
  assert "is not in the trial" in capsys.readouterr().err
  assert main(["sample", "received", location, "KIT-1", "L-1", "--on", "the Tuesday"]) == 1
  assert "is no day" in capsys.readouterr().err


def testTheTrialShowsItsSamples(newStore, capsys):
  location = newStore("samplesCliShow")
  workspace = Workspace.create(location, Actor.operator("t"))
  document = trialIn(workspace)
  workspace.takeSample("KIT-1", sampleOf(plotNumber=document.layout[0].plotNumber))
  workspace.close()
  assert main(["info", location, "KIT-1"]) == 0
  shown = capsys.readouterr().out
  assert "Samples:" in shown and "S-001" in shown and "held here" in shown


def testSamplesOfTwoStoresAreBroughtTogether():
  from openfurrow.merge import samplesToMerge, submissionsToMerge
  here = [sampleOf("S-001")]
  there = [sampleOf("S-001"), sampleOf("S-002", plotNumber=102)]
  added, same, differing = samplesToMerge(here, there)
  assert [one.sampleCode for one in added] == ["S-002"] and same == 1 and differing == []
  changed, _, disagreed = samplesToMerge(here, [sampleOf("S-001", material="soil 0-30 cm", takenBy="J. Diaz")])
  assert changed == [] and [one.code for one in disagreed] == ["S-001"]
  assert disagreed[0].differing == ["material", "takenBy"]

  sentHere = [submissionOf(sampleCodes=("S-001",))]
  carried, held, apart = submissionsToMerge(sentHere, [submissionOf("L-2", sampleCodes=("S-002",))])
  assert [one.submissionCode for one in carried] == ["L-2"] and held == 0 and apart == []
  _, _, twice = submissionsToMerge(sentHere, [submissionOf("L-9", sampleCodes=("S-001",))])
  assert [one.code for one in twice] == ["L-9"] and twice[0].differing == ["sampleCodes"]


def testASampleTakenElsewhereIsMergedIn(newStore):
  here = Workspace.create(newStore("samplesMergeHere"), Actor.operator("t"))
  document = trialIn(here)
  plots = [one.plotNumber for one in document.layout[:2]]
  here.takeSample("KIT-1", sampleOf("S-001", plotNumber=plots[0]))
  there = Workspace.create(newStore("samplesMergeThere"), Actor.operator("t"))
  standardStudy(there)
  there.addBundle(here.bundleFor("KIT-1"), "station/trials/study")
  there.takeSample("KIT-1", sampleOf("S-002", plotNumber=plots[1]))
  there.submitSamples("KIT-1", submissionOf(sampleCodes=("S-001", "S-002")))
  report = mergeFrom(here, "KIT-1", there.bundleFor("KIT-1"), "the field laptop")
  assert report.settled and report.samplesAdded == 1 and report.samplesSame == 1
  assert report.submissionsAdded == 1 and report.submissionsSame == 0
  assert [one.sampleCode for one in here.samples("KIT-1")] == ["S-001", "S-002"]
  assert here.submissions("KIT-1")[0].laboratory == "State Seed Laboratory"
  again = mergeFrom(here, "KIT-1", there.bundleFor("KIT-1"), "the field laptop")
  assert again.settled and again.samplesAdded == 0 and again.samplesSame == 2 and again.submissionsSame == 1
  here.close()
  there.close()


def testEveryFieldOfASampleAndASubmissionSurvivesTheStoreAndTheExchange(newStore, tmp_path):
  location = newStore("samplesEveryField")
  workspace = Workspace.create(location, Actor.operator("t"))
  plain = documentOf({"designType": "rcbd", "replications": 3}, treatments=codes)
  stated = plain.package.model_dump(mode="json")
  stated["trial"]["trialCode"] = "KIT-1"
  stated["assessments"][0]["subsamples"] = {"count": 4, "rule": "mean"}
  package = plain.package.model_validate(stated)
  workspace.addPackage(package, standardStudy(workspace))
  plot = workspace.layoutFor("KIT-1").plots[0].plotNumber
  sample = Sample(sampleCode="S-001", plotNumber=plot, subsample=3, material="youngest mature leaf",
                  takenOn="2026-09-14", takenBy="R. Ortiz", amount={"value": 12.5, "unit": "g"},
                  storage="dried at 60 C, in a paper bag", assessmentCodes=["YIELD"],
                  note="Taken from the two middle rows only")
  submission = Submission(submissionCode="L-1", laboratory="State Seed Laboratory", sentOn="2026-09-16",
                          sentBy="R. Ortiz", consignment="1Z999AA10123456784", sampleCodes=["S-001"],
                          receivedOn="2026-09-18", reportedOn="2026-10-02", reportReference="SSL-2026-4471")
  assert all(getattr(sample, name) is not None for name in Sample.model_fields)
  assert all(getattr(submission, name) is not None for name in Submission.model_fields)
  workspace.takeSample("KIT-1", sample)
  workspace.submitSamples("KIT-1", submission)
  assert workspace.samples("KIT-1") == [sample] and workspace.submissions("KIT-1") == [submission]
  path = str(tmp_path / "trial.json")
  workspace.exportDocument("KIT-1", path)
  workspace.close()
  elsewhere = Workspace.create(newStore("samplesEveryFieldTo"), Actor.operator("t"))
  standardStudy(elsewhere)
  elsewhere.importDocument(path, "station/trials/study")
  assert elsewhere.samples("KIT-1") == [sample] and elsewhere.submissions("KIT-1") == [submission]
  elsewhere.close()


def testTheCommandLineTakesARoundOfSamples(newStore, capsys):
  location = newStore("samplesCliRound")
  workspace = Workspace.create(location, Actor.operator("t"))
  document = trialIn(workspace)
  plots = sorted(plot.plotNumber for plot in document.layout)
  first = sorted(plot.plotNumber for plot in document.layout if plot.block == 1)
  workspace.close()
  assert main(["sample", "round", location, "KIT-1", "S-", "--material", "grain", "--on", "2026-09-14",
               "--by", "R. Ortiz", "--amount", "500 g", "--determines", "YIELD"]) == 0
  assert f"Took {len(plots)} sample(s)" in capsys.readouterr().out
  later = Workspace.open(location, Actor.operator("t"))
  assert [one.sampleCode for one in later.samples("KIT-1")] == [f"S-{number}" for number in plots]
  later.close()
  assert main(["sample", "round", location, "KIT-1", "B1-", "--block", "1", "--material", "soil 0-30 cm",
               "--on", "2026-09-15", "--by", "R. Ortiz", "--determines", "YIELD"]) == 0
  capsys.readouterr()
  again = Workspace.open(location, Actor.operator("t"))
  assert sorted(one.sampleCode for one in again.samples("KIT-1") if one.sampleCode.startswith("B1-")) == sorted(
    f"B1-{number}" for number in first)
  again.close()
  assert main(["sample", "round", location, "KIT-1", "S-", "--material", "grain", "--on", "2026-09-16",
               "--by", "R. Ortiz", "--determines", "YIELD"]) == 1
  assert "is given twice" in capsys.readouterr().err
  assert main(["sample", "round", location, "KIT-1", "X-", "--block", "9", "--material", "grain",
               "--on", "2026-09-16", "--by", "R. Ortiz", "--determines", "YIELD"]) == 1
  assert "no plots in block 9" in capsys.readouterr().err


def testNoPersonIsNamedInAPublishedDataset(newStore):
  """The dataset is published "without the names of people", and that must hold for every name the trial holds."""
  import io
  import zipfile
  from openfurrow.interop.dataset import Creator, DatasetFacts, Licence
  from openfurrow import PlotNoteFacts
  location = newStore("namelessDataset")
  workspace = Workspace.create(location, Actor.operator("t"))
  document = documentOf({"designType": "rcbd", "replications": 3}, treatments=codes)
  stated = document.package.model_dump(mode="json")
  stated["trial"]["trialCode"] = "KIT-1"
  stated["trial"]["investigator"] = "Dr Investigator"
  stated["assessments"][0]["assessedBy"] = "Mx Assessor"
  workspace.addDocument(document.model_copy(update={"package": document.package.model_validate(stated)}),
                        standardStudy(workspace))
  plot = workspace.layoutFor("KIT-1").plots[0].plotNumber
  workspace.recordPlotNote("KIT-1", PlotNoteFacts(
    plotNumber=plot, text="Flooded", writtenOn="2026-05-11", writtenBy="Mr NoteWriter"))
  workspace.takeSample("KIT-1", sampleOf(plotNumber=plot, takenBy="Ms SampleTaker"))
  workspace.submitSamples("KIT-1", submissionOf(sentBy="Mr Sender"))
  facts = DatasetFacts(title="A trial", description="For a test", creators=[Creator(name="Someone")],
                       licence=Licence.attribution, publishedOn="2026-12-23")
  with zipfile.ZipFile(io.BytesIO(workspace.dataset("KIT-1", facts))) as archive:
    whole = b"".join(archive.read(name) for name in archive.namelist())
  for who in (b"Dr Investigator", b"Mx Assessor", b"Mr NoteWriter", b"Ms SampleTaker", b"Mr Sender"):
    assert who not in whole, who
  # What the trial itself holds is untouched: the dataset is a copy without them, not a forgetting.
  assert workspace.samples("KIT-1")[0].takenBy == "Ms SampleTaker"
  workspace.close()


def closedTrialWithASubmission(newStore, sampleCodes=("S-001",)):
  """A trial whose samples went to a laboratory before the field work ended."""
  workspace = Workspace.create(newStore("closing"), Actor.operator("t"))
  document = trialIn(workspace)
  plots = [plot.plotNumber for plot in document.layout]
  workspace.takeSamples("KIT-1", [sampleOf(code, plotNumber=plot) for code, plot in zip(sampleCodes, plots)])
  workspace.submitSamples("KIT-1", submissionOf(sampleCodes=sampleCodes))
  workspace.closeTrial("KIT-1", datetime.date(2026, 9, 30), frozenset({"samplesAwaited"}))
  return workspace, plots


def testClosingATrialAsksAboutALaboratoryThatHasNotReported(newStore):
  workspace = Workspace.create(newStore("asking"), Actor.operator("t"))
  document = trialIn(workspace)
  workspace.takeSamples("KIT-1", [sampleOf(plotNumber=document.layout[0].plotNumber)])
  workspace.submitSamples("KIT-1", submissionOf())
  with pytest.raises(ConfirmationNeeded) as asked:
    workspace.closeTrial("KIT-1", datetime.date(2026, 9, 30))
  assert [one.token for one in asked.value.consequences] == ["samplesAwaited"]
  said = str(asked.value)
  assert "L-1" in said and "State Seed Laboratory" in said and "samplesAwaited" in said
  assert workspace.trialList()[0].closedOn is None
  workspace.closeTrial("KIT-1", datetime.date(2026, 9, 30), frozenset({"samplesAwaited"}))
  assert workspace.trialList()[0].closedOn == datetime.date(2026, 9, 30)


def testClosingAsksNothingOnceTheLaboratoryHasReported(newStore):
  workspace = Workspace.create(newStore("reported"), Actor.operator("t"))
  document = trialIn(workspace)
  workspace.takeSamples("KIT-1", [sampleOf(plotNumber=document.layout[0].plotNumber)])
  workspace.submitSamples("KIT-1", submissionOf())
  workspace.recordLaboratoryReport("KIT-1", "L-1", datetime.date(2026, 9, 20))
  workspace.closeTrial("KIT-1", datetime.date(2026, 9, 30))
  assert workspace.trialList()[0].closedOn == datetime.date(2026, 9, 30)


def testALaboratoryStillReportsAfterTheFieldWorkEnds(newStore):
  workspace, plots = closedTrialWithASubmission(newStore)
  received = workspace.recordLaboratoryReceipt("KIT-1", "L-1", datetime.date(2026, 10, 2))
  assert received.receivedOn == datetime.date(2026, 10, 2)
  reported = workspace.recordLaboratoryReport("KIT-1", "L-1", datetime.date(2026, 10, 9), "CSL-2026-118")
  assert reported.isReported and reported.reportReference == "CSL-2026-118"
  assert workspace.takeSample("KIT-1", sampleOf("S-002", plotNumber=plots[1])).sampleCode == "S-002"


def testTheResultsThemselvesAreValuesAndFollowTheValuesRule(newStore):
  workspace, _ = closedTrialWithASubmission(newStore)
  workspace.recordLaboratoryReport("KIT-1", "L-1", datetime.date(2026, 10, 9), "CSL-2026-118")
  with pytest.raises(EditRefused, match="editing.values"):
    workspace.recordLaboratoryResults("KIT-1", "L-1", {"S-001": {"YIELD": 4200.0}})


def testAnInstitutionMayHoldTheSamplesAtTheClosingDayToo(newStore):
  workspace = Workspace.create(newStore("held"), Actor.operator("t"))
  document = trialIn(workspace)
  workspace.setSetting("server", "editing.samples", "untilClosed")
  workspace.takeSamples("KIT-1", [sampleOf(plotNumber=document.layout[0].plotNumber)])
  workspace.closeTrial("KIT-1", datetime.date(2026, 9, 30))
  with pytest.raises(EditRefused, match="editing.samples"):
    workspace.takeSample("KIT-1", sampleOf("S-002", plotNumber=document.layout[1].plotNumber))
  with pytest.raises(EditRefused, match="editing.samples"):
    workspace.recordLaboratoryReceipt("KIT-1", "L-1", datetime.date(2026, 10, 2))


def testAnArchivedTrialTakesNoFurtherSampleWhateverTheRuleSays(newStore):
  workspace, plots = closedTrialWithASubmission(newStore)
  workspace.archiveTrial("KIT-1", "Box 12, cabinet 3")
  with pytest.raises(EditRefused, match="archive"):
    workspace.takeSample("KIT-1", sampleOf("S-002", plotNumber=plots[1]))
  with pytest.raises(EditRefused, match="archive"):
    workspace.recordLaboratoryReceipt("KIT-1", "L-1", datetime.date(2026, 10, 2))


def testASampleIsCorrectedOnTheCommandLineAndTheAPI(newStore, capsys):
  """A sample typed wrongly is put right wherever the person is working."""
  location = newStore("correcting")
  workspace = Workspace.create(location, Actor.operator("t"))
  document = trialIn(workspace)
  plot = document.layout[0].plotNumber
  workspace.takeSample("KIT-1", sampleOf(plotNumber=plot, material="grian"))
  assert main(["sample", "change", location, "KIT-1", "S-001", "--plot", str(plot), "--material", "grain",
               "--on", "2026-09-14", "--by", "R. Ortiz", "--determines", "YIELD"]) == 0
  assert "grain" in capsys.readouterr().out
  assert [one.material for one in workspace.samples("KIT-1")] == ["grain"]

  from openfurrow.service import createApp
  client = createApp(location).test_client()
  body = {"sampleCode": "S-001", "plotNumber": plot, "material": "wheat grain", "takenOn": "2026-09-14",
          "takenBy": "R. Ortiz", "assessmentCodes": ["YIELD"]}
  answer = client.put("/api/v1/trials/KIT-1/samples/S-001", json=body)
  assert answer.status_code == 200 and answer.get_json()["material"] == "wheat grain"
  wrong = client.put("/api/v1/trials/KIT-1/samples/S-002", json=body)
  assert wrong.status_code == 400 and "the address sample 'S-002'" in wrong.get_json()["error"]
  workspace.submitSamples("KIT-1", submissionOf())
  refused = client.put("/api/v1/trials/KIT-1/samples/S-001", json=body | {"material": "barley"})
  assert refused.status_code == 400 and "L-1" in refused.get_json()["error"]
  assert [one.material for one in workspace.samples("KIT-1")] == ["wheat grain"]
  workspace.close()
