# SPDX-License-Identifier: Apache-2.0
"""The plots an assessment is analysed on, for designs that are no table of blocks and treatments."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy

from openfurrow.analysis.anova import exclusionsFor, measuredRating, missingValuesError, onAnalysedScale
from openfurrow.analysis.missingPlots import MissingCell, MissingHandling, MissingPlotPolicy
from openfurrow.analysis.plotValues import analysedValues
from openfurrow.schema.deviation import Deviation
from openfurrow.schema.layout import PlotAssignment, TrialLayout
from openfurrow.schema.observation import Observation
from openfurrow.schema.trialPackage import TrialPackage


@dataclass(frozen=True)
class PlotsPresent:
  """The analysed treatments, the plots with a value and their values on the analysed scale, and the plots without one."""

  treatmentCodes: list[str]
  plots: list[PlotAssignment]
  values: numpy.ndarray
  treatmentIndex: numpy.ndarray
  missing: list[MissingCell]

  def countOf(self, treatment: int) -> int:
    return int((self.treatmentIndex == treatment).sum())


def plotsPresent(
  assessmentCode: str, package: TrialPackage, layout: TrialLayout, observations: list[Observation], missingPlots: MissingPlotPolicy, deviations: Sequence[Deviation],
) -> PlotsPresent:
  """The plots with a value; one without is refused unless the policy leaves it out."""
  rating = measuredRating(assessmentCode, package, "the ANOVA")
  codes = package.analysedTreatmentCodes(assessmentCode)
  excludedBy = exclusionsFor(assessmentCode, package, layout, deviations)
  recorded = {plotNumber: float(value) for plotNumber, value in analysedValues(assessmentCode, package, observations, excludedBy).items() if value is not None}
  plots = [plot for plot in sorted(layout.plots, key=lambda plot: plot.plotNumber) if plot.treatmentCode in codes]
  absent = [plot for plot in plots if plot.plotNumber not in recorded]
  if absent and missingPlots is not MissingPlotPolicy.leastSquares:
    refuses = missingPlots is MissingPlotPolicy.refuse
    why = ("the ANOVA requires every plot while the setting analysis.missingPlots is 'refuse'" if refuses
           else "the setting analysis.missingPlots is 'estimate', and Yates' estimates are used for tables of blocks and "
                "treatments; 'leastSquares' analyses a design of this kind without them")
    raise missingValuesError(assessmentCode, [(plot.plotNumber, plot.treatmentCode, plot.block) for plot in absent], why,
                             excludedBy, "analysis.why.everyPlot" if refuses else "analysis.why.yatesNeedsATable")
  present = [plot for plot in plots if plot.plotNumber in recorded]
  return PlotsPresent(
    codes, present, numpy.array(onAnalysedScale(assessmentCode, rating, [recorded[plot.plotNumber] for plot in present]), dtype=float),
    numpy.array([codes.index(plot.treatmentCode) for plot in present], dtype=int),
    [MissingCell(plotNumber=plot.plotNumber, treatmentCode=plot.treatmentCode, block=plot.block, handling=MissingHandling.leftOut,
                 excludedBy=excludedBy.get(plot.plotNumber, [])) for plot in absent])
