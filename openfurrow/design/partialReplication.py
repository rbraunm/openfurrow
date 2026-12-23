# SPDX-License-Identifier: Apache-2.0
"""Partially replicated designs: some entries on two plots, the rest on one, so that an early-generation trial of many lines still measures its own error
(Cullis, Smith and Coombes, 2006).

Method sha256PartialReplication1. The trial has b blocks of one size; r of the n treatments stand on two plots and n - r on one, which makes n + r plots. The two
plots of a replicated treatment stand in two different blocks, so that the blocks are compared through them. The pairs of blocks are walked as a cycle: the first
b pairs are (1,2), (2,3) ... (b,1), the next b are two blocks apart, and so on, which gives every block the same number of plots of replicated treatments and
leaves no block out of the chain. The treatments to replicate, which pair of blocks each of them takes, the blocks the single treatments go to, and the order
within every block are each taken from the trial's seed.
"""

from __future__ import annotations

from openfurrow.design.plotNumbers import blockStep
from openfurrow.design.stream import Sha256Stream, shuffled
from openfurrow.schema.layout import PlotAssignment, TrialLayout
from openfurrow.schema.trialPackage import DesignType, RandomizationMethod, TrialPackage


def generatePartiallyReplicatedLayout(package: TrialPackage) -> TrialLayout:
  """The plot map of a partially replicated design from its seed."""
  design = package.design
  if design.designType is not DesignType.partiallyReplicated or design.randomizationMethod is not RandomizationMethod.sha256PartialReplication1:
    raise ValueError(f"a partially replicated design is made by the method sha256PartialReplication1, not '{design.randomizationMethod.value}'")
  codes = [treatment.treatmentCode for treatment in package.treatments]
  blocks, replicated = design.replications, design.replicatedEntries
  stream = Sha256Stream(design.randomizationSeed, RandomizationMethod.sha256PartialReplication1.value)
  chosen = shuffled(len(codes), stream)
  twice, once = chosen[:replicated], chosen[replicated:]
  paired = _pairedBlocks(blocks, replicated)
  pairs = [paired[index] for index in shuffled(replicated, stream)]
  members: list[list[int]] = [[] for _ in range(blocks)]
  for treatment, (first, second) in zip(twice, pairs):
    members[first].append(treatment)
    members[second].append(treatment)
  room = (len(codes) + replicated) // blocks
  waiting = iter([once[index] for index in shuffled(len(once), stream)])
  for own in members:
    own += [next(waiting) for _ in range(room - len(own))]
  return TrialLayout.forPackage(package, _plots(members, codes, stream), [])


def _pairedBlocks(blocks: int, replicated: int) -> list[tuple[int, int]]:
  """The two blocks each replicated treatment stands in, as the cycle of blocks walked at one step and then at wider ones."""
  whole = replicated - replicated % blocks
  pairs = [(first, (first + (1 + group % (blocks - 1) if index < whole else blocks // 2)) % blocks)
           for index, (group, first) in ((index, divmod(index, blocks)) for index in range(replicated))]
  counted = [sum(block in pair for pair in pairs) for block in range(blocks)]
  if len(set(counted)) != 1:
    raise ValueError(f"{replicated} replicated treatments do not give every one of {blocks} blocks the same number of their plots, but {counted}")
  joined = {pairs[0][0]}
  while True:
    grown = {block for pair in pairs if joined & set(pair) for block in pair} | joined
    if grown == joined:
      break
    joined = grown
  if len(joined) != blocks:
    raise ValueError(f"the replicated treatments of {replicated} do not connect all {blocks} blocks, only {sorted(one + 1 for one in joined)}")
  return pairs


def _plots(members: list[list[int]], codes: list[str], stream: Sha256Stream) -> list[PlotAssignment]:
  """Every block's treatments shuffled over its plots."""
  step = blockStep(max(map(len, members)))
  return [PlotAssignment(plotNumber=block * step + position, block=block, positionInBlock=position, treatmentCode=codes[own[index]])
          for block, own in enumerate(members, start=1) for position, index in enumerate(shuffled(len(own), stream), start=1)]
