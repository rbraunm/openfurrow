# SPDX-License-Identifier: Apache-2.0
"""The analysis of variance of treatments on one error, by the trial's design."""

from __future__ import annotations

from collections.abc import Sequence

from openfurrow.analysis.alphaLattice import analyzeAlphaLattice
from openfurrow.analysis.rowColumn import analyzeRowColumn
from openfurrow.analysis.anova import AnalysisError, AnovaResult
from openfurrow.analysis.augmentedBlocks import analyzeAugmentedBlocks
from openfurrow.analysis.crd import analyzeCrd
from openfurrow.analysis.latinSquare import analyzeLatinSquare
from openfurrow.analysis.missingPlots import MissingPlotPolicy
from openfurrow.analysis.partialReplication import analyzePartiallyReplicated
from openfurrow.analysis.rcbd import analyzeRcbd
from openfurrow.schema.deviation import Deviation
from openfurrow.schema.layout import TrialLayout
from openfurrow.schema.observation import Observation
from openfurrow.schema.trialPackage import DesignType, TrialPackage

_byDesign = {DesignType.rcbd: analyzeRcbd, DesignType.crd: analyzeCrd, DesignType.latinSquare: analyzeLatinSquare, DesignType.alphaLattice: analyzeAlphaLattice,
             DesignType.rowColumn: analyzeRowColumn, DesignType.partiallyReplicated: analyzePartiallyReplicated,
             DesignType.augmentedBlocks: analyzeAugmentedBlocks}


def analyzeTreatments(
  assessmentCode: str, package: TrialPackage, layout: TrialLayout, observations: list[Observation],
  missingPlots: MissingPlotPolicy = MissingPlotPolicy.refuse, deviations: Sequence[Deviation] = (),
) -> AnovaResult:
  """The ANOVA of the trial's treatments; a split plot or strip plot has two or three errors and is not analysed so."""
  if layout.designType not in _byDesign:
    raise AnalysisError(f"a {layout.designType.value} design is analysed by its factors, not by treatments on one error")
  return _byDesign[layout.designType](assessmentCode, package, layout, observations, missingPlots, deviations)
