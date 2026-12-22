# SPDX-License-Identifier: Apache-2.0
"""Randomized complete block design (RCBD) layout generation."""

from __future__ import annotations

from openfurrow.design.spatialBalance import generateSpatiallyBalancedLayout
from openfurrow.design.stream import Sha256Stream, shuffled
from openfurrow.schema.layout import CheckPlot, PlotAssignment, TrialLayout
from openfurrow.schema.trialPackage import CheckArrangement, DesignType, RandomizationMethod, TrialPackage

_maxTreatmentsPerBlock = 99  # plotNumber = block * 100 + position; positions must stay 2-digit


def generatedCheckPlots(package: TrialPackage, plots: list[PlotAssignment]) -> list[CheckPlot]:
  """One untreated check beside each plot, numbered 10000 + the plot's number."""
  if package.design.checkArrangement is CheckArrangement.none:
    return []
  if package.design.replications > 99:
    raise ValueError("generated check plots are numbered 10000 + plot number, which needs at most 99 blocks")
  return [
    CheckPlot(plotNumber=10000 + plot.plotNumber, block=plot.block, pairedPlots=[plot.plotNumber])
    for plot in sorted(plots, key=lambda plot: plot.plotNumber)
  ]


def generateLayout(package: TrialPackage) -> TrialLayout:
  """Generate the plot map a package's design and seed call for."""
  if package.design.designType is DesignType.splitPlot:
    return generateSplitPlotLayout(package)
  if package.design.designType is DesignType.crd:
    return generateCrdLayout(package)
  if package.design.randomizationMethod is RandomizationMethod.sha256SpatialBalance1:
    return generateSpatiallyBalancedLayout(package)
  return generateRcbdLayout(package)


def generateCrdLayout(package: TrialPackage) -> TrialLayout:
  """Generate the plot map of a completely randomized design from its seed."""
  design = package.design
  if design.randomizationMethod is not RandomizationMethod.sha256FisherYates1:
    raise ValueError(
      f"a layout with randomization method '{design.randomizationMethod.value}' is supplied with the trial, not generated"
    )
  codes = [treatment.treatmentCode for treatment in package.treatments for _ in range(design.replications)]
  if len(codes) > _maxTreatmentsPerBlock:
    raise ValueError(f"{len(codes)} plots exceeds the {_maxTreatmentsPerBlock}-plot numbering of a completely randomized design")
  order = shuffled(len(codes), Sha256Stream(design.randomizationSeed, RandomizationMethod.sha256FisherYates1.value))
  plots = [
    PlotAssignment(plotNumber=100 + position, block=1, positionInBlock=position, treatmentCode=codes[index])
    for position, index in enumerate(order, start=1)
  ]
  return TrialLayout.forPackage(package, plots, generatedCheckPlots(package, plots))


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
  if len(mainLevels) * len(subLevels) > _maxTreatmentsPerBlock:
    raise ValueError(
      f"{len(mainLevels) * len(subLevels)} plots per block exceeds the "
      f"{_maxTreatmentsPerBlock}-per-block plot-number scheme"
    )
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
          plotNumber=block * 100 + positionInBlock,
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
  if treatmentCount > _maxTreatmentsPerBlock:
    raise ValueError(
      f"{treatmentCount} treatments exceeds the {_maxTreatmentsPerBlock}-per-block plot-number scheme"
    )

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
          plotNumber=block * 100 + positionInBlock,
          block=block,
          positionInBlock=positionInBlock,
          treatmentCode=treatmentCodes[treatmentIndex],
        )
      )

  return TrialLayout.forPackage(package, plots, generatedCheckPlots(package, plots))
