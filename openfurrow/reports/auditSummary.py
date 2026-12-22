# SPDX-License-Identifier: Apache-2.0
"""What the audit log of some days comes to, for whoever looks after the server."""

from __future__ import annotations

import datetime
from collections import Counter

from openfurrow.i18n import Translator
from openfurrow.store.audit import AuditEvent

mostRows = 50
_access = ("role.", "group.", "account.", "provider.", "workload.", "invitation.", "token.")
_settings = ("setting.", "levels.", "task.", "retention.")
_signIns = ("signIn", "signIn.refused")


def _table(header: list[str], rows: list[list[str]]) -> list[str]:
  cell = lambda text: " ".join(text.split()).replace("|", "\\|")
  return [f"| {' | '.join(header)} |", "|" + "---|" * len(header), *(f"| {' | '.join(map(cell, row))} |" for row in rows), ""]


def auditSummary(events: list[AuditEvent], since: datetime.datetime, until: datetime.datetime, translator: Translator) -> str:
  """Sign-ins, those refused, changes of access and settings, and how much was done to each trial, as Markdown."""
  text, number = translator.text, translator.integer
  who = lambda event: event.actorName or text(f"web.administration.audit.actor.{event.actorKind}")
  counted = lambda counts, columns: _table([text(f"report.audit.column.{column}") for column in columns],
                                           [[*(key if isinstance(key, tuple) else (key,)), number(count)] for key, count in counts.most_common(mostRows)])
  lines = [f"# {text('report.audit.title')}", "", text("report.audit.period", since=translator.date(since.date()), until=translator.date(until.date()), count=number(len(events))), ""]

  def section(name: str, body: list[str]) -> None:
    lines.extend([f"## {text(f'report.audit.{name}')}", "", *(body or [text("report.audit.nothing"), ""])])

  refused = Counter((str(event.detail.get("userName", "-")), str(event.detail.get("provider", "-"))) for event in events if event.action == "signIn.refused")
  section("refused", counted(refused, ("userName", "provider", "count")) if refused else [])
  signIns = Counter(who(event) for event in events if event.action == "signIn")
  section("signIns", counted(signIns, ("who", "count")) if signIns else [])
  emergencies = [event for event in events if event.action == "signIn" and event.detail.get("emergency")]
  if emergencies:
    lines += [text("report.audit.emergencies", count=number(len(emergencies)), when=", ".join(event.at for event in emergencies[:mostRows])), ""]

  def told(prefixes: tuple[str, ...]) -> list[str]:
    found = [event for event in events if event.action.startswith(prefixes) and not event.action.endswith(".use")]
    detail = lambda event: ", ".join(f"{key}: {value}" for key, value in event.detail.items() if isinstance(value, (str, int, float, bool)) and value != "")
    rows = [[event.at, who(event), event.action, event.scope, detail(event)] for event in found[:mostRows]]
    if not rows:
      return []
    more = [text("report.audit.more", count=number(len(found) - mostRows)), ""] if len(found) > mostRows else []
    return _table([text(f"report.audit.column.{column}") for column in ("when", "who", "what", "where", "detail")], rows) + more

  section("access", told(_access))
  section("settings", told(_settings))
  onTrials = Counter((event.scope.removeprefix("trial:"), event.action) for event in events if event.scope.startswith("trial:") and not event.action.startswith((*_access, *_settings)))
  section("trials", counted(onTrials, ("trial", "what", "count")) if onTrials else [])
  others = Counter(event.action for event in events if not event.scope.startswith("trial:") and event.action not in _signIns and not event.action.startswith((*_access, *_settings)))
  if others:
    section("others", counted(others, ("what", "count")))
  return "\n".join(lines).rstrip() + "\n"
