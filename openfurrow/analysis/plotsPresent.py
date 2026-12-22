# SPDX-License-Identifier: Apache-2.0
"""The plots an assessment is analysed on, for designs that are no table of blocks and treatments."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy

from openfurrow.analysis.anova import exclusionsFor, missingValuesError, numericRating, onAnalysedScale, withoutExcluded
from openfurrow.analysis.missingPlots import MissingCell, MissingHandling, MissingPlotPolicy
from openfurrow.analysis.subsamples import plotValues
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
  assessmentCode: str, package: TrialPackage, layout: TrialLayout, observations: list[Observation], missingPlots: MissingPlotPolicy, deviations: Sequence[Deviation], designName: str,
) -> PlotsPresent:
  """The plots with a value; one without is refused unless the policy leaves it out."""
  rating = numericRating(assessmentCode, package, "the ANOVA")
  codes = package.analysedTreatmentCodes(assessmentCode)
  excludedBy = exclusionsFor(assessmentCode, package, layout, deviations)
  recorded = {plotNumber: float(value) for plotNumber, value in plotValues(
    assessmentCode, package, withoutExcluded(assessmentCode, observations, excludedBy)).items() if value is not None}
  plots = [plot for plot in sorted(layout.plots, key=lambda plot: plot.plotNumber) if plot.treatmentCode in codes]
  absent = [plot for plot in plots if plot.plotNumber not in recorded]
  if absent and missingPlots is not MissingPlotPolicy.leastSquares:
    why = ("the ANOVA requires every plot while the setting analysis.missingPlots is 'refuse'" if missingPlots is MissingPlotPolicy.refuse
           else "the setting analysis.missingPlots is 'estimate', and Yates' estimates are used for tables of blocks and treatments; "
                f"'leastSquares' analyses {designName} without them")
    raise missingValuesError(assessmentCode, [(plot.plotNumber, plot.treatmentCode, plot.block) for plot in absent], why, excludedBy)
  present = [plot for plot in plots if plot.plotNumber in recorded]
  return PlotsPresent(
    codes, present, numpy.array(onAnalysedScale(assessmentCode, rating, [recorded[plot.plotNumber] for plot in present]), dtype=float),
    numpy.array([codes.index(plot.treatmentCode) for plot in present], dtype=int),
    [MissingCell(plotNumber=plot.plotNumber, treatmentCode=plot.treatmentCode, block=plot.block, handling=MissingHandling.leftOut,
                 excludedBy=excludedBy.get(plot.plotNumber, [])) for plot in absent])
