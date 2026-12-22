# SPDX-License-Identifier: Apache-2.0
"""Analysis of variance within the incomplete blocks of an alpha-lattice: each treatment's mean is adjusted for the blocks it stood in."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy

from openfurrow.analysis.anova import AnalysisError, AnovaResult, AnovaSource, TreatmentMean, coefficientOfVariation, requireError, tested
from openfurrow.analysis.linearModel import ColumnFit, NotEstimable, codedColumns, fitColumns
from openfurrow.analysis.missingPlots import MissingPlotPolicy, SumsOfSquares
from openfurrow.analysis.plotsPresent import PlotsPresent, plotsPresent
from openfurrow.schema.deviation import Deviation
from openfurrow.schema.layout import PlotAssignment, TrialLayout
from openfurrow.schema.observation import Observation
from openfurrow.schema.trialPackage import DesignType, TrialPackage


def blockColumns(plots: Sequence[PlotAssignment], replications: int, incompleteBlocks: int) -> dict[str, numpy.ndarray]:
  """The columns of the replications and of the incomplete blocks within them; the latter sum to 0 in each replication."""
  inBlock = numpy.array([plot.block - 1 for plot in plots], dtype=int)
  within = codedColumns([(incompleteBlocks, numpy.array([plot.incompleteBlock - 1 for plot in plots], dtype=int))])
  return {"block": codedColumns([(replications, inBlock)]), "incompleteBlock": numpy.hstack([within * (inBlock == block)[:, None] for block in range(replications)])}


@dataclass(frozen=True)
class AlphaLatticeFit:
  model: ColumnFit
  held: PlotsPresent

  def means(self) -> tuple[numpy.ndarray, numpy.ndarray]:
    """The adjusted mean of each treatment, over every incomplete block alike, and their covariance in units of the error variance."""
    count = len(self.held.treatmentCodes)
    rows = numpy.zeros((count, self.model.coefficients.size))
    rows[:, 0] = 1.0
    rows[:, self.model.columns["treatment"]] = codedColumns([(count, numpy.arange(count))])
    scaled = numpy.linalg.solve(self.model.triangle.T, rows.T)
    return self.model.level + rows @ self.model.coefficients, scaled.T @ scaled


def fitAlphaLattice(
  assessmentCode: str, package: TrialPackage, layout: TrialLayout, observations: list[Observation], missingPlots: MissingPlotPolicy, deviations: Sequence[Deviation] = (),
) -> AlphaLatticeFit:
  if layout.designType is not DesignType.alphaLattice:
    raise AnalysisError(f"analyzeAlphaLattice requires an alpha-lattice, got {layout.designType.value}")
  held = plotsPresent(assessmentCode, package, layout, observations, missingPlots, deviations, "an alpha-lattice")
  try:
    model = fitColumns(held.values, blockColumns(held.plots, layout.replications, layout.incompleteBlocks)
                       | {"treatment": codedColumns([(len(held.treatmentCodes), held.treatmentIndex)])})
  except NotEstimable as error:
    raise AnalysisError(f"assessment '{assessmentCode}' is not estimable with its missing plots: the plots present do not connect every treatment with every other "
                        "through the incomplete blocks") from error
  except AnalysisError as error:
    raise AnalysisError(f"assessment '{assessmentCode}': {error}") from error
  return AlphaLatticeFit(model, held)


def analyzeAlphaLattice(
  assessmentCode: str, package: TrialPackage, layout: TrialLayout, observations: list[Observation], missingPlots: MissingPlotPolicy = MissingPlotPolicy.refuse,
  deviations: Sequence[Deviation] = (),
) -> AnovaResult:
  """Run the intrablock analysis of variance of an alpha-lattice for one numeric assessment."""
  fit = fitAlphaLattice(assessmentCode, package, layout, observations, missingPlots, deviations)
  model, held = fit.model, fit.held
  errorDf = model.errorDegreesOfFreedom
  errorMeanSquare = model.errorSumOfSquares / errorDf
  requireError(assessmentCode, errorMeanSquare)
  means, covariance = fit.means()
  grandMean = float(means.mean())
  rating = package.ratingFor(assessmentCode)
  return AnovaResult(
    assessmentCode=assessmentCode, designType=DesignType.alphaLattice, transform=rating.transform, transformOffset=rating.transformOffset, treatmentCount=len(held.treatmentCodes),
    blockCount=layout.replications, grandMean=grandMean, coefficientOfVariation=coefficientOfVariation(errorMeanSquare, grandMean), errorMeanSquare=errorMeanSquare,
    errorDegreesOfFreedom=errorDf, sumsOfSquares=SumsOfSquares.typeIII,
    table=[
      *[tested(name, model.degreesOfFreedom[name], model.sumsOfSquares[name], errorMeanSquare, errorDf) for name in ("block", "incompleteBlock", "treatment")],
      AnovaSource(source="error", degreesOfFreedom=errorDf, sumOfSquares=model.errorSumOfSquares, meanSquare=errorMeanSquare),
      AnovaSource(source="total", degreesOfFreedom=held.values.size - 1, sumOfSquares=model.totalSumOfSquares),
    ],
    treatmentMeans=[TreatmentMean(treatmentCode=code, mean=float(mean), observationCount=held.countOf(index))
                    for index, (code, mean) in enumerate(zip(held.treatmentCodes, means))],
    meanCovariance=covariance.tolist(), missingPlotPolicy=missingPlots, missingCells=held.missing,
  )
