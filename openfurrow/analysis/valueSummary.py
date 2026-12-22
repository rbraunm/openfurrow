# SPDX-License-Identifier: Apache-2.0
"""An assessment's values as they are: each plot's with its distance from its treatment's mean, and each treatment's spread."""

from __future__ import annotations

from collections.abc import Sequence

import numpy
from pydantic import BaseModel, ConfigDict

from openfurrow.analysis.anova import AnalysisError, exclusionsFor
from openfurrow.analysis.plotValues import plotValues
from openfurrow.schema.assessment import AssessmentDataType
from openfurrow.schema.deviation import Deviation
from openfurrow.schema.layout import TrialLayout
from openfurrow.schema.observation import Observation
from openfurrow.schema.trialPackage import TrialPackage

whiskerReach = 1.5


class PlotValue(BaseModel):
  """A plot's value, the mean of its subsamples where it has some; `difference` is from the mean of the treatment's plots that count."""

  model_config = ConfigDict(extra="forbid")

  plotNumber: int
  treatmentCode: str | None
  value: float | str | None
  excluded: bool
  difference: float | None = None


class TreatmentSpread(BaseModel):
  """The quartiles of a treatment's plots, interpolated between the values (type 7 of Hyndman and Fan); the whiskers end at the furthest values within
  1.5 times the quartiles' distance, and the plots beyond are `outside`."""

  model_config = ConfigDict(extra="forbid")

  treatmentCode: str
  plotCount: int
  lowest: float
  lowerWhisker: float
  lowerQuartile: float
  median: float
  upperQuartile: float
  upperWhisker: float
  highest: float
  outside: list[int]


class ValueSummary(BaseModel):
  """The plots in the order of their numbers, checks with them, and the treatments in the trial's order; words have no spread."""

  model_config = ConfigDict(extra="forbid")

  assessmentCode: str
  plots: list[PlotValue]
  treatments: list[TreatmentSpread]


def _spread(treatmentCode: str, held: dict[int, float]) -> TreatmentSpread:
  values = numpy.array(sorted(held.values()))
  lower, median, upper = (float(one) for one in numpy.quantile(values, (0.25, 0.5, 0.75), method="linear"))
  reach = whiskerReach * (upper - lower)
  within = values[(values >= lower - reach) & (values <= upper + reach)]
  return TreatmentSpread(
    treatmentCode=treatmentCode, plotCount=values.size, lowest=float(values[0]), lowerWhisker=float(within[0]), lowerQuartile=lower, median=median, upperQuartile=upper,
    upperWhisker=float(within[-1]), highest=float(values[-1]), outside=[number for number, value in held.items() if not lower - reach <= value <= upper + reach])


def summarizeValues(assessmentCode: str, package: TrialPackage, layout: TrialLayout, observations: list[Observation], deviations: Sequence[Deviation] = ()) -> ValueSummary:
  """The values of one assessment by plot and by treatment. What deviations exclude is shown and counts for no treatment."""
  try:
    numeric = package.ratingFor(assessmentCode).dataType is AssessmentDataType.numeric
  except KeyError as error:
    raise AnalysisError(error.args[0]) from error
  excluded = exclusionsFor(assessmentCode, package, layout, deviations)
  recorded = plotValues(assessmentCode, package, observations)
  treatmentOf = {plot.plotNumber: plot.treatmentCode for plot in layout.plots} | {check.plotNumber: None for check in layout.checkPlots}
  counted: dict[str, dict[int, float]] = {treatment.treatmentCode: {} for treatment in package.treatments}
  for number, code in sorted(treatmentOf.items()):
    if numeric and code is not None and recorded.get(number) is not None and number not in excluded:
      counted[code][number] = float(recorded[number])
  means = {code: sum(held.values()) / len(held) for code, held in counted.items() if held}

  def shown(number: int, code: str | None) -> PlotValue:
    value = recorded.get(number)
    return PlotValue(plotNumber=number, treatmentCode=code, value=float(value) if numeric and value is not None else value, excluded=number in excluded,
                     difference=float(value) - means[code] if numeric and value is not None and code in means else None)

  return ValueSummary(assessmentCode=assessmentCode, plots=[shown(number, code) for number, code in sorted(treatmentOf.items())],
                      treatments=[_spread(code, held) for code, held in counted.items() if held])
