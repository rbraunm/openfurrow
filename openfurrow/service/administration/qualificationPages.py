# SPDX-License-Identifier: Apache-2.0
"""Qualifying the installation, for holders of manageTasks at the server."""

from __future__ import annotations

from flask import Blueprint, Response, request

from openfurrow.qualification import checkName, checkText, qualificationMarkdown
from openfurrow.service.administration.pages import Pages
from openfurrow.workspace import Workspace


def registerQualificationPages(blueprint: Blueprint, workspace: Workspace, pages: Pages, certificateFile: str | None) -> None:
  def shown(report, translator) -> dict:
    zone = {setting.key: setting.value for setting in workspace.effectiveSettings("server")}["tasks.timeZone"]
    return {"report": report, "zone": zone, "moment": lambda moment: pages.moment(moment, zone, translator),
            "checkName": lambda check: checkName(check, translator), "checkText": lambda check: checkText(check, translator)}

  @blueprint.route("/administration/qualification", methods=["GET", "POST"])
  def administrationQualification() -> Response:
    """The qualifications kept, the latest one in full, and the button that runs another."""
    translator = pages.translator()
    if request.method == "POST":
      workspace.qualifyInstallation(certificateFile)
      return pages.back("web.administrationQualification", translator, done="qualified")
    kept = workspace.qualifications()
    return pages.render("administrationQualification.html", translator, kept=kept,
                        **shown(kept[0] if kept else None, translator))

  @blueprint.get("/administration/qualification/<int:runID>.md")
  def administrationQualificationFile(runID: int) -> Response:
    """One qualification as the document a facility keeps."""
    translator = pages.translator()
    text = qualificationMarkdown(workspace.qualification(runID), translator)
    return Response(text, mimetype="text/markdown; charset=utf-8",
                    headers={"Content-Disposition": f"attachment; filename=qualification-{runID}.md"})
