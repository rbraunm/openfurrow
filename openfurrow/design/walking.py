# SPDX-License-Identifier: Apache-2.0
"""The order someone walks a trial's plots in."""

from __future__ import annotations

from openfurrow.schema.layout import TrialLayout


def walkingOrder(layout: TrialLayout) -> list[dict]:
  """The plots as someone walks them: along the rows of the field and back, or by number where no places are known; a check after its plot."""
  checksOf: dict[int, list] = {}
  for check in layout.checkPlots:
    checksOf.setdefault(max(check.pairedPlots), []).append(check)
  placed = layout.plots[0].row is not None
  ordered = sorted(layout.plots, key=lambda plot: (
    (plot.row, plot.column if plot.row % 2 else -plot.column) if placed else (plot.plotNumber, 0)))
  walked = []
  for plot in ordered:
    walked.append({"plot": plot.plotNumber, "block": plot.block, "row": plot.row, "column": plot.column, "treatment": plot.treatmentCode, "check": False,
                   "position": plot.positionInBlock, "incompleteBlock": plot.incompleteBlock, "mainPlot": plot.mainPlot})
    walked += [{"plot": check.plotNumber, "block": check.block, "row": check.row, "column": check.column, "treatment": None, "check": True,
                "position": None, "incompleteBlock": None, "mainPlot": None} for check in checksOf.get(plot.plotNumber, [])]
  return walked
