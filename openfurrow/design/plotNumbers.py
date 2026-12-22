# SPDX-License-Identifier: Apache-2.0
"""How the plots of a generated layout are numbered: 101 is the first plot of block 1."""

from __future__ import annotations


def blockStep(plotsPerBlock: int) -> int:
  """What a block's number is multiplied by: a hundred, or the first power of ten with room for all of a block's plots."""
  return 10 ** max(2, len(str(plotsPerBlock)))


def checkOffset(largestPlotNumber: int) -> int:
  """What a check plot's number adds to its plot's: ten thousand, or the first power of ten above every plot number."""
  return 10 ** max(4, len(str(largestPlotNumber)))
