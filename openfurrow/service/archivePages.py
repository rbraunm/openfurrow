# SPDX-License-Identifier: Apache-2.0
"""The archive: the index of what is held, and each trial's place in it."""

from __future__ import annotations

import csv
import io
from collections.abc import Callable

from flask import Blueprint, Response, redirect, render_template, request, url_for

from openfurrow.identity.model import Permission
from openfurrow.store.archive import ArchiveError
from openfurrow.workspace import Workspace

indexColumns = ("code", "title", "studyDirector", "site", "crop", "season", "firstWorkOn", "lastWorkOn", "closedOn",
                "archivedAt", "rawDataAt", "reportAt", "alsoHeld", "values", "attachments", "receivedFiles", "analyses",
                "deviations", "signOffs", "out")


def registerArchivePages(blueprint: Blueprint, workspace: Workspace, translatorOf: Callable, contextOf: Callable,
                         localized: Callable, moment: Callable, zoneOf: Callable) -> None:
  def mayArchive(trialCode: str) -> bool:
    return Permission.manageArchive in workspace.permissionsAt(f"trial:{trialCode}")

  def shown(translator) -> dict:
    zone = zoneOf()
    return {"moment": lambda at: moment(at, zone, translator), "day": lambda day: translator.date(day) if day else ""}

  @blueprint.get("/archive")
  def archive() -> Response:
    """Every archived trial with who answered for it, where it is held and what is held with it."""
    translator = translatorOf()
    return Response(render_template("archive.html", entries=workspace.archiveIndex(), columns=indexColumns,
                                    **shown(translator), **contextOf(translator)))

  @blueprint.get("/archive.csv")
  def archiveIndexFile() -> Response:
    """The index as a spreadsheet, to hand over or to keep with the archive itself."""
    translator = translatorOf()
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow([translator.text(f"web.archive.column.{column}") for column in indexColumns])
    for entry in workspace.archiveIndex():
      writer.writerow([
        entry.trialCode, entry.title, entry.studyDirector or "", entry.site, entry.crop, entry.season,
        entry.firstWorkOn or "", entry.lastWorkOn or "", entry.closedOn or "", entry.archivedAt.isoformat(),
        entry.rawDataAt, entry.reportAt, entry.alsoHeld, entry.values, entry.attachments, entry.receivedFiles,
        entry.analyses, entry.deviations, entry.signOffs, entry.out])
    return Response("﻿" + out.getvalue(), mimetype="text/csv; charset=utf-8",
                    headers={"Content-Disposition": "attachment; filename=archiveIndex.csv"})

  @blueprint.route("/trials/<trialCode>/archive", methods=["GET", "POST"])
  def trialArchive(trialCode: str) -> Response:
    """Where a trial is held in the archive, what has been taken out of it, and the archivist's forms."""
    translator, problem = translatorOf(), None
    typed = {name: request.form.get(name, "").strip() for name in ("rawDataAt", "reportAt", "alsoHeld", "item", "reason", "takenBy")}
    if request.method == "POST":
      workspace.require(Permission.manageArchive, f"trial:{trialCode}")
      try:
        asked = request.form.get("asked", "")
        if asked == "put":
          workspace.archiveTrial(trialCode, typed["rawDataAt"], typed["reportAt"], typed["alsoHeld"])
        elif asked == "take":
          workspace.takeOutOfArchive(trialCode, typed["reason"])
        elif asked == "removal":
          workspace.recordRemoval(trialCode, typed["item"], typed["reason"], typed["takenBy"])
        elif asked == "return":
          workspace.returnToArchive(trialCode, request.form.get("removalID", type=int) or 0)
        else:
          raise ArchiveError(f"'{asked}' is not something the archive does")
        return redirect(localized(url_for("web.trialArchive", trialCode=trialCode), translator))
      except ArchiveError as error:
        problem = str(error)
    return Response(render_template(
      "trialArchive.html", package=workspace.loadPackage(trialCode), held=workspace.archiveOf(trialCode),
      closedOn=workspace.closedOn(trialCode), removals=workspace.archiveRemovals(trialCode),
      responsible=workspace.responsibleFor(trialCode), mayArchive=mayArchive(trialCode), typed=typed, problem=problem,
      **shown(translator), **contextOf(translator)), 400 if problem else 200)
