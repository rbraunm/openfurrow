# SPDX-License-Identifier: Apache-2.0
"""Where a trial's deviations show and are recorded: the web pages, the API and the command line."""

import csv
import html
import json
import re

import pytest
from markupsafe import escape

from openfurrow import Observation, PlotNoteFacts, Workspace
from openfurrow.cli.main import main
from openfurrow.i18n import availableLocales, translatorFor
from openfurrow.schema.deviation import factsFrom, withdrawalFrom
from openfurrow.service import createApp
from administrationHelpers import formWith, origin, password, seededStore, signedIn, text
from storeHelpers import standardStudy

from testDeviations import datedTrial, hail, stated

trialCode = "DEV-1"
english = translatorFor("en-US")


@pytest.fixture
def served(newStore):
  location = newStore("pages")
  workspace = Workspace.create(location)
  package, layout = datedTrial()
  workspace.addPackage(package, standardStudy(workspace))
  numbers = sorted([plot.plotNumber for plot in layout.plots] + [check.plotNumber for check in layout.checkPlots])
  for code in ("JUNE", "JULY", "LATER"):
    workspace.recordValues(trialCode, code, [
      Observation(plotNumber=number, assessmentCode=code, value=float(number % 89)) for number in numbers])
  return workspace, layout, location, createApp(location).test_client()


def firstOfBlock(layout, block):
  return min(plot.plotNumber for plot in layout.plots if plot.block == block)


def lost(layout, **facts):
  return factsFrom(stated(**({"plotNumbers": [firstOfBlock(layout, 1)], "excludedAssessmentCodes": ["JULY"]} | facts)))


def typedDeviation(layout, **typed) -> dict:
  return {
    "kind": "plotLostOrDamaged", "noticedOn": "2026-06-09", "noticedBy": "Field lead", "description": hail,
    "extent": "plots", "numbers": str(firstOfBlock(layout, 1)), "applicationCode": "", "assessmentCode": "",
    "appliedTreatmentCode": "", "consequence": "valuesExcluded", "excludedFrom": "", "excludedAssessmentCodes": ["JULY"],
  } | typed


def testTheTrialPageListsDeviationsAndMarksTheirPlotsOnTheMap(served):
  workspace, layout, _, client = served
  page = text(client.get(f"/trials/{trialCode}"))
  assert '<section class="deviations" id="deviations"' in page
  assert "No deviation from the plan is recorded." in page and "Record or change deviations" in page
  assert "plot-deviation" not in page and english.text("web.deviations.mapNote") not in page

  plot = firstOfBlock(layout, 1)
  workspace.recordDeviation(trialCode, lost(layout))
  workspace.recordDeviation(trialCode, factsFrom(stated(
    kind="treatmentMisapplied", extent="blocks", blocks=[2], plotNumbers=[], applicationCode="A1", description="Double dose",
    consequence="none", excludedAssessmentCodes=[])))
  page = text(client.get(f"/trials/{trialCode}"))
  marked = re.findall(r'<li class="plot( plot-check)? plot-deviation( plot-excluded)?"[^>]*>\s*<span class="plot-number code">(\d+)</span>', page)
  inBlockTwo = sorted([p.plotNumber for p in layout.plots if p.block == 2] + [c.plotNumber for c in layout.checkPlots if c.block == 2])
  assert sorted(int(number) for _, _, number in marked) == sorted([plot] + inBlockTwo)
  assert [int(number) for _, excluded, number in marked if excluded] == [plot]
  assert page.count('<span class="plot-mark">dev. 1: excluded</span>') == 1
  assert page.count('<span class="plot-mark">dev. 2</span>') == 8
  assert escape(english.text("web.deviations.mapNote")) in page
  assert "No deviation from the plan is recorded." not in page
  for said in ("Plot lost or damaged", "Values excluded from JULY", "Treatment misapplied", "application A1",
               "None: every value is analyzed as recorded", f"plots {plot}", "blocks 2", "In force"):
    assert said in page
  assert f'href="/trials/{trialCode}/deviations/2"' in page and f'href="/trials/{trialCode}/deviations"' in page


def testANoteFromTheFieldIsListedAndADeviationIsStatedFromIt(served):
  workspace, layout, _, client = served
  address = f"/trials/{trialCode}/deviations"
  plot = firstOfBlock(layout, 1)
  assert "Nobody has written a note about a plot of this trial." in text(client.get(address))
  assert english.text("web.notes.count", count="1") not in text(client.get(f"/trials/{trialCode}"))

  workspace.recordPlotNote(trialCode, PlotNoteFacts(
    plotNumber=plot, assessmentCode="JULY", text="Flooded; the water stood over half the plot",
    writtenOn="2026-07-02", writtenBy="R. Ortiz"))
  page = text(client.get(address))
  assert "Flooded; the water stood over half the plot" in page and "7/2/2026 by R. Ortiz" in page
  assert "while rating JULY" in page and english.text("web.notes.action.deviation", number="1") in page
  assert english.text("web.notes.count", count="1") in text(client.get(f"/trials/{trialCode}"))

  fromNote = formWith(text(client.get(f"{address}?fromNote=1")), "noticedBy")
  assert fromNote == {"kind": "", "noticedOn": "2026-07-02", "noticedBy": "R. Ortiz", "extent": "plots",
                      "description": "Flooded; the water stood over half the plot", "numbers": str(plot),
                      "applicationCode": "", "assessmentCode": "JULY", "appliedTreatmentCode": "", "excludedFrom": ""}
  assert english.text("web.notes.fromNote", number="1") in text(client.get(f"{address}?fromNote=1"))
  assert client.get(f"{address}?fromNote=2").status_code == 404

  recorded = client.post(address, data=typedDeviation(layout) | {
    "noticedOn": fromNote["noticedOn"], "noticedBy": fromNote["noticedBy"], "description": fromNote["description"],
    "assessmentCode": "", "excludedAssessmentCodes": ["JULY"]})
  assert recorded.status_code == 302
  [deviation] = workspace.deviations(trialCode)
  assert (deviation.description, deviation.noticedBy, deviation.plotNumbers) == (fromNote["description"], "R. Ortiz", [plot])
  assert len(workspace.plotNotes(trialCode)) == 1


def testTheFieldMapMarksAPlotThatHasANote(served):
  workspace, layout, _, client = served
  plot = firstOfBlock(layout, 1)
  assert "plot-noted" not in text(client.get(f"/trials/{trialCode}"))
  workspace.recordPlotNote(trialCode, PlotNoteFacts(
    plotNumber=plot, text="Flooded", writtenOn="2026-07-02", writtenBy="R. Ortiz"))
  workspace.recordPlotNote(trialCode, PlotNoteFacts(
    plotNumber=plot, text="Still under water", writtenOn="2026-07-09", writtenBy="R. Ortiz"))
  for address in (f"/trials/{trialCode}", f"/trials/{trialCode}/map"):
    page = text(client.get(address))
    assert page.count("plot-noted") == 1, address
    assert page.count('<span class="plot-mark plot-note-mark">note 1, 2</span>') == 1, address
  assert escape(english.text("web.notes.mapNote")) in text(client.get(f"/trials/{trialCode}"))


def testTheEntryTableSaysAPlotHasANote(served):
  workspace, layout, _, client = served
  plot = firstOfBlock(layout, 1)
  address = f"/trials/{trialCode}/entry?assessment=JULY&plots=all"
  assert "entry-noted" not in text(client.get(address))
  workspace.recordPlotNote(trialCode, PlotNoteFacts(
    plotNumber=plot, text="Sprayer missed the south end", writtenOn="2026-07-02", writtenBy="R. Ortiz"))
  workspace.recordPlotNote(trialCode, PlotNoteFacts(
    plotNumber=plot, text="Still bare a week later", writtenOn="2026-07-09", writtenBy="R. Ortiz"))
  page = text(client.get(address))
  assert page.count('class="entry-noted"') == 1 and "Still bare a week later" in page
  assert "Sprayer missed the south end" not in page


def testADeviationIsRecordedChangedAndWithdrawnOnItsPages(served):
  workspace, layout, _, client = served
  plot = firstOfBlock(layout, 1)
  address = f"/trials/{trialCode}/deviations"
  blank = formWith(text(client.get(address)), "noticedBy")
  assert blank == {"kind": "", "noticedOn": "", "noticedBy": "", "description": "", "numbers": "", "applicationCode": "",
                   "assessmentCode": "", "appliedTreatmentCode": "", "excludedFrom": ""}

  recorded = client.post(address, data=typedDeviation(layout))
  assert recorded.status_code == 302 and recorded.headers["Location"] == f"{address}?done=recorded"
  page = text(client.get(recorded.headers["Location"]))
  assert english.text("web.deviations.done.recorded") in page and hail in page
  [deviation] = workspace.deviations(trialCode)
  assert deviation.model_dump(mode="json") == {
    "number": 1, "kind": "plotLostOrDamaged", "noticedOn": "2026-06-09", "noticedBy": "Field lead", "description": hail,
    "extent": "plots", "blocks": [], "plotNumbers": [plot], "applicationCode": None, "assessmentCode": None,
    "appliedTreatmentCode": None, "consequence": "valuesExcluded", "excludedFrom": None,
    "excludedAssessmentCodes": ["JULY"], "withdrawal": None,
  }

  one = f"{address}/1"
  shown = formWith(text(client.get(one)), "noticedBy")
  assert shown == {
    "action": "change", "kind": "plotLostOrDamaged", "noticedOn": "2026-06-09", "noticedBy": "Field lead",
    "description": hail, "extent": "plots", "numbers": str(plot), "applicationCode": "", "assessmentCode": "",
    "appliedTreatmentCode": "", "consequence": "valuesExcluded", "excludedFrom": "", "excludedAssessmentCodes": "JULY",
  }
  changed = client.post(one, data=shown | {"description": "Hail and then deer", "excludedAssessmentCodes": ["JULY", "LATER"]})
  assert changed.status_code == 302 and changed.headers["Location"] == f"{address}?done=changed"
  assert english.text("web.deviations.done.changed") in text(client.get(changed.headers["Location"]))
  assert workspace.deviations(trialCode)[0].description == "Hail and then deer"
  assert workspace.deviations(trialCode)[0].excludedAssessmentCodes == ["JULY", "LATER"]

  withdrawal = formWith(text(client.get(one)), "withdrawnBy")
  assert withdrawal == {"action": "withdraw", "withdrawnOn": "", "withdrawnBy": "", "reason": ""}
  withdrawn = client.post(one, data=withdrawal | {"withdrawnOn": "2026-06-20", "withdrawnBy": "Trial lead", "reason": "Wrong plot"})
  assert withdrawn.status_code == 302 and withdrawn.headers["Location"] == f"{address}?done=withdrawn"
  listing = text(client.get(withdrawn.headers["Location"]))
  assert english.text("web.deviations.done.withdrawn") in listing
  assert "Withdrawn 6/20/2026 by Trial lead: Wrong plot" in listing and '<tr class="deviation-withdrawn">' in listing
  assert workspace.deviations(trialCode)[0].withdrawal == withdrawalFrom(
    {"withdrawnOn": "2026-06-20", "withdrawnBy": "Trial lead", "reason": "Wrong plot"})

  page = text(client.get(one))
  assert english.text("web.deviations.withdrawn.notice") in page and 'name="action"' not in page
  again = client.post(one, data=shown | {"description": "Once more"})
  assert again.status_code == 400
  assert escape(f"Not saved: deviation 1 of trial '{trialCode}' was withdrawn on 2026-06-20 and is no longer changed") in text(again)
  assert [(event.actorKind, event.surface, event.action) for event in reversed(workspace.auditEvents())
          if event.action.startswith("deviation.")] == [
    ("everyone", "web", "deviation.record"), ("everyone", "web", "deviation.change"), ("everyone", "web", "deviation.withdraw")]
  assert client.get(f"{address}/9").status_code == 404 and client.get("/trials/NOPE/deviations").status_code == 404


@pytest.mark.parametrize("typed, refusal", [
  ({"noticedBy": "", "kind": ""}, "kind: Input should be"),
  ({"numbers": "one, two"}, "'one, two' is not a list of block or plot numbers"),
  ({"extent": "trial"}, "a deviation whose extent is trial names no plotNumbers"),
  ({"extent": "blocks", "numbers": "9"}, "deviation 1: blocks [9] are not blocks of the trial, which has 1 to 4"),
  ({"numbers": "7"}, "deviation 1: plots [7] are not in the trial's layout"),
  ({"consequence": "none"}, "a deviation without consequence for the analysis excludes nothing"),
  ({"excludedFrom": "2026-06-10"}, "says for which assessments, in exactly one way"),
  ({"consequence": "analysedAsApplied"}, "the consequence 'analysedAsApplied' is not supported"),
  ({"kind": "treatmentMisapplied", "appliedTreatmentCode": "A", "numbers": "all"}, "is not a list of block or plot numbers"),
])
def testARefusedDeviationKeepsWhatWasTypedAndSavesNothing(served, typed, refusal):
  workspace, layout, _, client = served
  before = workspace.contentHashFor(trialCode)
  sent = typedDeviation(layout, description="Typed and <kept>", **typed)
  answer = client.post(f"/trials/{trialCode}/deviations", data=sent)
  page = text(answer)
  assert answer.status_code == 400 and '<div class="error" role="alert">' in page
  assert escape("Not saved: ") in page and escape(refusal) in page
  kept = formWith(page, "noticedBy")
  assert kept["description"] == "Typed and <kept>" and kept["numbers"] == sent["numbers"] and kept["noticedBy"] == sent["noticedBy"]
  assert kept.get("extent") == sent["extent"] and kept["noticedOn"] == "2026-06-09"
  assert workspace.deviations(trialCode) == [] and workspace.contentHashFor(trialCode) == before
  assert [event for event in workspace.auditEvents() if event.action.startswith("deviation.")] == []


def testNumbersAreReadWithCommasSpacesAndTheArabicComma(served):
  workspace, layout, _, client = served
  first, second, third = sorted(plot.plotNumber for plot in layout.plots)[:3]
  answer = client.post(f"/trials/{trialCode}/deviations", data=typedDeviation(
    layout, numbers=f"{first}, {second}\u060c {third}"))
  assert answer.status_code == 302
  assert workspace.deviations(trialCode)[0].plotNumbers == [first, second, third]


def testTheEntryPageMarksExcludedValuesAndKeepsThemInTheirBoxes(served):
  workspace, layout, _, client = served
  plot = firstOfBlock(layout, 1)
  workspace.recordDeviation(trialCode, lost(layout))
  marked = english.text("web.entry.excluded", numbers="1")
  page = text(client.get(f"/trials/{trialCode}/entry?assessment=JULY"))
  assert page.count('<tr class="excluded">') == 1 and page.count(marked) == 1
  row = page[page.index('<tr class="excluded">'):]
  row = row[:row.index("</tr>")]
  assert f'<td class="code">{plot}</td>' in row and f'name="value-{plot}" value="{plot % 89}"' in row and marked in row
  assert marked not in text(client.get(f"/trials/{trialCode}/entry?assessment=JUNE"))

  form = {f"value-{o.plotNumber}": str(int(o.value)) for o in workspace.loadObservations(trialCode) if o.assessmentCode == "JULY"}
  saved = client.post(f"/trials/{trialCode}/entry?assessment=JULY", data=form | {f"value-{plot}": "55"})
  assert saved.status_code == 302
  stored = {o.plotNumber: o.value for o in workspace.loadObservations(trialCode) if o.assessmentCode == "JULY"}
  assert stored[plot] == 55.0 and len(stored) == 32
  assert list(workspace.excludedPlots(trialCode, "JULY")) == [plot]


def testTheEntryPageSaysWhenAnExclusionCannotBeTold(served):
  workspace, layout, _, client = served
  workspace.recordDeviation(trialCode, lost(layout, excludedFrom="2026-06-10", excludedAssessmentCodes=[]))
  page = text(client.get(f"/trials/{trialCode}/entry?assessment=LATER"))
  assert english.text("web.entry.exclusionUnknown") in page
  assert escape("assessment 'LATER' has no date, and deviation 1 excludes values from every assessment from 2026-06-10 on") in page
  assert '<tr class="excluded">' not in page
  july = text(client.get(f"/trials/{trialCode}/entry?assessment=JULY"))
  assert english.text("web.entry.exclusionUnknown") not in july and july.count('<tr class="excluded">') == 1
  assert '<tr class="excluded">' not in text(client.get(f"/trials/{trialCode}/entry?assessment=JUNE"))


def testAViewerReadsTheDeviationsAndIsAnsweredWithTheRefusalPageWhenRecording(newStore, validPackageDict):
  location = seededStore(newStore, validPackageDict)
  operator = Workspace.open(location)
  trial = validPackageDict["trial"]["trialCode"]
  plot = operator.layoutFor(trial).plots[0].plotNumber
  typed = {
    "kind": "plotLostOrDamaged", "noticedOn": "2026-06-09", "noticedBy": "Field lead", "description": hail,
    "extent": "plots", "numbers": str(plot), "consequence": "valuesExcluded", "excludedAssessmentCodes": ["YIELD"],
  }
  admin = signedIn(location, "admin")
  assert admin.post(f"/trials/{trial}/deviations", data=typed, headers=origin).status_code == 302
  assert [(event.actorName, event.action) for event in operator.auditEvents() if event.action.startswith("deviation.")] == [
    ("admin", "deviation.record")]

  viewer = signedIn(location, "viewer")
  listing = text(viewer.get(f"/trials/{trial}/deviations"))
  assert hail in listing and 'name="noticedBy"' not in listing
  one = text(viewer.get(f"/trials/{trial}/deviations/1"))
  assert hail in one and 'name="action"' not in one
  trialPage = text(viewer.get(f"/trials/{trial}"))
  assert "See the deviations" in trialPage and "Record or change deviations" not in trialPage
  for address, data in (
    (f"/trials/{trial}/deviations", typed),
    (f"/trials/{trial}/deviations/1", typed | {"action": "change", "description": "Changed"}),
    (f"/trials/{trial}/deviations/1", {"action": "withdraw", "withdrawnOn": "2026-06-20", "withdrawnBy": "V", "reason": "No"}),
  ):
    refused = viewer.post(address, data=data, headers=origin)
    page = text(refused)
    assert refused.status_code == 403 and english.text("web.refused.heading") in page
    assert '<span class="code">editRecord</span>' in page
  assert [deviation.model_dump(mode="json")["description"] for deviation in operator.deviations(trial)] == [hail]
  assert operator.deviations(trial)[0].inForce


@pytest.mark.parametrize("locale", availableLocales())
def testTheDeviationPagesAreInTheReadersLanguage(served, locale):
  workspace, layout, _, client = served
  translator = translatorFor(locale)
  workspace.recordDeviation(trialCode, lost(layout))
  workspace.recordDeviation(trialCode, lost(layout, excludedFrom="2026-06-10", excludedAssessmentCodes=[]))
  workspace.withdrawDeviation(trialCode, 2, withdrawalFrom({"withdrawnOn": "2026-06-20", "withdrawnBy": "Lead", "reason": "Twice"}))
  opening = f'<html lang="{locale}" dir="{translator.direction}">'
  pages = {
    "list": text(client.get(f"/trials/{trialCode}/deviations?locale={locale}")),
    "one": text(client.get(f"/trials/{trialCode}/deviations/1?locale={locale}")),
    "withdrawn": text(client.get(f"/trials/{trialCode}/deviations/2?locale={locale}")),
    "trial": text(client.get(f"/trials/{trialCode}?locale={locale}")),
    "entry": text(client.get(f"/trials/{trialCode}/entry?assessment=JULY&locale={locale}")),
    "report": text(client.get(f"/trials/{trialCode}/report?locale={locale}")),
  }
  assert all(opening in page for page in pages.values())
  kind = str(escape(translator.text("report.deviations.kind.plotLostOrDamaged")))
  for name in ("list", "one", "withdrawn", "trial"):
    assert kind in pages[name], name
  assert html.escape(translator.text("report.deviations.kind.plotLostOrDamaged")) in pages["report"]
  heading = str(escape(translator.text("web.deviations.heading")))
  assert f"<h1>{heading}</h1>" in pages["list"] and f"<h2>{heading}</h2>" in pages["trial"]
  assert str(escape(translator.text("web.deviations.record.heading"))) in pages["list"]
  for key in ("web.deviations.change.heading", "web.deviations.withdraw.heading", "web.deviations.help.exclusion",
              "web.deviations.help.appliedTreatment", "web.deviations.field.excludedAssessments"):
    assert str(escape(translator.text(key))) in pages["one"], key
  assert str(escape(translator.text("web.deviations.withdrawn.notice"))) in pages["withdrawn"]
  assert str(escape(translator.text("web.deviations.plotMarkExcluded", numbers="1"))) in pages["trial"]
  assert str(escape(translator.text("web.deviations.mapNote"))) in pages["trial"]
  assert str(escape(translator.text("web.entry.excluded", numbers="1"))) in pages["entry"]
  assert f"<h2>{html.escape(translator.text('report.heading.deviations'))}</h2>" in pages["report"]
  assert html.escape(translator.text("report.excluded.note")) in pages["report"]
  if locale not in ("en-US", "en-GB"):
    assert "Record a deviation" not in pages["list"] and "Withdraw this deviation" not in pages["one"]
    assert "Plot lost or damaged" not in pages["report"]
  answer = client.post(f"/trials/{trialCode}/deviations?locale={locale}", data=typedDeviation(layout, numbers="x"))
  assert answer.status_code == 400
  assert str(escape(translator.text("web.deviations.problem", reason=translator.text("web.deviations.problem.numbers", text="x")))) in text(answer)
  done = client.post(f"/trials/{trialCode}/deviations?locale={locale}", data=typedDeviation(layout))
  expected = f"/trials/{trialCode}/deviations?done=recorded" + ("" if locale == "en-US" else f"&locale={locale}")
  assert done.status_code == 302 and done.headers["Location"] == expected
  assert str(escape(translator.text("web.deviations.done.recorded"))) in text(client.get(expected))


def testArabicPagesAreRightToLeftWithCodesAndDatesKeptLeftToRight(served):
  workspace, layout, _, client = served
  workspace.recordDeviation(trialCode, lost(layout))
  page = text(client.get(f"/trials/{trialCode}/deviations/1?locale=ar"))
  assert '<html lang="ar" dir="rtl">' in page
  assert '<input type="date" id="deviation-noticedOn" name="noticedOn" dir="ltr" value="2026-06-09">' in page
  assert f'<input type="text" id="deviation-numbers" name="numbers" dir="ltr" size="40" value="{firstOfBlock(layout, 1)}">' in page
  assert '<textarea id="deviation-description" class="deviation-description" name="description" dir="auto" rows="3">' in page


def testTheAPIWritesAndListsNotesAndTheyLeaveTheContentHashAlone(served):
  workspace, layout, _, client = served
  plot = firstOfBlock(layout, 1)
  address = f"/api/v1/trials/{trialCode}/notes"
  assert json.loads(client.get(address).get_data()) == []
  before = workspace.contentHashFor(trialCode)
  said = {"plotNumber": plot, "assessmentCode": "JULY", "text": "Flooded; the water stood over half the plot",
          "writtenOn": "2026-07-02", "writtenBy": "R. Ortiz"}
  written = client.post(address, data=json.dumps(said))
  answer = json.loads(written.get_data())
  assert written.status_code == 201 and answer["trialCode"] == trialCode and answer["note"]["number"] == 1
  assert workspace.contentHashFor(trialCode) == before
  assert json.loads(client.get(address).get_data()) == [workspace.plotNotes(trialCode)[0].model_dump(mode="json")]
  document = json.loads(client.get(f"/api/v1/trials/{trialCode}/document").get_data())
  assert [row["text"] for row in document["plotNotes"]] == [said["text"]]
  assert client.post(address, data=json.dumps(said | {"plotNumber": 10 ** 6})).status_code == 400
  assert client.delete(f"{address}/1").status_code in (404, 405) and len(workspace.plotNotes(trialCode)) == 1
  assert [event.action for event in reversed(workspace.auditEvents()) if event.action.startswith("plotNote.")] == ["plotNote.record"]


def testTheAPIRecordsChangesAndWithdrawsAndHasNoDelete(served):
  workspace, layout, _, client = served
  plot = firstOfBlock(layout, 1)
  address = f"/api/v1/trials/{trialCode}/deviations"
  assert json.loads(client.get(address).get_data()) == []
  before = workspace.contentHashFor(trialCode)
  facts = stated(plotNumbers=[plot], excludedAssessmentCodes=["JULY"])
  recorded = client.post(address, data=json.dumps(facts))
  answer = json.loads(recorded.get_data())
  assert recorded.status_code == 201 and answer["trialCode"] == trialCode and answer["deviation"]["number"] == 1
  assert answer["contentHash"] == workspace.contentHashFor(trialCode) != before
  assert answer["deviation"] == workspace.deviations(trialCode)[0].model_dump(mode="json")

  changed = client.put(f"{address}/1", data=json.dumps(facts | {"description": "Hail, twice"}))
  assert changed.status_code == 200 and json.loads(changed.get_data())["deviation"]["description"] == "Hail, twice"
  refusedAnalysis = client.get(f"/api/v1/trials/{trialCode}/analysis/JULY")
  assert refusedAnalysis.status_code == 400
  assert "excluded by deviation 1). Deviation 1 (plotLostOrDamaged): Hail, twice" in json.loads(refusedAnalysis.get_data())["error"]
  document = json.loads(client.get(f"/api/v1/trials/{trialCode}/document").get_data())
  assert [row["description"] for row in document["deviations"]] == ["Hail, twice"]

  withdrawn = client.post(f"{address}/1/withdrawal", data=json.dumps(
    {"withdrawnOn": "2026-06-20", "withdrawnBy": "Lead", "reason": "Not lost"}))
  assert withdrawn.status_code == 200
  assert json.loads(withdrawn.get_data())["deviation"]["withdrawal"] == {
    "withdrawnOn": "2026-06-20", "withdrawnBy": "Lead", "reason": "Not lost"}
  assert json.loads(client.get(address).get_data()) == [workspace.deviations(trialCode)[0].model_dump(mode="json")]
  assert client.delete(f"{address}/1").status_code == 405 and len(workspace.deviations(trialCode)) == 1
  assert [(event.surface, event.action) for event in reversed(workspace.auditEvents()) if event.action.startswith("deviation.")] == [
    ("api", "deviation.record"), ("api", "deviation.change"), ("api", "deviation.withdraw")]


def testTheAPIRefusesWhatDoesNotHoldWithItsReason(served, newStore, validPackageDict):
  workspace, layout, _, client = served
  address = f"/api/v1/trials/{trialCode}/deviations"
  for body, status, reason in (
    ("not json", 400, "the request body is not JSON"),
    ("[1, 2]", 400, "the request body is a JSON object stating the deviation"),
    (json.dumps(stated(plotNumbers=[7])), 400, "deviation 1: plots [7] are not in the trial's layout"),
    (json.dumps(stated() | {"consequence": "analysedAsApplied"}), 400, "consequence: the consequence 'analysedAsApplied' is not supported"),
    (json.dumps(stated() | {"number": 5}), 400, "number: Extra inputs are not permitted"),
  ):
    answer = client.post(address, data=body)
    assert answer.status_code == status and answer.mimetype == "application/json"
    assert reason in json.loads(answer.get_data())["error"]
  assert client.put(f"{address}/3", data=json.dumps(stated(plotNumbers=[firstOfBlock(layout, 1)]))).status_code == 404
  assert client.get("/api/v1/trials/NOPE/deviations").status_code == 404
  assert workspace.deviations(trialCode) == []

  location = seededStore(newStore, validPackageDict)
  operator = Workspace.open(location)
  trial = validPackageDict["trial"]["trialCode"]
  _, session = operator.signIn("viewer", password, "test")
  bearer = {"Authorization": f"Bearer {operator.actingAs(operator.actorForSession(session, 'test')).issueAPIToken('script', 1)}"}
  api = createApp(location).test_client()
  facts = stated(plotNumbers=[operator.layoutFor(trial).plots[0].plotNumber], excludedAssessmentCodes=["YIELD"])
  refused = api.post(f"/api/v1/trials/{trial}/deviations", data=json.dumps(facts), headers=bearer)
  assert refused.status_code == 403
  assert json.loads(refused.get_data()) == {"error": f"viewer may not editRecord at trial:{trial}"}
  assert api.get(f"/api/v1/trials/{trial}/deviations", headers=bearer).status_code == 200 and operator.deviations(trial) == []


def testAnAnalysisFromTheAPINamesTheDeviationOnEachExcludedPlot(newStore):
  from testDeviations import lostPlot, seedRate
  from openfurrow import TrialDocument
  from testMissingPlots import plotOf

  location = newStore("analysis")
  workspace = Workspace.create(location)
  package, layout, observations = seedRate()
  workspace.addDocument(TrialDocument(package=package, layout=layout.plots, observations=observations), standardStudy(workspace))
  workspace.setSetting("trial:MISSING-1", "analysis.missingPlots", "estimate")
  workspace.recordDeviation("MISSING-1", lostPlot(layout))
  result = json.loads(createApp(location).test_client().get("/api/v1/trials/MISSING-1/analysis/Y").get_data())
  assert result["missingPlotPolicy"] == "estimate" and len(result["missingCells"]) == 1
  cell = result["missingCells"][0]
  assert cell["plotNumber"] == plotOf(layout, "R100", 2) and cell["handling"] == "estimated"
  assert cell["estimate"] == pytest.approx(5264.8667, abs=5e-5)
  assert cell["excludedBy"] == [{"number": 1, "kind": "plotLostOrDamaged", "description": hail}]


def testTheCommandLineRecordsListsChangesAndWithdraws(served, capsys, tmp_path):
  workspace, layout, location, _ = served
  plot, other = firstOfBlock(layout, 1), firstOfBlock(layout, 3)
  assert main(["deviation", "list", location, trialCode]) == 0
  assert capsys.readouterr().out == "(no deviations)\n"

  assert main(["deviation", "record", location, trialCode, "--kind", "plotLostOrDamaged", "--noticed-on", "2026-06-09",
               "--noticed-by", "Field lead", "--description", hail, "--plots", f"{plot},{other}",
               "--exclude-from", "2026-06-10"]) == 0
  output = capsys.readouterr().out.splitlines()
  line = (f"1\tplotLostOrDamaged\t2026-06-09\tField lead\tplots {plot},{other}\t"
          f"values excluded from every assessment from 2026-06-10\tin force\t{hail}")
  assert output == [f"Recorded deviation 1 of '{trialCode}'", line, f"Content hash: {workspace.contentHashFor(trialCode)}"]
  assert main(["deviation", "record", location, trialCode, "--kind", "treatmentMisapplied", "--noticed-on", "2026-05-02",
               "--noticed-by", "Sprayer", "--description", "Double dose", "--blocks", "2", "--application", "A1"]) == 0
  capsys.readouterr()
  assert workspace.deviations(trialCode)[1].model_dump(mode="json") == {
    "number": 2, "kind": "treatmentMisapplied", "noticedOn": "2026-05-02", "noticedBy": "Sprayer", "description": "Double dose",
    "extent": "blocks", "blocks": [2], "plotNumbers": [], "applicationCode": "A1", "assessmentCode": None,
    "appliedTreatmentCode": None, "consequence": "none", "excludedFrom": None, "excludedAssessmentCodes": [],
    "withdrawal": None,
  }

  assert main(["deviation", "change", location, trialCode, "1", "--plots", str(plot), "--exclude-assessments", "JULY,LATER"]) == 0
  changed = workspace.deviations(trialCode)[0]
  assert capsys.readouterr().out.splitlines()[0] == f"Changed deviation 1 of '{trialCode}'"
  assert (changed.plotNumbers, changed.excludedFrom, changed.excludedAssessmentCodes, changed.description) == (
    [plot], None, ["JULY", "LATER"], hail)
  assert main(["deviation", "change", location, trialCode, "2", "--no-application", "--whole-trial"]) == 0
  capsys.readouterr()
  second = workspace.deviations(trialCode)[1]
  assert (second.applicationCode, second.extent.value, second.blocks) == (None, "trial", [])
  assert main(["deviation", "change", location, trialCode, "1", "--no-exclusion"]) == 0
  capsys.readouterr()
  assert workspace.deviations(trialCode)[0].consequence.value == "none" and workspace.excludedPlots(trialCode, "JULY") == {}

  assert main(["deviation", "withdraw", location, trialCode, "2", "--on", "2026-05-03", "--by", "Lead", "--reason", "Wrong block"]) == 0
  assert capsys.readouterr().out.splitlines()[0] == (
    f"Withdrew deviation 2 of '{trialCode}'; it stays in the record and excludes nothing")
  assert main(["deviation", "list", location, trialCode]) == 0
  listed = capsys.readouterr().out.splitlines()
  assert listed == [
    f"1\tplotLostOrDamaged\t2026-06-09\tField lead\tplots {plot}\tno consequence: values analysed as recorded\tin force\t{hail}",
    "2\ttreatmentMisapplied\t2026-05-02\tSprayer\twhole trial\tno consequence: values analysed as recorded\t"
    "withdrawn 2026-05-03 by Lead: Wrong block\tDouble dose",
  ]
  assert main(["info", location, trialCode]) == 0
  info = capsys.readouterr().out
  assert "Deviations:\n  " + listed[0] + "\n  " + listed[1] + "\n" in info
  assert [(event.actorKind, event.surface, event.action) for event in reversed(workspace.auditEvents())
          if event.action.startswith("deviation.")] == [
    ("operator", "cli", "deviation.record"), ("operator", "cli", "deviation.record"), ("operator", "cli", "deviation.change"),
    ("operator", "cli", "deviation.change"), ("operator", "cli", "deviation.change"), ("operator", "cli", "deviation.withdraw")]


def testTheCommandLineRefusesByNameAndItsExportsCarryTheDeviations(served, capsys, tmp_path):
  workspace, layout, location, _ = served
  plot = firstOfBlock(layout, 1)
  record = ["deviation", "record", location, trialCode, "--kind", "plotLostOrDamaged", "--noticed-on", "2026-06-09",
            "--noticed-by", "Field lead", "--description", hail]
  for arguments, refusal in (
    (record + ["--plots", "7"], "error: deviation 1: plots [7] are not in the trial's layout"),
    (record + ["--plots", "a,b"], "error: --plots takes numbers separated by commas, got 'a,b'"),
    (record + ["--blocks", "2", "--exclude-assessments", "NOPE"], "error: deviation 1: assessment(s) ['NOPE'] are not declared in the trial"),
    (["deviation", "change", location, trialCode, "4", "--description", "x"], f"error: trial '{trialCode}' has no deviation 4"),
    (["deviation", "withdraw", location, trialCode, "1", "--on", "soon", "--by", "L", "--reason", "r"],
     "error: withdrawnOn: a date is written YYYY-MM-DD, got 'soon'"),
  ):
    assert main(arguments) == 1
    assert capsys.readouterr().err.strip() == refusal
  assert workspace.deviations(trialCode) == []

  assert main(record + ["--plots", str(plot), "--exclude-assessments", "JULY"]) == 0
  assert main(["deviation", "change", location, trialCode, "1", "--no-exclusion", "--exclude-from", "2026-06-10"]) == 1
  assert "error: --no-exclusion goes with neither --exclude-from nor --exclude-assessments" in capsys.readouterr().err
  csvPath, jsonPath = tmp_path / "observations.csv", tmp_path / "trial.json"
  assert main(["export", location, trialCode, "--csv", str(csvPath), "--json", str(jsonPath)]) == 0
  with csvPath.open(newline="", encoding="utf-8") as handle:
    rows = list(csv.DictReader(handle))
  assert len(rows) == 96
  assert [(row["plotNumber"], row["assessmentCode"]) for row in rows if row["excludedBy"] == "1"] == [(str(plot), "JULY")]
  assert all(row["excludedBy"] in ("", "1") for row in rows)
  assert json.loads(jsonPath.read_text(encoding="utf-8"))["deviations"][0]["plotNumbers"] == [plot]
  capsys.readouterr()
  assert main(["report", location, trialCode]) == 0
  report = capsys.readouterr().out
  assert f"| 1 | Plot lost or damaged | 6/9/2026, Field lead | plots {plot} | {hail} | Values excluded from JULY | In force |" in report
  assert f"- Values excluded by deviations: JULY: plot {plot} (deviation 1)\n" in report
