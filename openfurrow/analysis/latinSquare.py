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
  requireError,
  tested,
)
from openfurrow.analysis.linearModel import ModelFactor, ModelFit, fitModel
from openfurrow.analysis.missingPlots import MissingCell, MissingPlotPolicy, SumsOfSquares
from openfurrow.analysis.plotsPresent import plotsPresent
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
  held = plotsPresent(assessmentCode, package, layout, observations, missingPlots, deviations, "a Latin square")
  size = layout.replications
  rowIndex, columnIndex = numpy.array([(plot.block - 1, plot.positionInBlock - 1) for plot in held.plots], dtype=int).reshape(-1, 2).T
  try:
    model = fitModel(held.values, [
      ModelFactor("row", size, rowIndex),
      ModelFactor("column", size, columnIndex),
      ModelFactor("treatment", len(held.treatmentCodes), held.treatmentIndex),
    ], terms)
  except AnalysisError as error:
    raise AnalysisError(f"assessment '{assessmentCode}' is {error}") from error
  return LatinSquareFit(model, held.treatmentCodes, held.values, held.treatmentIndex, rowIndex, columnIndex, held.missing)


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
