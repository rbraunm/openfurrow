# SPDX-License-Identifier: Apache-2.0
"""Assumption diagnostics for the ANOVA of every design."""

from __future__ import annotations

import math

import numpy
from pydantic import BaseModel, ConfigDict, Field

from openfurrow.analysis.alphaLattice import blockColumns, fitAlphaLattice
from openfurrow.analysis.augmentedBlocks import fitAugmentedBlocks
from openfurrow.analysis.anova import additiveResiduals, collectBlockTreatmentCells
from openfurrow.analysis.crd import collectCRDGroups, fitCRDGroups, groupsByTreatment
from openfurrow.analysis.homogeneity import EqualVarianceTest, Mirrored, bartlett, leveneOfModel, leveneOfTable
from openfurrow.analysis.leastSquares import TreatmentFit
from openfurrow.analysis.linearModel import codedColumns
from openfurrow.analysis.latinSquare import fitLatinSquare
from openfurrow.analysis.missingPlots import MissingPlotPolicy
from openfurrow.analysis.partialReplication import fitPartiallyReplicated
from openfurrow.analysis.rcbd import collectRCBDCells, fitRCBDCells
from openfurrow.analysis.rowColumn import fitRowColumn, placeColumns
from openfurrow.analysis.splitPlot import byTreatment, fitStrata, splitPlotValues, strataColumns
from openfurrow.analysis.distributions import fDistributionSurvival, inverseNormalCdf, normalCdf
from openfurrow.analysis.transforms import preferredTransform
from openfurrow.schema.assessment import MeasurementKind, Transform
from openfurrow.schema.trialPackage import DesignType

shapiroWilkMinimum = 3
shapiroWilkMaximum = 5000

# AS R94 weight-correction polynomials (ascending powers of 1/sqrt(n)).
_weightPoly1 = (0.0, 0.221157, -0.147981, -2.071190, 4.434685, -2.706056)
_weightPoly2 = (0.0, 0.042981, -0.293762, -1.752461, 5.682633, -3.582633)
# AS R94 p-value polynomials.
_muPolySmall = (0.5440, -0.39978, 0.025054, -6.714e-4)
_sigmaPolySmall = (1.3822, -0.77857, 0.062767, -0.0020322)
_muPolyLarge = (-1.5861, -0.31082, -0.083751, 0.0038915)
_sigmaPolyLarge = (-0.4803, -0.082676, 0.0030302)
_gammaPoly = (-2.273, 0.459)
_pi6 = 1.90985931710274
_stqr = 1.04719755119660


def _poly(coefficients, x):
  """Evaluate a polynomial given ascending-power coefficients."""
  result = 0.0
  for coefficient in reversed(coefficients):
    result = result * x + coefficient
  return result


def shapiroWilk(values):
  """Shapiro-Wilk W and p-value for a sample, via Royston AS R94."""
  sample = sorted(float(value) for value in values)
  n = len(sample)
  if n < shapiroWilkMinimum:
    raise ValueError(f"Shapiro-Wilk needs at least {shapiroWilkMinimum} values, got {n}")
  if sample[-1] - sample[0] <= 0.0:
    raise ValueError("Shapiro-Wilk is undefined for a constant sample (zero spread)")

  weights = _shapiroWilkWeights(n)
  mean = sum(sample) / n
  numerator = sum(weight * (value - mean) for weight, value in zip(weights, sample)) ** 2
  denominator = sum((value - mean) ** 2 for value in sample)
  w = numerator / denominator
  return w, _shapiroWilkPValue(w, n)


def _shapiroWilkWeights(n):
  """The antisymmetric AS R94 weight vector, normalized to sum of squares 1."""
  weights = [0.0] * n
  if n == 3:
    weights[0] = -math.sqrt(0.5)
    weights[2] = math.sqrt(0.5)
    return weights
  half = n // 2
  orderStatistics = [inverseNormalCdf((i - 0.375) / (n + 0.25)) for i in range(1, half + 1)]
  summ2 = 2.0 * sum(value * value for value in orderStatistics)
  rootSumm2 = math.sqrt(summ2)
  rsn = 1.0 / math.sqrt(n)
  weight1 = _poly(_weightPoly1, rsn) - orderStatistics[0] / rootSumm2
  if n > 5:
    weight2 = _poly(_weightPoly2, rsn) - orderStatistics[1] / rootSumm2
    factor = math.sqrt(
      (summ2 - 2.0 * orderStatistics[0] ** 2 - 2.0 * orderStatistics[1] ** 2)
      / (1.0 - 2.0 * weight1 ** 2 - 2.0 * weight2 ** 2))
    magnitudes = [weight1, weight2] + [-orderStatistics[i] / factor for i in range(2, half)]
  else:
    factor = math.sqrt((summ2 - 2.0 * orderStatistics[0] ** 2) / (1.0 - 2.0 * weight1 ** 2))
    magnitudes = [weight1] + [-orderStatistics[i] / factor for i in range(1, half)]
  for index, magnitude in enumerate(magnitudes):
    weights[n - 1 - index] = magnitude
    weights[index] = -magnitude
  return weights


def _shapiroWilkPValue(w, n):
  if n == 3:
    probability = _pi6 * (math.asin(math.sqrt(w)) - _stqr)
    return min(1.0, max(0.0, probability))
  if w >= 1.0:
    return 1.0
  y = math.log(1.0 - w)
  if n <= 11:
    gamma = _poly(_gammaPoly, n)
    if y >= gamma:
      return 0.0
    y = -math.log(gamma - y)
    mu = _poly(_muPolySmall, n)
    sigma = math.exp(_poly(_sigmaPolySmall, n))
  else:
    logN = math.log(n)
    mu = _poly(_muPolyLarge, logN)
    sigma = math.exp(_poly(_sigmaPolyLarge, logN))
  return 1.0 - normalCdf((y - mu) / sigma)


class DiagnosticOutcome(BaseModel):
  """One assumption check: its statistic and a message key for the reading."""

  model_config = ConfigDict(extra="forbid")

  nameKey: str
  computed: bool
  statisticName: str | None = None
  statistic: float | None = None
  numeratorDegreesOfFreedom: int | None = None
  denominatorDegreesOfFreedom: int | None = None
  pValue: float | None = None
  readingKey: str | None = None
  notComputedKey: str | None = None
  notComputedDetail: dict[str, int] = Field(default_factory=dict)


class Assumptions(BaseModel):
  """The report-only ANOVA assumption diagnostics for one assessment."""

  model_config = ConfigDict(extra="forbid")

  assessmentCode: str
  significanceLevel: float
  equalVariance: DiagnosticOutcome
  nonAdditivity: DiagnosticOutcome | None = None
  mainPlotNormality: DiagnosticOutcome | None = None
  normality: DiagnosticOutcome
  residualsNoteKey: str
  varianceNoteKey: str
  recommendationKey: str | None = None
  recommendationTransform: Transform | None = None
  recommendationKind: MeasurementKind | None = None


def leveneOutcome(test, significanceLevel):
  """Levene's test on the residuals of a design with blocks, as `test` computes it."""
  nameKey = "diagnostic.blockedVariance.name"
  try:
    found = test()
  except Mirrored:
    return DiagnosticOutcome(nameKey=nameKey, computed=False, notComputedKey="diagnostic.notComputed.mirroredResiduals")
  if found is None:
    return DiagnosticOutcome(nameKey=nameKey, computed=False, notComputedKey="diagnostic.notComputed.equalResiduals")
  return DiagnosticOutcome(
    nameKey=nameKey, computed=True, statisticName="F", statistic=found.statistic, numeratorDegreesOfFreedom=found.numeratorDegreesOfFreedom,
    denominatorDegreesOfFreedom=found.denominatorDegreesOfFreedom, pValue=found.pValue,
    readingKey="diagnostic.equalVariance.flagged" if found.pValue < significanceLevel else "diagnostic.equalVariance.clear")


def brownForsytheGroups(groups, significanceLevel=0.05):
  """Brown-Forsythe equal-variance test across treatments, each given by the values of its own plots."""
  nameKey = "diagnostic.equalVariance.name"
  sizes = [int(group.size) for group in groups]
  if len(groups) < 2 or min(sizes) < 2:
    return DiagnosticOutcome(
      nameKey=nameKey, computed=False,
      notComputedKey="diagnostic.notComputed.needsTwoByTwo")
  deviations = [numpy.abs(group - numpy.median(group)) for group in groups]
  groupMeans = numpy.array([deviation.mean() for deviation in deviations])
  grandMean = float(numpy.concatenate(deviations).mean())
  numeratorDf = len(groups) - 1
  denominatorDf = sum(sizes) - len(groups)
  sumSquaresBetween = float((numpy.array(sizes) * (groupMeans - grandMean) ** 2).sum())
  sumSquaresWithin = float(sum(((deviation - mean) ** 2).sum() for deviation, mean in zip(deviations, groupMeans)))
  if sumSquaresWithin <= 0.0:
    return DiagnosticOutcome(
      nameKey=nameKey, computed=False,
      notComputedKey="diagnostic.notComputed.noDeviationVariation")
  fStatistic = (sumSquaresBetween / numeratorDf) / (sumSquaresWithin / denominatorDf)
  pValue = fDistributionSurvival(fStatistic, numeratorDf, denominatorDf)
  return DiagnosticOutcome(
    nameKey=nameKey, computed=True, statisticName="F", statistic=fStatistic,
    numeratorDegreesOfFreedom=numeratorDf, denominatorDegreesOfFreedom=denominatorDf,
    pValue=pValue,
    readingKey=("diagnostic.equalVariance.flagged" if pValue < significanceLevel
                else "diagnostic.equalVariance.clear"))


def bartlettGroups(groups, significanceLevel=0.05):
  """Bartlett's test of equal variances across treatments, each given by the values of its own plots, as ARM prints it."""
  nameKey = "diagnostic.bartlett.name"
  sizes = [int(group.size) for group in groups]
  if len(groups) < 2 or min(sizes) < 2:
    return DiagnosticOutcome(nameKey=nameKey, computed=False, notComputedKey="diagnostic.notComputed.needsTwoByTwo")
  variances = [float(numpy.var(group, ddof=1)) for group in groups]
  if min(variances) <= 0.0:
    return DiagnosticOutcome(nameKey=nameKey, computed=False, notComputedKey="diagnostic.notComputed.aTreatmentDoesNotVary")
  found = bartlett(variances, [size - 1 for size in sizes])
  return DiagnosticOutcome(
    nameKey=nameKey, computed=True, statisticName="chi-square", statistic=found.statistic,
    numeratorDegreesOfFreedom=found.degreesOfFreedom, pValue=found.pValue,
    readingKey=("diagnostic.equalVariance.flagged" if found.pValue < significanceLevel
                else "diagnostic.equalVariance.clear"))


def tukeyNonAdditivity(matrix, significanceLevel=0.05):
  """Tukey's one-degree-of-freedom test for block-by-treatment non-additivity."""
  nameKey = "diagnostic.nonAdditivity.name"
  blockCount, treatmentCount = matrix.shape
  denominatorDf = (treatmentCount - 1) * (blockCount - 1) - 1
  if denominatorDf < 1:
    return DiagnosticOutcome(
      nameKey=nameKey, computed=False,
      notComputedKey="diagnostic.notComputed.tooFewErrorDegreesOfFreedom")
  grand = float(matrix.mean())
  treatmentEffects = matrix.mean(axis=0) - grand
  blockEffects = matrix.mean(axis=1) - grand
  sumTreatmentSquares = float((treatmentEffects ** 2).sum())
  sumBlockSquares = float((blockEffects ** 2).sum())
  if sumTreatmentSquares <= 0.0 or sumBlockSquares <= 0.0:
    return DiagnosticOutcome(
      nameKey=nameKey, computed=False,
      notComputedKey="diagnostic.notComputed.noTreatmentOrBlockVariation")
  crossProduct = float((matrix * blockEffects[:, None] * treatmentEffects[None, :]).sum())
  sumSquaresNonadditivity = crossProduct * crossProduct / (sumTreatmentSquares * sumBlockSquares)
  sumSquaresTotal = float(((matrix - grand) ** 2).sum())
  sumSquaresError = sumSquaresTotal - blockCount * sumTreatmentSquares - treatmentCount * sumBlockSquares
  sumSquaresRemainder = sumSquaresError - sumSquaresNonadditivity
  if sumSquaresRemainder <= 1.0e-12 * max(1.0, sumSquaresError):
    return DiagnosticOutcome(
      nameKey=nameKey, computed=False,
      notComputedKey="diagnostic.notComputed.noRemainderVariation")
  fStatistic = sumSquaresNonadditivity / (sumSquaresRemainder / denominatorDf)
  pValue = fDistributionSurvival(fStatistic, 1, denominatorDf)
  return DiagnosticOutcome(
    nameKey=nameKey, computed=True, statisticName="F", statistic=fStatistic,
    numeratorDegreesOfFreedom=1, denominatorDegreesOfFreedom=denominatorDf, pValue=pValue,
    readingKey=("diagnostic.nonAdditivity.flagged" if pValue < significanceLevel
                else "diagnostic.nonAdditivity.clear"))


def nonAdditivityOfFit(fit: TreatmentFit, blockIndex, treatmentIndex, significanceLevel=0.05):
  """Tukey's one-degree-of-freedom test on a least-squares fit of blocks and treatments to the plots present."""
  nameKey = "diagnostic.nonAdditivity.name"
  denominatorDf = fit.errorDegreesOfFreedom - 1
  if denominatorDf < 1:
    return DiagnosticOutcome(
      nameKey=nameKey, computed=False,
      notComputedKey="diagnostic.notComputed.tooFewErrorDegreesOfFreedom")
  product = fit.blockEffects[blockIndex] * fit.treatmentEffects[treatmentIndex]
  term = fit.residualOf(product)
  termSquares = float(term @ term)
  if termSquares <= 1.0e-22 * float(product @ product):
    return DiagnosticOutcome(
      nameKey=nameKey, computed=False,
      notComputedKey="diagnostic.notComputed.noTreatmentOrBlockVariation")
  sumSquaresNonadditivity = float(fit.residuals @ term) ** 2 / termSquares
  sumSquaresRemainder = fit.errorSumOfSquares - sumSquaresNonadditivity
  if sumSquaresRemainder <= 1.0e-12 * max(1.0, fit.errorSumOfSquares):
    return DiagnosticOutcome(
      nameKey=nameKey, computed=False,
      notComputedKey="diagnostic.notComputed.noRemainderVariation")
  fStatistic = sumSquaresNonadditivity / (sumSquaresRemainder / denominatorDf)
  pValue = fDistributionSurvival(fStatistic, 1, denominatorDf)
  return DiagnosticOutcome(
    nameKey=nameKey, computed=True, statisticName="F", statistic=fStatistic,
    numeratorDegreesOfFreedom=1, denominatorDegreesOfFreedom=denominatorDf, pValue=pValue,
    readingKey=("diagnostic.nonAdditivity.flagged" if pValue < significanceLevel
                else "diagnostic.nonAdditivity.clear"))


def rcbdResiduals(matrix):
  """y_ij - (treatment mean + block mean - grand mean), from a block-by-treatment matrix."""
  return additiveResiduals(matrix).ravel()


def crdResiduals(matrix):
  """Each plot's value less its treatment mean, from a replicate-by-treatment matrix."""
  return (matrix - matrix.mean(axis=0)[None, :]).ravel()


def splitPlotResiduals(values):
  """The main-plot and subplot residuals of values indexed [block, main-plot level, subplot level]."""
  grand = float(values.mean())
  mainPlotMeans = values.mean(axis=2)
  mainResiduals = mainPlotMeans - values.mean(axis=(1, 2))[:, None] - values.mean(axis=(0, 2))[None, :] + grand
  cellMeans = values.mean(axis=0)
  subResiduals = values - mainPlotMeans[:, :, None] - cellMeans[None, :, :] + values.mean(axis=(0, 2))[None, :, None]
  return mainResiduals.ravel(), subResiduals.ravel()


def stripPlotResiduals(values):
  """What a strip plot's interaction error is made of, of values indexed [block, first factor, second factor]."""
  grand = float(values.mean())
  first, second, block = values.mean(axis=(0, 2)), values.mean(axis=(0, 1)), values.mean(axis=(1, 2))
  return (values - values.mean(axis=2)[:, :, None] - values.mean(axis=1)[:, None, :] - values.mean(axis=0)[None, :, :]
          + block[:, None, None] + first[None, :, None] + second[None, None, :] - grand).ravel()


def shapiroWilkResiduals(residuals, significanceLevel=0.05, nameKey="diagnostic.normality.name"):
  """Shapiro-Wilk normality test on a model's fitted residuals."""
  residuals = numpy.asarray(residuals, dtype=float)
  count = int(residuals.size)
  if count < shapiroWilkMinimum:
    return DiagnosticOutcome(
      nameKey=nameKey, computed=False,
      notComputedKey="diagnostic.notComputed.tooFewResiduals",
      notComputedDetail={"count": count, "minimum": shapiroWilkMinimum})
  if count > shapiroWilkMaximum:
    return DiagnosticOutcome(
      nameKey=nameKey, computed=False,
      notComputedKey="diagnostic.notComputed.tooManyResiduals",
      notComputedDetail={"count": count, "maximum": shapiroWilkMaximum})
  if float(residuals.max() - residuals.min()) <= 0.0:
    return DiagnosticOutcome(
      nameKey=nameKey, computed=False,
      notComputedKey="diagnostic.notComputed.zeroResidualSpread")
  w, pValue = shapiroWilk(residuals.tolist())
  return DiagnosticOutcome(
    nameKey=nameKey, computed=True, statisticName="W", statistic=w, pValue=pValue,
    readingKey=("diagnostic.normality.flagged" if pValue < significanceLevel
                else "diagnostic.normality.clear"))


def recommendTransform(outcomes, measurementKind, currentTransform, significanceLevel):
  """An advisory transform suggestion when assumptions are flagged; never applied."""
  if currentTransform is not Transform.none:
    return (None, None, None)
  flagged = any(
    outcome.computed and outcome.pValue is not None and outcome.pValue < significanceLevel
    for outcome in outcomes
  )
  if not flagged:
    return (None, None, None)
  if measurementKind in preferredTransform:
    return ("diagnostic.recommendation.forKind", preferredTransform[measurementKind], measurementKind)
  return ("diagnostic.recommendation.generic", None, None)


def assessAssumptions(
  assessmentCode, package, layout, observations, significanceLevel=0.05, missingPlots=MissingPlotPolicy.refuse,
  deviations=(), equalVarianceTest=EqualVarianceTest.levene,
):
  """Compute the report-only ANOVA assumption diagnostics for one assessment."""
  if not 0.0 < significanceLevel < 1.0:
    raise ValueError(f"significanceLevel must be in (0, 1), got {significanceLevel}")
  bartlettsTest = equalVarianceTest is EqualVarianceTest.bartlett

  def acrossTreatments(computeLevene, level):
    """The test of equal variances across treatments the settings ask for."""
    if bartlettsTest:
      return bartlettGroups(groupsByTreatment(assessmentCode, package, layout, observations, deviations).values, level)
    return leveneOutcome(computeLevene, level)

  rating = package.ratingFor(assessmentCode)
  designType = package.design.designType
  nonAdditivity = None
  mainPlotNormality = None
  if designType.hasStrata:
    strips = designType is DesignType.stripPlot
    cells = collectBlockTreatmentCells(assessmentCode, package, layout, observations, deviations)
    blockIndex, treatmentIndex = numpy.nonzero(~numpy.isnan(cells.values))
    if cells.missing:
      fit = fitStrata(assessmentCode, package, cells, missingPlots, designType).model
      mainResiduals, residuals = rcbdResiduals(fit.meansOf(("block", package.design.mainPlotFactor))[1].reshape(len(cells.blocks), -1)), fit.residuals
    else:
      values = splitPlotValues(package, cells)[0]
      mainResiduals, residuals = splitPlotResiduals(values)
      if strips:
        residuals = stripPlotResiduals(values)
      residuals = byTreatment(package, cells, residuals.reshape(values.shape)).ravel()
    mainPlotNormality = shapiroWilkResiduals(
      mainResiduals, significanceLevel, "diagnostic.stripNormality.name" if strips else "diagnostic.mainPlotNormality.name")
    normality = shapiroWilkResiduals(
      residuals, significanceLevel, "diagnostic.interactionNormality.name" if strips else "diagnostic.subPlotNormality.name")
    equalVariance = acrossTreatments(lambda: leveneOfModel(
      residuals, strataColumns(package, cells, blockIndex, treatmentIndex, designType), [codedColumns([(len(cells.blocks), blockIndex)])], treatmentIndex), significanceLevel)
  elif designType is DesignType.latinSquare:
    fit = fitLatinSquare(assessmentCode, package, layout, observations, missingPlots, deviations)
    normality = shapiroWilkResiduals(fit.model.residuals, significanceLevel)
    size = layout.replications
    square = [codedColumns([(size, fit.rowIndex)]), codedColumns([(size, fit.columnIndex)])]
    equalVariance = acrossTreatments(lambda: leveneOfModel(
      fit.model.residuals, [*square, codedColumns([(size, fit.treatmentIndex)])], square, fit.treatmentIndex), significanceLevel)
  elif designType is DesignType.alphaLattice:
    fit = fitAlphaLattice(assessmentCode, package, layout, observations, missingPlots, deviations)
    normality = shapiroWilkResiduals(fit.model.residuals, significanceLevel)
    blocks = list(blockColumns(fit.held.plots, layout.replications, layout.incompleteBlocks).values())
    equalVariance = acrossTreatments(lambda: leveneOfModel(
      fit.model.residuals, [*blocks, codedColumns([(len(fit.held.treatmentCodes), fit.held.treatmentIndex)])], blocks, fit.held.treatmentIndex), significanceLevel)
  elif designType is DesignType.rowColumn:
    fit = fitRowColumn(assessmentCode, package, layout, observations, missingPlots, deviations)
    normality = shapiroWilkResiduals(fit.model.residuals, significanceLevel)
    places = list(placeColumns(fit.held.plots, layout.replications).values())
    equalVariance = acrossTreatments(lambda: leveneOfModel(
      fit.model.residuals, [*places, codedColumns([(len(fit.held.treatmentCodes), fit.held.treatmentIndex)])], places, fit.held.treatmentIndex), significanceLevel)
  elif designType is DesignType.partiallyReplicated:
    # A treatment on one plot is fitted exactly; what varies by chance shows on the plots of the treatments that stand twice.
    fit = fitPartiallyReplicated(assessmentCode, package, layout, observations, missingPlots, deviations)
    twice = fit.isReplicated[fit.held.treatmentIndex]
    residuals, replicatedIndex = fit.model.residuals[twice], numpy.unique(fit.held.treatmentIndex[twice], return_inverse=True)[1]
    normality = shapiroWilkResiduals(residuals, significanceLevel)
    blocks = [fit.blockColumns()[twice]]
    equalVariance = acrossTreatments(lambda: leveneOfModel(
      residuals, [*blocks, codedColumns([(int(replicatedIndex.max()) + 1, replicatedIndex)])], blocks, replicatedIndex), significanceLevel)
  elif designType is DesignType.augmentedBlocks:
    # An entry's one plot is fitted exactly; what varies by chance shows on the checks' plots alone.
    fit = fitAugmentedBlocks(assessmentCode, package, layout, observations, missingPlots, deviations)
    ofChecks = fit.isCheck[fit.held.treatmentIndex]
    residuals, checkIndex = fit.model.residuals[ofChecks], numpy.unique(fit.held.treatmentIndex[ofChecks], return_inverse=True)[1]
    normality = shapiroWilkResiduals(residuals, significanceLevel)
    blocks = [fit.blockColumns()[ofChecks]]
    equalVariance = acrossTreatments(lambda: leveneOfModel(residuals, [*blocks, codedColumns([(int(checkIndex.max()) + 1, checkIndex)])], blocks, checkIndex), significanceLevel)
  elif designType is DesignType.crd:
    groups = collectCRDGroups(assessmentCode, package, layout, observations, missingPlots, deviations)
    if groups.missing:
      normality = shapiroWilkResiduals(fitCRDGroups(groups).residuals, significanceLevel)
    else:
      normality = shapiroWilkResiduals(crdResiduals(numpy.array(groups.values, dtype=float).T), significanceLevel)
    equalVariance = (bartlettGroups if bartlettsTest else brownForsytheGroups)(groups.values, significanceLevel)
  else:
    cells = collectRCBDCells(assessmentCode, package, layout, observations, missingPlots, deviations)
    if cells.missing:
      fit = fitRCBDCells(cells)
      blockIndex, treatmentIndex = numpy.nonzero(~numpy.isnan(cells.values))
      nonAdditivity = nonAdditivityOfFit(fit, blockIndex, treatmentIndex, significanceLevel)
      normality = shapiroWilkResiduals(fit.residuals, significanceLevel)
      blocks = codedColumns([(cells.values.shape[0], blockIndex)])
      equalVariance = acrossTreatments(lambda: leveneOfModel(
        fit.residuals, [blocks, codedColumns([(cells.values.shape[1], treatmentIndex)])], [blocks], treatmentIndex), significanceLevel)
    else:
      nonAdditivity = tukeyNonAdditivity(cells.values, significanceLevel)
      normality = shapiroWilkResiduals(rcbdResiduals(cells.values), significanceLevel)
      equalVariance = acrossTreatments(lambda: leveneOfTable(additiveResiduals(cells.values)), significanceLevel)
  outcomes = [outcome for outcome in (equalVariance, nonAdditivity, mainPlotNormality, normality) if outcome is not None]
  recommendationKey, recommendationTransform, recommendationKind = recommendTransform(
    outcomes,
    rating.measurementKind,
    rating.transform,
    significanceLevel,
  )
  return Assumptions(
    assessmentCode=assessmentCode,
    significanceLevel=significanceLevel,
    equalVariance=equalVariance,
    nonAdditivity=nonAdditivity,
    mainPlotNormality=mainPlotNormality,
    normality=normality,
    residualsNoteKey=f"report.assumptions.residualsNote.{designType.value}",
    varianceNoteKey=("report.assumptions.varianceNote.bartlett" if bartlettsTest
                     else "report.assumptions.varianceNote.crd" if designType is DesignType.crd
                     else "report.assumptions.varianceNote.blocks"),
    recommendationKey=recommendationKey,
    recommendationTransform=recommendationTransform,
    recommendationKind=recommendationKind,
  )
