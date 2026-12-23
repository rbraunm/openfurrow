# SPDX-License-Identifier: Apache-2.0
"""A trial's plots as its pages draw them: where they stand in the field, or by blocks where no places are recorded."""

from __future__ import annotations

from openfurrow.schema import TrialPackage

# Eight colours told apart by every kind of colour vision (Okabe and Ito, 2008), the eighth a grey for whatever comes after them.
treatmentPalette = [
  "#E69F00", "#56B4E9", "#009E73", "#F0E442",
  "#0072B2", "#D55E00", "#CC79A7", "#7F7F7F",
]


def fieldBlocks(layout, package, shows: bool = True) -> list[dict]:
  """The layout as the field is walked: blocks, the main plots of a split plot, and the plots; `shows` false leaves out which treatment each has."""
  levelNames = {}
  if package.design.mainPlotFactor is not None:
    factor = next(f for f in package.factors if f.factorCode == package.design.mainPlotFactor)
    levelNames = {level.levelCode: level.name for level in factor.levels}
  checksAfter: dict[int, list] = {}
  positionOf = {plot.plotNumber: (plot.block, plot.positionInBlock) for plot in layout.plots}
  for check in layout.checkPlots:
    last = max(check.pairedPlots, key=lambda number: positionOf[number])
    checksAfter.setdefault(last, []).append(check)
  grouped: dict[int, list] = {}
  for plot in layout.plots:
    grouped.setdefault(plot.block, []).append(plot)
  blocks = []
  for block in sorted(grouped):
    groups: list[dict] = []
    for plot in sorted(grouped[block], key=lambda plot: (plot.incompleteBlock or 0, plot.positionInBlock)):
      if not groups or (groups[-1]["mainPlot"], groups[-1]["incompleteBlock"]) != (plot.mainPlot, plot.incompleteBlock):
        level = layout.mainPlotLevels[plot.treatmentCode] if plot.mainPlot is not None else None
        groups.append({"mainPlot": plot.mainPlot, "incompleteBlock": plot.incompleteBlock,
                       "level": levelNames.get(level) if shows else None, "cells": []})
      groups[-1]["cells"].append({"plotNumber": plot.plotNumber,
                                  "treatmentCode": plot.treatmentCode if shows else None, "isCheck": False})
      for check in sorted(checksAfter.get(plot.plotNumber, []), key=lambda check: check.plotNumber):
        groups[-1]["cells"].append({"plotNumber": check.plotNumber, "treatmentCode": None, "isCheck": shows})
    blocks.append({"block": block, "groups": groups})
  return blocks


def fieldRows(layout, shows: bool = True) -> list[dict]:
  """The plots where they stand: each row of the field with a cell for every column; empty for a layout without places."""
  placed = {(plot.row, plot.column): {"plotNumber": plot.plotNumber, "treatmentCode": plot.treatmentCode if shows else None,
                                     "block": plot.block, "isCheck": False}
            for plot in layout.plots if plot.row is not None}
  if not placed:
    return []
  placed |= {(check.row, check.column): {"plotNumber": check.plotNumber, "treatmentCode": None, "block": check.block, "isCheck": shows}
             for check in layout.checkPlots if check.row is not None}
  columns = range(1, max(column for _, column in placed) + 1)
  return [{"row": row, "cells": [placed.get((row, column)) for column in columns]} for row in range(1, max(row for row, _ in placed) + 1)]


def treatmentColors(package: TrialPackage) -> dict[str, str]:
  return {
    treatment.treatmentCode: treatmentPalette[index % len(treatmentPalette)]
    for index, treatment in enumerate(package.treatments)
  }


def legendOf(package: TrialPackage, shows: bool = True) -> list[dict]:
  """The treatments the map is coloured by; none where the allocation is not shown."""
  if not shows:
    return []
  colors = treatmentColors(package)
  return [
    {"code": treatment.treatmentCode, "name": treatment.name, "color": colors[treatment.treatmentCode]}
    for treatment in package.treatments
  ]
