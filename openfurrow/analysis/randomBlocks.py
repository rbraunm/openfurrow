# SPDX-License-Identifier: Apache-2.0
"""A trial's analysis with blocks and whole plots as random effects, which says the same as the analysis of variance where no plot is missing."""

from __future__ import annotations

import functools
import math
from collections.abc import Sequence
from enum import Enum
from itertools import combinations, product

import numpy
from pydantic import BaseModel, ConfigDict, Field

from openfurrow.analysis.anova import AnalysisError, exclusionsFor, measuredRating, missingValuesError, onAnalysedScale
from openfurrow.analysis.contrasts import ContrastEstimate, contrastWeights
from openfurrow.analysis.distributions import fDistributionSurvival, tCriticalValue
from openfurrow.analysis.leastSquares import fitTreatments
from openfurrow.analysis.linearModel import codedColumns
from openfurrow.analysis.meanSeparation import MeanComparison, criticalValue, lettersFor, ownTreatmentsOnly
from openfurrow.analysis.missingPlots import MissingPlotPolicy
from openfurrow.analysis.mixedModel import MixedFit, fitMixed
from openfurrow.analysis.plotValues import analysedValues
from openfurrow.schema.assessment import Transform
from openfurrow.schema.deviation import Deviation
from openfurrow.schema.layout import TrialLayout
from openfurrow.schema.observation import Observation
from openfurrow.schema.trialPackage import DesignType, TrialPackage


class BlockEffects(str, Enum):
  """Whether the report adds the analysis with random blocks to the analysis of variance."""

  fixed = "fixed"
  random = "random"

  def analysed(self, designType: DesignType) -> bool:
    """Whether the mixed model is computed: where it is asked for, and always for the designs whose incomplete blocks tell of the treatments too."""
    return designType in (DesignType.alphaLattice, DesignType.rowColumn) or (self is BlockEffects.random and designType.isBlocked)


class VarianceComponent(BaseModel):
  """The variance of a random effect: `block`, `incompleteBlock`, `row`, `column`, `rowInReplicate`, `columnInReplicate`, `mainPlot`, `subPlot` (the strips
  across) or `error`.
  """

  model_config = ConfigDict(extra="forbid")

  source: str
  variance: float


class FixedEffectTest(BaseModel):
  """The test of the treatments, or of a factor or an interaction, which `factors` names."""

  model_config = ConfigDict(extra="forbid")

  factors: list[str]
  numeratorDegreesOfFreedom: int
  denominatorDegreesOfFreedom: float
  fStatistic: float
  pValue: float


class MixedMean(BaseModel):
  """An adjusted mean of a treatment, or of levels of factors, with the letters that compare it; none where the comparison takes none."""

  model_config = ConfigDict(extra="forbid")

  codes: list[str]
  mean: float
  standardError: float
  degreesOfFreedom: float
  group: str | None


class MixedMeans(BaseModel):
  """The means over some factors, highest first; `factors` is empty for the treatments of a trial without factors."""

  model_config = ConfigDict(extra="forbid")

  factors: list[str]
  means: list[MixedMean]


class RandomBlocksResult(BaseModel):
  """The mixed model of one assessment."""

  model_config = ConfigDict(extra="forbid")

  assessmentCode: str
  designType: DesignType
  transform: Transform
  transformOffset: float
  plotCount: int
  leftOutPlots: list[int]
  meanComparison: MeanComparison
  significanceLevel: float
  components: list[VarianceComponent]
  tests: list[FixedEffectTest]
  means: list[MixedMeans]
  contrasts: list[ContrastEstimate]
  relativeEfficiency: float | None = Field(
    default=None, description="Alpha-lattice: the mean variance of a difference between two treatments had the replications no smaller blocks, over that of this model.")


def _indicators(keys: list) -> numpy.ndarray:
  places = {key: index for index, key in enumerate(dict.fromkeys(keys))}
  columns = numpy.zeros((len(keys), len(places)))
  columns[numpy.arange(len(keys)), [places[key] for key in keys]] = 1.0
  return columns


def _letters(fit: MixedFit, rows: numpy.ndarray, order: list[int], comparison: MeanComparison, alpha: float) -> list[str] | None:
  """The letters of means in their order, each pair on its own standard error and degrees of freedom."""
  if comparison in ownTreatmentsOnly:
    return None

  differences, standardErrors, freedoms = fit.differences(rows[order])

  @functools.cache
  def differ(higher: int, lower: int) -> bool:
    ratio, freedom = float(differences[higher, lower] / standardErrors[higher, lower]), float(freedoms[higher, lower])
    if comparison is MeanComparison.tukeyHSD:
      return ratio > criticalValue(comparison, alpha, len(order), freedom)
    return fDistributionSurvival(ratio ** 2, 1, freedom) < alpha

  letters = lettersFor(len(order), differ)
  return None if letters[0] is None else letters


def meanDifferenceVariance(covariance: numpy.ndarray) -> float:
  """The variance of the difference between two means, over every pair of them alike."""
  count = len(covariance)
  return 2.0 * float(numpy.trace(covariance) - covariance.sum() / count) / (count - 1)


def analyzeRandomBlocks(
  assessmentCode: str, package: TrialPackage, layout: TrialLayout, observations: list[Observation], missingPlots: MissingPlotPolicy = MissingPlotPolicy.refuse,
  deviations: Sequence[Deviation] = (), significanceLevel: float = 0.05, meanComparison: MeanComparison = MeanComparison.protectedLSD,
) -> RandomBlocksResult:
  """The mixed model of one numeric assessment: treatments or factors fixed; blocks, rows and columns, the whole plots of a split or strip plot and the incomplete blocks of an alpha-lattice random."""
  design, designType = package.design, layout.designType
  if designType is DesignType.crd:
    raise AnalysisError("a completely randomized trial has no blocks to take as random")
  rating, codes = measuredRating(assessmentCode, package, "the mixed model"), package.analysedTreatmentCodes(assessmentCode)
  excludedBy = exclusionsFor(assessmentCode, package, layout, deviations)
  recorded = analysedValues(assessmentCode, package, observations, excludedBy)
  plots = [plot for plot in layout.plots if plot.treatmentCode in codes]
  present = [plot for plot in plots if recorded.get(plot.plotNumber) is not None]
  absent = [plot for plot in plots if recorded.get(plot.plotNumber) is None]
  if absent and missingPlots is not MissingPlotPolicy.leastSquares:
    raise missingValuesError(assessmentCode, [(plot.plotNumber, plot.treatmentCode, plot.block) for plot in absent],
                             "the mixed model takes the plots that have a value, which the setting analysis.missingPlots allows as 'leastSquares'",
                             excludedBy, "analysis.why.mixedModelTakesPresent")
  values = numpy.array(onAnalysedScale(assessmentCode, rating, [float(recorded[plot.plotNumber]) for plot in present]), dtype=float)

  # A trial with an untreated check beside its factorial combinations is analysed by treatments.
  factors = package.factors if package.factors and len(codes) == len(package.treatments) else []
  levelsOf = {treatment.treatmentCode: treatment.factorLevels for treatment in package.treatments}
  names = [factor.factorCode for factor in factors] or [""]
  levels = {factor.factorCode: [level.levelCode for level in factor.levels] for factor in factors} or {"": codes}
  levelOf = lambda code, name: levelsOf[code][name] if factors else code
  index = {name: numpy.array([levels[name].index(levelOf(plot.treatmentCode, name)) for plot in present], dtype=int) for name in names}
  terms = [term for size in range(1, len(names) + 1) for term in combinations(names, size)]
  columns, places, at = [numpy.ones((len(present), 1))], {}, 1
  for term in terms:
    columns.append(codedColumns([(len(levels[name]), index[name]) for name in term]))
    places[term] = slice(at, at + columns[-1].shape[1])
    at += columns[-1].shape[1]

  blocks = [plot.block for plot in present]
  if designType is DesignType.latinSquare:
    random = {"row": blocks, "column": [plot.positionInBlock for plot in present]}
  else:
    random = {"block": blocks}
    if designType is DesignType.alphaLattice:
      random["incompleteBlock"] = [(plot.block, plot.incompleteBlock) for plot in present]
    if designType is DesignType.rowColumn:
      random["rowInReplicate"] = [(plot.block, plot.row) for plot in present]
      random["columnInReplicate"] = [(plot.block, plot.column) for plot in present]
    if designType.hasStrata:
      random["mainPlot"] = [(plot.block, levelsOf[plot.treatmentCode][design.mainPlotFactor]) for plot in present]
    if designType is DesignType.stripPlot:
      random["subPlot"] = [(plot.block, levelsOf[plot.treatmentCode][design.subPlotFactor]) for plot in present]
  try:
    fit = fitMixed(values, numpy.hstack(columns), [_indicators(keys) for keys in random.values()])
  except AnalysisError as error:
    raise AnalysisError(f"assessment '{assessmentCode}': {error}") from error

  def rowsOver(over: tuple[str, ...]) -> tuple[list[tuple[int, ...]], numpy.ndarray]:
    """What gives the mean of each combination of the factors, averaged over the others."""
    cells = list(product(*(range(len(levels[name])) for name in over)))
    rows = numpy.zeros((len(cells), at))
    rows[:, 0] = 1.0
    for term, place in places.items():
      if set(term) <= set(over):
        rows[:, place] = codedColumns([(len(levels[name]), numpy.array([cell[over.index(name)] for cell in cells])) for name in term])
    return cells, rows

  tests = []
  for term, place in places.items():
    statistic, numerator, denominator, pValue = fit.test(numpy.eye(at)[place])
    tests.append(FixedEffectTest(factors=[name for name in term if name], numeratorDegreesOfFreedom=numerator, denominatorDegreesOfFreedom=denominator, fStatistic=statistic, pValue=pValue))
  found = []
  for term, test in zip(terms, tests):
    if len(term) > 2:
      continue
    cells, rows = rowsOver(term)
    estimates = [fit.estimate(row) for row in rows]
    order = sorted(range(len(cells)), key=lambda one: estimates[one][0], reverse=True)
    letters = ["a"] * len(order) if meanComparison is MeanComparison.protectedLSD and test.pValue >= significanceLevel else _letters(
      fit, rows, order, meanComparison, significanceLevel)
    found.append(MixedMeans(factors=test.factors, means=[MixedMean(
      codes=[levels[name][level] for name, level in zip(term, cells[one])], mean=estimates[one][0], standardError=estimates[one][1], degreesOfFreedom=estimates[one][2],
      group=None if letters is None else letters[position]) for position, one in enumerate(order)]))

  cells, rows = rowsOver(tuple(names))
  treatmentRows = {cell: row for cell, row in zip(cells, rows)}
  ofTreatment = numpy.array([treatmentRows[tuple(levels[name].index(levelOf(code, name)) for name in names)] for code in codes])

  def contrasted(contrast) -> ContrastEstimate:
    try:
      estimate, standardError, freedom = fit.estimate(contrastWeights(contrast, codes) @ ofTreatment)
    except AnalysisError as error:
      return ContrastEstimate(contrastCode=contrast.contrastCode, notComputed=str(error))
    reach = tCriticalValue(significanceLevel / 2.0, freedom) * standardError
    return ContrastEstimate(contrastCode=contrast.contrastCode, estimate=estimate, standardError=standardError, degreesOfFreedom=freedom, tStatistic=estimate / standardError,
                            pValue=fDistributionSurvival((estimate / standardError) ** 2, 1, freedom), lower=estimate - reach, upper=estimate + reach)

  efficiency = None
  if designType is DesignType.alphaLattice:
    whole = fitTreatments(values, index[""], len(codes), numpy.array(blocks) - 1, layout.replications)
    efficiency = (whole.errorSumOfSquares / whole.errorDegreesOfFreedom * meanDifferenceVariance(whole.meanCovariance)
                  / meanDifferenceVariance(ofTreatment @ fit.covariance @ ofTreatment.T))
  if not math.isfinite(sum(mean.standardError for one in found for mean in one.means)):
    raise AnalysisError(f"assessment '{assessmentCode}': the mixed model could not be estimated")
  return RandomBlocksResult(
    assessmentCode=assessmentCode, designType=designType, transform=rating.transform, transformOffset=rating.transformOffset, plotCount=len(present),
    leftOutPlots=sorted(plot.plotNumber for plot in absent), meanComparison=meanComparison, significanceLevel=significanceLevel,
    components=[VarianceComponent(source=source, variance=float(variance)) for source, variance in zip([*random, "error"], fit.variances)],
    tests=tests, means=found, contrasts=[contrasted(contrast) for contrast in package.contrasts], relativeEfficiency=efficiency)
