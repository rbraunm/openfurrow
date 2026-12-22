# SPDX-License-Identifier: Apache-2.0
"""A trial after MIAPPE 1.2, the minimum information about a plant phenotyping experiment, in the sheets and columns of its official template.

https://github.com/MIAPPE/MIAPPE, tag v1.2. What the checklist requires and the trial does not record is named, never left blank.
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from openfurrow.interop.workbook import Sheet, workbookBytes
from openfurrow.schema.document import TrialDocument
from openfurrow.schema.quantity import Quantity
from openfurrow.schema.site import Setting
from openfurrow.schema.trialPackage import DesignType

if TYPE_CHECKING:
  from openfurrow.interop.dataset import DatasetFacts

miappeVersion = "1.2"
notRecorded = "Unreported"

columns = {
  "Investigation": ("investigationId", "investigationTitle", "investigationDescription", "submissionDate", "publicReleaseDate", "license", "miappeVersion",
                    "associatedPublication"),
  "Study": ("studyId", "studyTitle", "studyDescription", "studyStartDate", "studyEndDate", "contactInst", "locationCountry", "siteName", "locationLatitude",
            "locationLongitude", "locationAltitude", "expeDesignDesc", "expeDesignType", "obsUnitLevelHierarchy", "obsUnitDesc", "growthFacilityDesc", "growthFacilityType",
            "culturalPractice", "expeDesignMap"),
  "Person": ("studyId", "personName", "personEmail", "personId", "personRole", "personAffiliation"),
  "Data file": ("studyId", "dataFileLink", "dataFileDesc", "dataFileVersion"),
  "Biological Material": ("studyId", "biologicalMaterialId", "biologicalMaterialExtId", "organism", "genus", "species", "infraspecificName", "biologicalMaterialLatitude",
                          "biologicalMaterialLongitude", "biologicalMaterialAltitude", "biologicalMaterialCoordUncertainty", "biologicalMaterialPreprocessing", "materialSourceId",
                          "materialSourceDoi", "materialSourceAccNumber", "materialSourceAccName", "materialSourceInstCode", "materialSourceInstName", "materialSourceOtherIds",
                          "materialSourceLatitude", "materialSourceLongitude", "materialSourceAltitude", "materialSourceCoordUncertainty", "materialSourceDesc"),
  "Environment": ("studyId", "envParam", "envParamValue"),
  "Experimental Factor": ("studyId", "expeFactorType", "expeFactorDesc", "expeFactorValues"),
  "Event": ("studyId", "obsUnitId", "eventType", "eventAccNumber", "eventDesc", "eventDate"),
  "Observation Unit": ("studyId", "biologicalMaterialId", "obsUnitId", "obsUnitType", "externalId", "spatialDistribution", "obsUnitFactorValue"),
  "Sample": ("obsUnitId", "sampleId", "developmentStage", "anatomicalEntity", "sampleDesc", "collectionDate", "externalId"),
  "Observed Variable": ("studyId", "variableId", "variableName", "variableAccNumber", "traitName", "traitEntity", "traitEntityAccessionNumber", "traitCharacteristic",
                        "traitCharacteristicAccessionNumber", "traitAccNumber", "methodName", "methodAccNumber", "methodDesc", "methodRef", "scaleName", "scaleAccNumber",
                        "timeScale"),
}
# What the checklist asks for once in every row of a sheet.
required = {
  "Investigation": ("investigationTitle", "miappeVersion"),
  "Study": ("studyTitle", "studyStartDate", "contactInst", "locationCountry", "siteName", "expeDesignDesc", "obsUnitDesc", "growthFacilityDesc"),
  "Person": ("personName", "personRole", "personAffiliation"), "Data file": ("dataFileLink", "dataFileDesc"), "Biological Material": ("biologicalMaterialId", "organism"),
  "Environment": ("envParam", "envParamValue"), "Experimental Factor": ("expeFactorType", "expeFactorValues"), "Event": ("eventType", "eventDate"),
  "Observation Unit": ("obsUnitId", "obsUnitType"), "Sample": ("sampleId", "anatomicalEntity", "collectionDate"),
  "Observed Variable": ("variableId", "traitName", "methodName", "scaleName"),
}
_recordedAt = {
  "studyStartDate": "the sowing date (Planting), or the day of an application or assessment", "contactInst": "Organization (Trial details)",
  "locationCountry": "Country (Site and plot dimensions)", "siteName": "Site (Trial details)", "growthFacilityDesc": "Setting (Site and plot dimensions)",
  "personName": "Investigator (Trial details)", "personAffiliation": "Organization (Trial details)", "organism": "EPPO code of the crop (Planting)",
  "eventDate": "the day of the application", "methodName": "Method (Ratings)", "scaleName": "Unit (Ratings)",
}
_facility = {Setting.field: "field", Setting.glasshouse: "glasshouse", Setting.growthChamber: "growth chamber", Setting.other: "other"}
_design = {
  DesignType.rcbd: "Randomized complete block design", DesignType.crd: "Completely randomized design", DesignType.splitPlot: "Split-plot design in complete blocks",
  DesignType.latinSquare: "Latin square", DesignType.stripPlot: "Strip-plot design in complete blocks",
}


@dataclass
class Miappe:
  """The rows of each sheet, and what is missing: the sheet, the field, which row it is of, and where a trial records it."""

  rows: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
  missing: list[tuple[str, str, str, str]] = field(default_factory=list)


def _said(quantity: Quantity | None) -> str | None:
  return None if quantity is None else f"{quantity.value:g} {quantity.unit}"


def _sentence(*parts: tuple[str, Any]) -> str | None:
  return "; ".join(f"{name}: {value}" for name, value in parts if value is not None) or None


def _study(document: TrialDocument, closedOn: datetime.date | None) -> dict[str, Any]:
  package = document.package
  trial, design, site, planting, soil = package.trial, package.design, package.siteDetails, package.planting, package.soil
  days = [day for day in (planting and planting.sowingDate, *(one.date for one in package.applications), *(one.date for one in package.assessments)) if day]
  plotCount, size = len(document.layout) + len(document.checkPlots), design.plotDimensions
  layers = {DesignType.crd: "plot", DesignType.splitPlot: "block>main plot>plot", DesignType.stripPlot: "block>strip>plot", DesignType.latinSquare: "row>plot"}.get(design.designType, "block>plot")
  counts = [one.subsamples.count for one in package.assessments if one.subsamples is not None]
  return {
    "studyId": trial.trialCode, "studyTitle": trial.title, "studyDescription": trial.objective, "studyStartDate": min(days, default=None),
    "studyEndDate": closedOn or max(days, default=None), "contactInst": trial.organization, "locationCountry": site and site.country, "siteName": trial.site,
    "locationLatitude": site and site.latitude, "locationLongitude": site and site.longitude, "locationAltitude": site and _said(site.elevation),
    "expeDesignDesc": f"{_design[design.designType]}: {len(package.treatments)} treatments, {design.replications} replications, {plotCount} plots"
                      + (f"; randomized by {design.randomizationMethod.value} from seed {design.randomizationSeed}" if design.randomizationSeed is not None else ""),
    "obsUnitLevelHierarchy": layers + (">subsample" if counts else ""),
    "obsUnitDesc": "Plots" + ("" if size is None or size.grossLength is None or size.grossWidth is None else f" of {_said(size.grossLength)} by {_said(size.grossWidth)}")
                   + (f", up to {max(counts)} subsamples in each" if counts else ""),
    "growthFacilityDesc": None if site is None or site.setting is None else _facility[site.setting],
    "culturalPractice": _sentence(("tillage", planting and planting.tillage), ("preceding crop", planting and planting.precedingCrop), ("fertilizer", soil and soil.fertilizerRegime)),
  }


def _materials(document: TrialDocument) -> tuple[list[dict[str, Any]], dict[str, str]]:
  """The plant material, and which of it each treatment is: one cultivar throughout, or, where none is recorded and no treatment has a product, the treatments themselves."""
  package, planting = document.package, document.package.planting
  organism = None if planting is None or planting.cropEPPOCode is None else f"EPPO:{planting.cropEPPOCode}"
  if package.factors or any(treatment.lines for treatment in package.treatments) or (planting is not None and planting.cultivar is not None):
    cultivar = planting.cultivar if planting is not None else None
    name = cultivar or package.trial.crop
    return [{"biologicalMaterialId": name, "organism": organism, "infraspecificName": cultivar and f"cultivar:{cultivar}"}], {one.treatmentCode: name for one in package.treatments}
  return ([{"biologicalMaterialId": one.treatmentCode, "organism": organism, "infraspecificName": f"cultivar:{one.name}"} for one in package.treatments],
          {one.treatmentCode: one.treatmentCode for one in package.treatments})


def _environment(document: TrialDocument) -> list[tuple[str, Any]]:
  planting, soil = document.package.planting, document.package.soil
  found: list[tuple[str, Any]] = []
  if planting is not None:
    found += [("sowing rate", _said(planting.seedingRate)), ("plant density", _said(planting.plantDensity)), ("row spacing", _said(planting.rowSpacing)),
              ("spacing in the row", _said(planting.inRowSpacing)), ("sowing depth", _said(planting.sowingDepth)), ("rootstock", planting.rootstock)]
  if soil is not None:
    found += [("soil type", soil.soilType), ("soil texture", soil.texture), ("soil pH", None if soil.pH is None else f"{soil.pH:g}" + (f" ({soil.pHMethod})" if soil.pHMethod else "")),
              ("soil organic matter", None if soil.organicMatter is None else f"{soil.organicMatter:g} %")]
  return [(name, value) for name, value in found if value is not None]


def _factors(document: TrialDocument) -> list[dict[str, Any]]:
  package = document.package
  if package.factors:
    return [{"expeFactorType": one.name, "expeFactorValues": "; ".join(level.name for level in one.levels)} for one in package.factors]
  said = lambda one: one.name + (f" ({', '.join(f'{line.product} {_said(line.rate)}' for line in one.lines)})" if one.lines else "")
  return [{"expeFactorType": "Treatment", "expeFactorDesc": "; ".join(f"{one.treatmentCode}: {said(one)}" for one in package.treatments),
           "expeFactorValues": "; ".join(one.treatmentCode for one in package.treatments)}]


def _events(document: TrialDocument) -> list[dict[str, Any]]:
  package = document.package
  events = [] if package.planting is None or package.planting.sowingDate is None else [{"eventType": "Sowing", "eventDate": package.planting.sowingDate}]
  for one in package.applications:
    products = sorted({f"{line.product} {_said(line.rate)}" for treatment in package.treatments for line in treatment.lines if one.applicationCode in line.applicationCodes})
    when = one.date if one.date is None or one.time is None else datetime.datetime.combine(one.date, one.time).isoformat(timespec="minutes")
    events.append({"eventType": f"Application {one.applicationCode}", "eventDate": when,
                   "eventDesc": _sentence(("products", ", ".join(products) or None), ("method", one.method), ("placement", one.placement), ("spray volume", _said(one.sprayVolume)),
                                          ("crop stage", one.cropStage))})
  for one in document.deviations:
    if one.withdrawal is None:
      events.append({"eventType": f"Deviation: {one.kind.value}", "eventDate": one.noticedOn, "eventDesc": one.description, "obsUnitId": "; ".join(map(str, one.plotNumbers)) or None})
  return events


def _variables(document: TrialDocument) -> list[dict[str, Any]]:
  found = []
  for one in document.package.assessments:
    rating = document.package.ratingFor(one.assessmentCode)
    scale = rating.unit or ("; ".join(rating.allowedValues) if rating.allowedValues else "; ".join(f"{score} {meaning}" for score, meaning in rating.scores.items()) or None)
    found.append({
      "variableId": one.assessmentCode, "variableName": rating.name + (f", {one.timing}" if one.timing else ""), "traitName": rating.name, "traitEntity": rating.partRated,
      "traitCharacteristic": rating.ratingType, "methodName": rating.method,
      "methodDesc": None if one.subsamples is None else f"{one.subsamples.count} subsamples a plot, combined by their {one.subsamples.rule.value}", "scaleName": scale,
      "timeScale": one.date and f"rated on {one.date.isoformat()}"})
  return found


def miappeOf(document: TrialDocument, facts: DatasetFacts | None = None, closedOn: datetime.date | None = None) -> Miappe:
  """The trial as the checklist has it; with `facts` as part of a dataset, whose files it names and whose creators are its people."""
  package, trial = document.package, document.package.trial
  materials, materialOf = _materials(document)
  levelNames = {(factor.factorCode, level.levelCode): level.name for factor in package.factors for level in factor.levels}
  factorValue = {one.treatmentCode: "; ".join(levelNames[(factor.factorCode, one.factorLevels[factor.factorCode])] for factor in package.factors) or one.treatmentCode for one in package.treatments}
  spot = lambda plot: "; ".join(f"{name}:{value}" for name, value in (("block", plot.block), ("row", plot.row), ("column", plot.column)) if value is not None)
  rows: dict[str, list[dict[str, Any]]] = {
    "Investigation": [{"investigationId": trial.protocol and trial.protocol.protocolCode, "investigationTitle": facts.title if facts else trial.title,
                       "investigationDescription": facts.description if facts else trial.objective, "publicReleaseDate": facts and facts.publishedOn,
                       "license": facts and facts.licence.value, "miappeVersion": miappeVersion}],
    "Study": [_study(document, closedOn) | {"expeDesignMap": facts and "data/plots.csv"}],
    "Person": [{"personName": one.name, "personId": one.orcid and f"orcid.org/{one.orcid}", "personRole": "author", "personAffiliation": one.affiliation or trial.organization} for one in facts.creators]
              if facts else [{"personName": trial.investigator, "personRole": "investigator", "personAffiliation": trial.organization}],
    "Data file": [{"dataFileLink": "data/values.csv", "dataFileDesc": "comma-separated values; one row a value: plot, assessment, subsample, value"},
                  {"dataFileLink": "data/plots.csv", "dataFileDesc": "comma-separated values; one row a plot: where it is, its treatment, and the value of each assessment"}] if facts else [],
    "Biological Material": materials,
    "Environment": [{"envParam": name, "envParamValue": value} for name, value in _environment(document)],
    "Experimental Factor": _factors(document),
    "Event": _events(document),
    "Observation Unit": [{"biologicalMaterialId": materialOf[plot.treatmentCode], "obsUnitId": plot.plotNumber, "obsUnitType": "plot", "spatialDistribution": spot(plot),
                          "obsUnitFactorValue": factorValue[plot.treatmentCode]} for plot in sorted(document.layout, key=lambda plot: plot.plotNumber)]
                        + [{"obsUnitId": check.plotNumber, "obsUnitType": "plot", "spatialDistribution": spot(check), "obsUnitFactorValue": "untreated check"} for check in document.checkPlots],
    "Sample": [],
    "Observed Variable": _variables(document),
  }
  told = Miappe()
  for sheet, held in rows.items():
    names = {"Study": "studyTitle", "Biological Material": "biologicalMaterialId", "Event": "eventType", "Observed Variable": "variableId", "Person": "personName"}
    for row in held:
      if "studyId" in columns[sheet]:
        row["studyId"] = trial.trialCode
      for name in required[sheet]:
        if row.get(name) in (None, ""):
          told.missing.append((sheet, name, str(row.get(names.get(sheet, "")) or ""), _recordedAt[name]))
          row[name] = notRecorded
      if "eventDate" in row and isinstance(row["eventDate"], datetime.date):
        row["eventDate"] = row["eventDate"].isoformat()
    told.rows[sheet] = held
  return told


def miappeWorkbook(told: Miappe) -> bytes:
  """The template's sheets, after one that names what is missing."""
  first = Sheet("README", [["MIAPPE", miappeVersion], ["Written by OpenFurrow. The columns are those of MIAPPE_Spreadsheet_Template.xlsx."],
                           [f"What the checklist requires and the trial does not record says '{notRecorded}':" if told.missing else "Everything the checklist requires is recorded."],
                           *([["Sheet", "Field", "Of", "Record it as"], *map(list, told.missing)] if told.missing else [])])
  return workbookBytes([first, *(Sheet(name, [list(own), *([row.get(column) for column in own] for row in told.rows[name])]) for name, own in columns.items())])
