# SPDX-License-Identifier: Apache-2.0
"""Counts by generalized linear models: Poisson's with its dispersion estimated, the negative binomial, and the binomial for a count out of a known whole. Blocks and treatments
are fixed; tests are of the change in deviance."""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import Enum

import numpy
from pydantic import BaseModel, ConfigDict

from openfurrow.analysis.anova import plotsWithoutValues, AnalysisError, AnovaResult, AnovaSource, TreatmentMean, deviationsExplained, exclusionsFor, numericRating
from openfurrow.analysis.distributions import fDistributionSurvival
from openfurrow.analysis.linearModel import codedColumns
from openfurrow.analysis.missingPlots import MissingCell, MissingHandling, MissingPlotPolicy, SumsOfSquares
from openfurrow.analysis.plotValues import plotValues
from openfurrow.schema.assessment import Assessment, AssessmentDataType, MeasurementKind, Rating, Transform
from openfurrow.schema.deviation import Deviation
from openfurrow.schema.layout import PlotAssignment, TrialLayout
from openfurrow.schema.observation import Observation
from openfurrow.schema.trialPackage import DesignType, TrialPackage


class CountModel(str, Enum):
  """Whether counts are analysed by generalized linear models too, and what lets them vary more than chance alone: a dispersion or the negative binomial."""

  none = "none"
  quasiLikelihood = "quasiLikelihood"
  negativeBinomial = "negativeBinomial"

  def analysed(self, assessment: Assessment, rating: Rating) -> bool:
    return self is not CountModel.none and rating.dataType is AssessmentDataType.numeric and (assessment.outOf is not None or rating.measurementKind is MeasurementKind.count)


class CountFamily(str, Enum):
  poisson = "poisson"
  negativeBinomial = "negativeBinomial"
  binomial = "binomial"


class GeneralizedResult(BaseModel):
  """A generalized linear model of one assessment. `onLink` holds its tests, deviances in place of sums of squares, and the treatments' means on the logarithmic or logit scale,
  over the blocks alike, as an analysis whose means can be compared like any other's. `dispersion` is Pearson's chi-square over its degrees of freedom, `shape` the negative
  binomial's theta: the variance is mean + mean²/theta."""

  model_config = ConfigDict(extra="forbid")

  assessmentCode: str
  family: CountFamily
  dispersion: float
  shape: float | None
  leftOutPlots: list[int]
  onLink: AnovaResult


@dataclass(frozen=True)
class _Fit:
  coefficients: numpy.ndarray
  fitted: numpy.ndarray
  covariance: numpy.ndarray
  deviance: float
  pearson: float


@dataclass(frozen=True)
class CountedValues:
  """The counts and, for a binomial, the whole each is a part of."""

  counts: numpy.ndarray
  wholes: numpy.ndarray | None
  shape: float | None = None

  def start(self) -> numpy.ndarray:
    if self.wholes is not None:
      share = (self.counts + 0.5) / (self.wholes + 1.0)
      return numpy.log(share / (1.0 - share))
    return numpy.log(self.counts + 0.1)

  def mean(self, link: numpy.ndarray) -> numpy.ndarray:
    return numpy.exp(link) if self.wholes is None else self.wholes / (1.0 + numpy.exp(-link))

  def variance(self, mean: numpy.ndarray) -> numpy.ndarray:
    if self.wholes is not None:
      return mean * (1.0 - mean / self.wholes)
    return mean if self.shape is None else mean + mean ** 2 / self.shape

  def slope(self, mean: numpy.ndarray) -> numpy.ndarray:
    """How fast the mean changes with the link."""
    return mean if self.wholes is None else mean * (1.0 - mean / self.wholes)

  def deviance(self, mean: numpy.ndarray) -> float:
    part = lambda seen, expected: numpy.where(seen > 0.0, seen * numpy.log(numpy.where(seen > 0.0, seen, 1.0) / expected), 0.0)
    if self.wholes is not None:
      return 2.0 * float((part(self.counts, mean) + part(self.wholes - self.counts, self.wholes - mean)).sum())
    if self.shape is not None:
      return 2.0 * float((part(self.counts, mean) - (self.counts + self.shape) * numpy.log((self.counts + self.shape) / (mean + self.shape))).sum())
    return 2.0 * float((part(self.counts, mean) - (self.counts - mean)).sum())


def fitGeneralized(design: numpy.ndarray, values: CountedValues) -> _Fit:
  """The maximum likelihood by iterated weighted least squares."""
  link, before = values.start(), math.inf
  for _ in range(100):
    mean = values.mean(link)
    slope = values.slope(mean)
    weight = slope ** 2 / values.variance(mean)
    working, root = link + (values.counts - mean) / slope, numpy.sqrt(weight)
    coefficients, *_ = numpy.linalg.lstsq(design * root[:, None], working * root, rcond=None)
    link = design @ coefficients
    if abs(link).max() > 30.0:
      raise AnalysisError("the counts leave a treatment or a block without a finite mean on the model's scale")
    mean = values.mean(link)
    deviance = values.deviance(mean)
    if abs(deviance - before) <= 1.0e-12 * (abs(deviance) + 0.1):
      slope = values.slope(mean)
      information = design.T @ (design * (slope ** 2 / values.variance(mean))[:, None])
      return _Fit(coefficients, mean, numpy.linalg.inv(information), deviance, float(((values.counts - mean) ** 2 / values.variance(mean)).sum()))
    before = deviance
  raise AnalysisError("the generalized linear model did not settle on an estimate")


def _shapeOf(counts: numpy.ndarray, mean: numpy.ndarray, shape: float) -> float:
  """The negative binomial's theta that makes the counts likeliest for these means, by Newton's steps."""
  steps = [numpy.arange(int(count)) for count in counts]
  for _ in range(200):
    score = sum(float((1.0 / (shape + step)).sum()) for step in steps) + float((math.log(shape) + 1.0 - numpy.log(shape + mean) - (counts + shape) / (mean + shape)).sum())
    information = sum(float((1.0 / (shape + step) ** 2).sum()) for step in steps) - float((1.0 / shape - 2.0 / (mean + shape) + (counts + shape) / (mean + shape) ** 2).sum())
    moved = shape + score / information if information > 0.0 else shape * 2.0
    moved = min(max(moved, shape / 4.0), shape * 4.0)
    if moved > 1.0e6:
      raise AnalysisError("the counts vary no more than Poisson's, so there is no negative binomial to fit; quasiLikelihood suits them")
    if abs(moved - shape) <= 1.0e-9 * shape:
      return moved
    shape = moved
  raise AnalysisError("the negative binomial's theta did not settle on an estimate")


def _negativeBinomial(design: numpy.ndarray, counts: numpy.ndarray) -> tuple[_Fit, float]:
  fit = fitGeneralized(design, CountedValues(counts, None))
  excess = float((((counts - fit.fitted) ** 2 - fit.fitted) / fit.fitted ** 2).mean())
  shape = _shapeOf(counts, fit.fitted, 1.0 / excess if excess > 1.0e-3 else 100.0)
  for _ in range(200):
    fit = fitGeneralized(design, CountedValues(counts, None, shape))
    moved = _shapeOf(counts, fit.fitted, shape)
    if abs(moved - shape) <= 1.0e-8 * shape:
      return fitGeneralized(design, CountedValues(counts, None, moved)), moved
    shape = moved
  raise AnalysisError("the negative binomial's theta did not settle on an estimate")


def countsOf(
  assessmentCode: str, package: TrialPackage, layout: TrialLayout, observations: list[Observation], excluded: dict[int, list],
) -> dict[int, tuple[float, float | None]]:
  """Each plot's count with the whole it is a part of, where the assessment has one; what is no count is refused."""
  assessment = package.assessmentFor(assessmentCode)
  counts = plotValues(assessmentCode, package, observations, excluded)
  whole = assessment.outOf
  wholes = plotValues(whole.assessmentCode, package, observations, excluded) if whole is not None and whole.assessmentCode is not None else None
  found = {}
  for number, count in counts.items():
    of = None if whole is None else whole.number if wholes is None else wholes.get(number)
    if count is None or (whole is not None and of is None):
      continue
    if count < 0 or not float(count).is_integer():
      raise AnalysisError(f"assessment '{assessmentCode}' has {count:g} on plot {number}, which is no count")
    if of is not None and (not float(of).is_integer() or of < 1 or count > of):
      raise AnalysisError(f"assessment '{assessmentCode}' has {count:g} out of {of:g} on plot {number}")
    found[number] = float(count), None if of is None else float(of)
  return found


def placeColumns(plots: Sequence[PlotAssignment], designType: DesignType) -> dict[str, numpy.ndarray]:
  """The blocks of the design, or the rows and columns of a square, as effects that add up to nothing."""
  keys: dict[str, Callable[[PlotAssignment], object]] = {
    DesignType.crd: {}, DesignType.latinSquare: {"block": lambda plot: plot.block, "column": lambda plot: plot.positionInBlock},
    DesignType.alphaLattice: {"incompleteBlock": lambda plot: (plot.block, plot.incompleteBlock)}}.get(designType, {"block": lambda plot: plot.block})
  columns = {}
  for name, key in keys.items():
    levels = {level: index for index, level in enumerate(sorted({key(plot) for plot in plots}))}
    if len(levels) > 1:
      columns[name] = codedColumns([(len(levels), numpy.array([levels[key(plot)] for plot in plots]))])
  return columns


def analyzeGeneralized(
  assessmentCode: str, package: TrialPackage, layout: TrialLayout, observations: list[Observation], model: CountModel, missingPlots: MissingPlotPolicy = MissingPlotPolicy.refuse,
  deviations: Sequence[Deviation] = (),
) -> GeneralizedResult:
  """The generalized linear model of a count: binomial where the assessment is out of a whole, else Poisson with a dispersion or negative binomial, as `model` says."""
  rating, assessment = numericRating(assessmentCode, package, "a generalized linear model"), package.assessmentFor(assessmentCode)
  if assessment.outOf is None and rating.measurementKind is not MeasurementKind.count:
    raise AnalysisError(f"assessment '{assessmentCode}' is not declared a count: its rating's measurementKind is {rating.measurementKind.value}, and it is out of no whole")
  if layout.designType.hasStrata:
    raise AnalysisError(f"a {layout.designType.value} design has plots of two sizes, each with an error of its own, and this model has one")
  excludedBy = exclusionsFor(assessmentCode, package, layout, deviations)
  held = countsOf(assessmentCode, package, layout, observations, excludedBy)
  codes = package.analysedTreatmentCodes(assessmentCode)
  plots = [plot for plot in sorted(layout.plots, key=lambda plot: plot.plotNumber) if plot.treatmentCode in codes]
  absent, present = [plot for plot in plots if plot.plotNumber not in held], [plot for plot in plots if plot.plotNumber in held]
  if absent and missingPlots is MissingPlotPolicy.refuse:
    raise plotsWithoutValues(
      f"assessment '{assessmentCode}' has missing values, on plots {[plot.plotNumber for plot in absent]}, and the setting analysis.missingPlots is 'refuse'"
      + deviationsExplained([plot.plotNumber for plot in absent], excludedBy),
      "analysis.missingOnPlots", {"assessment": assessmentCode, "plots": [plot.plotNumber for plot in absent]},
      [plot.plotNumber for plot in absent], excludedBy)
  counts = numpy.array([held[plot.plotNumber][0] for plot in present])
  wholes = None if assessment.outOf is None else numpy.array([held[plot.plotNumber][1] for plot in present])
  of = numpy.array([codes.index(plot.treatmentCode) for plot in present], dtype=int)
  for index, code in enumerate(codes):
    own = of == index
    if not own.any():
      raise AnalysisError(f"treatment '{code}' has no plot with a value")
    if not counts[own].any() or (wholes is not None and (counts[own] == wholes[own]).all()):
      what = "nothing on any plot" if not counts[own].any() else "the whole on every plot"
      raise AnalysisError(f"treatment '{code}' counts {what}, which gives it no finite mean on the model's scale; the analysis of transformed values or of ranks takes such a trial")
  terms = placeColumns(present, layout.designType) | {"treatment": codedColumns([(len(codes), of)])}
  design = numpy.hstack([numpy.ones((len(present), 1)), *terms.values()])
  freedom = len(present) - design.shape[1]
  if freedom < 1 or numpy.linalg.matrix_rank(design) != design.shape[1]:
    raise AnalysisError(f"the model is not estimable: {len(present)} plots have values, and it takes {design.shape[1]} of them")
  shape = None
  try:
    if wholes is None and model is CountModel.negativeBinomial:
      fit, shape = _negativeBinomial(design, counts)
    else:
      fit = fitGeneralized(design, CountedValues(counts, wholes))
    values = CountedValues(counts, wholes, shape)
    without = {name: fitGeneralized(numpy.hstack([numpy.ones((len(present), 1)), *(columns for other, columns in terms.items() if other != name)]), values).deviance for name in terms}
  except AnalysisError as error:
    raise AnalysisError(f"assessment '{assessmentCode}': {error}") from error
  dispersion = fit.pearson / freedom
  if dispersion <= 1.0e-12:
    raise AnalysisError(f"assessment '{assessmentCode}': the model leaves no variation to test on")
  # The negative binomial has its excess variation in theta already.
  scale = 1.0 if shape is not None else dispersion

  def tested(name: str) -> AnovaSource:
    count = terms[name].shape[1]
    change = max(without[name] - fit.deviance, 0.0)
    if name != "treatment":
      return AnovaSource(source=name, degreesOfFreedom=count, sumOfSquares=change, meanSquare=change / count)
    statistic = change / count / scale
    return AnovaSource(source=name, degreesOfFreedom=count, sumOfSquares=change, meanSquare=change / count, fStatistic=statistic, pValue=fDistributionSurvival(statistic, count, freedom))

  rows = numpy.zeros((len(codes), design.shape[1]))
  rows[:, 0] = 1.0
  rows[:, design.shape[1] - (len(codes) - 1):] = codedColumns([(len(codes), numpy.arange(len(codes)))])
  means, covariance = rows @ fit.coefficients, rows @ fit.covariance @ rows.T
  onLink = AnovaResult(
    assessmentCode=assessmentCode, designType=layout.designType, transform=Transform.log if wholes is None else Transform.logit, transformOffset=0.0, treatmentCount=len(codes),
    blockCount=layout.replications, grandMean=float(fit.coefficients[0]), coefficientOfVariation=None, errorMeanSquare=scale, errorDegreesOfFreedom=freedom, sumsOfSquares=SumsOfSquares.typeIII,
    table=[*(tested(name) for name in terms), AnovaSource(source="error", degreesOfFreedom=freedom, sumOfSquares=fit.deviance, meanSquare=fit.deviance / freedom)],
    treatmentMeans=[TreatmentMean(treatmentCode=code, mean=float(mean), observationCount=int((of == index).sum())) for index, (code, mean) in enumerate(zip(codes, means))],
    meanCovariance=covariance.tolist(), missingPlotPolicy=missingPlots,
    missingCells=[MissingCell(plotNumber=plot.plotNumber, treatmentCode=plot.treatmentCode, block=plot.block, handling=MissingHandling.leftOut, excludedBy=excludedBy.get(plot.plotNumber, []))
                  for plot in absent])
  return GeneralizedResult(
    assessmentCode=assessmentCode, family=CountFamily.binomial if wholes is not None else CountFamily.poisson if shape is None else CountFamily.negativeBinomial, dispersion=dispersion, shape=shape,
    leftOutPlots=[plot.plotNumber for plot in absent], onLink=onLink)
