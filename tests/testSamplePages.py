# SPDX-License-Identifier: Apache-2.0
"""The pages a sample is taken on, sent from, and the laboratory's file read in on."""

import html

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
