# SPDX-License-Identifier: Apache-2.0
"""A trial as a dataset to publish: documented tables, methods, a licence and checksums, described for people and as an RO-Crate."""

from __future__ import annotations

import datetime
import hashlib
import io
import json
import re
import zipfile
from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from openfurrow.interop.analysisFiles import PlotTable, analysisMembers, csvBytes, treatmentRows, valueRows
from openfurrow.interop.miappe import miappeOf, miappeWorkbook
from openfurrow.schema.document import TrialDocument, canonicalBytes, contentHash
from openfurrow.version import schemaVersion, softwareVersion

withheld = "withheld"
_orcid = re.compile(r"\d{4}-\d{4}-\d{4}-\d{3}[\dX]")


class Licence(str, Enum):
  """What others may do with the data."""

  attribution = "CC-BY-4.0"
  publicDomain = "CC0-1.0"


licenceNames = {Licence.attribution: ("Creative Commons Attribution 4.0 International", "https://creativecommons.org/licenses/by/4.0/"),
                Licence.publicDomain: ("Creative Commons Zero 1.0 Universal", "https://creativecommons.org/publicdomain/zero/1.0/")}


class Creator(BaseModel):
  """Someone the dataset is by."""

  model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

  name: str = Field(min_length=1, description="Family name, given name.")
  orcid: str | None = None
  affiliation: str | None = None

  @field_validator("orcid")
  @classmethod
  def checksOut(cls, value: str | None) -> str | None:
    if value is None:
      return None
    value = value.removeprefix("https://orcid.org/")
    total = 0
    for digit in value.replace("-", "")[:-1]:
      total = (total + int(digit) if digit.isdigit() else 0) * 2
    if not _orcid.fullmatch(value) or "0123456789X"[(12 - total % 11) % 11] != value[-1]:
      raise ValueError(f"'{value}' is not an ORCID iD")
    return value

  @classmethod
  def fromLine(cls, line: str) -> Creator:
    """A creator written as 'Family, Given; ORCID iD; affiliation', the last two if there are any."""
    parts = [part.strip() for part in line.split(";")]
    orcid = next((part for part in parts[1:] if re.search(r"\d{4}-\d{4}-", part)), None)
    others = [part for part in parts[1:] if part and part != orcid]
    return cls(name=parts[0], orcid=orcid, affiliation="; ".join(others) or None)


class DatasetFacts(BaseModel):
  """What the publisher of a dataset says about it."""

  model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

  title: str = Field(min_length=1)
  description: str = Field(min_length=1)
  creators: list[Creator] = Field(min_length=1)
  licence: Licence = Licence.attribution
  keywords: list[str] = Field(default_factory=list)
  funding: str | None = None
  publishedOn: datetime.date


def withoutNames(document: TrialDocument) -> TrialDocument:
  """The document without the people it names: the investigator, who assessed, who noticed what, who wrote a note about
  a plot, who took a sample and who sent it to a laboratory."""
  package = document.package
  assessments = [assessment.model_copy(update={"assessedBy": None}) for assessment in package.assessments]
  deviations = [deviation.model_copy(update={
    "noticedBy": withheld, "withdrawal": None if deviation.withdrawal is None else deviation.withdrawal.model_copy(update={"withdrawnBy": withheld})})
    for deviation in document.deviations]
  trial = package.trial.model_copy(update={"investigator": None})
  return document.model_copy(update={
    "package": package.model_copy(update={"trial": trial, "assessments": assessments}),
    "deviations": deviations,
    "plotNotes": [note.model_copy(update={"writtenBy": withheld}) for note in document.plotNotes],
    "samples": [one.model_copy(update={"takenBy": withheld}) for one in document.samples],
    "submissions": [one.model_copy(update={"sentBy": withheld}) for one in document.submissions],
  })


_plainColumns = {
  "values.csv": {
    "plot": "Plot number", "assessmentCode": "Code of the assessment, as in dataDictionary.csv", "column": "The column of plots.csv this value goes into",
    "subsample": "Number of the subsample within the plot; blank when the plot has one value", "value": "The value as recorded",
    "excludedByDeviations": "Numbers of the deviations (deviations.csv) that keep the value out of the analysis; blank when none does"},
  "treatments.csv": {
    "treatment": "Treatment code", "name": "Treatment name", "role": "Part the treatment plays, such as untreatedControl", "product": "Product applied",
    "productKind": "Kind of product", "formulation": "Formulation type", "activeSubstances": "Active substances with their concentration", "rate": "Rate of the product",
    "rateUnit": "Unit of the rate", "rateBasis": "Whether the rate is of the product or of the active substance", "applications": "Codes of the applications it was given in"},
  "deviations.csv": {
    "number": "Number of the deviation", "kind": "Kind of deviation", "noticedOn": "Day it was noticed", "description": "What happened", "extent": "Trial, blocks or plots",
    "blocks": "Blocks concerned", "plots": "Plots concerned", "consequence": "What it does to the analysis", "withdrawn": "yes when it was recorded in error"},
  "weather.csv": {
    "date": "Day", "rainfall": "Rain", "irrigation": "Water given", "minimumTemperature": "Lowest temperature of the day", "maximumTemperature": "Highest temperature of the day",
    "notes": "Notes of the day"},
}


def _weatherRows(document: TrialDocument) -> tuple[list[list[Any]], dict[str, str]]:
  measures = [name for name in ("rainfall", "irrigation", "minimumTemperature", "maximumTemperature") if any(getattr(day, name) for day in document.package.weather)]
  units = {name: next(getattr(day, name).unit for day in document.package.weather if getattr(day, name)) for name in measures}
  mixed = [name for name in measures if any(getattr(day, name) and getattr(day, name).unit != units[name] for day in document.package.weather)]
  if mixed:
    raise ValueError(f"the weather log gives {', '.join(mixed)} in more than one unit; a published column has one")
  rows: list[list[Any]] = [["date", *measures, "notes"]]
  rows += [[day.date, *(None if getattr(day, name) is None else getattr(day, name).value for name in measures), day.notes] for day in document.package.weather]
  return rows, units


def _dictionary(document: TrialDocument, table: PlotTable, tables: dict[str, list[list[Any]]], units: dict[str, str]) -> list[list[Any]]:
  rows: list[list[Any]] = [["file", "column", "meaning", "unit", "type", "values", "missing", "assessmentCode", "timing", "date", "method", "term"]]
  for column in table.columns:
    rating, assessment = column.rating, column.assessment
    if rating is None or assessment is None:
      rows.append(["plots.csv", column.name, column.label, column.unit, "code" if column.name == "treatment" or column.holds != "design" else "", "", "", "", "", "", "", ""])
      continue
    allowed = "; ".join(f"{score} = {meaning}" for score, meaning in rating.scores.items()) or "; ".join(rating.allowedValues or [])
    if not allowed and (rating.minValue is not None or rating.maxValue is not None):
      allowed = f"{'' if rating.minValue is None else format(rating.minValue, 'g')} to {'' if rating.maxValue is None else format(rating.maxValue, 'g')}".strip()
    subsampled = f"; worked out as {assessment.calculation.told()}" if assessment.calculation is not None else "" if assessment.subsamples is None else f"; the {assessment.subsamples.rule.value} of {assessment.subsamples.count} subsamples"
    subsampled += "" if assessment.outOf is None else f"; a count out of {assessment.outOf.told()}"
    method = ". ".join(one for one in (rating.partRated, rating.method) if one)
    term = "" if rating.term is None else f"{rating.term.label} ({rating.term.identifier}) {rating.term.address}"
    rows.append(["plots.csv", column.name, column.label + subsampled, column.unit, rating.dataType.value, allowed, "blank: not recorded, or kept out by a deviation",
                 assessment.assessmentCode, assessment.timing, assessment.date, method, term])
  factors = {factor.factorCode: factor.name for factor in document.package.factors}
  for name, table_ in tables.items():
    if name == "plots.csv":
      continue
    told = _plainColumns[name]
    rows += [[name, column, told.get(column) or f"Level of the factor {factors[column]}", units.get(column, "") if name == "weather.csv" else "", "", "", "blank: none", "", "", "", "", ""]
             for column in table_[0]]
  return rows


def _readme(document: TrialDocument, original: TrialDocument, facts: DatasetFacts, tables: dict[str, list[list[Any]]], settings: dict[str, Any]) -> str:
  package = document.package
  licence, address = licenceNames[facts.licence]
  names = "; ".join(creator.name for creator in facts.creators)
  design = package.design
  lines = [
    f"# {facts.title}", "", facts.description, "",
    "## Cite as", "", f"{names} ({facts.publishedOn.year}): {facts.title} [Data set].", "",
    "## By", "", *(f"- {creator.name}" + (f", {creator.affiliation}" if creator.affiliation else "") + (f", https://orcid.org/{creator.orcid}" if creator.orcid else "")
                   for creator in facts.creators), "",
    *(["## Funding", "", facts.funding, ""] if facts.funding else []),
    "## Licence", "", f"{licence} ({facts.licence.value}), {address}", "",
    "## The trial", "",
    f"- Trial: {package.trial.trialCode}, {package.trial.title}", f"- Objective: {package.trial.objective}", f"- Crop: {package.trial.crop}",
    f"- Season and site: {package.trial.season}, {package.trial.site}",
    f"- Design: {design.designType.value}, {design.replications} replications, {len(package.treatments)} treatments, {len(document.layout)} plots",
    f"- Randomization: {design.randomizationMethod.value}" + (f", seed {design.randomizationSeed}" if design.randomizationSeed is not None else ""), "",
    "How each quantity was measured is in `dataDictionary.csv` (method, unit, limits, timing) and in the report.", "",
    "## Files", "",
    "| File | Holds |", "|---|---|",
    "| data/plots.csv | One row a plot: its place, its treatment and the value each assessment analyses |",
    "| data/values.csv | Every value as recorded, each subsample and each excluded value among them |",
    "| data/treatments.csv | What each treatment is made of |",
    *(["| data/deviations.csv | What happened that the plan did not foresee, and what it did to the analysis |"] if "deviations.csv" in tables else []),
    *(["| data/weather.csv | The weather day by day |"] if "weather.csv" in tables else []),
    "| data/dataDictionary.csv | What every column of these files means, its unit, its permitted values and how a missing value looks |",
    "| analysis/analysis.R, analysis/analysis.sas | The analysis of variance and comparisons of means in R and SAS, reading data/plots.csv |",
    "| report.docx, report.md | The report with its analyses, assumption checks and methods |",
    "| trial.json | The whole trial, machine-readable, for import into OpenFurrow |",
    "| ro-crate-metadata.json | This description for machines (RO-Crate 1.1) |", "| SHA256SUMS | A checksum of every file |", "",
    "All tables are CSV in UTF-8 with a header row, a dot as decimal mark and dates as YYYY-MM-DD. A missing value is blank.", "",
    "## How the numbers came about", "",
    f"Analysed with OpenFurrow {softwareVersion}, settings {', '.join(f'{key} = {value}' for key, value in settings.items())}.",
    "Its statistics are checked against published tables and R (VALIDATION.md of the software). Subsamples are not replicates: a plot's subsamples make one value.", "",
    f"- Content hash (SHA-256) of trial.json as published here: `{contentHash(document)}`",
    f"- Content hash of the trial as recorded, with the names of people that are left out here: `{contentHash(original)}`", "",
    "People's names are left out, apart from those the dataset is by.", ""]
  return "\n".join(lines)


def _crate(document: TrialDocument, facts: DatasetFacts, files: dict[str, bytes], dictionary: list[list[Any]]) -> dict:
  licence, address = licenceNames[facts.licence]
  media = {"csv": "text/csv", "md": "text/markdown", "json": "application/json", "R": "text/x-r", "sas": "text/x-sas",
           "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}
  people = [{"@id": f"https://orcid.org/{creator.orcid}" if creator.orcid else f"#creator-{number}", "@type": "Person", "name": creator.name,
             **({"affiliation": creator.affiliation} if creator.affiliation else {})} for number, creator in enumerate(facts.creators, start=1)]
  measured = [{"@type": "PropertyValue", "name": row[2], **({"unitText": row[3]} if row[3] else {}), **({"measurementTechnique": row[10]} if row[10] else {}),
               **({"propertyID": row[11].rsplit(" ", 1)[1]} if row[11] else {})}
              for row in dictionary[1:] if row[7]]
  return {"@context": "https://w3id.org/ro/crate/1.1/context", "@graph": [
    {"@id": "ro-crate-metadata.json", "@type": "CreativeWork", "conformsTo": {"@id": "https://w3id.org/ro/crate/1.1"}, "about": {"@id": "./"}},
    {"@id": "./", "@type": "Dataset", "name": facts.title, "description": facts.description, "datePublished": facts.publishedOn.isoformat(),
     "license": {"@id": address}, "author": [{"@id": person["@id"]} for person in people], "keywords": facts.keywords,
     "identifier": f"sha256:{contentHash(document)}", "variableMeasured": measured, "hasPart": [{"@id": name} for name in files],
     **({"funding": facts.funding} if facts.funding else {})},
    {"@id": address, "@type": "CreativeWork", "name": licence, "identifier": facts.licence.value}, *people,
    {"@id": "https://github.com/rbraunm/openfurrow", "@type": "SoftwareApplication", "name": "OpenFurrow", "softwareVersion": softwareVersion, "schemaVersion": schemaVersion},
    *({"@id": name, "@type": "File", "contentSize": str(len(content)), "encodingFormat": media[name.rsplit(".", 1)[1]], "sha256": hashlib.sha256(content).hexdigest()}
      for name, content in files.items())]}


def datasetArchive(original: TrialDocument, settings: dict[str, Any], facts: DatasetFacts, reportMarkdown: str, reportInWord: bytes) -> bytes:
  """The dataset as a zip archive; the same trial and facts give the same bytes. The report is of the document without names."""
  document = withoutNames(original)
  table = PlotTable(document)
  tables = {"plots.csv": table.table(), "values.csv": valueRows(document, table), "treatments.csv": treatmentRows(document)}
  if document.deviations:
    rows = [["number", "kind", "noticedOn", "description", "extent", "blocks", "plots", "consequence", "withdrawn"]]
    rows += [[one.number, one.kind.value, one.noticedOn, one.description, one.extent.value, " ".join(map(str, one.blocks)), " ".join(map(str, one.plotNumbers)),
              one.consequence.value, "yes" if one.withdrawal else ""] for one in document.deviations]
    tables["deviations.csv"] = rows
  units: dict[str, str] = {}
  if document.package.weather:
    tables["weather.csv"], units = _weatherRows(document)
  dictionary = _dictionary(document, table, tables, units)
  files = {f"data/{name}": csvBytes(rows) for name, rows in tables.items()}
  files["data/dataDictionary.csv"] = csvBytes(dictionary)
  scripts = analysisMembers(table, settings)
  files |= {f"analysis/{name}": content.replace("plots.csv", "../data/plots.csv").encode("utf-8") for name, content in scripts.items()}
  files |= {"report.md": reportMarkdown.encode("utf-8"), "report.docx": reportInWord, "trial.json": canonicalBytes(document)}
  files["miappe.xlsx"] = miappeWorkbook(miappeOf(document, facts))
  files["README.md"] = _readme(document, original, facts, tables, settings).encode("utf-8")
  files["ro-crate-metadata.json"] = (json.dumps(_crate(document, facts, files, dictionary), indent=2, ensure_ascii=False) + "\n").encode("utf-8")
  files["SHA256SUMS"] = "".join(f"{hashlib.sha256(content).hexdigest()}  {name}\n" for name, content in sorted(files.items())).encode("utf-8")
  out = io.BytesIO()
  with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
    for name, content in files.items():
      info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
      info.compress_type, info.create_system, info.external_attr = zipfile.ZIP_DEFLATED, 3, 0o644 << 16
      archive.writestr(info, content)
  return out.getvalue()
