# SPDX-License-Identifier: Apache-2.0
"""Analysis of variance of an augmented design (Federer, 1956): checks in every block, each entry on one plot, compared through what the checks say of the blocks."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace

import numpy

from openfurrow.analysis.anova import AnalysisError, AnovaResult, AnovaSource, TreatmentMean, coefficientOfVariation, requireError, tested
from openfurrow.analysis.linearModel import ColumnFit, NotEstimable, adjustedMeans, codedColumns, fitColumns
from openfurrow.analysis.missingPlots import MissingPlotPolicy, SumsOfSquares
from openfurrow.analysis.plotsPresent import PlotsPresent, plotsPresent
from openfurrow.schema.deviation import Deviation
from openfurrow.schema.layout import TrialLayout
from openfurrow.schema.observation import Observation
from openfurrow.schema.trialPackage import DesignType, TrialPackage


@dataclass(frozen=True)
class AugmentedFit:
  """The fitted trial: the model, its plots, and which of its treatments are checks. An entry whose plot has no value is no part of it."""

  model: ColumnFit
  held: PlotsPresent
  isCheck: numpy.ndarray

  def blockColumns(self) -> numpy.ndarray:
    blocks = numpy.array([plot.block - 1 for plot in self.held.plots], dtype=int)
    return codedColumns([(int(blocks.max()) + 1, blocks)])


def fitAugmentedBlocks(
  assessmentCode: str, package: TrialPackage, layout: TrialLayout, observations: list[Observation], missingPlots: MissingPlotPolicy, deviations: Sequence[Deviation] = (),
) -> AugmentedFit:
  if layout.designType is not DesignType.augmentedBlocks:
    raise AnalysisError(f"analyzeAugmentedBlocks requires an augmented design, got {layout.designType.value}")
  held = plotsPresent(assessmentCode, package, layout, observations, missingPlots, deviations, "an augmented design")
  there = [index for index in range(len(held.treatmentCodes)) if held.countOf(index)]
  held = replace(held, treatmentCodes=[held.treatmentCodes[index] for index in there], treatmentIndex=numpy.searchsorted(there, held.treatmentIndex))
  blocks = numpy.array([plot.block - 1 for plot in held.plots], dtype=int)
  try:
    model = fitColumns(held.values, {"block": codedColumns([(layout.replications, blocks)]), "treatment": codedColumns([(len(there), held.treatmentIndex)])})
  except NotEstimable as error:
    raise AnalysisError(f"assessment '{assessmentCode}' is not estimable with its missing plots: the checks present do not connect every block with every other") from error
  except AnalysisError as error:
    raise AnalysisError(f"assessment '{assessmentCode}': {error}") from error
  return AugmentedFit(model, held, numpy.array([code in package.checkCodes for code in held.treatmentCodes]))


def _contrasted(means: numpy.ndarray, covariance: numpy.ndarray, contrasts: numpy.ndarray) -> float:
  """The sum of squares of some contrasts between the means together."""
  values = contrasts @ means
  return float(values @ numpy.linalg.solve(contrasts @ covariance @ contrasts.T, values))


def analyzeAugmentedBlocks(
  assessmentCode: str, package: TrialPackage, layout: TrialLayout, observations: list[Observation], missingPlots: MissingPlotPolicy = MissingPlotPolicy.refuse,
  deviations: Sequence[Deviation] = (),
) -> AnovaResult:
  """Run the ANOVA of an augmented design for one numeric assessment, its treatments parted into checks, entries and one against the other."""
  fit = fitAugmentedBlocks(assessmentCode, package, layout, observations, missingPlots, deviations)
  model, held = fit.model, fit.held
  errorDf, count = model.errorDegreesOfFreedom, len(held.treatmentCodes)
  errorMeanSquare = model.errorSumOfSquares / errorDf
  requireError(assessmentCode, errorMeanSquare)
  means, covariance = adjustedMeans(model, count)
  parts = []
  for source, within in (("checks", numpy.flatnonzero(fit.isCheck)), ("entries", numpy.flatnonzero(~fit.isCheck))):
    if within.size > 1:
      contrasts = numpy.zeros((within.size - 1, count))
      contrasts[:, within[0]], contrasts[numpy.arange(within.size - 1), within[1:]] = 1.0, -1.0
      parts.append(tested(source, within.size - 1, _contrasted(means, covariance, contrasts), errorMeanSquare, errorDf))
  if 0 < fit.isCheck.sum() < count:
    against = numpy.where(fit.isCheck, 1.0 / fit.isCheck.sum(), -1.0 / (~fit.isCheck).sum())[None, :]
    parts.append(tested("checksAgainstEntries", 1, _contrasted(means, covariance, against), errorMeanSquare, errorDf))
  grandMean = float(means.mean())
  rating = package.ratingFor(assessmentCode)
  return AnovaResult(
    assessmentCode=assessmentCode, designType=DesignType.augmentedBlocks, transform=rating.transform, transformOffset=rating.transformOffset, treatmentCount=count,
    blockCount=layout.replications, grandMean=grandMean, coefficientOfVariation=coefficientOfVariation(errorMeanSquare, grandMean), errorMeanSquare=errorMeanSquare,
    errorDegreesOfFreedom=errorDf, sumsOfSquares=SumsOfSquares.typeIII,
    table=[
      *[tested(name, model.degreesOfFreedom[name], model.sumsOfSquares[name], errorMeanSquare, errorDf) for name in ("block", "treatment")], *parts,
      AnovaSource(source="error", degreesOfFreedom=errorDf, sumOfSquares=model.errorSumOfSquares, meanSquare=errorMeanSquare),
      AnovaSource(source="total", degreesOfFreedom=held.values.size - 1, sumOfSquares=model.totalSumOfSquares),
    ],
    treatmentMeans=[TreatmentMean(treatmentCode=code, mean=float(mean), observationCount=held.countOf(index))
                    for index, (code, mean) in enumerate(zip(held.treatmentCodes, means))],
    meanCovariance=covariance.tolist(), missingPlotPolicy=missingPlots, missingCells=held.missing,
  )
