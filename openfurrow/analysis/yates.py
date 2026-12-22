# SPDX-License-Identifier: Apache-2.0
"""Yates' missing-plot estimates for a randomized complete block design."""

from __future__ import annotations

import numpy

from openfurrow.analysis.anova import AnalysisError

tolerance = 1.0e-12
maximumCycles = 10000


def estimateMissingValues(values: numpy.ndarray) -> tuple[numpy.ndarray, int]:
  """The table completed with Yates' estimates where `values` holds nan, and the cycles it took."""
  blockCount, treatmentCount = values.shape
  present = ~numpy.isnan(values)
  cells = [(int(block), int(treatment)) for block, treatment in zip(*numpy.nonzero(~present))]
  # Worked on departures from the mean of the values present, which the formula carries through unchanged: the
  # stopping rule and the rounding are then relative to how much the values vary, not to how large they are.
  centre = float(values[present].mean())
  completed = values - centre
  treatmentMeans = numpy.nanmean(completed, axis=0)
  blockMeans = numpy.nanmean(completed, axis=1)
  for block, treatment in cells:
    completed[block, treatment] = (treatmentMeans[treatment] + blockMeans[block]) / 2.0
  spread = float(numpy.abs(completed[present]).max())
  for cycle in range(1, maximumCycles + 1):
    largestMove = 0.0
    for block, treatment in cells:
      current = completed[block, treatment]
      blockTotal = completed[block].sum() - current
      treatmentTotal = completed[:, treatment].sum() - current
      grandTotal = completed.sum() - current
      estimate = float(
        (blockCount * blockTotal + treatmentCount * treatmentTotal - grandTotal)
        / ((blockCount - 1) * (treatmentCount - 1))
      )
      largestMove = max(largestMove, abs(estimate - current))
      completed[block, treatment] = estimate
    if len(cells) == 1 or largestMove <= tolerance * spread:
      return completed + centre, cycle
  raise AnalysisError(
    f"the missing-plot estimates did not settle within {maximumCycles} cycles "
    f"(the last cycle still moved one by {largestMove:g})"
  )


def sumOfSquaresWithinBlocks(values: numpy.ndarray) -> float:
  """The sum of squares of the values present about the mean of those present in their block."""
  return float(numpy.nansum((values - numpy.nanmean(values, axis=1)[:, None]) ** 2))
