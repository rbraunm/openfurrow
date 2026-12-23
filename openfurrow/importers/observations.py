# SPDX-License-Identifier: Apache-2.0
"""Import observations from a CSV or a workbook into the canonical long-format atom."""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from openfurrow.config.profile import ImportFormat, ImportProfile
from openfurrow.i18n.phrase import Phrase
from openfurrow.importers.spreadsheet import SheetTable, SpreadsheetError, readTable
from openfurrow.schema.observation import Observation
from openfurrow.schema.dateAndTime import isCalendarDay
from openfurrow.schema.assessment import AssessmentDataType, Rating, longestText
from openfurrow.schema.trialPackage import TrialPackage
from openfurrow.schema.layout import TrialLayout
from openfurrow.schema.valueRecord import Circumstance

_observed = ("observedAt", "observedBy", "observedWhere")


class ObservationImportError(ValueError):
  """An observation file is malformed, or a value does not fit its rating; `phrase` says why where a rater reads it."""

  def __init__(self, message: str, phrase: Phrase | None = None) -> None:
    super().__init__(message)
    self.phrase = phrase


class ImportWarning(BaseModel):
  """A non-fatal note raised during import."""

  model_config = ConfigDict(extra="forbid")

  kind: str
  message: str
  rowNumber: int | None = None
  plotNumber: int | None = None
  assessmentCode: str | None = None


class MappedColumn(BaseModel):
  """A column of a wide file, and the assessment and subsample its values were read as."""

  model_config = ConfigDict(extra="forbid")

  column: str
  assessmentCode: str
  subsample: int | None = None


class ColumnMapping(BaseModel):
  """The columns an import read and how it read their values: the profile, resolved against the file's header."""

  model_config = ConfigDict(extra="forbid")

  format: ImportFormat
  plotNumber: str
  assessmentCode: str | None = Field(default=None, description="Long format: the column of assessment codes.")
  value: str | None = Field(default=None, description="Long format: the column of values.")
  subsample: str | None = Field(default=None, description="Long format: the column numbering subsamples.")
  observedAt: str | None = Field(default=None, description="Long format: the column saying when each value was taken.")
  observedBy: str | None = Field(default=None, description="Long format: the column naming who took each value.")
  observedWhere: str | None = Field(default=None, description="Long format: the column saying where each value was taken.")
  assessmentColumns: list[MappedColumn] = Field(default_factory=list, description="Wide format: each column read.")
  unreadColumns: list[str]
  decimalSeparator: str
  naTokens: list[str]


class ImportResult(BaseModel):
  """The outcome of an import: the observations with who took them when, any warnings, and the column mapping used."""

  model_config = ConfigDict(extra="forbid")

  observations: list[Observation]
  circumstances: list[Circumstance | None] = Field(description="One for each observation, or None where the file says nothing.")
  warnings: list[ImportWarning]
  mapping: ColumnMapping


class AssessmentCount(BaseModel):
  """How one assessment came out of an import, against the plots of the trial."""

  model_config = ConfigDict(extra="forbid")

  assessmentCode: str
  values: int
  missing: int
  plotsWithout: list[int]


def countByAssessment(result: ImportResult, layout: TrialLayout) -> list[AssessmentCount]:
  """Each imported assessment's values, its marked-missing values, and the plots the file left out."""
  plots = sorted({plot.plotNumber for plot in layout.plots} | {check.plotNumber for check in layout.checkPlots})
  codes = list(dict.fromkeys(observation.assessmentCode for observation in result.observations))
  counts = []
  for code in codes:
    given = [observation for observation in result.observations if observation.assessmentCode == code]
    present = {observation.plotNumber for observation in given}
    counts.append(AssessmentCount(
      assessmentCode=code,
      values=sum(observation.value is not None for observation in given),
      missing=sum(observation.value is None for observation in given),
      plotsWithout=[number for number in plots if number not in present],
    ))
  return counts


def importObservations(
  path: str | Path,
  package: TrialPackage,
  layout: TrialLayout,
  profile: ImportProfile | None = None,
  sheetName: str | None = None,
) -> ImportResult:
  """Read an observation .csv or .xlsx file and return validated observations plus warnings."""
  path = Path(path)
  try:
    table = readTable(path.name, path.read_bytes(), sheetName)
  except SpreadsheetError as error:
    raise ObservationImportError(str(error)) from error
  return importTable(table, package, layout, profile)


def importTable(
  table: SheetTable,
  package: TrialPackage,
  layout: TrialLayout,
  profile: ImportProfile | None = None,
) -> ImportResult:
  """Validate a table's observations against the trial and return them plus warnings."""
  if layout.trialCode != package.trial.trialCode:
    raise ObservationImportError(
      f"layout trialCode '{layout.trialCode}' does not match package trial '{package.trial.trialCode}'"
    )
  profile = profile or ImportProfile()
  assessments = _ratingsOf(package)
  subsampleCounts = _subsampleCounts(package)
  validPlots = {plot.plotNumber for plot in layout.plots} | {check.plotNumber for check in layout.checkPlots}

  parsed, read = readRows(table, package, profile)
  mapping = ColumnMapping(
    format=profile.format, decimalSeparator=profile.parsing.decimalSeparator, naTokens=profile.parsing.naTokens,
    unreadColumns=[column for column in table.header if column not in _columnsOf(read)], **read,
  )

  observations: list[Observation] = []
  warnings: list[ImportWarning] = []
  seen: set[tuple[int, str, int | None]] = set()
  circumstances: list[Circumstance | None] = []
  for rowNumber, plotNumber, assessmentCode, subsample, rawValue, circumstance in parsed:
    if plotNumber not in validPlots:
      raise ObservationImportError(
        f"row {rowNumber}: plot {plotNumber} is not in the trial layout"
      )
    count = subsampleCounts.get(assessmentCode)
    if count is None and subsample is not None:
      raise ObservationImportError(
        f"row {rowNumber}: subsample {subsample} given, but assessment '{assessmentCode}' takes no subsamples"
      )
    if count is not None and subsample is None:
      raise ObservationImportError(
        f"row {rowNumber}: assessment '{assessmentCode}' takes {count} subsamples; the row gives no subsample number"
      )
    if count is not None and subsample > count:
      raise ObservationImportError(
        f"row {rowNumber}: subsample {subsample} is beyond the {count} assessment '{assessmentCode}' takes"
      )
    key = (plotNumber, assessmentCode, subsample)
    if key in seen:
      which = "" if subsample is None else f" subsample {subsample}"
      raise ObservationImportError(
        f"row {rowNumber}: duplicate observation for plot {plotNumber} assessment '{assessmentCode}'{which}"
      )
    seen.add(key)

    value, warning = parseValue(
      rawValue, assessmentCode, assessments[assessmentCode], profile, rowNumber, plotNumber
    )
    observations.append(
      Observation(plotNumber=plotNumber, assessmentCode=assessmentCode, value=value, subsample=subsample)
    )
    circumstances.append(circumstance)
    if warning is not None:
      warnings.append(warning)

  return ImportResult(observations=observations, circumstances=circumstances, warnings=warnings, mapping=mapping)


def _ratingsOf(package: TrialPackage) -> dict[str, Rating]:
  return {assessment.assessmentCode: package.ratingFor(assessment.assessmentCode) for assessment in package.recordedAssessments}


def _subsampleCounts(package: TrialPackage) -> dict[str, int]:
  return {assessment.assessmentCode: assessment.subsamples.count
          for assessment in package.assessments if assessment.subsamples is not None}


def readRows(table: SheetTable, package: TrialPackage, profile: ImportProfile) -> tuple[list[tuple], dict]:
  """Each value of a table as (row, plot, assessment, subsample, text, circumstance), and the columns read."""
  rows = [(rowNumber, dict(zip(table.header, cells))) for rowNumber, cells in zip(table.rowNumbers, table.rows)]
  if profile.format is ImportFormat.long:
    return _parseLong(rows, table.header, profile, _ratingsOf(package))
  return _parseWide(rows, table.header, profile, _ratingsOf(package), _subsampleCounts(package))


def _columnsOf(read: dict) -> set[str]:
  named = {read[role] for role in ("plotNumber", "assessmentCode", "value", "subsample", *_observed) if read.get(role) is not None}
  return named | {mapped.column for mapped in read.get("assessmentColumns", [])}


def _requireColumns(fieldnames: list[str], needed: list[str], role: str) -> None:
  missing = [column for column in needed if column not in fieldnames]
  if missing:
    raise ObservationImportError(f"{role} column(s) not found in the header: {missing}")


def _parseLong(rows, fieldnames, profile, assessments):
  columns = profile.long
  observed = {role: getattr(columns, role) for role in _observed if getattr(columns, role) is not None}
  needed = [columns.plotNumber, columns.assessmentCode, columns.value] + ([columns.subsample] if columns.subsample else [])
  needed += list(observed.values())
  _requireColumns(fieldnames, needed, "long-format")
  parsed = []
  for rowNumber, row in rows:
    plotNumber = _parsePlotNumber(row[columns.plotNumber], rowNumber)
    assessmentCode = (row[columns.assessmentCode] or "").strip()
    if assessmentCode not in assessments:
      raise ObservationImportError(
        f"row {rowNumber}: assessment '{assessmentCode}' is not defined in the trial package"
      )
    subsample = _parseSubsample(row[columns.subsample], rowNumber) if columns.subsample else None
    parsed.append((rowNumber, plotNumber, assessmentCode, subsample, row[columns.value], _circumstance(row, observed, rowNumber)))
  return parsed, {"plotNumber": columns.plotNumber, "assessmentCode": columns.assessmentCode, "value": columns.value,
                  "subsample": columns.subsample} | observed


def _circumstance(row: dict, observed: dict[str, str], rowNumber: int) -> Circumstance | None:
  try:
    found = Circumstance(**{role: (row[column] or "").strip() or None for role, column in observed.items()})
  except ValidationError as error:
    problem = error.errors()[0]
    raise ObservationImportError(f"row {rowNumber}: {observed[problem['loc'][0]]}: {problem['msg']}") from error
  return found if found.stated else None


def _parseSubsample(rawText: str, rowNumber: int) -> int | None:
  text = (rawText or "").strip()
  if not text:
    return None
  if not text.isdigit() or int(text) < 1:
    raise ObservationImportError(f"row {rowNumber}: subsample '{rawText}' is not a whole number from 1")
  return int(text)


def _parseWide(rows, fieldnames, profile, assessments, subsampleCounts):
  columns = profile.wide
  _requireColumns(fieldnames, [columns.plotNumber], "wide-format plot")
  ignored = set(columns.ignoreColumns)
  if columns.assessmentColumns is not None:
    _requireColumns(fieldnames, list(columns.assessmentColumns), "wide-format assessment")
    assessmentColumns = columns.assessmentColumns
  else:
    assessmentColumns = {
      column: column for column in fieldnames if column != columns.plotNumber and column not in ignored
    }
  unknown = sorted(code for code in assessmentColumns.values() if code not in assessments)
  if unknown:
    raise ObservationImportError(
      f"wide-format assessment(s) not defined in the trial package, or worked out from others and so not recorded: {unknown}"
    )

  numbered: dict[str, int | None] = {}
  for code in dict.fromkeys(assessmentColumns.values()):
    columnsOf = [column for column, mapped in assessmentColumns.items() if mapped == code]
    if code not in subsampleCounts:
      if len(columnsOf) > 1:
        raise ObservationImportError(
          f"wide-format columns {columnsOf} all hold assessment '{code}', which takes no subsamples"
        )
      numbered[columnsOf[0]] = None
      continue
    if len(columnsOf) > subsampleCounts[code]:
      raise ObservationImportError(
        f"wide-format columns {columnsOf} hold assessment '{code}', which takes {subsampleCounts[code]} subsamples"
      )
    numbered |= {column: index for index, column in enumerate(columnsOf, start=1)}

  parsed = []
  for rowNumber, row in rows:
    plotNumber = _parsePlotNumber(row[columns.plotNumber], rowNumber)
    for column, assessmentCode in assessmentColumns.items():
      parsed.append((rowNumber, plotNumber, assessmentCode, numbered[column], row[column], None))
  return parsed, {"plotNumber": columns.plotNumber, "assessmentColumns": [
    MappedColumn(column=column, assessmentCode=assessmentCode, subsample=numbered[column])
    for column, assessmentCode in assessmentColumns.items()
  ]}


def _parsePlotNumber(rawText: str, rowNumber: int) -> int:
  text = (rawText or "").strip()
  try:
    return int(text)
  except ValueError as error:
    raise ObservationImportError(
      f"row {rowNumber}: plot number '{rawText}' is not an integer"
    ) from error


def parseValue(
  rawText: str,
  assessmentCode: str,
  rating: Rating,
  profile: ImportProfile,
  rowNumber: int,
  plotNumber: int,
) -> tuple[float | str | None, ImportWarning | None]:
  """The value a text says for an assessment, or None with a warning where it says there is none."""
  text = (rawText or "").strip()
  if text in profile.parsing.naTokens:
    warning = ImportWarning(
      kind="missingValue",
      message=f"plot {plotNumber} assessment '{assessmentCode}': value treated as missing",
      rowNumber=rowNumber,
      plotNumber=plotNumber,
      assessmentCode=assessmentCode,
    )
    return None, warning

  if rating.dataType is AssessmentDataType.numeric:
    return _parseNumeric(text, assessmentCode, rating, profile, rowNumber), None
  if rating.dataType is AssessmentDataType.text:
    if len(text) > longestText:
      raise ObservationImportError(f"row {rowNumber}: value for assessment '{assessmentCode}' is longer than the {longestText} characters a text value holds")
    return text, None
  if rating.dataType is AssessmentDataType.date:
    if not isCalendarDay(text):
      raise ObservationImportError(f"row {rowNumber}: value '{text}' for assessment '{assessmentCode}' is not a day of the calendar, written as 2026-04-30")
    return text, None
  return _parseCategorical(text, assessmentCode, rating, rowNumber), None


def _parseNumeric(text, assessmentCode, rating, profile, rowNumber):
  separator = profile.parsing.decimalSeparator
  normalized = text.replace(separator, ".") if separator != "." else text
  try:
    value = float(normalized)
  except ValueError as error:
    raise ObservationImportError(
      f"row {rowNumber}: value '{text}' for numeric assessment "
      f"'{assessmentCode}' is not a number"
    ) from error
  if rating.minValue is not None and value < rating.minValue:
    raise ObservationImportError(
      f"row {rowNumber}: value {value} for assessment '{assessmentCode}' "
      f"is below the minimum {rating.minValue}"
    )
  if rating.maxValue is not None and value > rating.maxValue:
    raise ObservationImportError(
      f"row {rowNumber}: value {value} for assessment '{assessmentCode}' "
      f"is above the maximum {rating.maxValue}"
    )
  return value


def _parseCategorical(text, assessmentCode, rating, rowNumber):
  if rating.allowedValues is None or text not in rating.allowedValues:
    raise ObservationImportError(
      f"row {rowNumber}: value '{text}' for assessment '{assessmentCode}' "
      f"is not one of {rating.allowedValues}"
    )
  return text
