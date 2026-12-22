# SPDX-License-Identifier: Apache-2.0
"""The hierarchy's levels: put one in or take one out, after the page says what moves."""

from __future__ import annotations

from collections.abc import Callable

from flask import Blueprint, Response, redirect, render_template, request, url_for
from pydantic import ValidationError

from openfurrow.identity.model import Permission
from openfurrow.schema.hierarchy import HierarchyLevel
from openfurrow.store.reshape import LevelAddition
from openfurrow.workspace import StoreError, Workspace

_fields = ("levelCode", "levelName", "above", "placeCode", "placeName", "remove")


def registerLevelPages(blueprint: Blueprint, workspace: Workspace, translatorOf: Callable, contextOf: Callable, localized: Callable, levelNameOf: Callable) -> None:
  @blueprint.route("/places/levels", methods=["GET", "POST"])
  def levels() -> Response:
    translator, problem, change = translatorOf(), None, None
    workspace.require(Permission.manageStructure, "server")
    typed = {field: request.form.get(field, "").strip() for field in _fields}
    if request.method == "POST":
      try:
        asked = typed["remove"] or LevelAddition(
          level=HierarchyLevel(levelCode=typed["levelCode"], name=typed["levelName"] or None), above=typed["above"] or None, placeCode=typed["placeCode"], placeName=typed["placeName"])
        change = workspace.reshapeLevels(asked, request.form.get("confirm") == "yes")
        if request.form.get("confirm") == "yes":
          return redirect(localized(url_for("web.places"), translator))
      except ValidationError as error:
        problem = "; ".join(str(found["ctx"]["error"]) if "error" in found.get("ctx", {}) else f"{found['loc'][-1]}: {found['msg']}" for found in error.errors())
      except (StoreError, ValueError) as error:
        problem = str(error)
    held = workspace.hierarchyLevels()
    return Response(render_template(
      "levels.html", levels=[{"code": level.levelCode, "name": levelNameOf(level, translator), "places": sum(place.levelCode == level.levelCode for place in workspace.places())} for level in held],
      typed=typed, problem=problem, change=change, **contextOf(translator)), 400 if problem else 200)
