# SPDX-License-Identifier: Apache-2.0
"""What is still to do in the field: the assessments a trial has not finished and the applications it has not dated, and those as a calendar anyone can subscribe to."""

from __future__ import annotations

import datetime
import re
from enum import Enum

from pydantic import BaseModel, ConfigDict

from openfurrow.schema.layout import TrialLayout
from openfurrow.schema.observation import Observation
from openfurrow.schema.trialPackage import TrialPackage
from openfurrow.version import softwareVersion

# ARM's way of writing a timing: so many days after (DA) or before (DB) an application, such as 14 DA-A or 3 DB-B.
_days = re.compile(r"^\s*(-?\d+)\s*(?:days?\s+after|days?\s+before|d\s*a|d\s*b)", re.IGNORECASE)
_before = re.compile(r"d\s*b|before", re.IGNORECASE)
_wrapAt = 75
_folded = "\r\n "


class WorkKind(str, Enum):
  application = "application"
  assessment = "assessment"


class WorkItem(BaseModel):
  """One piece of work a trial is waiting for. `dueOn` is the day it is to be done, where that follows from the record."""

  model_config = ConfigDict(extra="forbid")

  trialCode: str
  title: str
  site: str
  kind: WorkKind
  code: str
  name: str
  timing: str | None
  dueOn: datetime.date | None
  plots: int
  done: int


def daysInTiming(timing: str | None) -> int | None:
  """The days a timing counts from its application, negative before it; None where it says no number of days."""
  found = _days.match(timing or "")
  if found is None:
    return None
  days = int(found[1])
  return -abs(days) if _before.search(found[0]) else days


def dueDayOf(package: TrialPackage, assessmentCode: str) -> datetime.date | None:
  """The day an assessment is to be done: its own where it has one, else the application it is timed from and the days after it."""
  assessment = package.assessmentFor(assessmentCode)
  if assessment.date is not None:
    return assessment.date
  days = daysInTiming(assessment.timing)
  if days is None or assessment.timedFromApplicationCode is None:
    return None
  application = next((one for one in package.applications if one.applicationCode == assessment.timedFromApplicationCode), None)
  if application is None or application.date is None:
    return None
  return application.date + datetime.timedelta(days=days)


def workDue(package: TrialPackage, plots: int, recorded: dict[str, int], site: str = "") -> list[WorkItem]:
  """The assessments that are not finished and the applications without a day, in the order of the record.

  `plots` counts the trial's plots, its check plots among them, and `recorded` how many of them hold a value of each assessment.
  """
  trial = package.trial
  held = (trial.trialCode, trial.title, site or trial.site)
  found = [WorkItem(trialCode=held[0], title=held[1], site=held[2], kind=WorkKind.application, code=one.applicationCode, name=one.method or one.applicationCode, timing=one.timing,
                    dueOn=None, plots=plots, done=0) for one in package.applications if one.date is None]
  for assessment in package.recordedAssessments:
    code = assessment.assessmentCode
    done = recorded.get(code, 0)
    if done < plots:
      found.append(WorkItem(trialCode=held[0], title=held[1], site=held[2], kind=WorkKind.assessment, code=code, name=package.ratingFor(code).name, timing=assessment.timing,
                            dueOn=dueDayOf(package, code), plots=plots, done=done))
  return found


def recordedPlots(layout: TrialLayout, observations: list[Observation]) -> tuple[int, dict[str, int]]:
  """How many plots a trial has and how many of them are done for each assessment: a value, or the mark that there was nothing to record."""
  numbers = {plot.plotNumber for plot in (*layout.plots, *layout.checkPlots)}
  counted: dict[str, set[int]] = {}
  for one in observations:
    if (one.value is not None or one.notAvailable) and one.plotNumber in numbers:
      counted.setdefault(one.assessmentCode, set()).add(one.plotNumber)
  return len(numbers), {code: len(plots) for code, plots in counted.items()}


def _escaped(text: str) -> str:
  return text.replace("\\", "\\\\").replace(";", r"\;").replace(",", r"\,").replace("\n", r"\n")


def _line(name: str, value: str) -> str:
  """One line of a calendar, folded where it is longer than a line may be; the fold counts octets, not characters."""
  written, out = f"{name}:{value}".encode("utf-8"), []
  while len(written) > _wrapAt:
    cut = _wrapAt
    while cut > 1 and written[cut] & 0xC0 == 0x80:
      cut -= 1
    out.append(written[:cut].decode("utf-8"))
    written = written[cut:]
  return _folded.join([*out, written.decode("utf-8")])


def iCalendar(items: list[WorkItem], now: datetime.datetime, name: str, summaryOf, descriptionOf) -> str:
  """The work with a day as an iCalendar file (RFC 5545): one whole-day event each, its identifier the same every time it is written."""
  lines = ["BEGIN:VCALENDAR", "VERSION:2.0", _line("PRODID", f"-//OpenFurrow//{softwareVersion}//EN"), "CALSCALE:GREGORIAN", "METHOD:PUBLISH", _line("X-WR-CALNAME", _escaped(name))]
  stamp = now.astimezone(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
  for item in items:
    if item.dueOn is None:
      continue
    day = item.dueOn.strftime("%Y%m%d")
    lines += ["BEGIN:VEVENT", _line("UID", f"{item.trialCode}.{item.kind.value}.{item.code}@openfurrow"), f"DTSTAMP:{stamp}", f"DTSTART;VALUE=DATE:{day}",
              f"DTEND;VALUE=DATE:{(item.dueOn + datetime.timedelta(days=1)).strftime('%Y%m%d')}", _line("SUMMARY", _escaped(summaryOf(item))),
              _line("DESCRIPTION", _escaped(descriptionOf(item))), _line("CATEGORIES", item.kind.value), "TRANSP:TRANSPARENT"]
    if item.site:
      lines.append(_line("LOCATION", _escaped(item.site)))
    lines.append("END:VEVENT")
  return "\r\n".join([*lines, "END:VCALENDAR", ""])
