# SPDX-License-Identifier: Apache-2.0
"""Analysis of variance of a partially replicated design: the blocks and the treatments fitted together, the error coming from the treatments that stand twice."""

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
class PartialReplicationFit:
  """The fitted trial: the model, its plots, and which of its treatments are on more than one plot of those present."""

  model: ColumnFit
  held: PlotsPresent

  @property
  def isReplicated(self) -> numpy.ndarray:
    return numpy.array([self.held.countOf(index) > 1 for index in range(len(self.held.treatmentCodes))])

  def blockColumns(self) -> numpy.ndarray:
    blocks = numpy.array([plot.block - 1 for plot in self.held.plots], dtype=int)
    return codedColumns([(int(blocks.max()) + 1, blocks)])


def fitPartiallyReplicated(
  assessmentCode: str, package: TrialPackage, layout: TrialLayout, observations: list[Observation], missingPlots: MissingPlotPolicy,
  deviations: Sequence[Deviation] = (),
) -> PartialReplicationFit:
  if layout.designType is not DesignType.partiallyReplicated:
    raise AnalysisError(f"analyzePartiallyReplicated requires a partially replicated design, got {layout.designType.value}")
  held = plotsPresent(assessmentCode, package, layout, observations, missingPlots, deviations, "a partially replicated design")
  there = [index for index in range(len(held.treatmentCodes)) if held.countOf(index)]
  held = replace(held, treatmentCodes=[held.treatmentCodes[index] for index in there], treatmentIndex=numpy.searchsorted(there, held.treatmentIndex))
  blocks = numpy.array([plot.block - 1 for plot in held.plots], dtype=int)
  try:
    model = fitColumns(held.values, {"block": codedColumns([(layout.replications, blocks)]), "treatment": codedColumns([(len(there), held.treatmentIndex)])})
  except NotEstimable as error:
    raise AnalysisError(f"assessment '{assessmentCode}' is not estimable with its missing plots: the treatments on two plots that are left do not connect every "
                        "block with every other") from error
  except AnalysisError as error:
    raise AnalysisError(f"assessment '{assessmentCode}': {error}") from error
  return PartialReplicationFit(model, held)


def analyzePartiallyReplicated(
  assessmentCode: str, package: TrialPackage, layout: TrialLayout, observations: list[Observation], missingPlots: MissingPlotPolicy = MissingPlotPolicy.refuse,
  deviations: Sequence[Deviation] = (),
) -> AnovaResult:
  """The analysis of variance of a partially replicated design for one numeric assessment, the blocks and the treatments each adjusted for the other."""
  fit = fitPartiallyReplicated(assessmentCode, package, layout, observations, missingPlots, deviations)
  model, held = fit.model, fit.held
  errorDf = model.errorDegreesOfFreedom
  errorMeanSquare = model.errorSumOfSquares / errorDf
  requireError(assessmentCode, errorMeanSquare)
  means, covariance = adjustedMeans(model, len(held.treatmentCodes))
  grandMean = float(means.mean())
  rating = package.ratingFor(assessmentCode)
  return AnovaResult(
    assessmentCode=assessmentCode, designType=DesignType.partiallyReplicated, transform=rating.transform, transformOffset=rating.transformOffset,
    treatmentCount=len(held.treatmentCodes), blockCount=layout.replications, grandMean=grandMean,
    coefficientOfVariation=coefficientOfVariation(errorMeanSquare, grandMean), errorMeanSquare=errorMeanSquare, errorDegreesOfFreedom=errorDf,
    sumsOfSquares=SumsOfSquares.typeIII,
    table=[
      *[tested(name, model.degreesOfFreedom[name], model.sumsOfSquares[name], errorMeanSquare, errorDf) for name in ("block", "treatment")],
      AnovaSource(source="error", degreesOfFreedom=errorDf, sumOfSquares=model.errorSumOfSquares, meanSquare=errorMeanSquare),
      AnovaSource(source="total", degreesOfFreedom=held.values.size - 1, sumOfSquares=model.totalSumOfSquares),
    ],
    treatmentMeans=[TreatmentMean(treatmentCode=code, mean=float(mean), observationCount=held.countOf(index))
                    for index, (code, mean) in enumerate(zip(held.treatmentCodes, means))],
    meanCovariance=covariance.tolist(), missingPlotPolicy=missingPlots, missingCells=held.missing,
  )
