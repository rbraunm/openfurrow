# SPDX-License-Identifier: Apache-2.0
"""What the fields and choices of a trial's record are called on its pages, as keys of the message catalog."""

from __future__ import annotations

from enum import Enum

from openfurrow.schema import (
  AssessmentDataType,
  DesignType,
  EfficacyMethod,
  ProductKind,
  Setting,
  SoilMoisture,
  SubsampleRule,
  TargetKind,
  Transform,
  TreatmentRole,
)

_code = "report.treatments.column.code"
_name = "report.treatments.column.name"
_unit = "report.ratings.column.unit"
_reportPrefixOf = {
  "Planting": "report.planting.", "Soil": "report.soil.", "PlotDimensions": "report.plot.",
  "WeatherRecord": "report.weather.column.", "Application": "report.applications.row.", "SoilLayer": "report.soil.layer.",
}
_reportNames = {
  ("TrialMetadata", "title"): "web.form.trial.title",
  ("TrialMetadata", "crop"): "report.field.crop",
  ("TrialMetadata", "season"): "report.field.season",
  ("TrialMetadata", "site"): "report.field.site",
  ("TrialMetadata", "objective"): "report.field.objective",
  ("TrialMetadata", "investigator"): "report.field.investigator",
  ("TrialMetadata", "organization"): "report.field.organization",
  ("TrialMetadata", "year"): "report.field.year",
  ("TrialMetadata", "protocol"): "report.field.protocol",
  ("TrialMetadata", "assessmentKnowledge"): "report.field.assessmentKnowledge",
  ("Soil", "layers"): "report.soil.layers",
  ("ActualDose", "treatmentCode"): "report.actualDoses.column.treatment",
  ("ActualDose", "product"): "report.actualDoses.column.product",
  ("ActualDose", "rate"): "report.actualDoses.column.applied",
  ("ActualDose", "notes"): "report.actualDoses.column.notes",
  ("Application", "actualDoses"): "report.actualDoses.heading",
  ("DesignSpecification", "fieldMap"): "report.design.fieldMap",
  ("SiteDetails", "address"): "report.site.address",
  ("SiteDetails", "country"): "report.site.country",
  ("SiteDetails", "elevation"): "report.site.elevation",
  ("SiteDetails", "setting"): "report.site.setting",
  ("SiteDetails", "exposure"): "report.site.exposure",
  ("SiteDetails", "slope"): "report.site.slope",
  ("Target", "targetCode"): _code,
  ("Target", "name"): _name,
  ("Target", "kind"): "report.targets.column.kind",
  ("Target", "scientificName"): "report.targets.column.scientificName",
  ("Target", "eppoCode"): "report.targets.column.eppoCode",
  ("Application", "applicationCode"): _code,
  ("Treatment", "treatmentCode"): _code,
  ("Treatment", "name"): _name,
  ("Treatment", "role"): "report.treatments.column.role",
  ("TreatmentLine", "product"): "report.treatments.column.product",
  ("TreatmentLine", "kind"): "report.treatments.column.kind",
  ("TreatmentLine", "formulationType"): "report.treatments.column.formulation",
  ("TreatmentLine", "activeSubstances"): "report.treatments.column.activeSubstances",
  ("TreatmentLine", "rate"): "report.treatments.column.rate",
  ("TreatmentLine", "applicationCodes"): "report.treatments.column.applications",
  ("ActiveSubstance", "name"): _name,
  ("Product", "name"): "report.treatments.column.product",
  ("Product", "kind"): "report.treatments.column.kind",
  ("Product", "formulationType"): "report.treatments.column.formulation",
  ("Product", "activeSubstances"): "report.treatments.column.activeSubstances",
  ("Product", "notes"): "report.assessments.column.notes",
  ("LabelRate", "crop"): "report.field.crop",
  ("LabelRate", "target"): "report.ratings.column.target",
  ("LabelRate", "notes"): "report.assessments.column.notes",
  ("Quantity", "value"): "web.entry.column.value",
  ("Quantity", "unit"): _unit,
  ("Factor", "factorCode"): _code,
  ("Factor", "name"): _name,
  ("FactorLevel", "levelCode"): _code,
  ("FactorLevel", "name"): _name,
  ("DesignSpecification", "designType"): "report.design.design",
  ("DesignSpecification", "incompleteBlocks"): "report.design.incompleteBlocks",
  ("DesignSpecification", "rowsInReplicate"): "report.design.rowsInReplicate",
  ("DesignSpecification", "replicatedEntries"): "report.design.replicatedEntries",
  ("DesignSpecification", "replications"): "web.form.replications",
  ("DesignSpecification", "randomizationSeed"): "report.design.seed",
  ("DesignSpecification", "mainPlotFactor"): "report.design.mainPlotFactor",
  ("DesignSpecification", "subPlotFactor"): "report.design.subPlotFactor",
  ("DesignSpecification", "checkArrangement"): "report.checks.heading",
  ("Rating", "ratingCode"): _code,
  ("Rating", "name"): _name,
  ("Rating", "ratingType"): "report.ratings.column.type",
  ("Rating", "partRated"): "report.ratings.column.partRated",
  ("Rating", "method"): "report.ratings.column.method",
  ("Rating", "targetCode"): "report.ratings.column.target",
  ("Rating", "dataType"): "web.form.column.dataType",
  ("Rating", "unit"): _unit,
  ("Rating", "minValue"): "web.form.column.minValue",
  ("Rating", "maxValue"): "web.form.column.maxValue",
  ("Rating", "scoreMeanings"): "report.ratings.column.scoreMeanings",
  ("Rating", "allowedValues"): "web.form.column.categories",
  ("Rating", "transform"): "report.ratings.column.transform",
  ("Assessment", "assessmentCode"): _code,
  ("Assessment", "ratingCode"): "report.assessments.column.rating",
  ("Assessment", "timing"): "report.assessments.column.timing",
  ("Assessment", "date"): "report.assessments.column.date",
  ("Assessment", "cropStage"): "report.assessments.column.cropStage",
  ("Assessment", "targetStage"): "report.assessments.column.targetStage",
  ("Assessment", "assessedBy"): "report.assessments.column.assessedBy",
  ("Assessment", "sampleSize"): "report.assessments.column.sampleSize",
  ("Assessment", "notes"): "report.assessments.column.notes",
  ("Assessment", "instrumentCode"): "web.record.label.Assessment.instrumentCode",
  ("Assessment", "efficacy"): "report.checks.column.efficacy",
  ("Contrast", "contrastCode"): _code,
  ("Contrast", "name"): "report.contrasts.column.question",
  ("Contrast", "terms"): "report.contrasts.column.terms",
  ("ContrastTerm", "treatmentCode"): "report.means.column.treatment",
  ("ContrastTerm", "coefficient"): "report.contrasts.column.coefficient",
  ("Efficacy", "method"): "report.ratings.column.method",
}
_reportChoices: dict[type[Enum], str] = {
  TreatmentRole: "report.treatments.role.",
  ProductKind: "report.treatments.kind.",
  SoilMoisture: "report.applications.soilMoisture.",
  Setting: "report.site.setting.",
  TargetKind: "report.targets.kind.",
  AssessmentDataType: "web.form.dataType.",
  SubsampleRule: "web.entry.subsampleRule.",
  EfficacyMethod: "report.checks.efficacyMethod.",
  DesignType: "report.design.",
}
_reportChoiceNames = {
  (Transform, "sqrt"): "report.scale.sqrt",
  (Transform, "log"): "report.scale.log",
  (Transform, "log10"): "report.scale.log10",
  (Transform, "arcsinSqrt"): "report.scale.arcsinSqrt",
  (Transform, "logit"): "report.scale.logit",
}


_helped = frozenset({("Rating", "allowedValues"), ("Rating", "scoreMeanings"), ("Target", "eppoCode"), ("Planting", "cropEPPOCode"),
                     ("Calculation", "formula"), ("YieldFromPlot", "harvestedArea"), ("YieldFromPlot", "standardMoisture"), ("YieldFromPlot", "bushelWeight"), ("Whole", "number"),
                     ("OntologyTerm", "identifier"), ("Assessment", "analysed")})


def helpKey(model: str, setting: str) -> str | None:
  """The catalog key of what a field's form says about how it is written; None for a field that needs no word."""
  return f"web.record.help.{model}.{setting}" if (model, setting) in _helped else None


def labelKey(model: str, setting: str) -> str:
  """The catalog key of a field's name."""
  if (model, setting) in _reportNames:
    return _reportNames[(model, setting)]
  if model in _reportPrefixOf:
    return f"{_reportPrefixOf[model]}{setting}"
  return f"web.record.label.{model}.{setting}"


def choiceKey(enumeration: type[Enum], value: str) -> str:
  """The catalog key of one of an enumeration's values."""
  if (enumeration, value) in _reportChoiceNames:
    return _reportChoiceNames[(enumeration, value)]
  if enumeration in _reportChoices:
    return f"{_reportChoices[enumeration]}{value}"
  return f"web.record.choice.{enumeration.__name__}.{value}"
