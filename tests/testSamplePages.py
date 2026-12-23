# SPDX-License-Identifier: Apache-2.0
"""The pages a sample is taken on, sent from, and the laboratory's file read in on."""

import datetime
import html
import json

import pytest

from openfurrow import Workspace
from openfurrow.i18n import translatorFor
from openfurrow.service import createApp
from io import BytesIO

from administrationHelpers import formWith, text
from storeHelpers import standardStudy

from testSamples import sampleOf, submissionOf, trialIn

english = translatorFor("en-US")


@pytest.fixture
def served(newStore):
  location = newStore("samplePages")
  workspace = Workspace.create(location)
  document = trialIn(workspace)
  return workspace, document, createApp(location).test_client()


def testTheTrialPageLinksToItsSamples(served):
  workspace, document, client = served
  page = text(client.get("/trials/KIT-1"))
  assert english.text("web.trial.samples") in page
  assert english.text("web.trial.samplesAwaited", count="1") not in page
  workspace.takeSample("KIT-1", sampleOf(plotNumber=document.layout[0].plotNumber))
  workspace.submitSamples("KIT-1", submissionOf())
  assert english.text("web.trial.samplesAwaited", count="1") in text(client.get("/trials/KIT-1"))


def testASampleIsTakenOnThePage(served):
  workspace, document, client = served
  plot = document.layout[0].plotNumber
  page = text(client.get("/trials/KIT-1/samples"))
  assert english.text("web.samples.nothing") in page
  form = formWith(page, "sampleCode")
  taken = client.post("/trials/KIT-1/samples", data=form | {
    "action": "take", "sampleCode": "S-001", "plotNumber": str(plot), "material": "grain",
    "takenOn": "2026-09-14", "takenBy": "R. Ortiz", "amountValue": "500", "amountUnit": "g",
    "assessmentCodes": ["YIELD"]})
  assert taken.status_code == 302
  assert [one.sampleCode for one in workspace.samples("KIT-1")] == ["S-001"]
  listed = text(client.get("/trials/KIT-1/samples"))
  assert "S-001" in listed and english.text("web.samples.state.held") in listed


def testASampleOfNoPlotIsRefusedOnThePage(served):
  workspace, document, client = served
  form = formWith(text(client.get("/trials/KIT-1/samples")), "sampleCode")
  refused = client.post("/trials/KIT-1/samples", data=form | {
    "action": "take", "sampleCode": "S-001", "plotNumber": "999999", "material": "grain",
    "takenOn": "2026-09-14", "takenBy": "R. Ortiz", "assessmentCodes": ["YIELD"]})
  assert refused.status_code == 400
  assert "is not in the trial" in text(refused)
  assert workspace.samples("KIT-1") == []


def testTheHeldSamplesAreSentFromThePage(served):
  workspace, document, client = served
  for number, plot in enumerate([one.plotNumber for one in document.layout[:2]], start=1):
    workspace.takeSample("KIT-1", sampleOf(f"S-{number:03d}", plotNumber=plot))
  page = text(client.get("/trials/KIT-1/samples"))
  assert english.text("web.samples.nothingHeld") not in page
  form = formWith(page, "submissionCode")
  sent = client.post("/trials/KIT-1/samples", data=form | {
    "action": "submit", "submissionCode": "L-1", "laboratory": "State Seed Laboratory",
    "sentOn": "2026-09-16", "sentBy": "R. Ortiz", "sampleCodes": ["S-001", "S-002"]})
  assert sent.status_code == 302
  assert [one.sampleCodes for one in workspace.submissions("KIT-1")] == [["S-001", "S-002"]]
  assert english.text("web.samples.nothingHeld") in text(client.get("/trials/KIT-1/samples"))


def testTheConsignmentPageCarriesWhatWentWithTheBox(served):
  workspace, document, client = served
  workspace.takeSample("KIT-1", sampleOf(plotNumber=document.layout[0].plotNumber, storage="frozen at -20 C"))
  workspace.submitSamples("KIT-1", submissionOf(consignment="1Z999AA10123456784"))
  page = text(client.get("/trials/KIT-1/submissions/L-1"))
  assert "State Seed Laboratory" in page and "1Z999AA10123456784" in page
  assert "frozen at -20 C" in page and "S-001" in page
  assert english.text("web.submission.print") in page
  assert client.get("/trials/KIT-1/submissions/L-9").status_code == 404


def testTheReturnAndTheResultsAreRecordedOnTheConsignmentPage(served):
  workspace, document, client = served
  plot = document.layout[0].plotNumber
  workspace.takeSample("KIT-1", sampleOf(plotNumber=plot))
  workspace.submitSamples("KIT-1", submissionOf())
  address = "/trials/KIT-1/submissions/L-1"
  received = client.post(address, data=formWith(text(client.get(address)), "receivedOn") | {
    "action": "received", "receivedOn": "2026-09-18"})
  assert received.status_code == 302
  reported = client.post(address, data=formWith(text(client.get(address)), "reportedOn") | {
    "action": "reported", "reportedOn": "2026-10-02", "reportReference": "SSL-2026-4471"})
  assert reported.status_code == 302
  assert workspace.submissions("KIT-1")[0].reportReference == "SSL-2026-4471"
  written = client.post(address, data={
    "action": "results", "reason": "State Seed Laboratory SSL-2026-4471",
    "file": (BytesIO(b"Sample,YIELD\nS-001,4.20\n"), "ssl-2026-4471.csv")},
    content_type="multipart/form-data")
  assert written.status_code == 302
  values = {one.plotNumber: one.value for one in workspace.loadObservations("KIT-1") if one.assessmentCode == "YIELD"}
  assert values[plot] == 4.2
  assert english.text("web.samples.done.results", values="1") in html.unescape(text(client.get(f"{address}?values=1")))


def testAResultsPostWithoutAFileSaysSo(served):
  workspace, document, client = served
  workspace.takeSample("KIT-1", sampleOf(plotNumber=document.layout[0].plotNumber))
  workspace.submitSamples("KIT-1", submissionOf(reportedOn="2026-10-02"))
  refused = client.post("/trials/KIT-1/submissions/L-1", data={"action": "results"},
                        content_type="multipart/form-data")
  assert refused.status_code == 400
  assert english.text("web.samples.problem.noFile") in text(refused)


def testTheAPITakesSamplesSendsThemAndBringsTheResultsBack(served):
  workspace, document, client = served
  plot = document.layout[0].plotNumber
  samples = "/api/v1/trials/KIT-1/samples"
  assert json.loads(client.get(samples).get_data()) == []
  taken = client.post(samples, data=json.dumps({
    "sampleCode": "S-001", "plotNumber": plot, "material": "grain", "takenOn": "2026-09-14",
    "takenBy": "R. Ortiz", "assessmentCodes": ["YIELD"]}))
  assert taken.status_code == 201 and [one["sampleCode"] for one in json.loads(taken.get_data())["samples"]] == ["S-001"]
  assert [one["sampleCode"] for one in json.loads(client.get(samples).get_data())] == ["S-001"]

  submissions = "/api/v1/trials/KIT-1/submissions"
  sent = client.post(submissions, data=json.dumps({
    "submissionCode": "L-1", "laboratory": "State Seed Laboratory", "sentOn": "2026-09-16",
    "sentBy": "R. Ortiz", "sampleCodes": ["S-001"]}))
  assert sent.status_code == 201 and json.loads(sent.get_data())["submission"]["sampleCodes"] == ["S-001"]

  results = f"{submissions}/L-1/results"
  tooEarly = client.post(results, data=json.dumps({"results": {"S-001": {"YIELD": 4.2}}}))
  assert tooEarly.status_code == 400 and "not recorded as reported" in json.loads(tooEarly.get_data())["error"]
  assert client.post(f"{submissions}/L-1/receipt", data=json.dumps({"receivedOn": "2026-09-18"})).status_code == 200
  reported = client.post(f"{submissions}/L-1/report", data=json.dumps({
    "reportedOn": "2026-10-02", "reportReference": "SSL-2026-4471"}))
  assert reported.status_code == 200 and json.loads(reported.get_data())["submission"]["reportReference"] == "SSL-2026-4471"
  written = client.post(results, data=json.dumps({
    "results": {"S-001": {"YIELD": 4.2}}, "reason": "State Seed Laboratory SSL-2026-4471"}))
  assert written.status_code == 200 and json.loads(written.get_data())["values"] == 1
  values = {one.plotNumber: one.value for one in workspace.loadObservations("KIT-1") if one.assessmentCode == "YIELD"}
  assert values[plot] == 4.2


def testTheAPIRefusesASampleOfNoPlotAndASubmissionOfNoSample(served):
  workspace, document, client = served
  stray = client.post("/api/v1/trials/KIT-1/samples", data=json.dumps({
    "sampleCode": "S-001", "plotNumber": 999999, "material": "grain", "takenOn": "2026-09-14",
    "takenBy": "R. Ortiz", "assessmentCodes": ["YIELD"]}))
  assert stray.status_code == 400 and "is not in the trial" in json.loads(stray.get_data())["error"]
  unknown = client.post("/api/v1/trials/KIT-1/submissions", data=json.dumps({
    "submissionCode": "L-1", "laboratory": "State Seed Laboratory", "sentOn": "2026-09-16",
    "sentBy": "R. Ortiz", "sampleCodes": ["S-404"]}))
  assert unknown.status_code == 400 and "is not a sample of this trial" in json.loads(unknown.get_data())["error"]
  assert client.get("/api/v1/trials/NOPE/samples").status_code == 404
  assert client.post("/api/v1/trials/KIT-1/samples", data=b"not json").status_code == 400
  assert workspace.samples("KIT-1") == []


def testTheDocumentOverTheAPICarriesTheSamples(served):
  workspace, document, client = served
  workspace.takeSample("KIT-1", sampleOf(plotNumber=document.layout[0].plotNumber))
  workspace.submitSamples("KIT-1", submissionOf())
  told = json.loads(client.get("/api/v1/trials/KIT-1/document").get_data())
  assert [one["sampleCode"] for one in told["samples"]] == ["S-001"]
  assert [one["submissionCode"] for one in told["submissions"]] == ["L-1"]


def testARoundTakesOneSampleFromEveryPlot(served):
  workspace, document, client = served
  plots = sorted(plot.plotNumber for plot in document.layout)
  form = formWith(text(client.get("/trials/KIT-1/samples")), "prefix")
  taken = client.post("/trials/KIT-1/samples", data=form | {
    "action": "round", "prefix": "S-", "block": "", "material": "grain", "takenOn": "2026-09-14",
    "takenBy": "R. Ortiz", "amountValue": "500", "amountUnit": "g", "assessmentCodes": ["YIELD"]})
  assert taken.status_code == 302
  held = workspace.samples("KIT-1")
  assert [one.sampleCode for one in held] == [f"S-{number}" for number in plots]
  assert [one.plotNumber for one in held] == plots
  assert {one.material for one in held} == {"grain"} and {one.amount.value for one in held} == {500.0}


def testARoundOfOneBlockLeavesTheRest(served):
  workspace, document, client = served
  first = sorted(plot.plotNumber for plot in document.layout if plot.block == 1)
  form = formWith(text(client.get("/trials/KIT-1/samples")), "prefix")
  assert client.post("/trials/KIT-1/samples", data=form | {
    "action": "round", "prefix": "B1-", "block": "1", "material": "soil 0-30 cm", "takenOn": "2026-09-14",
    "takenBy": "R. Ortiz", "assessmentCodes": ["YIELD"]}).status_code == 302
  assert [one.plotNumber for one in workspace.samples("KIT-1")] == first


def testARoundIsWrittenWholeOrNotAtAll(served):
  workspace, document, client = served
  plot = document.layout[0].plotNumber
  workspace.takeSample("KIT-1", sampleOf(f"S-{plot}", plotNumber=plot))
  form = formWith(text(client.get("/trials/KIT-1/samples")), "prefix")
  refused = client.post("/trials/KIT-1/samples", data=form | {
    "action": "round", "prefix": "S-", "block": "", "material": "grain", "takenOn": "2026-09-14",
    "takenBy": "R. Ortiz", "assessmentCodes": ["YIELD"]})
  assert refused.status_code == 400 and "is given twice" in text(refused)
  assert [one.sampleCode for one in workspace.samples("KIT-1")] == [f"S-{plot}"]


def testEachContainerHasALabelWithItsCodeAsABarcode(served):
  workspace, document, client = served
  plots = [one.plotNumber for one in document.layout[:2]]
  for number, plot in enumerate(plots, start=1):
    workspace.takeSample("KIT-1", sampleOf(f"S-{number:03d}", plotNumber=plot, material="grain"))
  workspace.submitSamples("KIT-1", submissionOf(sampleCodes=("S-001",)))
  page = text(client.get("/trials/KIT-1/samples/labels"))
  assert "S-001" in page and "S-002" in page and page.count("<svg") == 2
  assert english.text("web.samples.labelOf", sample="S-001") in html.unescape(page)
  one = text(client.get("/trials/KIT-1/samples/labels?submission=L-1"))
  assert "S-001" in one and "S-002" not in one and one.count("<svg") == 1
  assert client.get("/trials/KIT-1/samples/labels?submission=L-9").status_code == 404
  assert english.text("web.samples.labels") in text(client.get("/trials/KIT-1/samples"))


def testTheAPITakesARoundOfSamplesWholeOrNotAtAll(served):
  workspace, document, client = served
  plots = [one.plotNumber for one in document.layout[:3]]
  stated = [{"sampleCode": f"S-{number}", "plotNumber": number, "material": "grain", "takenOn": "2026-09-14",
             "takenBy": "R. Ortiz", "assessmentCodes": ["YIELD"]} for number in plots]
  taken = client.post("/api/v1/trials/KIT-1/samples", data=json.dumps(stated))
  assert taken.status_code == 201
  assert [one["sampleCode"] for one in json.loads(taken.get_data())["samples"]] == [f"S-{number}" for number in plots]
  again = client.post("/api/v1/trials/KIT-1/samples", data=json.dumps(stated))
  assert again.status_code == 400 and "is given twice" in json.loads(again.get_data())["error"]
  assert len(workspace.samples("KIT-1")) == 3
  empty = client.post("/api/v1/trials/KIT-1/samples", data=json.dumps([]))
  assert empty.status_code == 400 and "at least one sample" in json.loads(empty.get_data())["error"]


def testHalfAnAmountIsSaidPlainlyAndNotInTheSchemasWords(served):
  """A field technician reads the page, not pydantic: half an amount says what to give, not that a string is short."""
  workspace, document, client = served
  form = formWith(text(client.get("/trials/KIT-1/samples")), "sampleCode")
  refused = client.post("/trials/KIT-1/samples", data=form | {
    "action": "take", "sampleCode": "S-001", "plotNumber": str(document.layout[0].plotNumber), "material": "grain",
    "takenOn": "2026-09-14", "takenBy": "R. Ortiz", "amountValue": "500", "amountUnit": "",
    "assessmentCodes": ["YIELD"]})
  assert refused.status_code == 400
  said = html.unescape(text(refused))
  assert english.text("web.samples.problem.amount") in said
  assert "String should have at least" not in said
  assert workspace.samples("KIT-1") == []


def testTheTrialPageAsksBeforeClosingWithALaboratoryOutstanding(served):
  workspace, document, client = served
  workspace.takeSample("KIT-1", sampleOf(plotNumber=document.layout[0].plotNumber))
  workspace.submitSamples("KIT-1", submissionOf())
  asked = client.post("/trials/KIT-1/retention", data={"action": "close", "closedOn": "2026-09-30"})
  page = text(asked)
  assert asked.status_code == 400
  assert "has not reported on L-1, sent to State Seed Laboratory" in page
  assert english.text("web.retention.trial.closeAnyway") in page
  assert '<input type="hidden" name="confirm" value="samplesAwaited">' in page
  assert workspace.trialList()[0].closedOn is None
  closed = client.post("/trials/KIT-1/retention",
                       data={"action": "close", "closedOn": "2026-09-30", "confirm": "samplesAwaited"})
  assert closed.status_code == 302 and workspace.trialList()[0].closedOn == datetime.date(2026, 9, 30)


def testASampleIsCorrectedOnThePage(served):
  workspace, document, client = served
  plot = document.layout[0].plotNumber
  workspace.takeSample("KIT-1", sampleOf(plotNumber=plot, material="grian"))
  page = text(client.get("/trials/KIT-1/samples"))
  assert english.text("web.samples.change") in page
  form = text(client.get("/trials/KIT-1/samples?sample=S-001"))
  assert 'name="action" value="change"' in form and "grian" in form
  changed = client.post("/trials/KIT-1/samples", data=formWith(form, "sampleCode") | {
    "action": "change", "sampleCode": "S-001", "plotNumber": str(plot), "material": "grain",
    "takenOn": "2026-09-14", "takenBy": "R. Ortiz", "assessmentCodes": ["YIELD"]})
  assert changed.status_code == 302
  assert [one.material for one in workspace.samples("KIT-1")] == ["grain"]
  workspace.submitSamples("KIT-1", submissionOf())
  sent = text(client.get("/trials/KIT-1/samples?sample=S-001"))
  assert 'name="action" value="take"' in sent, "a sample already sent is not offered for changing"
  refused = client.post("/trials/KIT-1/samples", data={
    "action": "change", "sampleCode": "S-001", "plotNumber": str(plot), "material": "barley",
    "takenOn": "2026-09-14", "takenBy": "R. Ortiz", "assessmentCodes": ["YIELD"]})
  assert refused.status_code == 400 and "L-1" in text(refused)
  assert [one.material for one in workspace.samples("KIT-1")] == ["grain"]


def testASampleRefusedOnThePageIsSaidInTheSamplersOwnLanguage(served):
  """Whoever takes samples in the field reads the page in their language; a refusal is in it too."""
  workspace, document, client = served
  plot = document.layout[0].plotNumber
  workspace.takeSample("KIT-1", sampleOf(plotNumber=plot))
  form = formWith(text(client.get("/trials/KIT-1/samples?locale=es")), "sampleCode")
  refused = client.post("/trials/KIT-1/samples?locale=es", data=form | {
    "action": "take", "sampleCode": "S-001", "plotNumber": str(plot), "material": "grain",
    "takenOn": "2026-09-14", "takenBy": "R. Ortiz", "assessmentCodes": ["YIELD"]})
  said = text(refused)
  assert refused.status_code == 400
  assert "los códigos de muestra son únicos en un ensayo" in said
  assert "sample codes are unique" not in said
