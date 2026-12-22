# SPDX-License-Identifier: Apache-2.0
"""Alpha-lattices: resolvable incomplete blocks (Patterson and Williams, 1976, Biometrika 63:83-92).

Method sha256AlphaLattice1. With s incomplete blocks in each replication and k = the treatments over s, rounded up, a k by r array of numbers modulo s makes the
design: symbol q * s + z stands in replication j in the block (z - array[q][j]) modulo s, and symbols beyond the treatments are left out. The array is built row by
row, the first row and the first column 0; each further row is the vector that puts the fewest pairs of symbols together again, and of those the one first in a
shuffled order. Of 40 arrays, or 8000 over the treatments where that is fewer, each from a stream of its own seeded by its number and not by the trial, the one is taken whose concurrences have the smallest
sum of squares, then the smallest trace of their matrix's cube, then the first. All of this is in whole numbers, so every machine finds the same.
From the trial's seed, one after the other: the treatments are shuffled over the symbols, the array's columns over the replications, and in each replication
its blocks and then, block by block, the plots.
"""

from __future__ import annotations

import functools
import itertools

import numpy

from openfurrow.design.plotNumbers import blockStep
from openfurrow.design.stream import Sha256Stream, shuffled
from openfurrow.schema.layout import PlotAssignment, TrialLayout
from openfurrow.schema.trialPackage import DesignType, RandomizationMethod, TrialPackage

mostStarts, startsTimesTreatments = 40, 8000
mostVectors = 4000


def _vectors(modulus: int, replications: int, stream: Sha256Stream) -> numpy.ndarray:
  """The rows an array may have, its first number 0, in a shuffled order: every one, or a sample where there are too many."""
  free = replications - 1
  if modulus ** free <= mostVectors:
    every = numpy.array(list(itertools.product(range(modulus), repeat=free)), dtype=numpy.int64)
    every = every[shuffled(len(every), stream)]
  else:
    every = numpy.array([[stream.below(modulus) for _ in range(free)] for _ in range(mostVectors)], dtype=numpy.int64)
  return numpy.hstack([numpy.zeros((len(every), 1), dtype=numpy.int64), every])


def _array(rows: int, modulus: int, replications: int, stream: Sha256Stream) -> numpy.ndarray:
  vectors = _vectors(modulus, replications, stream)
  chosen = [numpy.zeros(replications, dtype=numpy.int64)]
  repeats = numpy.zeros(len(vectors), dtype=numpy.int64)
  for _ in range(1, rows):
    shifts = (vectors - chosen[-1]) % modulus
    for one, other in itertools.combinations(range(replications), 2):
      repeats += shifts[:, one] == shifts[:, other]
    chosen.append(vectors[int(repeats.argmin())])
  return numpy.array(chosen)


def incidence(array: numpy.ndarray, modulus: int, treatments: int) -> numpy.ndarray:
  """Which symbol is in which block of each replication, as 0 and 1; the blocks of a replication stand together."""
  replications = array.shape[1]
  found = numpy.zeros((treatments, replications * modulus), dtype=numpy.int64)
  for symbol in range(treatments):
    row, shift = divmod(symbol, modulus)
    found[symbol, [replication * modulus + (shift - int(array[row, replication])) % modulus for replication in range(replications)]] = 1
  return found


@functools.lru_cache(maxsize=64)
def _bestArray(treatments: int, modulus: int, replications: int) -> tuple[tuple[int, ...], ...]:
  best, chosen = None, None
  for start in range(max(1, min(mostStarts, startsTimesTreatments // treatments))):
    array = _array(-(-treatments // modulus), modulus, replications, Sha256Stream(start, f"{RandomizationMethod.sha256AlphaLattice1.value}:array"))
    blocks = incidence(array, modulus, treatments)
    together = blocks @ blocks.T
    judged = int((together * together).sum()), int((together @ together * together).sum())
    if best is None or judged < best:
      best, chosen = judged, array
  return tuple(tuple(int(number) for number in row) for row in chosen)


def alphaArray(treatments: int, modulus: int, replications: int) -> numpy.ndarray:
  """The array for so many treatments in `modulus` incomplete blocks in each replication."""
  return numpy.array(_bestArray(treatments, modulus, replications), dtype=numpy.int64)


def averageEfficiency(blocks: numpy.ndarray) -> float:
  """The harmonic mean of a design's canonical efficiency factors: how well it compares treatments within its blocks, 1 for complete blocks; 0 where some it cannot."""
  replications, sizes = blocks.sum(axis=1), blocks.sum(axis=0)
  scaled = blocks / numpy.sqrt(replications)[:, None]
  information = numpy.eye(len(blocks)) - (scaled / sizes) @ scaled.T
  factors = numpy.linalg.eigvalsh(information)[1:]
  return 0.0 if factors[0] < 1.0e-9 else float(len(factors) / (1.0 / factors).sum())


def blocksOf(layout: TrialLayout) -> numpy.ndarray:
  """Which treatment of a layout is in which incomplete block, as 0 and 1."""
  places = {one: index for index, one in enumerate(sorted({(plot.block, plot.incompleteBlock) for plot in layout.plots}))}
  found = numpy.zeros((len(layout.treatmentCodes), len(places)), dtype=numpy.int64)
  for plot in layout.plots:
    found[layout.treatmentCodes.index(plot.treatmentCode), places[plot.block, plot.incompleteBlock]] = 1
  return found


def generateAlphaLatticeLayout(package: TrialPackage) -> TrialLayout:
  """The plot map of an alpha-lattice from its seed."""
  design = package.design
  if design.designType is not DesignType.alphaLattice or design.randomizationMethod is not RandomizationMethod.sha256AlphaLattice1:
    raise ValueError(f"an alpha-lattice is made by the method sha256AlphaLattice1, not '{design.randomizationMethod.value}'")
  codes = [treatment.treatmentCode for treatment in package.treatments]
  count, modulus = len(codes), design.incompleteBlocks
  array = alphaArray(count, modulus, design.replications)
  stream = Sha256Stream(design.randomizationSeed, RandomizationMethod.sha256AlphaLattice1.value)
  treatmentOf, step = shuffled(count, stream), blockStep(count)
  plots = []
  for replication, column in enumerate(shuffled(design.replications, stream), start=1):
    members: list[list[int]] = [[] for _ in range(modulus)]
    for symbol in range(count):
      row, shift = divmod(symbol, modulus)
      members[(shift - int(array[row, column])) % modulus].append(symbol)
    position = 0
    for incompleteBlock, chosen in enumerate(shuffled(modulus, stream), start=1):
      for place in shuffled(len(members[chosen]), stream):
        position += 1
        plots.append(PlotAssignment(plotNumber=replication * step + position, block=replication, positionInBlock=position, incompleteBlock=incompleteBlock,
                                    treatmentCode=codes[treatmentOf[members[chosen][place]]]))
  return TrialLayout.forPackage(package, plots, [])
