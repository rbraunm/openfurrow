# SPDX-License-Identifier: Apache-2.0
"""A store's trials in the words of BrAPI 2.1 (https://brapi.org/specification), its core and phenotyping parts.

A program is the place trials are in, a BrAPI trial the trials of one protocol there, a study one trial, a variable an assessment, a unit a plot or a subsample of one.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any
from urllib.parse import unquote

from pydantic import BaseModel, ConfigDict, Field

from openfurrow.design.walking import walkingOrder
from openfurrow.interop.material import Material, materials
from openfurrow.schema.assessment import Assessment, AssessmentDataType, Rating
from openfurrow.schema.deviation import Deviation, deviationsByPlot
from openfurrow.schema.layout import TrialLayout
from openfurrow.schema.observation import Observation
from openfurrow.schema.ontology import Ontology, OntologyTerm
from openfurrow.schema.trialPackage import DesignType, TrialPackage
from openfurrow.schema.valueRecord import Circumstance, ValueRevision

if TYPE_CHECKING:
  from openfurrow.store.trialList import TrialEntry

brapiVersion = "2.1"
brapiPrefix = "/brapi/v2"
noPlace = "~none"
missingValue = "NA"
plotLevel, sampleLevel = "plot", "sample"
_levelOrders = {"block": 0, "sub-block": 1, plotLevel: 2, sampleLevel: 3}
_dataTypes = {AssessmentDataType.numeric: "Numerical", AssessmentDataType.ordinal: "Ordinal", AssessmentDataType.categorical: "Nominal",
              AssessmentDataType.date: "Date", AssessmentDataType.text: "Text"}


class BrAPIError(ValueError):
  """A request that BrAPI, or the trial it is about, does not allow."""


class ObservationGiven(BaseModel):
  """An observation as a client sends it; what OpenFurrow does not record of it is left."""

  model_config = ConfigDict(extra="ignore")

  observationDbId: str | None = None
  observationUnitDbId: str | None = None
  observationVariableDbId: str | None = None
  studyDbId: str | None = None
  value: str | int | float | None = None
  observationTimeStamp: str | None = None
  collector: str | None = None
  externalReferences: list[dict[str, Any]] | None = None
  additionalInfo: dict[str, Any] | None = Field(default=None, description="Its `reason` says why a recorded value is changed.")

  @property
  def text(self) -> str:
    return "" if self.value is None else str(self.value)

  @property
  def reason(self) -> str | None:
    return None if self.additionalInfo is None or self.additionalInfo.get("reason") is None else str(self.additionalInfo["reason"])

  @property
  def circumstance(self) -> Circumstance | None:
    found = Circumstance(observedAt=self.observationTimeStamp, observedBy=(self.collector or "").strip() or None)
    return found if found.stated else None


@dataclass(frozen=True)
class Candidate:
  """A record that a request may ask for: what it can be found by, and the record itself, built only when it is sent."""

  facets: Mapping[str, Sequence[str] | Callable[[], Sequence[str]]]
  build: Callable[[], dict[str, Any]]
  levels: Sequence[tuple[str, int, str]] = ()
  moment: str | None = None


@dataclass(frozen=True)
class Study:
  """A trial with the program and the BrAPI trial it is found under."""

  entry: TrialEntry
  programName: str
  trialName: str

  @property
  def studyDbId(self) -> str:
    return identifier(self.entry.trialCode)

  @property
  def programDbId(self) -> str:
    return noPlace if self.entry.place is None else identifier(*self.entry.place.split("/"))

  @property
  def trialDbId(self) -> str:
    return f"{self.programDbId}~{'' if self.entry.protocolCode is None else identifier(self.entry.protocolCode)}"

  @property
  def seasonDbId(self) -> str:
    return identifier(self.entry.season, *([] if self.entry.year is None else [str(self.entry.year)]))

  @property
  def name(self) -> str:
    return f"{self.entry.trialCode} {self.entry.title}"

  @property
  def facets(self) -> dict[str, Sequence[str]]:
    return {"commonCropName": [self.entry.crop], "programDbId": [self.programDbId], "programName": [self.programName], "trialDbId": [self.trialDbId], "trialName": [self.trialName],
            "studyDbId": [self.studyDbId], "studyName": [self.name], "locationDbId": [self.studyDbId], "locationName": [self.entry.site], "seasonDbId": [self.seasonDbId]}


def identifier(*parts: str) -> str:
  """An identifier that stands in an address as it is: letters, digits and hyphens as they are, anything else as _ and its two hexadecimal digits, parts joined by dots."""
  return ".".join("".join(sign if sign.isascii() and (sign.isalnum() or sign == "-") else "".join(f"_{byte:02X}" for byte in sign.encode("utf-8")) for sign in part) for part in parts)


def partsOf(dbID: str) -> list[str] | None:
  """The parts an identifier was made of; None where it is not one."""
  if "%" in dbID:
    return None
  try:
    parts = [unquote(part.replace("_", "%"), errors="strict") for part in dbID.split(".")]
  except UnicodeDecodeError:
    return None
  return parts if identifier(*parts) == dbID else None


def _digest(record: Any) -> str:
  return hashlib.sha256(json.dumps(record, sort_keys=True).encode("utf-8")).hexdigest()[:10]


def _moment(day: datetime.date | None) -> str | None:
  return None if day is None else f"{day.isoformat()}T00:00:00Z"


def _number(value: float) -> str:
  return str(int(value)) if float(value).is_integer() else str(value)


def _told(record: dict[str, Any]) -> dict[str, Any]:
  return {name: value for name, value in record.items() if value is not None}


def programs(studies: Sequence[Study]) -> list[Candidate]:
  held: dict[str, list[Study]] = {}
  for one in studies:
    held.setdefault(one.programDbId, []).append(one)
  return [Candidate({"commonCropName": sorted({one.entry.crop for one in own}), "programDbId": [programDbId], "programName": [own[0].programName], "programType": ["STANDARD"]},
                    lambda programDbId=programDbId, own=own: {"programDbId": programDbId, "programName": own[0].programName, "programType": "STANDARD"})
          for programDbId, own in sorted(held.items(), key=lambda item: item[1][0].programName)]


def trials(studies: Sequence[Study]) -> list[Candidate]:
  """The BrAPI trials; one is active while a study of it is open."""
  held: dict[str, list[Study]] = {}
  for one in studies:
    held.setdefault(one.trialDbId, []).append(one)

  def candidate(trialDbId: str, own: list[Study]) -> Candidate:
    first, crops = own[0], sorted({one.entry.crop for one in own})
    active = any(one.entry.closedOn is None for one in own)
    facets = {"commonCropName": crops, "programDbId": [first.programDbId], "programName": [first.programName], "trialDbId": [trialDbId], "trialName": [first.trialName],
              "active": [str(active).lower()], **{name: [value for one in own for value in one.facets[name]] for name in ("studyDbId", "studyName", "locationDbId", "locationName")}}
    return Candidate(facets, lambda: _told({"trialDbId": trialDbId, "trialName": first.trialName, "programDbId": first.programDbId, "programName": first.programName, "active": active,
                                            "commonCropName": crops[0] if len(crops) == 1 else None}))

  return [candidate(trialDbId, own) for trialDbId, own in sorted(held.items(), key=lambda item: item[1][0].trialName)]


def seasons(studies: Sequence[Study]) -> list[Candidate]:
  held = {one.seasonDbId: one.entry for one in studies}
  return [Candidate({"seasonDbId": [seasonDbId], "season": [entry.season], "seasonName": [entry.season], "year": [] if entry.year is None else [str(entry.year)]},
                    lambda seasonDbId=seasonDbId, entry=entry: _told({"seasonDbId": seasonDbId, "seasonName": entry.season, "year": entry.year}))
          for seasonDbId, entry in sorted(held.items(), key=lambda item: (-(item[1].year or 0), item[1].season))]


def location(study: Study, packageOf: Callable[[], TrialPackage]) -> Candidate:
  """Where a trial is. A site is a name in OpenFurrow, so each trial has a location of its own."""
  def build() -> dict[str, Any]:
    site = packageOf().siteDetails
    placed = site is not None and site.latitude is not None and site.longitude is not None
    high = [site.elevation.value] if placed and site.elevation is not None and site.elevation.unit == "m" else []
    return _told({
      "locationDbId": study.studyDbId, "locationName": study.entry.site, "locationType": "Field" if site is None or site.setting is None else site.setting.value,
      "instituteAddress": site and site.address, "exposure": site and site.exposure, "slope": site and site.slope,
      "coordinates": {"type": "Feature", "geometry": {"type": "Point", "coordinates": [site.longitude, site.latitude, *high]}} if placed else None})
  return Candidate({name: study.facets[name] for name in ("commonCropName", "programDbId", "programName", "locationDbId", "locationName")}, build)


def _levelsOf(package: TrialPackage) -> list[str]:
  design = package.design.designType
  return [*([] if design is DesignType.crd else ["block"]), *(["sub-block"] if design.hasStrata or design is DesignType.alphaLattice else []), plotLevel,
          *([sampleLevel] if any(one.subsamples is not None for one in package.assessments) else [])]


def levelRecords(packages: Sequence[TrialPackage]) -> list[dict[str, Any]]:
  used = {name for package in packages for name in _levelsOf(package)}
  return [{"levelName": name, "levelOrder": order} for name, order in _levelOrders.items() if name in used]


def studyRecord(study: Study, packageOf: Callable[[], TrialPackage]) -> Candidate:
  active = study.entry.closedOn is None

  def build() -> dict[str, Any]:
    package = packageOf()
    planting, design = package.planting, package.design
    return _told({
      "studyDbId": study.studyDbId, "studyName": study.name, "studyCode": study.entry.trialCode, "studyDescription": package.trial.objective or study.entry.title, "studyType": "Phenotyping",
      "active": active, "commonCropName": study.entry.crop, "trialDbId": study.trialDbId, "trialName": study.trialName, "locationDbId": study.studyDbId, "locationName": study.entry.site,
      "seasons": [study.seasonDbId], "startDate": _moment(planting and planting.sowingDate), "culturalPractices": planting and planting.tillage,
      "experimentalDesign": {"description": f"{design.designType.value}, {len(package.treatments)} treatments, {design.replications} replications"},
      "observationLevels": levelRecords([package]), "observationVariableDbIds": [variable(package, one)["observationVariableDbId"] for one in package.recordedAssessments]})

  facets = study.facets | {
    "studyCode": [study.entry.trialCode], "studyType": ["Phenotyping"], "active": [str(active).lower()],
    "observationVariableDbId": lambda: [variable(packageOf(), one)["observationVariableDbId"] for one in packageOf().recordedAssessments]}
  return Candidate(facets, build)


def germplasmDbID(trialCode: str, material: Material) -> str:
  return identifier(trialCode, material.code)


def germplasm(study: Study, package: TrialPackage) -> list[Candidate]:
  """What grew in a trial. A cultivar is a name in OpenFurrow, so each trial has material of its own."""
  def candidate(one: Material) -> Candidate:
    dbID = germplasmDbID(study.entry.trialCode, one)
    return Candidate({name: study.facets[name] for name in ("commonCropName", "programDbId", "programName", "trialDbId", "trialName", "studyDbId", "studyName")}
                     | {"germplasmDbId": [dbID], "germplasmName": [one.name], "germplasmPUI": [dbID]},
                     lambda: {"germplasmDbId": dbID, "germplasmName": one.name, "germplasmPUI": dbID, "commonCropName": study.entry.crop})
  return [candidate(one) for one in dict.fromkeys(materials(package).values())]


def _scale(rating: Rating) -> dict[str, Any]:
  if rating.dataType.isEnumerated:
    valid = {"categories": [{"label": value, "value": value} for value in rating.allowedValues]}
  elif rating.dataType in (AssessmentDataType.date, AssessmentDataType.text):
    valid = None
  else:
    valid = _told({"minimumValue": None if rating.minValue is None else _number(rating.minValue), "maximumValue": None if rating.maxValue is None else _number(rating.maxValue)})
  scale = _told({"scaleName": rating.unit or rating.name, "units": rating.unit, "dataType": _dataTypes[rating.dataType], "validValues": valid})
  return {"scaleDbId": _digest(scale), **scale}


# A term of the plant trait or plant ontology describes the trait; one of a crop ontology or the agronomy ontology describes the variable itself.
_traitOntologies = (Ontology.plantTrait, Ontology.plantOntology)
_ontologyNames = {Ontology.cropOntology: "Crop Ontology", Ontology.agronomyOntology: "Agronomy Ontology",
                  Ontology.plantTrait: "Plant Trait Ontology", Ontology.plantOntology: "Plant Ontology"}


def _ontology(term: OntologyTerm) -> dict[str, Any]:
  """The term as BrAPI carries one: where the ontology is published, and the term's own accession beside it."""
  return {
    "ontologyReference": {"ontologyDbId": term.identifier.split(":")[0], "ontologyName": _ontologyNames[term.ontology],
                          **({} if term.release is None else {"version": term.release}),
                          "documentationLinks": [{"URL": term.address, "type": "OBO" if term.ontology is not Ontology.cropOntology else "WEBPAGE"}]},
    "externalReferences": [{"referenceId": term.identifier, "referenceSource": _ontologyNames[term.ontology]}],
  }


def variable(package: TrialPackage, assessment: Assessment) -> dict[str, Any]:
  """An assessment as a variable. Trials share one where all of it agrees, so its identifier follows from its code and what it says."""
  rating = package.ratingFor(assessment.assessmentCode)
  scores = ", ".join(f"{score} {meaning}" for score, meaning in rating.scores.items())
  trait = _told({"traitName": rating.name, "entity": rating.partRated, "attribute": rating.ratingType,
                 "traitDescription": rating.name + (f" ({rating.unit})" if rating.unit else "") + (f": {scores}" if scores else "")})
  method = {"methodName": rating.method or rating.name}
  held = {"traitDbId": _digest(trait), **trait}
  if rating.term is not None and rating.term.ontology in _traitOntologies:
    held |= _ontology(rating.term)
  told = {"observationVariableName": assessment.assessmentCode, "trait": held, "method": {"methodDbId": _digest(method), **method},
          "scale": _scale(rating), "additionalInfo": {"observationLevelNames": [plotLevel if assessment.subsamples is None else sampleLevel]}}
  if rating.term is not None and rating.term.ontology not in _traitOntologies:
    told |= _ontology(rating.term)
  return {"observationVariableDbId": f"{identifier(assessment.assessmentCode)}.{_digest(told)}", **told}


def variables(held: Sequence[tuple[Study, TrialPackage]]) -> list[Candidate]:
  """The variables of some trials, each once."""
  found: dict[str, tuple[dict[str, Any], list[Study]]] = {}
  for study, package in held:
    for one in package.recordedAssessments:
      record = variable(package, one)
      found.setdefault(record["observationVariableDbId"], (record, []))[1].append(study)

  def candidate(record: dict[str, Any], studies: list[Study]) -> Candidate:
    facets = {name: list(dict.fromkeys(value for one in studies for value in one.facets[name])) for name in ("commonCropName", "programDbId", "programName", "trialDbId", "trialName", "studyDbId", "studyName")}
    own = {"observationVariableDbId": [record["observationVariableDbId"]], "observationVariableName": [record["observationVariableName"]],
           **{name: [record[part][name]] for part in ("trait", "method", "scale") for name in (f"{part}DbId", f"{part}Name")}}
    return Candidate(facets | own, lambda: record)

  return [candidate(*one) for one in found.values()]


def _levelsOfUnits(package: TrialPackage, layout: TrialLayout) -> dict[tuple[int, int | None], list[tuple[str, int, str]]]:
  """The levels each plot and each subsample is in, by name, order and code, its own the last; the plots as someone walks them."""
  within = {plot.plotNumber: plot.incompleteBlock if plot.mainPlot is None else plot.mainPlot for plot in layout.plots}
  subsamples = max((one.subsamples.count for one in package.assessments if one.subsamples is not None), default=0)
  used = _levelsOf(package)
  found = {}
  for plot in walkingOrder(layout):
    codes = {"block": plot["block"], "sub-block": within.get(plot["plot"]), plotLevel: plot["plot"]}
    above = [(name, _levelOrders[name], str(codes[name])) for name in used if codes.get(name) is not None]
    found[plot["plot"], None] = above
    found |= {(plot["plot"], sample): [*above, (sampleLevel, _levelOrders[sampleLevel], str(sample))] for sample in range(1, subsamples + 1)}
  return found


def _levelFacets(levels: Sequence[tuple[str, int, str]]) -> dict[str, Sequence[str]]:
  name, order, code = levels[-1]
  return {"observationUnitLevelName": [name], "observationUnitLevelOrder": [str(order)], "observationUnitLevelCode": [code]}


def units(study: Study, package: TrialPackage, layout: TrialLayout, deviations: Sequence[Deviation],
          shows: bool = True) -> list[Candidate]:
  """The plots as someone walks them, then their subsamples; `shows` false leaves out which treatment each has."""
  treatments = {one.treatmentCode: ([{"factor": factor.name, "modality": next(level.name for level in factor.levels if level.levelCode == one.factorLevels[factor.factorCode])}
                                     for factor in package.factors] or [{"factor": "Treatment", "modality": one.name}]) for one in package.treatments}
  concerning = deviationsByPlot(layout, deviations)
  materialOf = materials(package)
  plots = {plot["plot"]: (place, plot) for place, plot in enumerate(walkingOrder(layout), start=1)}

  def candidate(number: int, sample: int | None, levels: list[tuple[str, int, str]]) -> Candidate:
    dbID, name = unitDbID(study.entry.trialCode, number, sample), str(number) if sample is None else f"{number}-{sample}"
    material = materialOf.get(plots[number][1]["treatment"]) if shows else None
    grown = {} if material is None else {"germplasmDbId": germplasmDbID(study.entry.trialCode, material), "germplasmName": material.name}

    def build() -> dict[str, Any]:
      place, plot = plots[number]
      relations = [{"levelName": level, "levelOrder": order, "levelCode": code} for level, order, code in levels]
      where = {} if plot["row"] is None else {"positionCoordinateX": str(plot["column"]), "positionCoordinateXType": "GRID_COL", "positionCoordinateY": str(plot["row"]),
                                              "positionCoordinateYType": "GRID_ROW"}
      return {
        "observationUnitDbId": dbID, "observationUnitName": name, "studyDbId": study.studyDbId, "studyName": study.name, "trialDbId": study.trialDbId, "trialName": study.trialName,
        "programDbId": study.programDbId, "programName": study.programName, "locationDbId": study.studyDbId, "locationName": study.entry.site, **grown,
        **({} if not shows else {"treatments": [{"factor": "Treatment", "modality": "untreated check"}] if plot["check"] else treatments[plot["treatment"]]}),
        "additionalInfo": {"walkingOrder": str(place).zfill(len(str(len(plots))))} | ({"deviations": " ".join(str(one.number) for one in concerning[number])} if number in concerning else {}),
        "observationUnitPosition": {"entryType": "CHECK" if shows and (plot["check"] or plot["treatment"] in package.checkCodes) else "TEST",
                                    "observationLevel": relations[-1], "observationLevelRelationships": relations, **where}}

    return Candidate(study.facets | {"observationUnitDbId": [dbID], "observationUnitName": [name], **{key: [value] for key, value in grown.items()}} | _levelFacets(levels), build, levels=levels)

  held = [(number, sample, levels) for (number, sample), levels in _levelsOfUnits(package, layout).items()]
  return [candidate(*one) for one in sorted(held, key=lambda one: one[1] is not None)]


def _whenObserved(revision: ValueRevision) -> str | None:
  """The moment a value was taken: as the collecting tool wrote it if that is one, or when it was recorded if nothing was written."""
  if revision.observedAt is None:
    return revision.recordedAt
  try:
    found = datetime.datetime.fromisoformat(revision.observedAt)
  except ValueError:
    return None
  return None if found.tzinfo is None else found.isoformat(timespec="seconds")


def observations(study: Study, package: TrialPackage, layout: TrialLayout, held: Sequence[Observation], history: Sequence[ValueRevision]) -> list[Candidate]:
  """The values of a trial, each with who took it when."""
  latest = {(one.plotNumber, one.assessmentCode, one.subsample): one for one in history}
  dbIDs = {one.assessmentCode: variable(package, one)["observationVariableDbId"] for one in package.recordedAssessments}
  levelsOf = _levelsOfUnits(package, layout)

  def candidate(one: Observation) -> Candidate:
    revision = latest.get((one.plotNumber, one.assessmentCode, one.subsample))
    sample = [] if one.subsample is None else [str(one.subsample)]
    dbID, unit = observationDbID(study.entry.trialCode, one), unitDbID(study.entry.trialCode, one.plotNumber, one.subsample)
    levels = levelsOf[one.plotNumber, one.subsample]
    moment = None if revision is None else _whenObserved(revision)

    def build() -> dict[str, Any]:
      return _told({
        "observationDbId": dbID, "observationUnitDbId": unit, "observationUnitName": "-".join([str(one.plotNumber), *sample]), "observationVariableDbId": dbIDs[one.assessmentCode],
        "observationVariableName": one.assessmentCode, "studyDbId": study.studyDbId, "value": missingValue if one.value is None else one.value if isinstance(one.value, str) else _number(one.value),
        "season": _told({"seasonDbId": study.seasonDbId, "seasonName": study.entry.season, "year": study.entry.year}),
        "observationTimeStamp": moment, "collector": None if revision is None else revision.observedBy or revision.actorName, "uploadedBy": None if revision is None else revision.actorName})

    return Candidate(study.facets | {"observationDbId": [dbID], "observationUnitDbId": [unit], "observationVariableDbId": [dbIDs[one.assessmentCode]],
                                     "observationVariableName": [one.assessmentCode]} | _levelFacets(levels), build, levels=levels, moment=moment)

  return [candidate(one) for one in held]


def imageDbID(trialCode: str, imageID: int) -> str:
  return identifier(trialCode, "image", str(imageID))


def imageOf(dbID: str) -> tuple[str, int] | None:
  """The trial and the image an identifier names."""
  parts = partsOf(dbID)
  if parts is None or len(parts) != 3 or parts[1] != "image" or not re.fullmatch(r"[1-9]\d{0,8}", parts[2]):
    return None
  return parts[0], int(parts[2])


def imageRecord(image, study: Study, bytesAndType: tuple[int, str] | None) -> dict[str, Any]:
  """A picture as BrAPI has it; `imageURL` is there once its bytes have come."""
  dbID = imageDbID(image.trialCode, image.imageID)
  unit = unitDbID(image.trialCode, image.plotNumber, image.subsample) if image.plotNumber is not None else None
  return _told({
    "imageDbId": dbID, "imageName": image.fileName, "imageFileName": image.fileName, "description": image.description or None, "imageTimeStamp": image.takenAt,
    "observationUnitDbId": unit, "observationDbIds": image.observationDbIds, "studyDbId": study.studyDbId, "imageFileSize": None if bytesAndType is None else bytesAndType[0],
    "mimeType": None if bytesAndType is None else bytesAndType[1], "imageURL": None if bytesAndType is None else f"{brapiPrefix}/images/{dbID}/imagecontent",
    "copyright": None, "additionalInfo": {"plotNumber": None if image.plotNumber is None else str(image.plotNumber)}})


def unitDbID(trialCode: str, plotNumber: int, subsample: int | None) -> str:
  return identifier(trialCode, str(plotNumber), *([] if subsample is None else [str(subsample)]))


def observationDbID(trialCode: str, one: Observation) -> str:
  return unitDbID(trialCode, one.plotNumber, one.subsample) + "~" + identifier(one.assessmentCode)


def observationOf(dbID: str) -> tuple[str, int, int | None, str] | None:
  """The trial, plot, subsample and assessment an observation's identifier names."""
  unit, split, code = dbID.partition("~")
  place, assessment = unitOf(unit), partsOf(code)
  return None if not split or place is None or assessment is None or len(assessment) != 1 else (*place, assessment[0])


def unitOf(dbID: str) -> tuple[str, int, int | None] | None:
  """The trial, plot and subsample a unit's identifier names."""
  parts = partsOf(dbID)
  if parts is None or len(parts) not in (2, 3) or not all(re.fullmatch(r"[1-9]\d{0,8}", part) for part in parts[1:]):
    return None
  return parts[0], int(parts[1]), int(parts[2]) if len(parts) == 3 else None


@dataclass
class Asked:
  """What a request asks for: a value or several by name, the page of what matches, and what of it was not understood."""

  filters: dict[str, list[str]] = field(default_factory=dict)
  levels: list[dict[str, str]] = field(default_factory=list)
  since: datetime.datetime | None = None
  until: datetime.datetime | None = None
  sortBy: str | None = None
  descending: bool = False
  page: int = 0
  pageSize: int = 1000

  def matching(self, candidates: Sequence[Candidate]) -> list[Candidate]:
    found = [one for one in candidates if self._matches(one)]
    if self.sortBy is not None:
      found.sort(key=lambda one: list(_valuesOf(one, self.sortBy)), reverse=self.descending)
    return found

  def _matches(self, candidate: Candidate) -> bool:
    if not all(set(wanted) & set(_valuesOf(candidate, name)) for name, wanted in self.filters.items()):
      return False
    if self.levels and not any(all({"levelName": name, "levelOrder": str(order), "levelCode": code}.get(key) == value for key, value in level.items())
                               for level in self.levels for name, order, code in candidate.levels):
      return False
    if self.since is None and self.until is None:
      return True
    if candidate.moment is None:
      return False
    moment = datetime.datetime.fromisoformat(candidate.moment)
    return (self.since is None or moment >= self.since) and (self.until is None or moment < self.until)


def _valuesOf(candidate: Candidate, name: str) -> Sequence[str]:
  held = candidate.facets.get(name, ())
  return held() if callable(held) else held
