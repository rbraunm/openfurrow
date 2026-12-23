# SPDX-License-Identifier: Apache-2.0
"""A field day: a sign for every plot, and the list someone walks the trial with."""

from __future__ import annotations

from collections.abc import Callable

from flask import Blueprint, Response, render_template, request

from openfurrow.design.walking import walkingOrder
from openfurrow.schema.trialPackage import TrialPackage
from openfurrow.units import inOtherSystem
from openfurrow.workspace import Workspace

perPageChoices = (1, 2, 4)


def treatmentLines(package: TrialPackage, translator, otherUnits: bool) -> dict[str, list[str]]:
  """What each treatment is, line by line: the product and the rate it goes on at."""
  def rate(line) -> str:
    text = f"{translator.number(line.rate.value, decimals=4).rstrip('0').rstrip(translator.decimalSeparator)} {line.rate.unit}"
    other = inOtherSystem(line.rate.value, line.rate.unit) if otherUnits else None
    if other is not None:
      text = translator.text("report.value.alsoInUnits", amount=text, other=f"{translator.significant(other[0])} {other[1]}")
    return translator.text("web.signs.line", product=line.product, rate=text)

  return {treatment.treatmentCode: [rate(line) for line in treatment.lines] for treatment in package.treatments}


def registerSignPages(blueprint: Blueprint, workspace: Workspace, translatorOf: Callable, contextOf: Callable) -> None:
  def shown(trialCode: str) -> dict:
    translator = translatorOf()
    package = workspace.loadPackage(trialCode)
    names = {treatment.treatmentCode: treatment.name for treatment in package.treatments}
    plots = walkingOrder(workspace.layoutFor(trialCode))
    for plot in plots:
      plot["treatmentName"] = names.get(plot["treatment"], "")
    settings = {setting.key: setting.value for setting in workspace.effectiveSettings(f"trial:{trialCode}")}
    return {"package": package, "plots": plots, "lines": treatmentLines(package, translator, bool(settings["report.otherUnits"])),
            "blind": not workspace.showsAllocation(trialCode) or request.args.get("blind") == "yes",
            "mayShow": workspace.showsAllocation(trialCode), "paperSize": workspace.paperSizeFor(trialCode).cssSize,
            **contextOf(translator)}

  @blueprint.get("/trials/<trialCode>/signs")
  def signs(trialCode: str) -> Response:
    """A sign for each plot, as large as the page allows, to print and set out before a field day."""
    asked = request.args.get("perPage", 2, type=int)
    return Response(render_template("signs.html", perPage=asked if asked in perPageChoices else 2, choices=perPageChoices, **shown(trialCode)))

  @blueprint.get("/trials/<trialCode>/tour")
  def tour(trialCode: str) -> Response:
    """The plots in walking order with what is on them, for whoever leads the tour."""
    return Response(render_template("tour.html", **shown(trialCode)))
