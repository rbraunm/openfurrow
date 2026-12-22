# SPDX-License-Identifier: Apache-2.0
"""A field layout as planted, read from a CSV file."""

from __future__ import annotations

import csv
import io

from pydantic import BaseModel, ConfigDict

from openfurrow.schema.layout import PlotAssignment

layoutColumns = ("plotNumber", "block", "positionInBlock", "treatmentCode")
optionalColumns = ("mainPlot", "incompleteBlock", "row", "column")


class LayoutFileError(ValueError):
  """A layout file that cannot be read as plots."""


class LayoutFile(BaseModel):
  """The plots a layout file lists, in file order, and the columns it has that a layout does not read."""

  model_config = ConfigDict(extra="forbid")

  plots: list[PlotAssignment]
  columns: list[str]
  unreadColumns: list[str]


def readLayoutCsv(data: bytes) -> LayoutFile:
  """The plots a layout CSV lists."""
  try:
    text = data.decode("utf-8-sig")
  except UnicodeDecodeError as error:
    raise LayoutFileError(f"the layout file is not UTF-8 text (byte {error.start}); save it as CSV UTF-8") from error
  reader = csv.DictReader(io.StringIO(text, newline=""))
  header = reader.fieldnames or []
  missing = [column for column in layoutColumns if column not in header]
  if missing:
    raise LayoutFileError(f"the layout file lacks the column(s) {missing}; it needs {list(layoutColumns)}")
  # A row without its column says nothing about where a plot stands.
  placed = {"row", "column"} <= set(header)
  read = [*layoutColumns, *(column for column in optionalColumns if column in header and (placed or column not in ("row", "column")))]
  plots = []
  for rowNumber, row in enumerate(reader, start=2):
    try:
      numbers = {column: int(row[column].strip()) for column in layoutColumns[:3]}
    except (ValueError, AttributeError) as error:
      raise LayoutFileError(f"row {rowNumber}: plotNumber, block and positionInBlock are whole numbers") from error
    treatmentCode = (row["treatmentCode"] or "").strip()
    if not treatmentCode:
      raise LayoutFileError(f"row {rowNumber}: treatmentCode is empty")
    for column in read[len(layoutColumns):]:
      written = (row.get(column) or "").strip()
      if written:
        if not (written.isascii() and written.isdigit() and int(written) > 0):
          raise LayoutFileError(f"row {rowNumber}: {column} is a whole number from 1, not '{written}'")
        numbers[column] = int(written)
    plots.append(PlotAssignment(treatmentCode=treatmentCode, **numbers))
  if not plots:
    raise LayoutFileError("the layout file lists no plots")
  return LayoutFile(plots=plots, columns=read, unreadColumns=[column for column in header if column not in read])
