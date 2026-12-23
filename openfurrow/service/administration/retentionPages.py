# SPDX-License-Identifier: Apache-2.0
"""Retention, for holders of manageRetention at the server."""

from __future__ import annotations

import csv
import datetime
import io

from flask import Blueprint, Response, request

from openfurrow.retention import RetentionError, retentionTaskName
from openfurrow.service.administration.pages import Pages
from openfurrow.service.retentionWords import ruleText
from openfurrow.workspace import Workspace


def registerRetentionPages(blueprint: Blueprint, workspace: Workspace, pages: Pages) -> None:
  def words(translator) -> dict:
    """What the two pages say rules, scopes, sources and moments with."""
    zone = {setting.key: setting.value for setting in workspace.effectiveSettings("server")}["tasks.timeZone"]

    def sourceName(source: str) -> str:
      if source == "default":
        return translator.text("web.administration.settings.source.default")
      return pages.scopeName(source, translator)

    return {
      "ruleText": lambda rule: ruleText(rule, translator),
      "scopeName": lambda scope: pages.scopeName(scope, translator),
      "sourceName": sourceName,
      "moment": lambda moment: pages.moment(moment, zone, translator),
      "zone": zone,
      "retentionTask": retentionTaskName,
    }

  @blueprint.get("/administration/retention")
  def administrationRetention() -> Response:
    """The storage areas and the holds; with `preview=yes`, also what pruning now would remove."""
    translator = pages.translator()
    status = workspace.retentionStatus()
    preview = workspace.previewPruning() if request.args.get("preview") == "yes" else None
    return pages.render("administrationRetention.html", translator, status=status, preview=preview, **words(translator))

  def asked() -> tuple[datetime.date, datetime.date]:
    """The days the report covers: a month back from today where the person named none."""
    today = datetime.datetime.now(datetime.UTC).date()
    given = [request.args.get(name, "") for name in ("from", "to")]
    read = lambda text, fallback: datetime.date.fromisoformat(text) if text else fallback
    try:
      return read(given[0], today - datetime.timedelta(days=30)), read(given[1], today)
    except ValueError as error:
      raise RetentionError(f"a day is written as YYYY-MM-DD: {error}") from error

  def destroyed() -> tuple[datetime.date, datetime.date, list]:
    since, until = asked()
    moment = lambda day, hour: datetime.datetime.combine(day, hour, tzinfo=datetime.UTC)
    return since, until, workspace.destroyedRecords(moment(since, datetime.time.min), moment(until, datetime.time.max))

  @blueprint.get("/administration/retention/destroyed")
  def administrationRetentionDestroyed() -> Response:
    """What was destroyed in a period: the list a records office files with the state."""
    translator = pages.translator()
    since, until, records = destroyed()
    return pages.render("administrationRetentionDestroyed.html", translator, since=since, until=until, records=records,
                        asMoment=datetime.datetime.fromisoformat, asDay=datetime.date.fromisoformat, **words(translator))

  @blueprint.get("/administration/retention/destroyed.csv")
  def administrationRetentionDestroyedFile() -> Response:
    """The same list as a file, to attach to a destruction report."""
    _, _, records = destroyed()
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(["destroyedAt", "area", "scope", "trialCode", "title", "season", "closedOn", "contentHash", "count",
                     "sizeBytes", "rule", "ruleSetAt", "destroyedBy"])
    for one in records:
      writer.writerow([one.at, one.area.value, one.scope, one.trialCode or "", one.title or "", one.season or "", one.closedOn or "",
                       one.contentHash or "", one.count, one.sizeBytes, one.rule, one.ruleSetAt, one.destroyedBy])
    return Response("﻿" + out.getvalue(), mimetype="text/csv; charset=utf-8",
                    headers={"Content-Disposition": "attachment; filename=destroyedRecords.csv"})

  @blueprint.route("/administration/retention/prune", methods=["GET", "POST"])
  def administrationRetentionPrune() -> Response:
    """Pruning: the GET shows exactly what would go and asks; only the POST removes it."""
    translator = pages.translator()
    if request.method == "GET":
      return pages.render("administrationRetentionPrune.html", translator, preview=workspace.previewPruning(),
                          **words(translator))
    outcome = workspace.prune()
    return pages.back("web.administrationRetention", translator, done="pruned" if outcome.lines else "nothingPruned")
