# SPDX-License-Identifier: Apache-2.0
"""Layout generation: every plot's treatment from the design and its seed."""

from __future__ import annotations

from openfurrow.design.alphaLattice import generateAlphaLatticeLayout
from openfurrow.design.rowColumn import generateRowColumnLayout
from openfurrow.design.partialReplication import generatePartiallyReplicatedLayout
from openfurrow.design.plotNumbers import blockStep, checkOffset
from openfurrow.design.spatialBalance import generateSpatiallyBalancedLayout
from openfurrow.design.stream import Sha256Stream, shuffled
from openfurrow.schema.layout import CheckPlot, PlotAssignment, TrialLayout
from openfurrow.schema.trialPackage import (
  CheckArrangement,
  DesignSpecification,
  DesignType,
  FieldMap,
  RandomizationMethod,
  TrialPackage,
  Walking,
)


def generatedCheckPlots(package: TrialPackage, plots: list[PlotAssignment]) -> list[CheckPlot]:
  """One untreated check beside each plot, numbered 10000 (or the next power of ten that is free) + the plot's number."""
  if package.design.checkArrangement is CheckArrangement.none:
    return []
  offset = checkOffset(max(plot.plotNumber for plot in plots))
  return [
    CheckPlot(plotNumber=offset + plot.plotNumber, block=plot.block, pairedPlots=[plot.plotNumber])
    for plot in sorted(plots, key=lambda plot: plot.plotNumber)
  ]


def generateLayout(package: TrialPackage) -> TrialLayout:
  """Generate the plot map a package's design and seed call for."""
  design = package.design
  if design.designType is DesignType.splitPlot:
    layout = generateSplitPlotLayout(package)
  elif design.designType is DesignType.stripPlot:
    return generateStripPlotLayout(package)
  elif design.designType is DesignType.latinSquare:
    return generateLatinSquareLayout(package)
  elif design.designType is DesignType.crd:
    layout = generateCrdLayout(package)
  elif design.designType is DesignType.augmentedBlocks:
    layout = generateAugmentedLayout(package)
  elif design.designType is DesignType.alphaLattice:
    layout = generateAlphaLatticeLayout(package)
  elif design.designType is DesignType.rowColumn:
    return generateRowColumnLayout(package)
  elif design.designType is DesignType.partiallyReplicated:
    layout = generatePartiallyReplicatedLayout(package)
  elif design.randomizationMethod is RandomizationMethod.sha256SpatialBalance1:
    layout = generateSpatiallyBalancedLayout(package)
  else:
    layout = generateRcbdLayout(package)
  if design.fieldMap is None:
    return layout
  return TrialLayout.forPackage(package, inTheField(layout.plots, design.fieldMap), layout.checkPlots)


def inTheField(plots: list[PlotAssignment], fieldMap: FieldMap) -> list[PlotAssignment]:
  """The plots with their rows and columns: blocks one behind the other, each filling whole rows of the field."""
  across = fieldMap.plotsAcross
  largest = max(plot.positionInBlock for plot in plots)
  rowsPerBlock = -(-largest // across)
  placed = []
  for plot in plots:
    ahead, along = divmod(plot.positionInBlock - 1, across)
    row = (plot.block - 1) * rowsPerBlock + ahead + 1
    back = fieldMap.walking is Walking.serpentine and row % 2 == 0
    placed.append(plot.model_copy(update={"row": row, "column": across - along if back else along + 1}))
  return placed


def _requireShuffled(design: DesignSpecification) -> None:
  if design.randomizationMethod is not RandomizationMethod.sha256FisherYates1:
    raise ValueError(
      f"a layout with randomization method '{design.randomizationMethod.value}' is supplied with the trial, not generated"
    )


def generateLatinSquareLayout(package: TrialPackage) -> TrialLayout:
  """A Latin square from the cyclic one: its rows, its columns and the treatments on its letters each shuffled."""
  design = package.design
  _requireShuffled(design)
  codes = [treatment.treatmentCode for treatment in package.treatments]
  size = len(codes)
  stream = Sha256Stream(design.randomizationSeed, RandomizationMethod.sha256FisherYates1.value)
  rows, columns, letters = (shuffled(size, stream) for _ in range(3))
  step = blockStep(size)
  plots = [
    PlotAssignment(plotNumber=row * step + column, block=row, positionInBlock=column, row=row, column=column,
                   treatmentCode=codes[letters[(rowOfSquare + columnOfSquare) % size]])
    for row, rowOfSquare in enumerate(rows, start=1) for column, columnOfSquare in enumerate(columns, start=1)
  ]
  return TrialLayout.forPackage(package, plots, [])


def generateStripPlotLayout(package: TrialPackage) -> TrialLayout:
  """A strip plot from its seed: in every block the strips along and the strips across are shuffled apart."""
  design = package.design
  _requireShuffled(design)
  factors = {factor.factorCode: factor for factor in package.factors}
  along = [level.levelCode for level in factors[design.mainPlotFactor].levels]
  across = [level.levelCode for level in factors[design.subPlotFactor].levels]
  step = blockStep(len(along) * len(across))
  treatmentFor = {(treatment.factorLevels[design.mainPlotFactor], treatment.factorLevels[design.subPlotFactor]): treatment.treatmentCode
                  for treatment in package.treatments}
  stream = Sha256Stream(design.randomizationSeed, RandomizationMethod.sha256FisherYates1.value)
  plots = []
  for block in range(1, design.replications + 1):
    ordered = block == 1 and design.firstBlockInTreatmentOrder
    alongOrder = list(range(len(along))) if ordered else shuffled(len(along), stream)
    acrossOrder = list(range(len(across))) if ordered else shuffled(len(across), stream)
    for strip, alongIndex in enumerate(alongOrder, start=1):
      for column, acrossIndex in enumerate(acrossOrder, start=1):
        position = (strip - 1) * len(across) + column
        plots.append(PlotAssignment(
          plotNumber=block * step + position, block=block, positionInBlock=position, mainPlot=strip,
          row=(block - 1) * len(along) + strip, column=column, treatmentCode=treatmentFor[(along[alongIndex], across[acrossIndex])]))
  return TrialLayout.forPackage(package, plots, [])


def generateCrdLayout(package: TrialPackage) -> TrialLayout:
  """Generate the plot map of a completely randomized design from its seed."""
  design = package.design
  if design.randomizationMethod is not RandomizationMethod.sha256FisherYates1:
    raise ValueError(
      f"a layout with randomization method '{design.randomizationMethod.value}' is supplied with the trial, not generated"
    )
  codes = [treatment.treatmentCode for treatment in package.treatments for _ in range(design.replications)]
  order = shuffled(len(codes), Sha256Stream(design.randomizationSeed, RandomizationMethod.sha256FisherYates1.value))
  step = blockStep(len(codes))
  plots = [
    PlotAssignment(plotNumber=step + position, block=1, positionInBlock=position, treatmentCode=codes[index])
    for position, index in enumerate(order, start=1)
  ]
  return TrialLayout.forPackage(package, plots, generatedCheckPlots(package, plots))


def generateAugmentedLayout(package: TrialPackage) -> TrialLayout:
  """An augmented design from its seed: the entries are shuffled and dealt to the blocks in turn, then each block with its checks is shuffled."""
  design = package.design
  _requireShuffled(design)
  checks = package.checkCodes
  entries = [treatment.treatmentCode for treatment in package.treatments if treatment.treatmentCode not in checks]
  stream = Sha256Stream(design.randomizationSeed, RandomizationMethod.sha256FisherYates1.value)
  order = [entries[index] for index in shuffled(len(entries), stream)]
  members = [[*checks, *order[block::design.replications]] for block in range(design.replications)]
  step = blockStep(max(map(len, members)))
  plots = [PlotAssignment(plotNumber=block * step + position, block=block, positionInBlock=position, treatmentCode=own[index])
           for block, own in enumerate(members, start=1) for position, index in enumerate(shuffled(len(own), stream), start=1)]
  return TrialLayout.forPackage(package, plots, [])


def generateSplitPlotLayout(package: TrialPackage) -> TrialLayout:
  """Generate the split-plot plot map for a trial package from its seed."""
  design = package.design
  if design.designType is not DesignType.splitPlot:
    raise ValueError(f"generateSplitPlotLayout requires a split-plot design, got {design.designType.value}")
  if design.randomizationMethod is not RandomizationMethod.sha256FisherYates1:
    raise ValueError(
      f"a layout with randomization method '{design.randomizationMethod.value}' "
      f"is supplied with the trial, not generated"
    )
  factors = {factor.factorCode: factor for factor in package.factors}
  mainLevels = [level.levelCode for level in factors[design.mainPlotFactor].levels]
  subLevels = [level.levelCode for level in factors[design.subPlotFactor].levels]
  step = blockStep(len(mainLevels) * len(subLevels))
  treatmentFor = {
    (treatment.factorLevels[design.mainPlotFactor], treatment.factorLevels[design.subPlotFactor]): treatment.treatmentCode
    for treatment in package.treatments
  }
  stream = Sha256Stream(design.randomizationSeed, RandomizationMethod.sha256FisherYates1.value)
  plots: list[PlotAssignment] = []
  for block in range(1, design.replications + 1):
    ordered = block == 1 and design.firstBlockInTreatmentOrder
    mainOrder = list(range(len(mainLevels))) if ordered else shuffled(len(mainLevels), stream)
    for mainPlot, mainIndex in enumerate(mainOrder, start=1):
      subOrder = list(range(len(subLevels))) if ordered else shuffled(len(subLevels), stream)
      for subPosition, subIndex in enumerate(subOrder, start=1):
        positionInBlock = (mainPlot - 1) * len(subLevels) + subPosition
        plots.append(PlotAssignment(
          plotNumber=block * step + positionInBlock,
          block=block,
          positionInBlock=positionInBlock,
          mainPlot=mainPlot,
          treatmentCode=treatmentFor[(mainLevels[mainIndex], subLevels[subIndex])],
        ))
  return TrialLayout.forPackage(package, plots, generatedCheckPlots(package, plots))


def generateRcbdLayout(package: TrialPackage) -> TrialLayout:
  """Generate the RCBD plot map for a trial package from its seed."""
  design = package.design
  if design.designType is not DesignType.rcbd:
    raise ValueError(f"generateRcbdLayout requires an RCBD design, got {design.designType.value}")
  if design.randomizationMethod is not RandomizationMethod.sha256FisherYates1:
    raise ValueError(
      f"a layout with randomization method '{design.randomizationMethod.value}' "
      f"is supplied with the trial, not generated"
    )

  treatmentCodes = [treatment.treatmentCode for treatment in package.treatments]
  treatmentCount = len(treatmentCodes)
  step = blockStep(treatmentCount)
  stream = Sha256Stream(design.randomizationSeed, RandomizationMethod.sha256FisherYates1.value)
  plots: list[PlotAssignment] = []
  for block in range(1, design.replications + 1):
    if block == 1 and design.firstBlockInTreatmentOrder:
      order = list(range(treatmentCount))
    else:
      order = shuffled(treatmentCount, stream)
    for positionInBlock, treatmentIndex in enumerate(order, start=1):
      plots.append(
        PlotAssignment(
          plotNumber=block * step + positionInBlock,
          block=block,
          positionInBlock=positionInBlock,
          treatmentCode=treatmentCodes[treatmentIndex],
        )
      )

  return TrialLayout.forPackage(package, plots, generatedCheckPlots(package, plots))
