# SPDX-License-Identifier: Apache-2.0
"""Analysis: native statistics for trial data."""

from openfurrow.analysis.anova import (
  AnalysisError,
  AnovaResult,
  AnovaSource,
  TreatmentMean,
  differenceStandardError,
  meanStandardError,
)
from openfurrow.analysis.checks import (
  CheckPair,
  PairedComparison,
  PlotEfficacy,
  analyzeEfficacy,
  analyzeHalves,
  checkPairs,
  compareWithChecks,
  plotEfficacies,
)
from openfurrow.analysis.factorial import (
  FactorialResult,
  analyzeFactorial,
  factorialInteractionComparisons,
  separateFactorialMeans,
)
from openfurrow.analysis.acrossTrials import CombinedResult, Environments, TrialInputs, analyzeAcrossTrials
from openfurrow.analysis.oneFactor import analyzeTreatments
from openfurrow.analysis.generalized import CountModel, GeneralizedResult, analyzeGeneralized
from openfurrow.analysis.alphaLattice import analyzeAlphaLattice
from openfurrow.analysis.augmentedBlocks import analyzeAugmentedBlocks
from openfurrow.analysis.latinSquare import analyzeLatinSquare
from openfurrow.analysis.contrasts import ContrastResult, estimateContrasts
from openfurrow.analysis.correlations import CorrelationResult, CorrelationTables, analyzeCorrelations
from openfurrow.analysis.crd import analyzeCrd
from openfurrow.analysis.doseResponse import DoseResponse, DoseResponseResult, analyzeDoseResponse, doseSeriesOf
from openfurrow.analysis.quantal import QuantalLink, QuantalResult, analyzeQuantal
from openfurrow.analysis.stability import StabilityAnalysis, StabilityResult, analyzeStability
from openfurrow.analysis.dunnett import (
  CheckComparison,
  DunnettResult,
  compareWithControl,
  dunnettCdf,
  dunnettQuantile,
)
from openfurrow.analysis.diagnostics import (
  Assumptions,
  DiagnosticOutcome,
  assessAssumptions,
)
from openfurrow.analysis.missingPlots import (
  ExcludingDeviation,
  MissingCell,
  MissingHandling,
  MissingPlotEstimation,
  MissingPlotPolicy,
  SumsOfSquares,
)
from openfurrow.analysis.overTime import OverTimeResult, analyzeOverTime, areaCode, areaUnderCurve, seriesOf
from openfurrow.analysis.planning import PlannedDesign, PlannedReplications, ReplicationPlan, ReplicationQuestion, planReplications
from openfurrow.analysis.homogeneity import EqualVarianceTest
from openfurrow.analysis.randomBlocks import BlockEffects, RandomBlocksResult, analyzeRandomBlocks
from openfurrow.analysis.ranks import RankResult, RankTests, analyzeRanks
from openfurrow.analysis.partialReplication import analyzePartiallyReplicated
from openfurrow.analysis.rcbd import analyzeRcbd
from openfurrow.analysis.rowColumn import analyzeRowColumn
from openfurrow.analysis.separable import SeparableMean, SeparableResult, analyzeSeparableAR1
from openfurrow.analysis.spatial import SpatialMethod, SpatialResult, SpatialTerm, analyzeSpatially
from openfurrow.analysis.valueSummary import ValueSummary, summarizeValues
from openfurrow.analysis.splitPlot import (
  FactorSeparation,
  LevelGroup,
  LevelMean,
  InteractionComparisons,
  CriticalDifference,
  SplitPlotResult,
  analyzeSplitPlot,
  splitPlotInteractionComparisons,
  weightedCriticalT,
  separateFactorMeans,
)
from openfurrow.analysis.meanSeparation import (
  MeanComparison,
  MeanSeparation,
  PairComparison,
  TreatmentGroup,
  methodKeyFor,
  separateMeans,
)

__all__ = [
  "AnalysisError",
  "AnovaResult",
  "AnovaSource",
  "CheckComparison",
  "Assumptions",
  "CheckPair",
  "DiagnosticOutcome",
  "DunnettResult",
  "ExcludingDeviation",
  "FactorialResult",
  "InteractionComparisons",
  "CriticalDifference",
  "FactorSeparation",
  "LevelGroup",
  "LevelMean",
  "MeanComparison",
  "MeanSeparation",
  "MissingCell",
  "MissingHandling",
  "MissingPlotEstimation",
  "MissingPlotPolicy",
  "PairComparison",
  "PairedComparison",
  "PlotEfficacy",
  "SplitPlotResult",
  "SumsOfSquares",
  "TreatmentGroup",
  "TreatmentMean",
  "analyzeCrd",
  "analyzeAlphaLattice",
  "analyzeAugmentedBlocks",
  "analyzeLatinSquare",
  "analyzePartiallyReplicated",
  "analyzeRowColumn",
  "analyzeSeparableAR1",
  "analyzeSpatially",
  "SeparableMean",
  "SeparableResult",
  "SpatialMethod",
  "SpatialResult",
  "SpatialTerm",
  "analyzeTreatments",
  "CombinedResult",
  "Environments",
  "TrialInputs",
  "analyzeAcrossTrials",
  "analyzeEfficacy",
  "analyzeFactorial",
  "factorialInteractionComparisons",
  "analyzeHalves",
  "analyzeRcbd",
  "analyzeSplitPlot",
  "assessAssumptions",
  "BlockEffects",
  "EqualVarianceTest",
  "ContrastResult",
  "RandomBlocksResult",
  "analyzeRandomBlocks",
  "CountModel",
  "GeneralizedResult",
  "analyzeGeneralized",
  "DoseResponse",
  "DoseResponseResult",
  "QuantalLink",
  "QuantalResult",
  "StabilityAnalysis",
  "StabilityResult",
  "analyzeDoseResponse",
  "analyzeQuantal",
  "analyzeStability",
  "doseSeriesOf",
  "PlannedDesign",
  "PlannedReplications",
  "ReplicationPlan",
  "ReplicationQuestion",
  "planReplications",
  "ValueSummary",
  "summarizeValues",
  "CorrelationResult",
  "CorrelationTables",
  "analyzeCorrelations",
  "RankResult",
  "RankTests",
  "analyzeRanks",
  "OverTimeResult",
  "analyzeOverTime",
  "areaCode",
  "areaUnderCurve",
  "seriesOf",
  "estimateContrasts",
  "checkPairs",
  "compareWithChecks",
  "compareWithControl",
  "differenceStandardError",
  "dunnettCdf",
  "dunnettQuantile",
  "meanStandardError",
  "methodKeyFor",
  "plotEfficacies",
  "separateFactorMeans",
  "separateFactorialMeans",
  "separateMeans",
  "splitPlotInteractionComparisons",
  "weightedCriticalT",
]
