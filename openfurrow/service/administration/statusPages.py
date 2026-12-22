# SPDX-License-Identifier: Apache-2.0
"""How the installation is, for holders of manageTasks at the server."""

from __future__ import annotations

from flask import Blueprint, Response

from openfurrow.health import checkText
from openfurrow.service.administration.pages import Pages
from openfurrow.workspace import Workspace


def registerStatusPages(blueprint: Blueprint, workspace: Workspace, pages: Pages, certificateFile: str | None) -> None:
  @blueprint.get("/administration/status")
  def administrationStatus() -> Response:
    translator = pages.translator()
    return pages.render("administrationStatus.html", translator, checks=[
      {"name": check.name, "level": check.level.value, "text": checkText(check, translator)}
      for check in workspace.health(certificateFile)])
