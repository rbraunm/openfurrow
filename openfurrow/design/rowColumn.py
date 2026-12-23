# SPDX-License-Identifier: Apache-2.0
"""Lattice squares: each replication a square of rows and columns, so that a gradient along the field and one across it are both taken out (Yates, 1940).

Method sha256LatticeSquare1. With k * k treatments, k prime, a treatment is a point (x, y) of the plane over the numbers modulo k. That plane has k + 1 parallel
classes of lines: the lines x = constant, and for each slope m the lines y - m * x = constant. Any two classes are orthogonal, so one of them read as the rows and
another as the columns puts exactly one treatment in every cell. Replication s takes the classes 2s and 2s + 1 of the k + 1, which is why the construction gives
(k + 1) / 2 replications; a replication's rows and columns are then two blockings of the treatments that no other replication repeats.
From the trial's seed, one after the other: the treatments are shuffled over the points, the replications over the construction's, and in each replication its
rows and then its columns. The replications stand one behind the other in the field, so a plot's row is its replication's rows before it and its own.
"""

from __future__ import annotations

from openfurrow.design.plotNumbers import blockStep
from openfurrow.design.stream import Sha256Stream, shuffled
from openfurrow.schema.layout import PlotAssignment, TrialLayout
from openfurrow.schema.trialPackage import DesignType, RandomizationMethod, TrialPackage


def isPrime(number: int) -> bool:
  return number > 1 and all(number % divisor for divisor in range(2, int(number ** 0.5) + 1))


def replicationsAvailable(rows: int) -> int:
  """How many replications the construction gives a square of this side."""
  return (rows + 1) // 2


def classOf(index: int, point: tuple[int, int], rows: int) -> int:
  """Which line of parallel class `index` the point lies on: the class of index k reads x, the others y - index * x."""
  x, y = point
  return x % rows if index == rows else (y - index * x) % rows


def generateRowColumnLayout(package: TrialPackage) -> TrialLayout:
  """The plot map of a lattice square from its seed; the plots are walked row by row within each replication."""
  design = package.design
  if design.designType is not DesignType.rowColumn or design.randomizationMethod is not RandomizationMethod.sha256LatticeSquare1:
    raise ValueError(f"a row-column design is made by the method sha256LatticeSquare1, not '{design.randomizationMethod.value}'")
  codes = [treatment.treatmentCode for treatment in package.treatments]
  count, rows = len(codes), design.rowsInReplicate
  if rows * rows != count or not isPrime(rows):
    raise ValueError(f"the lattice square takes a prime number of rows and as many columns: {count} treatments in {rows} rows is not a square of a prime. "
                     f"A design of other sizes is laid out elsewhere and imported as planted")
  if design.replications > replicationsAvailable(rows):
    raise ValueError(f"a lattice square of {rows} rows has {replicationsAvailable(rows)} replications in the construction, not {design.replications}")
  points = [(x, y) for x in range(rows) for y in range(rows)]
  stream = Sha256Stream(design.randomizationSeed, RandomizationMethod.sha256LatticeSquare1.value)
  treatmentOf, step = shuffled(count, stream), blockStep(count)
  plots = []
  for replication, square in enumerate(shuffled(design.replications, stream), start=1):
    byRow, byColumn = 2 * square % (rows + 1), (2 * square + 1) % (rows + 1)
    byPlace = {(classOf(byRow, point, rows), classOf(byColumn, point, rows)): place for place, point in enumerate(points)}
    rowOrder, columnOrder = shuffled(rows, stream), shuffled(rows, stream)
    position = 0
    for row, chosenRow in enumerate(rowOrder, start=1):
      for column, chosenColumn in enumerate(columnOrder, start=1):
        position += 1
        plots.append(PlotAssignment(
          plotNumber=replication * step + position, block=replication, positionInBlock=position, row=(replication - 1) * rows + row, column=column,
          treatmentCode=codes[treatmentOf[byPlace[chosenRow, chosenColumn]]]))
  return TrialLayout.forPackage(package, plots, [])
