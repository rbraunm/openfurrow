# SPDX-License-Identifier: Apache-2.0
"""The words a field of the trial record may hold, for holders of manageRegistry at the server."""

from __future__ import annotations

from flask import Blueprint, Response, request

from openfurrow.identity.model import Permission
from openfurrow.schema.wordList import ListedField
from openfurrow.service.administration.pages import Pages, refusals
from openfurrow.workspace import Workspace


def registerWordListPages(blueprint: Blueprint, workspace: Workspace, pages: Pages) -> None:
  @blueprint.route("/administration/words", methods=["GET", "POST"])
  def administrationWords() -> Response:
    """Every field that has a list of words, and the forms that set one or take one away."""
    translator = pages.translator()
    workspace.require(Permission.manageRegistry, "server")
    problems: list[str] = []
    if request.method == "POST":
      field = request.form.get("field", "")
      try:
        if request.form.get("remove") == "yes":
          workspace.removeWordList(field)
          return pages.back("web.administrationWords", translator, done="removed")
        words = [line.strip() for line in request.form.get("words", "").splitlines() if line.strip()]
        workspace.setWordList(field, words)
        return pages.back("web.administrationWords", translator, done="set")
      except refusals as error:
        problems = pages.reasons(error)
    held = workspace.wordLists()
    return pages.render(
      "administrationWords.html", translator, problems,
      lists=[(field, held.get(field, [])) for field in ListedField], chosen=request.args.get("field", ""))
