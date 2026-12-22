# SPDX-License-Identifier: Apache-2.0
"""Analysis of variance of a Latin square: rows, columns and treatments, each clear of the others."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy

from openfurrow.analysis.anova import (
  AnalysisError,
  AnovaResult,
  AnovaSource,
  TreatmentMean,
  coefficientOfVariation,
  exclusionsFor,
  missingValuesError,
  numericRating,
  onAnalysedScale,
  requireError,
  tested,
  withoutExcluded,
)
from openfurrow.analysis.linearModel import ModelFactor, ModelFit, fitModel
from openfurrow.analysis.missingPlots import MissingCell, MissingHandling, MissingPlotPolicy, SumsOfSquares
from openfurrow.analysis.subsamples import plotValues
from openfurrow.schema.deviation import Deviation
from openfurrow.schema.layout import TrialLayout
from openfurrow.schema.observation import Observation
from openfurrow.schema.trialPackage import DesignType, TrialPackage

terms = (("row",), ("column",), ("treatment",))


@dataclass(frozen=True)
class LatinSquareFit:
  """The fitted square: its model, the values in it by treatment, and the plots without one."""

  model: ModelFit
  treatmentCodes: list[str]
  values: numpy.ndarray
  treatmentIndex: numpy.ndarray
  rowIndex: numpy.ndarray
  columnIndex: numpy.ndarray
  missing: list[MissingCell]


def fitLatinSquare(
  assessmentCode: str, package: TrialPackage, layout: TrialLayout, observations: list[Observation],
  missingPlots: MissingPlotPolicy, deviations: Sequence[Deviation] = (),
) -> LatinSquareFit:
  if layout.designType is not DesignType.latinSquare:
    raise AnalysisError(f"analyzeLatinSquare requires a Latin square, got {layout.designType.value}")
  rating = numericRating(assessmentCode, package, "the ANOVA")
  codes = package.analysedTreatmentCodes(assessmentCode)
  excludedBy = exclusionsFor(assessmentCode, package, layout, deviations)
  recorded = {plotNumber: float(value) for plotNumber, value in plotValues(
    assessmentCode, package, withoutExcluded(assessmentCode, observations, excludedBy)).items() if value is not None}
  plots = [plot for plot in sorted(layout.plots, key=lambda plot: plot.plotNumber) if plot.treatmentCode in codes]
  absent = [plot for plot in plots if plot.plotNumber not in recorded]
  if absent and missingPlots is not MissingPlotPolicy.leastSquares:
    why = ("the ANOVA requires every plot while the setting analysis.missingPlots is 'refuse'" if missingPlots is MissingPlotPolicy.refuse
           else "the setting analysis.missingPlots is 'estimate', and Yates' estimates are used for tables of blocks and treatments; "
                "'leastSquares' analyses a Latin square without them")
    raise missingValuesError(assessmentCode, [(plot.plotNumber, plot.treatmentCode, plot.block) for plot in absent], why, excludedBy)
  present = [plot for plot in plots if plot.plotNumber in recorded]
  values = numpy.array(onAnalysedScale(assessmentCode, rating, [recorded[plot.plotNumber] for plot in present]), dtype=float)
  size = layout.replications
  treatmentIndex = numpy.array([codes.index(plot.treatmentCode) for plot in present], dtype=int)
  rowIndex, columnIndex = numpy.array([(plot.block - 1, plot.positionInBlock - 1) for plot in present], dtype=int).reshape(-1, 2).T
  try:
    model = fitModel(values, [
      ModelFactor("row", size, rowIndex),
      ModelFactor("column", size, columnIndex),
      ModelFactor("treatment", len(codes), treatmentIndex),
    ], terms)
  except AnalysisError as error:
    raise AnalysisError(f"assessment '{assessmentCode}' is {error}") from error
  return LatinSquareFit(model, codes, values, treatmentIndex, rowIndex, columnIndex, [
    MissingCell(plotNumber=plot.plotNumber, treatmentCode=plot.treatmentCode, block=plot.block, handling=MissingHandling.leftOut,
                excludedBy=excludedBy.get(plot.plotNumber, [])) for plot in absent])


def analyzeLatinSquare(
  assessmentCode: str, package: TrialPackage, layout: TrialLayout, observations: list[Observation],
  missingPlots: MissingPlotPolicy = MissingPlotPolicy.refuse, deviations: Sequence[Deviation] = (),
) -> AnovaResult:
  """Run the ANOVA of a Latin square for one numeric assessment."""
  fit = fitLatinSquare(assessmentCode, package, layout, observations, missingPlots, deviations)
  model = fit.model
  errorDf = model.errorDegreesOfFreedom
  errorMeanSquare = model.errorSumOfSquares / errorDf
  requireError(assessmentCode, errorMeanSquare)
  _, means, covariance = model.meansOf(("treatment",))
  counts = [int((fit.treatmentIndex == index).sum()) for index in range(len(fit.treatmentCodes))]
  whole = fit.values.size == layout.replications ** 2
  if whole:
    means = [fit.values[fit.treatmentIndex == index].mean() for index in range(len(counts))]
  grandMean = float(numpy.mean(means))
  rating = package.ratingFor(assessmentCode)
  return AnovaResult(
    assessmentCode=assessmentCode, designType=DesignType.latinSquare, transform=rating.transform, transformOffset=rating.transformOffset,
    treatmentCount=len(counts), blockCount=layout.replications, grandMean=grandMean,
    coefficientOfVariation=coefficientOfVariation(errorMeanSquare, grandMean), errorMeanSquare=errorMeanSquare,
    errorDegreesOfFreedom=errorDf, sumsOfSquares=SumsOfSquares.balanced if whole else SumsOfSquares.typeIII,
    table=[
      *[tested(term[0], model.degreesOfFreedom[term], model.sumsOfSquares[term], errorMeanSquare, errorDf) for term in terms],
      AnovaSource(source="error", degreesOfFreedom=errorDf, sumOfSquares=model.errorSumOfSquares, meanSquare=errorMeanSquare),
      AnovaSource(source="total", degreesOfFreedom=fit.values.size - 1, sumOfSquares=model.totalSumOfSquares),
    ],
    treatmentMeans=[TreatmentMean(treatmentCode=code, mean=float(mean), observationCount=count)
                    for code, mean, count in zip(fit.treatmentCodes, means, counts)],
    meanCovariance=covariance.tolist(), missingPlotPolicy=missingPlots, missingCells=fit.missing,
  )
