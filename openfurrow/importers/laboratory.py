# SPDX-License-Identifier: Apache-2.0
"""Reading a laboratory's result file: a row per sample, a column per assessment it was sent for."""

from __future__ import annotations

from collections.abc import Sequence

from openfurrow.importers.spreadsheet import readTable
from openfurrow.schema.assessment import AssessmentDataType, Rating, longestText
from openfurrow.schema.dateAndTime import isCalendarDay
from openfurrow.schema.sample import Sample, SampleError
from openfurrow.schema.trialPackage import TrialPackage

sampleColumnNames = ("sample", "samplecode", "sampleid", "sampleidentifier", "labsample", "laboratorysample")
belowDetection = ("na", "nd", "notdetected", "belowloq", "belowlod", "lt", "trace")


def _folded(name: str) -> str:
  return "".join(character for character in name.casefold() if character.isalnum())


def _valueOf(text: str, rating: Rating, where: str) -> float | str:
  if rating.dataType is AssessmentDataType.numeric:
    try:
      return float(text)
    except ValueError as error:
      if _folded(text) in belowDetection or text.startswith("<"):
        raise SampleError(
          f"{where}: '{text}' says the laboratory found less than it can measure, and what that is worth in the "
          f"analysis is not for this tool to decide. Put the number you stand behind in the file, or leave the cell "
          f"empty and record on the entry page that there was nothing to find"
        ) from error
      raise SampleError(f"{where}: '{text}' is no number") from error
  if rating.dataType is AssessmentDataType.date:
    if not isCalendarDay(text):
      raise SampleError(f"{where}: '{text}' is no day, which is written as 2026-10-02")
    return text
  if rating.dataType is AssessmentDataType.text:
    if len(text) > longestText:
      raise SampleError(f"{where}: the text is {len(text)} characters long, and at most {longestText} are kept")
    return text
  if rating.allowedValues is not None and text not in rating.allowedValues:
    raise SampleError(f"{where}: '{text}' is not one of {rating.allowedValues}")
  return text


def resultsFromFile(
  fileName: str, data: bytes, package: TrialPackage, samples: Sequence[Sample], sheetName: str | None = None,
) -> dict[str, dict[str, float | str]]:
  """What a laboratory reported, by sample code and assessment code, read from the file it returned."""
  table = readTable(fileName, data, sheetName)
  header = [_folded(name) for name in table.header]
  found = [position for position, name in enumerate(header) if name in sampleColumnNames]
  if not found:
    raise SampleError(
      f"'{fileName}': no column names the sample; one of {list(sampleColumnNames)} is expected, and the file has "
      f"{table.header}"
    )
  if len(found) > 1:
    raise SampleError(f"'{fileName}': {[table.header[position] for position in found]} all name the sample; keep one")
  byFoldedCode = {_folded(code): code for code in (assessment.assessmentCode for assessment in package.assessments)}
  columns: dict[int, str] = {}
  for position, name in enumerate(header):
    if position in found or not name:
      continue
    code = byFoldedCode.get(name)
    if code is None:
      raise SampleError(
        f"'{fileName}': column '{table.header[position]}' is no assessment of the trial; name each column of results "
        f"after the assessment it fills, or leave it out of the file"
      )
    if code in columns.values():
      raise SampleError(f"'{fileName}': assessment '{code}' is in two columns")
    columns[position] = code
  if not columns:
    raise SampleError(f"'{fileName}': no column names an assessment of the trial, so the file reports nothing")
  known = {sample.sampleCode: sample for sample in samples}
  results: dict[str, dict[str, float | str]] = {}
  for row, rowNumber in zip(table.rows, table.rowNumbers):
    sampleCode = row[found[0]].strip()
    if not sampleCode:
      continue
    if sampleCode not in known:
      raise SampleError(f"'{fileName}' row {rowNumber}: '{sampleCode}' is no sample of this trial")
    if sampleCode in results:
      raise SampleError(f"'{fileName}' row {rowNumber}: sample '{sampleCode}' is reported twice")
    reported: dict[str, float | str] = {}
    for position, code in columns.items():
      text = (row[position] if position < len(row) else "").strip()
      if not text:
        continue
      where = f"'{fileName}' row {rowNumber}, assessment '{code}'"
      reported[code] = _valueOf(text, package.ratingFor(code), where)
    if reported:
      results[sampleCode] = reported
  if not results:
    raise SampleError(f"'{fileName}': no row reports a result")
  return results
