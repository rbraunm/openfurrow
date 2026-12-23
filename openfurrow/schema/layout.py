# SPDX-License-Identifier: Apache-2.0
"""Trial layout schema: the plot map of a trial."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, model_validator

from openfurrow.schema.trialPackage import CheckArrangement, DesignType, TrialPackage


class PlotAssignment(BaseModel):
  """One plot: a treatment placed at a position within a block."""

  model_config = ConfigDict(extra="forbid")

  plotNumber: int = Field(gt=0, description="Field plot label, e.g. 101 for block 1 position 1.")
  block: int = Field(ge=1, description="Block (replication) number, 1-based.")
  positionInBlock: int = Field(ge=1, description="Plot position within the block, 1-based.")
  mainPlot: int | None = Field(default=None, ge=1, description="Split plot: the main plot within the block; strip plot: the strip along; 1-based.")
  incompleteBlock: int | None = Field(default=None, ge=1, description="Alpha-lattice: the incomplete block within the block, which is a replication; 1-based.")
  treatmentCode: str = Field(min_length=1, description="Treatment placed in this plot.")
  row: int | None = Field(default=None, ge=1, description="The plot's row in the field, 1-based.")
  column: int | None = Field(default=None, ge=1, description="Its place in that row, 1-based.")


class CheckPlot(BaseModel):
  """An untreated check plot and the treated plot or plots it is compared with."""

  model_config = ConfigDict(extra="forbid")

  plotNumber: int = Field(gt=0, description="Field label; a generated check of plot 101 is 10101.")
  block: int = Field(ge=1)
  pairedPlots: list[int] = Field(min_length=1, description="The treated plots this check is compared with.")
  row: int | None = Field(default=None, ge=1)
  column: int | None = Field(default=None, ge=1)


def checkCheckPlots(arrangement: CheckArrangement, plots: list[PlotAssignment], checkPlots: list[CheckPlot]) -> None:
  """Raise unless the check plots fit the arrangement and the treated plots."""
  if arrangement is CheckArrangement.none:
    if checkPlots:
      raise ValueError("check plots are given, but the design has no checkArrangement")
    return
  if not checkPlots:
    raise ValueError(f"a design with checkArrangement '{arrangement.value}' needs its check plots")
  blockOf = {plot.plotNumber: plot.block for plot in plots}
  numbers = [check.plotNumber for check in checkPlots]
  clashing = sorted(set(numbers) & set(blockOf) | {n for n in numbers if numbers.count(n) > 1})
  if clashing:
    raise ValueError(f"check plot numbers used more than once or by treated plots: {clashing}")
  served: list[int] = []
  for check in checkPlots:
    if arrangement is not CheckArrangement.imbricated and len(check.pairedPlots) != 1:
      raise ValueError(f"check plot {check.plotNumber}: a {arrangement.value} check belongs to exactly one plot")
    for plotNumber in check.pairedPlots:
      if plotNumber not in blockOf:
        raise ValueError(f"check plot {check.plotNumber} names plot {plotNumber}, which is not a treated plot")
      if blockOf[plotNumber] != check.block:
        raise ValueError(f"check plot {check.plotNumber} is in block {check.block}, its plot {plotNumber} is not")
    served += check.pairedPlots
  without = sorted(set(blockOf) - set(served))
  twice = sorted({number for number in served if served.count(number) > 1})
  if without or twice:
    raise ValueError(f"every treated plot has exactly one check; without one {without}, with several {twice}")


def checkCompleteBlocks(treatmentCodes: list[str], replications: int, plots: list[PlotAssignment]) -> None:
  """Raise unless the plots are complete blocks of the treatments, each plot distinct."""
  if len(set(treatmentCodes)) != len(treatmentCodes):
    raise ValueError("treatmentCodes contains duplicates")
  if len(plots) != len(treatmentCodes) * replications:
    raise ValueError(
      f"plot count {len(plots)} does not equal treatments "
      f"{len(treatmentCodes)} x replications {replications}"
    )
  plotNumbers = [plot.plotNumber for plot in plots]
  if len(set(plotNumbers)) != len(plotNumbers):
    repeated = sorted({number for number in plotNumbers if plotNumbers.count(number) > 1})
    raise ValueError(f"plot numbers used more than once: {repeated}")
  byBlock: dict[int, list[PlotAssignment]] = {}
  for plot in plots:
    byBlock.setdefault(plot.block, []).append(plot)
  if set(byBlock) != set(range(1, replications + 1)):
    raise ValueError(f"blocks {sorted(byBlock)} are not 1..{replications}")
  for block, blockPlots in byBlock.items():
    if sorted(plot.treatmentCode for plot in blockPlots) != sorted(treatmentCodes):
      raise ValueError(f"block {block} is not a complete set of every treatment exactly once")
    positions = [plot.positionInBlock for plot in blockPlots]
    if len(set(positions)) != len(positions):
      raise ValueError(f"block {block} has two plots at the same position")


def checkFieldPlaces(plots: list[PlotAssignment], checkPlots: list[CheckPlot]) -> None:
  """Raise unless every treated plot has a row and a column or none has, and no two plots of any kind share one."""
  half = sorted(plot.plotNumber for plot in [*plots, *checkPlots] if (plot.row is None) != (plot.column is None))
  if half:
    raise ValueError(f"plots {half} have a row or a column without the other")
  placed = [plot for plot in plots if plot.row is not None]
  if placed and len(placed) != len(plots):
    raise ValueError(f"plots {sorted(plot.plotNumber for plot in plots if plot.row is None)} have no row and column, and the others have")
  held: dict[tuple[int, int], int] = {}
  for plot in [*placed, *(check for check in checkPlots if check.row is not None)]:
    place = (plot.row, plot.column)
    if place in held:
      raise ValueError(f"plots {held[place]} and {plot.plotNumber} both stand at row {plot.row}, column {plot.column}")
    held[place] = plot.plotNumber


def checkLatinSquare(treatmentCodes: list[str], plots: list[PlotAssignment]) -> None:
  """Raise unless each treatment also stands once in every column; a column is a position in every row."""
  size = len(treatmentCodes)
  byColumn: dict[int, list[str]] = {}
  for plot in plots:
    byColumn.setdefault(plot.positionInBlock, []).append(plot.treatmentCode)
  if set(byColumn) != set(range(1, size + 1)):
    raise ValueError(f"the columns of a Latin square are the positions 1 to {size} of every row, got {sorted(byColumn)}")
  for column, codes in sorted(byColumn.items()):
    if sorted(codes) != sorted(treatmentCodes):
      raise ValueError(f"column {column} does not hold every treatment once")


def checkStrips(mainPlotLevels: dict[str, str], plots: list[PlotAssignment]) -> None:
  """Raise unless each block is a grid: a main-plot level along each strip, the other factor in the same order in all of them."""
  checkMainPlots(mainPlotLevels, plots)
  subplotCount = len(mainPlotLevels) // len(set(mainPlotLevels.values()))
  otherLevel = {code: index for level in dict.fromkeys(mainPlotLevels.values())
                for index, code in enumerate(code for code, own in mainPlotLevels.items() if own == level)}
  orders: dict[int, dict[int, list[int]]] = {}
  for plot in sorted(plots, key=lambda plot: plot.positionInBlock):
    orders.setdefault(plot.block, {}).setdefault(plot.mainPlot, []).append(otherLevel[plot.treatmentCode])
    if (plot.positionInBlock - 1) // subplotCount + 1 != plot.mainPlot:
      raise ValueError(f"plot {plot.plotNumber}: position {plot.positionInBlock} of the block is not in strip {plot.mainPlot}")
  for block, strips in sorted(orders.items()):
    if len({tuple(order) for order in strips.values()}) != 1:
      raise ValueError(f"block {block}: the strips across do not run straight through every strip along")


def checkMainPlots(mainPlotLevels: dict[str, str], plots: list[PlotAssignment]) -> None:
  """Raise unless each block's main plots each hold one main-plot level, every subplot of it."""
  subplotCount = len(mainPlotLevels) // len(set(mainPlotLevels.values()))
  byMainPlot: dict[tuple[int, int], list[PlotAssignment]] = {}
  for plot in plots:
    if plot.mainPlot is None:
      raise ValueError(f"plot {plot.plotNumber} of a split plot names no main plot")
    byMainPlot.setdefault((plot.block, plot.mainPlot), []).append(plot)
  levelsByBlock: dict[int, list[str]] = {}
  for (block, mainPlot), mainPlotPlots in sorted(byMainPlot.items()):
    levels = {mainPlotLevels[plot.treatmentCode] for plot in mainPlotPlots}
    if len(levels) != 1 or len(mainPlotPlots) != subplotCount:
      raise ValueError(
        f"block {block}, main plot {mainPlot} must hold the {subplotCount} subplots of one main-plot level"
      )
    levelsByBlock.setdefault(block, []).append(levels.pop())
  for block, levels in levelsByBlock.items():
    if len(set(levels)) != len(levels):
      raise ValueError(f"block {block} holds a main-plot level in more than one main plot")


def checkIncompleteBlocks(count: int, plots: list[PlotAssignment]) -> None:
  """Raise unless every replication is divided into so many incomplete blocks of two plots or more, and all treatments can be compared through them."""
  members: dict[tuple[int, int], set[str]] = {}
  for plot in plots:
    if plot.incompleteBlock is None:
      raise ValueError(f"plot {plot.plotNumber}: an alpha-lattice plot names its incompleteBlock")
    members.setdefault((plot.block, plot.incompleteBlock), set()).add(plot.treatmentCode)
  for block in {plot.block for plot in plots}:
    held = {number: len(own) for (of, number), own in members.items() if of == block}
    if set(held) != set(range(1, count + 1)) or min(held.values()) < 2:
      raise ValueError(f"replication {block} has incomplete blocks {sorted(held)} with {[held[number] for number in sorted(held)]} plots; it needs 1..{count}, each with two or more")
  sets = [set(own) for own in members.values()]
  joined, grown = sets.pop(0), True
  while grown:
    grown = False
    for one in [one for one in sets if one & joined]:
      joined |= one
      sets.remove(one)
      grown = True
  if sets:
    raise ValueError(f"treatments {sorted(joined)[:5]} and {sorted(sets[0])[:5]} are never compared, through no chain of incomplete blocks")


def checkRowColumnGrid(rows: int, treatments: int, plots: list[PlotAssignment]) -> None:
  """Raise unless every replication fills a grid of so many rows, and as many columns as the treatments need, with one plot in each cell."""
  columns = treatments // rows
  byBlock: dict[int, list[PlotAssignment]] = {}
  for plot in plots:
    if plot.row is None or plot.column is None:
      raise ValueError(f"plot {plot.plotNumber}: a row-column plot stands at a row and a column of its replication")
    byBlock.setdefault(plot.block, []).append(plot)
  for block, own in sorted(byBlock.items()):
    first, leftmost = min(plot.row for plot in own), min(plot.column for plot in own)
    places = {(plot.row - first, plot.column - leftmost) for plot in own}
    if places != {(row, column) for row in range(rows) for column in range(columns)}:
      raise ValueError(f"replication {block} does not fill a grid of {rows} rows and {columns} columns, one plot in each cell")


def checkPartialReplication(treatmentCodes: list[str], blocks: int, plots: list[PlotAssignment]) -> None:
  """Raise unless the blocks are of one size, every treatment stands on one plot or two, and no treatment stands twice in a block."""
  members: dict[int, list[str]] = {}
  for plot in plots:
    members.setdefault(plot.block, []).append(plot.treatmentCode)
  if sorted(members) != list(range(1, blocks + 1)):
    raise ValueError(f"a partially replicated design of {blocks} blocks has plots in blocks {sorted(members)}")
  sizes = {len(own) for own in members.values()}
  if len(sizes) != 1:
    raise ValueError(f"the blocks of a partially replicated design are of one size, and these hold {[len(members[block]) for block in sorted(members)]} plots")
  for block, own in sorted(members.items()):
    twice = sorted({code for code in own if own.count(code) > 1})
    if twice:
      raise ValueError(f"treatments {twice} stand more than once in block {block}; the two plots of a replicated treatment stand in two blocks")
  counts = {code: sum(own.count(code) for own in members.values()) for code in treatmentCodes}
  wrong = sorted(code for code, count in counts.items() if count not in (1, 2))
  if wrong:
    raise ValueError(f"treatments {wrong} stand on {[counts[code] for code in wrong]} plots; a partially replicated design gives each one plot or two")


def checkAugmentedBlocks(checkCodes: list[str], treatmentCodes: list[str], blocks: int, plots: list[PlotAssignment]) -> None:
  """Raise unless every block holds every check and each other treatment stands on one plot of the trial."""
  numbers = [plot.plotNumber for plot in plots]
  if len(set(numbers)) != len(numbers):
    raise ValueError(f"plot numbers used more than once: {sorted({number for number in numbers if numbers.count(number) > 1})}")
  held = {block: [plot.treatmentCode for plot in plots if plot.block == block] for block in sorted({plot.block for plot in plots})}
  if set(held) != set(range(1, blocks + 1)):
    raise ValueError(f"blocks {sorted(held)} are not 1..{blocks}")
  for block, codes in held.items():
    without = sorted(set(checkCodes) - set(codes))
    if without:
      raise ValueError(f"block {block} of an augmented design has every check; {without} are not in it")
    places = [plot.positionInBlock for plot in plots if plot.block == block]
    if len(set(places)) != len(places):
      raise ValueError(f"block {block} has two plots at the same position")
  every = [plot.treatmentCode for plot in plots]
  strange = sorted(set(every) - set(treatmentCodes))
  wrong = sorted(code for code in treatmentCodes if code not in checkCodes and every.count(code) != 1)
  if strange or wrong:
    raise ValueError(f"each entry of an augmented design stands on one plot: {wrong} do not" if wrong else f"treatments {strange} are not in the trial")


def checkCompletelyRandomized(treatmentCodes: list[str], replications: int, plots: list[PlotAssignment]) -> None:
  """Raise unless the plots are one field holding each treatment `replications` times, each plot distinct."""
  if len(plots) != len(treatmentCodes) * replications:
    raise ValueError(
      f"plot count {len(plots)} does not equal treatments {len(treatmentCodes)} x replications {replications}"
    )
  plotNumbers = [plot.plotNumber for plot in plots]
  if len(set(plotNumbers)) != len(plotNumbers):
    raise ValueError(f"plot numbers used more than once: {sorted({n for n in plotNumbers if plotNumbers.count(n) > 1})}")
  if {plot.block for plot in plots} != {1}:
    raise ValueError("a completely randomized design has no blocks; every plot is in block 1")
  positions = [plot.positionInBlock for plot in plots]
  if len(set(positions)) != len(positions):
    raise ValueError("two plots share a position")
  counts = {code: 0 for code in treatmentCodes}
  for plot in plots:
    if plot.treatmentCode not in counts:
      raise ValueError(f"plot {plot.plotNumber} holds treatment '{plot.treatmentCode}', which the trial does not have")
    counts[plot.treatmentCode] += 1
  uneven = sorted(code for code, count in counts.items() if count != replications)
  if uneven:
    raise ValueError(f"treatments {uneven} are not on exactly {replications} plots")


class TrialLayout(BaseModel):
  """The complete plot map for a trial, with the design it belongs to."""

  model_config = ConfigDict(extra="forbid")

  trialCode: str = Field(min_length=1)
  designType: DesignType
  replications: int = Field(ge=2)
  treatmentCodes: list[str] = Field(min_length=2)
  plots: list[PlotAssignment] = Field(min_length=1)

  mainPlotLevels: dict[str, str] | None = Field(
    default=None, description="Split plot: each treatment's main-plot level.",
  )
  incompleteBlocks: int | None = Field(default=None, description="Alpha-lattice: the incomplete blocks of each replication.")
  rowsInReplicate: int | None = Field(default=None, description="Row-column: the rows each replication is laid out in.")
  checkCodes: list[str] | None = Field(default=None, description="Augmented design: the treatments in every block.")
  checkArrangement: CheckArrangement
  checkPlots: list[CheckPlot]

  @model_validator(mode="after")
  def plotsFormCompleteBlocks(self) -> TrialLayout:
    if self.designType is DesignType.crd:
      checkCompletelyRandomized(self.treatmentCodes, self.replications, self.plots)
    elif self.designType is DesignType.partiallyReplicated:
      checkPartialReplication(self.treatmentCodes, self.replications, self.plots)
    elif self.designType is DesignType.augmentedBlocks:
      if self.checkCodes is None:
        raise ValueError("an augmented layout says which treatments are its checks")
      checkAugmentedBlocks(self.checkCodes, self.treatmentCodes, self.replications, self.plots)
    else:
      checkCompleteBlocks(self.treatmentCodes, self.replications, self.plots)
    if self.designType.hasStrata:
      if self.mainPlotLevels is None:
        raise ValueError(f"a {self.designType.value} layout needs each treatment's main-plot level")
      (checkStrips if self.designType is DesignType.stripPlot else checkMainPlots)(self.mainPlotLevels, self.plots)
    elif any(plot.mainPlot is not None for plot in self.plots) or self.mainPlotLevels is not None:
      raise ValueError(f"a {self.designType.value} layout has no main plots")
    if self.designType is DesignType.latinSquare:
      checkLatinSquare(self.treatmentCodes, self.plots)
    if (self.designType is DesignType.rowColumn) != (self.rowsInReplicate is not None):
      raise ValueError(f"a row-column layout says how many rows a replication is laid out in, and a {self.designType.value} layout has none")
    if self.designType is DesignType.rowColumn:
      checkRowColumnGrid(self.rowsInReplicate, len(self.treatmentCodes), self.plots)
    if self.designType is DesignType.alphaLattice:
      if self.incompleteBlocks is None:
        raise ValueError("an alpha-lattice layout says how many incomplete blocks a replication has")
      checkIncompleteBlocks(self.incompleteBlocks, self.plots)
    elif any(plot.incompleteBlock is not None for plot in self.plots) or self.incompleteBlocks is not None:
      raise ValueError(f"a {self.designType.value} layout has no incomplete blocks")
    checkCheckPlots(self.checkArrangement, self.plots, self.checkPlots)
    checkFieldPlaces(self.plots, self.checkPlots)
    return self

  def checkFor(self, plotNumber: int) -> CheckPlot:
    """The check a treated plot is compared with."""
    return next(check for check in self.checkPlots if plotNumber in check.pairedPlots)

  @classmethod
  def forPackage(
    cls, package: TrialPackage, plots: list[PlotAssignment], checkPlots: list[CheckPlot],
  ) -> TrialLayout:
    """The layout view of `plots` and `checkPlots` for the trial `package` describes."""
    return cls(
      trialCode=package.trial.trialCode,
      designType=package.design.designType,
      replications=package.design.replications,
      treatmentCodes=[treatment.treatmentCode for treatment in package.treatments],
      plots=plots,
      checkArrangement=package.design.checkArrangement,
      checkPlots=checkPlots,
      incompleteBlocks=package.design.incompleteBlocks,
      rowsInReplicate=package.design.rowsInReplicate,
      checkCodes=package.checkCodes if package.design.designType is DesignType.augmentedBlocks else None,
      mainPlotLevels=(
        {treatment.treatmentCode: package.mainPlotLevelOf(treatment.treatmentCode) for treatment in package.treatments}
        if package.design.designType.hasStrata else None
      ),
    )
