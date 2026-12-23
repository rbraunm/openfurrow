# SPDX-License-Identifier: Apache-2.0
"""Spatial adjustment of a field trial: the nearest-neighbour covariate of Papadakis (1937), and a trend along and across the rows.

Both are an analysis of covariance on the design's own model. The nearest-neighbour covariate of a plot is the mean of the residuals of the plots touching it,
taken from the analysis without any covariate; a trial whose neighbouring plots agree beyond what the blocks say then has part of its error explained by where
its plots stood. The trend covariates are the position along the rows and across them, and their squares where the field has places enough for a bend.
The adjusted treatment means are the means at the average of every covariate, and the relative efficiency is the error mean square without the adjustment over
the one with it: the number of plots the unadjusted trial would have needed for the precision this one reaches.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from enum import Enum

import numpy
from pydantic import BaseModel, ConfigDict

from openfurrow.analysis.alphaLattice import blockColumns
from openfurrow.analysis.anova import (
  AnalysisError,
  AnovaResult,
  AnovaSource,
  TreatmentMean,
  coefficientOfVariation,
  requireError,
  tested,
)
from openfurrow.analysis.distributions import fDistributionSurvival
from openfurrow.analysis.linearModel import ColumnFit, NotEstimable, adjustedMeans, codedColumns, fitColumns
from openfurrow.analysis.missingPlots import MissingPlotPolicy, SumsOfSquares
from openfurrow.analysis.plotsPresent import PlotsPresent, plotsPresent
from openfurrow.analysis.rowColumn import placeColumns
from openfurrow.schema.assessment import Transform
from openfurrow.schema.deviation import Deviation
from openfurrow.schema.layout import PlotAssignment, TrialLayout
from openfurrow.schema.observation import Observation
from openfurrow.schema.trialPackage import DesignType, TrialPackage


class SpatialMethod(str, Enum):
  """How a report adjusts a trial for where its plots stood."""

  none = "none"
  nearestNeighbour = "nearestNeighbour"
  rowAndColumnTrend = "rowAndColumnTrend"
  separableAR1 = "separableAR1"


class SpatialTerm(BaseModel):
  """One covariate of the adjustment: how much the response moves with it, and whether that move is more than chance."""

  model_config = ConfigDict(extra="forbid")

  name: str
  coefficient: float
  standardError: float
  tStatistic: float
  pValue: float


class SpatialResult(BaseModel):
  """A trial adjusted for where its plots stood: the covariates fitted, the analysis that follows them, and what the adjustment was worth."""

  model_config = ConfigDict(extra="forbid")

  assessmentCode: str
  method: SpatialMethod
  plotCount: int
  terms: list[SpatialTerm]
  analysis: AnovaResult
  errorMeanSquareUnadjusted: float
  errorDegreesOfFreedomUnadjusted: int
  relativeEfficiency: float


_termNames = {SpatialMethod.nearestNeighbour: ("neighbour",), SpatialMethod.rowAndColumnTrend: ("rowLinear", "rowQuadratic", "columnLinear", "columnQuadratic")}


def designColumns(package: TrialPackage, layout: TrialLayout, held: PlotsPresent) -> dict[str, numpy.ndarray]:
  """The columns of the design's own places in the field: what the analysis of variance of that design fits beside its treatments."""
  designType = layout.designType
  if designType.hasStrata:
    raise AnalysisError(f"a {designType.value} design is adjusted for its places by its strata, which this analysis does not fit; it takes a design with one error")
  if designType is DesignType.crd:
    return {}
  if designType is DesignType.latinSquare:
    size = layout.replications
    return {"row": codedColumns([(size, numpy.array([plot.block - 1 for plot in held.plots], dtype=int))]),
            "column": codedColumns([(size, numpy.array([plot.positionInBlock - 1 for plot in held.plots], dtype=int))])}
  if designType is DesignType.alphaLattice:
    return dict(blockColumns(held.plots, layout.replications, layout.incompleteBlocks))
  if designType is DesignType.rowColumn:
    return {name if name == "block" else f"{name}InReplicate": columns for name, columns in placeColumns(held.plots, layout.replications).items()}
  return {"block": codedColumns([(layout.replications, numpy.array([plot.block - 1 for plot in held.plots], dtype=int))])}


def neighbourCovariate(plots: Sequence[PlotAssignment], residuals: numpy.ndarray) -> numpy.ndarray:
  """Each plot's mean of the residuals of the plots touching it along its row and across the rows."""
  at = {(plot.row, plot.column): index for index, plot in enumerate(plots)}
  covariate = numpy.zeros(len(plots))
  for index, plot in enumerate(plots):
    touching = [at[place] for place in ((plot.row - 1, plot.column), (plot.row + 1, plot.column), (plot.row, plot.column - 1), (plot.row, plot.column + 1))
                if place in at]
    if not touching:
      raise AnalysisError(f"plot {plot.plotNumber} at row {plot.row}, column {plot.column} has no plot with a value beside it; "
                          "a nearest-neighbour adjustment compares every plot with the plots touching it")
    covariate[index] = residuals[touching].mean()
  return covariate


def trendColumns(plots: Sequence[PlotAssignment]) -> dict[str, numpy.ndarray]:
  """The position along the rows and across them, and their squares where the field has three places or more that way."""
  held: dict[str, numpy.ndarray] = {}
  for name, places in (("row", [plot.row for plot in plots]), ("column", [plot.column for plot in plots])):
    many = len(set(places))
    if many < 2:
      continue
    low, high = min(places), max(places)
    scaled = (numpy.array(places, dtype=float) - (low + high) / 2.0) / ((high - low) / 2.0)
    held[f"{name}Linear"] = scaled
    if many > 2:
      held[f"{name}Quadratic"] = scaled ** 2
  if not held:
    raise AnalysisError("the plots stand in one row and one column, so there is no trend across the field to fit")
  return {name: (column - column.mean())[:, None] for name, column in held.items()}


def _terms(fit: ColumnFit, names: Sequence[str], errorMeanSquare: float, errorDegreesOfFreedom: int) -> list[SpatialTerm]:
  """Each covariate's slope with the standard error, t and p of the fitted model."""
  held = []
  for name in names:
    place = fit.columns[name].start
    direction = numpy.zeros(fit.coefficients.size)
    direction[place] = 1.0
    standardError = math.sqrt(errorMeanSquare * float((numpy.linalg.solve(fit.triangle.T, direction) ** 2).sum()))
    coefficient = float(fit.coefficients[place])
    statistic = coefficient / standardError
    held.append(SpatialTerm(name=name, coefficient=coefficient, standardError=standardError, tStatistic=statistic,
                            pValue=fDistributionSurvival(statistic ** 2, 1, errorDegreesOfFreedom)))
  return held


def analyzeSpatially(
  assessmentCode: str, package: TrialPackage, layout: TrialLayout, observations: list[Observation], method: SpatialMethod,
  missingPlots: MissingPlotPolicy = MissingPlotPolicy.refuse, deviations: Sequence[Deviation] = (),
) -> SpatialResult:
  """The trial adjusted for where its plots stood, by nearest neighbours or by a trend along and across the rows."""
  if method not in _termNames:
    raise AnalysisError(f"a covariate of the field is 'nearestNeighbour' or 'rowAndColumnTrend', not '{method.value}'")
  held = plotsPresent(assessmentCode, package, layout, observations, missingPlots, deviations, "a spatial adjustment")
  without = [plot.plotNumber for plot in held.plots if plot.row is None or plot.column is None]
  if without:
    raise AnalysisError(f"plots {without[:5]} have no row and column; a spatial adjustment is of the field, so every plot says where it stood")
  places = designColumns(package, layout, held)
  treatments = {"treatment": codedColumns([(len(held.treatmentCodes), held.treatmentIndex)])}
  try:
    plain = fitColumns(held.values, places | treatments)
    covariates = ({"neighbour": neighbourCovariate(held.plots, plain.residuals)[:, None]} if method is SpatialMethod.nearestNeighbour
                  else trendColumns(held.plots))
    covariates = {name: column - column.mean() for name, column in covariates.items()}
    fit = fitColumns(held.values, places | covariates | treatments)
  except NotEstimable as error:
    raise AnalysisError(f"assessment '{assessmentCode}' is not estimable with its missing plots: {error}") from error
  except AnalysisError as error:
    raise AnalysisError(f"assessment '{assessmentCode}': {error}") from error
  errorDf = fit.errorDegreesOfFreedom
  errorMeanSquare = fit.errorSumOfSquares / errorDf
  requireError(assessmentCode, errorMeanSquare)
  means, covariance = adjustedMeans(fit, len(held.treatmentCodes))
  grandMean = float(means.mean())
  rating = package.ratingFor(assessmentCode)
  unadjusted = plain.errorSumOfSquares / plain.errorDegreesOfFreedom
  names = [name for name in _termNames[method] if name in covariates]
  analysis = AnovaResult(
    assessmentCode=assessmentCode, designType=layout.designType, transform=rating.transform, transformOffset=rating.transformOffset,
    treatmentCount=len(held.treatmentCodes), blockCount=layout.replications, grandMean=grandMean,
    coefficientOfVariation=coefficientOfVariation(errorMeanSquare, grandMean), errorMeanSquare=errorMeanSquare, errorDegreesOfFreedom=errorDf,
    sumsOfSquares=SumsOfSquares.typeIII,
    table=[
      *[tested(name, fit.degreesOfFreedom[name], fit.sumsOfSquares[name], errorMeanSquare, errorDf) for name in places],
      tested(method.value, sum(fit.degreesOfFreedom[name] for name in names), sum(fit.sumsOfSquares[name] for name in names), errorMeanSquare, errorDf),
      tested("treatment", fit.degreesOfFreedom["treatment"], fit.sumsOfSquares["treatment"], errorMeanSquare, errorDf),
      AnovaSource(source="error", degreesOfFreedom=errorDf, sumOfSquares=fit.errorSumOfSquares, meanSquare=errorMeanSquare),
      AnovaSource(source="total", degreesOfFreedom=held.values.size - 1, sumOfSquares=fit.totalSumOfSquares),
    ],
    treatmentMeans=[TreatmentMean(treatmentCode=code, mean=float(mean), observationCount=held.countOf(index))
                    for index, (code, mean) in enumerate(zip(held.treatmentCodes, means))],
    meanCovariance=covariance.tolist(), missingPlotPolicy=missingPlots, missingCells=held.missing,
  )
  return SpatialResult(
    assessmentCode=assessmentCode, method=method, plotCount=held.values.size, terms=_terms(fit, names, errorMeanSquare, errorDf), analysis=analysis,
    errorMeanSquareUnadjusted=unadjusted, errorDegreesOfFreedomUnadjusted=plain.errorDegreesOfFreedom, relativeEfficiency=unadjusted / errorMeanSquare,
  )
