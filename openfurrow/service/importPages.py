# SPDX-License-Identifier: Apache-2.0
"""Importing a file of values: upload, preview, column mapping, import, and the reconciliation of every row."""

from __future__ import annotations

import csv
import io
from collections.abc import Callable

from flask import Blueprint, Response, render_template, request
from pydantic import ValidationError

from openfurrow.config import ImportProfile
from openfurrow.importers.entry import writeEntry
from openfurrow.interop.fieldbook import (
  fieldBookImportProfile,
  fieldBookTraitColumn,
  fieldBookValueColumn,
  fieldUniqueIDColumn,
)
from openfurrow.workspace import NotFoundError, ObservationImportError, Workspace


class _MappingProblem(Exception):
  """A choice missing from the column mapping, named by its catalog key."""

  def __init__(self, key: str) -> None:
    super().__init__(key)
    self.key = key


_plotColumnNames = {"plotnumber", "plot", "plotno", "plotid", "parcela", "parcelle"}
_assessmentColumnNames = {"assessmentcode", "assessment", "trait"}
_valueColumnNames = {"value", "valor", "valeur"}
_subsampleColumnNames = {"subsample", "subsamplenumber", "submuestra", "souséchantillon", "sample"}


def _normalized(name: str) -> str:
  return "".join(character for character in name.lower() if character.isalnum())


def _suggestedMapping(table, package, profile) -> dict:
  """A first mapping by column names, shown for the person to confirm or change."""
  names = [_normalized(name) for name in table.header]

  def find(candidates):
    return next((index for index, name in enumerate(names) if name in candidates), None)

  plot = find(_plotColumnNames | {_normalized(profile.long.plotNumber), _normalized(profile.wide.plotNumber),
                                  _normalized(fieldUniqueIDColumn)})
  assessment = find(_assessmentColumnNames | {_normalized(profile.long.assessmentCode), _normalized(fieldBookTraitColumn)})
  value = find(_valueColumnNames | {_normalized(profile.long.value), _normalized(fieldBookValueColumn)})
  subsample = find(_subsampleColumnNames)
  codes = {_normalized(a.assessmentCode): a.assessmentCode for a in package.recordedAssessments}
  return {
    "shape": "long" if assessment is not None and value is not None else "wide",
    "plot": plot,
    "columns": {index: codes.get(name, "") for index, name in enumerate(names) if index != plot},
    "longPlot": plot,
    "longAssessment": assessment,
    "longValue": value,
    "longSubsample": subsample,
    "decimal": profile.parsing.decimalSeparator,
  }


def _formMapping(table) -> dict:
  def index(field):
    text = request.form.get(field, "")
    return int(text) if text.isdigit() and int(text) < len(table.header) else None

  return {
    "shape": request.form.get("shape", ""),
    "plot": index("plot"),
    "columns": {column: request.form.get(f"column-{column}", "") for column in range(len(table.header))},
    "longPlot": index("longPlot"),
    "longAssessment": index("longAssessment"),
    "longValue": index("longValue"),
    "longSubsample": index("longSubsample"),
    "decimal": request.form.get("decimal", ""),
  }


def _profileFor(mapping, table, base, package):
  """The import profile the person's mapping states; every choice must be made."""
  if mapping["decimal"] not in (".", ","):
    raise _MappingProblem("web.importFile.problem.decimal")
  header = table.header
  parsing = {"decimalSeparator": mapping["decimal"]}
  if mapping["shape"] == "wide":
    if mapping["plot"] is None:
      raise _MappingProblem("web.importFile.problem.plotColumn")
    columns = {header[index]: code for index, code in mapping["columns"].items() if code}
    if not columns:
      raise _MappingProblem("web.importFile.problem.noAssessmentColumn")
    takesSubsamples = {a.assessmentCode for a in package.assessments if a.subsamples is not None}
    codes = [code for code in columns.values() if code not in takesSubsamples]
    if len(set(codes)) != len(codes):
      raise _MappingProblem("web.importFile.problem.repeatedAssessment")
    return base.withOverrides(
      format="wide", parsing=parsing,
      wide={"plotNumber": header[mapping["plot"]], "assessmentColumns": columns, "ignoreColumns": []},
    )
  if mapping["shape"] == "long":
    chosen = [mapping["longPlot"], mapping["longAssessment"], mapping["longValue"]]
    if None in chosen:
      raise _MappingProblem("web.importFile.problem.longColumns")
    subsample = mapping["longSubsample"]
    if len(set(chosen + ([subsample] if subsample is not None else []))) != len(chosen) + (subsample is not None):
      raise _MappingProblem("web.importFile.problem.sameColumn")
    return base.withOverrides(
      format="long", parsing=parsing,
      long={"plotNumber": header[chosen[0]], "assessmentCode": header[chosen[1]], "value": header[chosen[2]],
            "subsample": None if subsample is None else header[subsample]} | _fieldBookCircumstances(header, header[chosen[1]]),
    )
  raise _MappingProblem("web.importFile.problem.shape")


def _fieldBookCircumstances(header: list[str], assessmentColumn: str) -> dict:
  """The columns of a Field Book export that say when, by whom and where; no other file is read as if it had them."""
  if assessmentColumn != fieldBookTraitColumn:
    return {}
  long = fieldBookImportProfile(header).long
  return {role: getattr(long, role) for role in ("observedAt", "observedBy", "observedWhere")}


def _mappingAsBefore(table, mapping: dict | None) -> dict | None:
  """The choices of an earlier import of a file with these columns, for the person to confirm or change."""
  if mapping is None:
    return None
  place = {name: index for index, name in enumerate(table.header)}
  read = {column["column"]: column["assessmentCode"] for column in mapping["assessmentColumns"]}
  long = mapping["format"] == "long"
  return {
    "shape": mapping["format"],
    "plot": place[mapping["plotNumber"]],
    "columns": {index: read.get(name, "") for name, index in place.items()},
    "longPlot": place[mapping["plotNumber"]],
    "longAssessment": place[mapping["assessmentCode"]] if long else None,
    "longValue": place[mapping["value"]] if long else None,
    "longSubsample": place[mapping["subsample"]] if long and mapping["subsample"] else None,
    "decimal": mapping["decimalSeparator"],
    "asBefore": True,
  }


def registerImportPages(
  blueprint: Blueprint, workspace: Workspace, importProfile: ImportProfile, translatorOf: Callable, contextOf: Callable,
) -> None:
  @blueprint.route("/trials/<trialCode>/import", methods=["GET", "POST"])
  def importFile(trialCode: str) -> Response:
    """Upload a file, preview it, map its columns, then import."""
    translator = translatorOf()
    package = workspace.loadPackage(trialCode)
    context = {
      "package": package, "table": None, "problem": None, "imported": None,
      "assessments": [
        {"code": assessment.assessmentCode, "rating": package.ratingFor(assessment.assessmentCode)}
        for assessment in package.recordedAssessments
      ],
      "subsampleAssessments": ", ".join(
        f"{a.assessmentCode} ({a.subsamples.count})" for a in package.assessments if a.subsamples is not None
      ),
    }
    if request.method == "GET":
      return Response(render_template("importFile.html", **context, **contextOf(translator)))
    try:
      upload = request.files.get("file")
      if upload and upload.filename:
        fileName, data = upload.filename, upload.read()
        key = workspace.stageUpload(trialCode, fileName, data)
      else:
        key = request.form.get("upload", "")
        if not key:
          raise _MappingProblem("web.importFile.problem.noFile")
        fileName, data = workspace.stagedUpload(trialCode, key)
      requestedSheet = request.form.get("sheet") or None
      table = workspace.readObservationTable(fileName, data, requestedSheet)
      sameSheet = "shape" in request.form and request.form.get("previewedSheet", "") == (table.sheetName or "")
      mapping = _formMapping(table) if sameSheet else (
        _mappingAsBefore(table, workspace.lastMapping(trialCode, table.header)) or _suggestedMapping(table, package, importProfile))
      context |= {
        "table": table, "fileName": fileName, "upload": key,
        "mapping": mapping,
      }
      if request.form.get("action") == "import" and sameSheet:
        result = workspace.importObservationFile(
          trialCode, fileName, data, _profileFor(mapping, table, importProfile, package), table.sheetName)
        workspace.discardUpload(trialCode, key)
        layout = workspace.layoutFor(trialCode)
        context["imported"] = {
          "fileID": workspace.receivedFiles(trialCode)[-1].fileID,
          "count": len(result.observations),
          "warnings": [warning.message for warning in result.warnings],
          "assessments": workspace.countImported(trialCode, result),
          "plotCount": len(layout.plots) + len(layout.checkPlots),
        }
    except _MappingProblem as problem:
      context["problem"] = translator.text(problem.key)
    except (ObservationImportError, ValidationError, NotFoundError) as error:
      context["problem"] = translator.text("web.import.error", reason=str(error))
    status = 400 if context["problem"] else 200
    return Response(render_template("importFile.html", **context, **contextOf(translator)), status=status)

  @blueprint.get("/trials/<trialCode>/received/<int:fileID>/reconciliation")
  def reconciliation(trialCode: str, fileID: int) -> Response:
    """Every row of an imported file beside what became of it, and the plots it had nothing for, as CSV."""
    translator = translatorOf()
    rows = workspace.reconcile(trialCode, fileID)
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow([translator.text(f"web.reconciliation.column.{column}") for column in ("row", "plot", "assessment", "subsample", "source", "value", "outcome")])
    for row in rows:
      writer.writerow([
        row.rowNumber or "", row.plotNumber, row.assessmentCode, row.subsample or "", row.sourceText or "",
        "" if row.value is None else writeEntry(row.value, translator.decimalSeparator),
        translator.text(f"web.reconciliation.outcome.{row.outcome.value}")])
    return Response(
      "\ufeff" + out.getvalue(), mimetype="text/csv; charset=utf-8",
      headers={"Content-Disposition": f"attachment; filename=reconciliation-{fileID}.csv"})
