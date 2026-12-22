# SPDX-License-Identifier: Apache-2.0
"""What is due: the work the trials are waiting for, as a page and as a calendar to subscribe to."""

from __future__ import annotations

import datetime
import zoneinfo
from collections.abc import Callable

from flask import Blueprint, Response, render_template

from openfurrow.fieldWork import WorkItem, WorkKind, iCalendar
from openfurrow.workspace import Workspace

soon = 7


def registerCalendarPages(blueprint: Blueprint, workspace: Workspace, translatorOf: Callable, contextOf: Callable, zoneOf: Callable) -> None:
  def words(translator):
    """What an entry of the calendar is called and what it says."""
    def summary(item: WorkItem) -> str:
      return translator.text(f"web.calendar.summary.{item.kind.value}", name=item.name, trial=item.trialCode)

    def description(item: WorkItem) -> str:
      parts = [item.title, translator.text("web.calendar.code", code=item.code)]
      if item.timing:
        parts.append(translator.text("web.calendar.timing", timing=item.timing))
      if item.kind is WorkKind.assessment:
        parts.append(translator.text("web.collect.progress", done=translator.integer(item.done), all=translator.integer(item.plots)))
      return "\n".join(parts)

    return summary, description

  def today() -> datetime.date:
    """The day where the trials are, which is the server's own time zone."""
    return datetime.datetime.now(zoneinfo.ZoneInfo(zoneOf())).date()

  def grouped(translator) -> dict:
    now = today()
    found = workspace.workDue()
    when = {"overdue": [], "soon": [], "later": [], "undated": []}
    for item in found:
      if item.dueOn is None:
        when["undated"].append(item)
      elif item.dueOn < now:
        when["overdue"].append(item)
      elif (item.dueOn - now).days <= soon:
        when["soon"].append(item)
      else:
        when["later"].append(item)
    return {"found": found, "when": when, "today": now, "parts": list(when)}

  @blueprint.get("/calendar")
  def calendar() -> Response:
    """Every trial's outstanding work, the oldest first."""
    translator = translatorOf()
    return Response(render_template("calendar.html", moment=lambda day: translator.date(day), **grouped(translator), **contextOf(translator)))

  @blueprint.get("/calendar.ics")
  def calendarFile() -> Response:
    """The same work as an iCalendar file, which a calendar can subscribe to."""
    translator = translatorOf()
    summary, description = words(translator)
    text = iCalendar(workspace.workDue(), datetime.datetime.now(datetime.timezone.utc), translator.text("web.calendar.heading"), summary, description)
    return Response(text, mimetype="text/calendar; charset=utf-8", headers={"Content-Disposition": 'attachment; filename="openfurrow.ics"'})
