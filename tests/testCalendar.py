# SPDX-License-Identifier: Apache-2.0
"""What is due: the day worked out from the record, and the calendar file against RFC 5545."""

import datetime
import re

import pytest

from analysisDocuments import codes, documentOf
from openfurrow.fieldWork import WorkKind, daysInTiming, dueDayOf, iCalendar, recordedPlots, workDue
from openfurrow.i18n import translatorFor
from openfurrow.identity import Actor
from openfurrow.schema import Observation, TrialLayout, TrialPackage
from openfurrow.service import createApp
from openfurrow.workspace import Workspace
from storeHelpers import standardStudy

applied = datetime.date(2026, 5, 4)


def trialOf(trialCode="KIT-1", rated=(), **more):
  """Four treatments in three blocks, sprayed on 4 May, rated at the day of the application, a week after and a month after."""
  document = documentOf({"designType": "rcbd", "replications": 3}, treatments=codes, without=range(10 ** 6),
                        ratings=[{"ratingCode": "SEV", "name": "Severity", "dataType": "numeric"}],
                        assessments=[{"assessmentCode": f"SEV{days}", "ratingCode": "SEV", "timing": f"{days} DA-A"} for days in (0, 7, 28)])
  package = document.package.model_dump(mode="json")
  for assessment in package["assessments"]:
    assessment["timedFromApplicationCode"] = "A"
  package["applications"] = [{"applicationCode": "A", "timing": "BBCH 31", "method": "Broadcast spray", "date": applied.isoformat()}, {"applicationCode": "B", "timing": "BBCH 65", "method": "Second spray"}]
  package["trial"] |= {"trialCode": trialCode} | more
  held = TrialPackage.model_validate(package)
  observations = [Observation(plotNumber=plot.plotNumber, assessmentCode=code, value=1.0) for code, plots in rated for plot in document.layout[:plots]]
  return document.model_copy(update={"package": held, "observations": observations})


def dueIn(document):
  layout = TrialLayout.forPackage(document.package, document.layout, [])
  plots, recorded = recordedPlots(layout, document.observations)
  return workDue(document.package, plots, recorded)


@pytest.mark.parametrize("timing, days", [
  ("14 DA-A", 14), ("0 DA-A", 0), ("7 DAT", 7), ("21 days after application", 21), ("3 DB-B", -3), ("3 days before harvest", -3), ("-5 DA-A", -5),
  ("BBCH 31", None), ("", None), (None, None), ("at harvest", None), ("DA-A 14", None)])
def testTheDaysOfATimingAreRead(timing, days):
  assert daysInTiming(timing) == days


def testTheDayComesFromTheApplicationItIsTimedFrom():
  document = trialOf()
  assert [dueDayOf(document.package, f"SEV{days}") for days in (0, 7, 28)] == [applied, applied + datetime.timedelta(days=7), applied + datetime.timedelta(days=28)]
  package = document.package.model_dump(mode="json")
  package["assessments"][1]["date"] = "2026-05-20"
  assert dueDayOf(TrialPackage.model_validate(package), "SEV7") == datetime.date(2026, 5, 20), "the day it was done, where there is one"
  package["applications"][0].pop("date")
  assert dueDayOf(TrialPackage.model_validate(package), "SEV0") is None, "an application without a day times nothing"


def testWhatIsDueIsWhatIsNotFinished():
  document = trialOf(rated=[("SEV0", 12), ("SEV7", 5)])
  found = dueIn(document)
  assert [(one.kind, one.code, one.done, one.dueOn) for one in found] == [
    (WorkKind.application, "B", 0, None), (WorkKind.assessment, "SEV7", 5, applied + datetime.timedelta(days=7)), (WorkKind.assessment, "SEV28", 0, applied + datetime.timedelta(days=28))]
  assert [one.plots for one in found] == [12, 12, 12] and found[1].name == "Severity" and found[0].name == "Broadcast spray" or found[0].name == "Second spray"
  assert [one.code for one in dueIn(trialOf(rated=[("SEV0", 12), ("SEV7", 12), ("SEV28", 12)]))] == ["B"]


def testACalculatedAssessmentIsNoWorkOfItsOwn():
  document = trialOf()
  package = document.package.model_dump(mode="json")
  package["assessments"].append({"assessmentCode": "TWICE", "ratingCode": "SEV", "calculation": {"formula": "[SEV7] * 2"}})
  assert "TWICE" not in [one.code for one in dueIn(document.model_copy(update={"package": TrialPackage.model_validate(package)}))]


def testTheCalendarFileFollowsTheStandard():
  document = trialOf(title="Seed treatments, early & late; a long enough title to fold the line it is written on", site="North Field")
  now = datetime.datetime(2026, 5, 10, 14, 30, tzinfo=datetime.timezone.utc)
  text = iCalendar(dueIn(document), now, "What is due", lambda one: f"Rate {one.name} ({one.trialCode})", lambda one: f"{one.title}\nCode: {one.code}")
  assert text.startswith("BEGIN:VCALENDAR\r\nVERSION:2.0\r\n") and text.endswith("END:VCALENDAR\r\n") and "\n" not in text.replace("\r\n", "")
  assert text.count("BEGIN:VEVENT") == 3, "the three assessments, and not the application without a day"
  assert "UID:KIT-1.assessment.SEV7@openfurrow" in text and "DTSTAMP:20260510T143000Z" in text
  assert "DTSTART;VALUE=DATE:20260511\r\nDTEND;VALUE=DATE:20260512" in text and "LOCATION:North Field" in text
  assert r"Seed treatments\, early & late\; a long enough title" in text and r"\nCode: SEV7" in text
  assert max(len(line.encode("utf-8")) for line in text.split("\r\n")) <= 75, "no line is longer than the standard allows"
  unfolded = text.replace("\r\n ", "")
  longest = [line for line in unfolded.split(chr(13) + chr(10)) if line.startswith("DESCRIPTION:")]
  assert len(longest) == 3 and min(map(len, longest)) > 100, "folding and unfolding give the line back whole"


def testEveryLineOfTheFileIsWhole():
  """A line is folded by octets, so a letter of two or three bytes must not be cut in half."""
  document = trialOf(title="\N{ARABIC LETTER ALEF}\N{ARABIC LETTER LAM}\N{ARABIC LETTER TEH MARBUTA}" * 40, site="\N{GREEK SMALL LETTER ALPHA}" * 60)
  text = iCalendar(dueIn(document), datetime.datetime(2026, 5, 10, tzinfo=datetime.timezone.utc), "x", lambda one: "x", lambda one: one.title)
  assert max(len(line.encode("utf-8")) for line in text.split("\r\n")) <= 75
  assert text.replace("\r\n ", "").count(document.package.trial.title) == 3


def testThePageAndTheFileAreServed(newStore):
  location = newStore("calendar")
  workspace = Workspace.create(location, Actor.operator("t"))
  place = standardStudy(workspace)
  workspace.addDocument(trialOf("OPEN-1", rated=[("SEV0", 12)]), place)
  workspace.addDocument(trialOf("CLOSED-1"), place)
  workspace.closeTrial("CLOSED-1", datetime.date(2026, 6, 1))
  client = createApp(location).test_client()
  page = client.get("/calendar").text
  assert "OPEN-1" in page and "CLOSED-1" not in page and "Rate Severity" in page
  assert re.search(r"Past its day|Within a week|Later", page) and "/calendar.ics" in page
  answer = client.get("/calendar.ics")
  assert answer.mimetype == "text/calendar" and answer.text.count("BEGIN:VEVENT") == 2
  assert client.get("/calendar.ics?locale=fr").text.count("Noter") == 2 and translatorFor("fr").text("web.calendar.heading") in client.get("/calendar.ics?locale=fr").text
  assert "/calendar" in client.get("/").text
  workspace.close()


def testEachPieceOfWorkLinksToWhereItIsRecorded(newStore):
  location = newStore("calendarLinks")
  workspace = Workspace.create(location, Actor.operator("t"))
  workspace.addDocument(trialOf("LINK-1"), standardStudy(workspace))
  page = createApp(location).test_client().get("/calendar").text
  assert page.count("/trials/LINK-1/collect?assessment=SEV") == 3
  assert page.count("/trials/LINK-1/record/applications") == 1
  assert translatorFor("en-US").text("web.calendar.recordTheDay") in page
  workspace.close()
