# SPDX-License-Identifier: Apache-2.0
"""How two assessments go together: over the plots, over the treatments' means, and among plots alike in treatment and place."""

from __future__ import annotations

import math
from collections.abc import Sequence
from enum import Enum
from itertools import combinations

import numpy
from pydantic import BaseModel, ConfigDict

from openfurrow.analysis.anova import AnalysisError, exclusionsFor, numericRating, onAnalysedScale, withoutExcluded
from openfurrow.analysis.designModel import designDirections
from openfurrow.analysis.distributions import tDistributionSurvival
from openfurrow.analysis.subsamples import plotValues
from openfurrow.schema.assessment import AssessmentDataType
from openfurrow.schema.deviation import Deviation
from openfurrow.schema.layout import TrialLayout
from openfurrow.schema.observation import Observation
from openfurrow.schema.trialPackage import TrialPackage


class CorrelationTables(str, Enum):
  """Whether the report has the correlations between the numeric assessments."""

  none = "none"
  numericRatings = "numericRatings"


class Correlation(BaseModel):
  """Pearson's coefficient and its test by Student's t; without a coefficient, one of the two does not vary or too few values are left."""

  model_config = ConfigDict(extra="forbid")

  coefficient: float | None
  degreesOfFreedom: int
  pValue: float | None


class AssessmentPair(BaseModel):
  """Two assessments over the plots that have a value of both, each on the scale it is analysed on.

  `residual` is the correlation of what treatments and blocks leave unexplained: the one that the treatments do not make.
  """

  model_config = ConfigDict(extra="forbid")

  firstCode: str
  secondCode: str
  plotCount: int
  treatmentCount: int
  overPlots: Correlation
  overMeans: Correlation
  residual: Correlation


class CorrelationResult(BaseModel):
  """Every pair of a trial's numeric assessments, and why an assessment is in none."""

  model_config = ConfigDict(extra="forbid")

  pairs: list[AssessmentPair]
  leftOut: dict[str, str]


def _correlation(first: numpy.ndarray, second: numpy.ndarray, degreesOfFreedom: int, scales: tuple[float, float]) -> Correlation:
  """The correlation of two sets of departures from what the model expects; `scales` say what counts as no departure."""
  sizes = [math.sqrt(float(one @ one)) for one in (first, second)]
  if degreesOfFreedom < 1 or any(size <= 1.0e-10 * scale for size, scale in zip(sizes, scales)):
    return Correlation(coefficient=None, degreesOfFreedom=max(degreesOfFreedom, 0), pValue=None)
  coefficient = max(-1.0, min(1.0, float((first / sizes[0]) @ (second / sizes[1]))))
  unexplained = 1.0 - coefficient ** 2
  probability = 0.0 if unexplained <= 1.0e-15 else 2.0 * tDistributionSurvival(abs(coefficient) * math.sqrt(degreesOfFreedom / unexplained), degreesOfFreedom)
  return Correlation(coefficient=coefficient, degreesOfFreedom=degreesOfFreedom, pValue=probability)


def analyzeCorrelations(package: TrialPackage, layout: TrialLayout, observations: list[Observation], deviations: Sequence[Deviation] = ()) -> CorrelationResult:
  """The correlations of every two numeric assessments of the trial."""
  plots = {plot.plotNumber: plot for plot in sorted(layout.plots, key=lambda plot: plot.plotNumber)}
  held: dict[str, dict[int, float]] = {}
  leftOut: dict[str, str] = {}
  for assessment in package.assessments:
    code = assessment.assessmentCode
    if package.ratingFor(code).dataType is not AssessmentDataType.numeric:
      continue
    try:
      rating, treatments = numericRating(code, package, "a correlation"), package.analysedTreatmentCodes(code)
      kept = withoutExcluded(code, observations, exclusionsFor(code, package, layout, deviations))
      recorded = {number: float(value) for number, value in plotValues(code, package, kept).items() if value is not None and plots[number].treatmentCode in treatments}
      held[code] = dict(zip(recorded, onAnalysedScale(code, rating, list(recorded.values()))))
    except AnalysisError as error:
      leftOut[code] = str(error)

  def pair(first: str, second: str) -> AssessmentPair:
    both = [plot for number, plot in plots.items() if number in held[first] and number in held[second]]
    treatments = {code: index for index, code in enumerate(dict.fromkeys(plot.treatmentCode for plot in both))}
    if not both:
      nothing = Correlation(coefficient=None, degreesOfFreedom=0, pValue=None)
      return AssessmentPair(firstCode=first, secondCode=second, plotCount=0, treatmentCount=0, overPlots=nothing, overMeans=nothing, residual=nothing)
    values = numpy.array([[held[code][plot.plotNumber] for plot in both] for code in (first, second)])
    of = numpy.array([treatments[plot.treatmentCode] for plot in both])
    means = numpy.array([numpy.bincount(of, weights=row) for row in values]) / numpy.bincount(of)
    directions = designDirections(both, layout.designType)
    residuals = values - (values @ directions) @ directions.T
    scales = tuple(math.sqrt(float(row @ row)) for row in values)
    return AssessmentPair(
      firstCode=first, secondCode=second, plotCount=len(both), treatmentCount=len(treatments),
      overPlots=_correlation(*(values - values.mean(axis=1, keepdims=True)), len(both) - 2, scales),
      overMeans=_correlation(*(means - means.mean(axis=1, keepdims=True)), len(treatments) - 2, scales),
      residual=_correlation(*residuals, len(both) - directions.shape[1] - 1, scales))

  return CorrelationResult(pairs=[pair(*codes) for codes in combinations(held, 2)], leftOut=leftOut)
