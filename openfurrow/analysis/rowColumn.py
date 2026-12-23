# SPDX-License-Identifier: Apache-2.0
"""Analysis of a resolvable row-column design: each treatment's mean adjusted for the replication, the row it stood in and the column it stood in."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy

from openfurrow.analysis.anova import AnalysisError, AnovaResult, AnovaSource, TreatmentMean, coefficientOfVariation, requireError, tested
from openfurrow.analysis.linearModel import ColumnFit, NotEstimable, adjustedMeans, codedColumns, fitColumns
from openfurrow.analysis.missingPlots import MissingPlotPolicy, SumsOfSquares
from openfurrow.analysis.plotsPresent import PlotsPresent, plotsPresent
from openfurrow.schema.deviation import Deviation
from openfurrow.schema.layout import PlotAssignment, TrialLayout
from openfurrow.schema.observation import Observation
from openfurrow.schema.trialPackage import DesignType, TrialPackage


def placesInReplicate(plots: Sequence[PlotAssignment]) -> tuple[list[int], list[int]]:
  """Each plot's row and column counted from the first of its own replication, so that a layout laid out anywhere in the field is read the same."""
  lowest: dict[int, tuple[int, int]] = {}
  for plot in plots:
    if plot.row is None or plot.column is None:
      raise AnalysisError(f"plot {plot.plotNumber} has no row and column; a row-column design is analysed by where its plots stood")
    row, column = lowest.get(plot.block, (plot.row, plot.column))
    lowest[plot.block] = (min(row, plot.row), min(column, plot.column))
  return ([plot.row - lowest[plot.block][0] for plot in plots], [plot.column - lowest[plot.block][1] for plot in plots])


def placeColumns(plots: Sequence[PlotAssignment], replications: int) -> dict[str, numpy.ndarray]:
  """The columns of the replications, and of the rows and the columns within each of them; both sum to 0 in every replication."""
  rows, columns = placesInReplicate(plots)
  inReplicate = numpy.array([plot.block - 1 for plot in plots], dtype=int)
  held = {"block": codedColumns([(replications, inReplicate)])}
  for name, places in (("row", rows), ("column", columns)):
    many = max(places) + 1
    if many < 2:
      raise AnalysisError(f"the plots present stand in one {name} of their replication; a row-column design is analysed by both")
    within = codedColumns([(many, numpy.array(places, dtype=int))])
    held[name] = numpy.hstack([within * (inReplicate == replication)[:, None] for replication in range(replications)])
  return held


@dataclass(frozen=True)
class RowColumnFit:
  model: ColumnFit
  held: PlotsPresent


def fitRowColumn(
  assessmentCode: str, package: TrialPackage, layout: TrialLayout, observations: list[Observation], missingPlots: MissingPlotPolicy,
  deviations: Sequence[Deviation] = (),
) -> RowColumnFit:
  if layout.designType is not DesignType.rowColumn:
    raise AnalysisError(f"analyzeRowColumn requires a row-column design, got {layout.designType.value}")
  held = plotsPresent(assessmentCode, package, layout, observations, missingPlots, deviations, "a row-column design")
  try:
    model = fitColumns(held.values, placeColumns(held.plots, layout.replications)
                       | {"treatment": codedColumns([(len(held.treatmentCodes), held.treatmentIndex)])})
  except NotEstimable as error:
    raise AnalysisError(f"assessment '{assessmentCode}' is not estimable with its missing plots: the plots present do not connect every treatment with every other "
                        "through the rows and columns they stood in") from error
  except AnalysisError as error:
    raise AnalysisError(f"assessment '{assessmentCode}': {error}") from error
  return RowColumnFit(model, held)


def analyzeRowColumn(
  assessmentCode: str, package: TrialPackage, layout: TrialLayout, observations: list[Observation], missingPlots: MissingPlotPolicy = MissingPlotPolicy.refuse,
  deviations: Sequence[Deviation] = (),
) -> AnovaResult:
  """The analysis of variance of a row-column design for one numeric assessment, each term adjusted for all the others."""
  fit = fitRowColumn(assessmentCode, package, layout, observations, missingPlots, deviations)
  model, held = fit.model, fit.held
  errorDf = model.errorDegreesOfFreedom
  errorMeanSquare = model.errorSumOfSquares / errorDf
  requireError(assessmentCode, errorMeanSquare)
  means, covariance = adjustedMeans(model, len(held.treatmentCodes))
  grandMean = float(means.mean())
  rating = package.ratingFor(assessmentCode)
  return AnovaResult(
    assessmentCode=assessmentCode, designType=DesignType.rowColumn, transform=rating.transform, transformOffset=rating.transformOffset,
    treatmentCount=len(held.treatmentCodes), blockCount=layout.replications, grandMean=grandMean,
    coefficientOfVariation=coefficientOfVariation(errorMeanSquare, grandMean), errorMeanSquare=errorMeanSquare, errorDegreesOfFreedom=errorDf,
    sumsOfSquares=SumsOfSquares.typeIII,
    table=[
      *[tested(source, model.degreesOfFreedom[name], model.sumsOfSquares[name], errorMeanSquare, errorDf) for name, source in
        (("block", "block"), ("row", "rowInReplicate"), ("column", "columnInReplicate"), ("treatment", "treatment"))],
      AnovaSource(source="error", degreesOfFreedom=errorDf, sumOfSquares=model.errorSumOfSquares, meanSquare=errorMeanSquare),
      AnovaSource(source="total", degreesOfFreedom=held.values.size - 1, sumOfSquares=model.totalSumOfSquares),
    ],
    treatmentMeans=[TreatmentMean(treatmentCode=code, mean=float(mean), observationCount=held.countOf(index))
                    for index, (code, mean) in enumerate(zip(held.treatmentCodes, means))],
    meanCovariance=covariance.tolist(), missingPlotPolicy=missingPlots, missingCells=held.missing,
  )
