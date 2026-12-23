# SPDX-License-Identifier: Apache-2.0
"""Pydantic models for the OpenFurrow trial package (import/export boundary)."""

from openfurrow.schema.application import Application, SoilMoisture
from openfurrow.schema.assessment import (
  Assessment,
  AssessmentDataType,
  Efficacy,
  EfficacyMethod,
  MeasurementKind,
  Rating,
  Transform,
  SubsampleRule,
  Subsamples,
  UntreatedCheck,
  Whole,
)
from openfurrow.schema.calculation import Calculation, YieldFromPlot
from openfurrow.schema.contrast import Contrast, ContrastTerm
from openfurrow.schema.deviation import (
  AnalysisConsequence,
  Deviation,
  DeviationError,
  DeviationExtent,
  DeviationFacts,
  DeviationKind,
  Withdrawal,
)
from openfurrow.schema.document import (
  TrialDocument,
  canonicalBytes,
  contentHash,
)
from openfurrow.schema.factor import Factor, FactorLevel
from openfurrow.schema.layout import (
  CheckPlot,
  PlotAssignment,
  TrialLayout,
)
from openfurrow.schema.observation import Observation
from openfurrow.schema.ontology import Ontology, OntologyTerm
from openfurrow.schema.plotNote import PlotNote, PlotNoteError, PlotNoteFacts, notesByPlot
from openfurrow.schema.sample import Sample, SampleError, Submission
from openfurrow.schema.quantity import Quantity
from openfurrow.schema.site import PlotDimensions, Setting, SiteDetails
from openfurrow.schema.target import Target, TargetKind
from openfurrow.schema.trialConditions import Planting, Soil, WeatherRecord
from openfurrow.schema.treatment import (
  ActiveSubstance,
  ProductKind,
  RateBasis,
  Treatment,
  TreatmentLine,
  TreatmentRole,
)
from openfurrow.schema.trialPackage import (
  CheckArrangement,
  DesignSpecification,
  DesignType,
  RandomizationMethod,
  TrialMetadata,
  TrialPackage,
)

__all__ = [
  "ActiveSubstance",
  "AnalysisConsequence",
  "Application",
  "Assessment",
  "AssessmentDataType",
  "Calculation",
  "CheckArrangement",
  "CheckPlot",
  "Efficacy",
  "EfficacyMethod",
  "DesignSpecification",
  "DesignType",
  "Contrast",
  "ContrastTerm",
  "Deviation",
  "DeviationError",
  "DeviationExtent",
  "DeviationFacts",
  "DeviationKind",
  "Factor",
  "FactorLevel",
  "MeasurementKind",
  "Observation",
  "Ontology",
  "OntologyTerm",
  "Planting",
  "PlotDimensions",
  "PlotAssignment",
  "PlotNote",
  "PlotNoteError",
  "PlotNoteFacts",
  "Sample",
  "SampleError",
  "Submission",
  "ProductKind",
  "Quantity",
  "RandomizationMethod",
  "RateBasis",
  "Rating",
  "Soil",
  "Setting",
  "SiteDetails",
  "SoilMoisture",
  "Target",
  "TargetKind",
  "Transform",
  "SubsampleRule",
  "Subsamples",
  "UntreatedCheck",
  "Treatment",
  "TreatmentLine",
  "TreatmentRole",
  "TrialDocument",
  "TrialLayout",
  "TrialMetadata",
  "TrialPackage",
  "WeatherRecord",
  "Whole",
  "YieldFromPlot",
  "Withdrawal",
  "canonicalBytes",
  "contentHash",
  "notesByPlot",
]
