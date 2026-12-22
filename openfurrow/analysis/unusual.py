# SPDX-License-Identifier: Apache-2.0
"""Values to look at again: those far from what the rest of the trial leads one to expect at their plot."""

from __future__ import annotations

from collections.abc import Sequence

import numpy
from pydantic import BaseModel, ConfigDict

from openfurrow.analysis.anova import exclusionsFor, numericRating, onAnalysedScale, withoutExcluded
from openfurrow.analysis.designModel import designDirections
from openfurrow.analysis.distributions import tDistributionSurvival
from openfurrow.analysis.subsamples import plotValues
from openfurrow.analysis.transforms import backTransformMean
from openfurrow.schema.deviation import Deviation
from openfurrow.schema.layout import TrialLayout
from openfurrow.schema.observation import Observation
from openfurrow.schema.trialPackage import TrialPackage


class UnusualValue(BaseModel):
  """A plot's value, what the model of the other plots expects there, and how rarely a sound trial has one so far off."""

  model_config = ConfigDict(extra="forbid")

  plotNumber: int
  treatmentCode: str
  value: float
  expected: float
  studentizedResidual: float
  probability: float


def unusualValues(
  assessmentCode: str, package: TrialPackage, layout: TrialLayout, observations: list[Observation], deviations: Sequence[Deviation] = (),
  probability: float = 0.05,
) -> list[UnusualValue]:
  """The values whose externally studentized residual is improbable even as the largest of the trial's (Bonferroni), the furthest first.

  The model has the treatments and the design's blocks, on the scale the assessment is analysed on. Too few values for an error give none.
  """
  rating = numericRating(assessmentCode, package, "looking for unusual values")
  kept = withoutExcluded(assessmentCode, observations, exclusionsFor(assessmentCode, package, layout, deviations))
  recorded = plotValues(assessmentCode, package, kept)
  plots = [plot for plot in layout.plots if recorded.get(plot.plotNumber) is not None]
  if not plots:
    return []
  raw = [float(recorded[plot.plotNumber]) for plot in plots]
  values = numpy.array(onAnalysedScale(assessmentCode, rating, raw))
  directions = designDirections(plots, package.design.designType)
  freedom = len(plots) - directions.shape[1] - 1
  if freedom < 1:
    return []
  fitted = directions @ (directions.T @ values)
  residuals, room = values - fitted, 1.0 - (directions ** 2).sum(axis=1)
  error = float(residuals @ residuals)
  found = []
  for index, plot in enumerate(plots):
    # A plot that is the only one of its treatment or block left has nothing to be compared with.
    if room[index] < 1e-9:
      continue
    others = (error - residuals[index] ** 2 / room[index]) / freedom
    if others <= 1e-12 * max(error, 1e-300):
      others = 0.0
    if others == 0.0 and abs(residuals[index]) < 1e-9 * (abs(values).max() or 1.0):
      continue
    studentized = float("inf") if others == 0.0 else float(residuals[index] / (others * room[index]) ** 0.5)
    chance = 0.0 if others == 0.0 else min(1.0, 2.0 * tDistributionSurvival(abs(studentized), freedom) * len(plots))
    if chance < probability:
      without = values[index] - residuals[index] / room[index]
      found.append(UnusualValue(
        plotNumber=plot.plotNumber, treatmentCode=plot.treatmentCode, value=raw[index],
        expected=backTransformMean(rating.transform, float(without), rating.transformOffset), studentizedResidual=studentized, probability=chance))
  return sorted(found, key=lambda one: one.probability)
