# SPDX-License-Identifier: Apache-2.0
"""What the treatments and the design's places in the field explain of any set of plots."""

from __future__ import annotations

from collections.abc import Sequence

import numpy

from openfurrow.schema.layout import PlotAssignment
from openfurrow.schema.trialPackage import DesignType


def _classes(plot: PlotAssignment, design: DesignType) -> list[tuple]:
  """What the plot shares with others: its treatment, and whatever the design sets apart in the field."""
  shared: list[tuple] = [("treatment", plot.treatmentCode)]
  if design is DesignType.latinSquare:
    shared += [("row", plot.block), ("column", plot.positionInBlock)]
  elif design is DesignType.splitPlot:
    shared.append(("mainPlot", plot.block, plot.mainPlot))
  elif design is DesignType.stripPlot:
    shared += [("along", plot.block, plot.mainPlot), ("across", plot.block, plot.column)]
  elif design is DesignType.alphaLattice:
    shared.append(("incompleteBlock", plot.block, plot.incompleteBlock))
  elif design is DesignType.rowColumn:
    shared += [("block", plot.block), ("row", plot.block, plot.row), ("column", plot.block, plot.column)]
  elif design is not DesignType.crd:
    shared.append(("block", plot.block))
  return shared


def designDirections(plots: Sequence[PlotAssignment], design: DesignType) -> numpy.ndarray:
  """Orthonormal columns, a row for each plot, that span the treatments and the design's blocks."""
  classes = [_classes(plot, design) for plot in plots]
  places = {one: index for index, one in enumerate(dict.fromkeys(one for own in classes for one in own))}
  model = numpy.zeros((len(plots), len(places)))
  for row, own in enumerate(classes):
    model[row, [places[one] for one in own]] = 1.0
  directions, sizes, _ = numpy.linalg.svd(model, full_matrices=False)
  return directions[:, sizes > 1e-9 * sizes[0]]
