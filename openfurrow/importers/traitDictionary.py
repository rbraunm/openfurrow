# SPDX-License-Identifier: Apache-2.0
"""Reading a crop's trait dictionary as Crop Ontology publishes it: the workbook of template 5, or a comma-separated file with the same columns."""

from __future__ import annotations

import csv
import io
import re
import zipfile
from pathlib import Path

from openfurrow.schema.traitDictionary import ScaleClass, TraitVariable, mostCategories

columns = {
  "variableIdentifier": "Variable ID", "variableName": "Variable name", "crop": "Crop", "traitIdentifier": "Trait ID", "traitName": "Trait name",
  "traitClass": "Trait class", "traitDescription": "Trait description", "entity": "Entity", "methodIdentifier": "Method ID", "methodName": "Method name",
  "methodClass": "Method class", "methodDescription": "Method description", "scaleIdentifier": "Scale ID", "scaleName": "Scale name",
  "scaleClass": "Scale class", "decimalPlaces": "Decimal places", "lowerLimit": "Lower limit", "upperLimit": "Upper limit",
}
needed = ("Variable ID", "Variable name", "Trait name", "Scale class")
longestFile = 20_000_000


class TraitDictionaryError(ValueError):
  """A file that is no trait dictionary, or a variable in it that cannot be read."""


def _rowsOfWorkbook(content: bytes) -> list[list[str]]:
  """The first sheet of an xlsx as rows of text; the published dictionaries hold their text in the cells themselves."""
  try:
    with zipfile.ZipFile(io.BytesIO(content)) as bundle:
      names = [name for name in bundle.namelist() if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", name)]
      if not names:
        raise TraitDictionaryError("the workbook holds no sheet")
      sheet = bundle.read(sorted(names)[0]).decode("utf-8")
      shared = ([re.sub("<[^>]+>", "", one) for one in re.findall(r"<si>(.*?)</si>", bundle.read("xl/sharedStrings.xml").decode("utf-8"), re.S)]
                if "xl/sharedStrings.xml" in bundle.namelist() else [])
  except zipfile.BadZipFile as error:
    raise TraitDictionaryError("the file is no workbook and no comma-separated file") from error
  rows = []
  for row in re.findall(r"<row[^>]*>(.*?)</row>", sheet, re.S):
    held = []
    for cell in re.findall(r"<c([^>]*)>(.*?)</c>", row, re.S):
      value = re.sub("<[^>]+>", "", cell[1]).strip()
      held.append(shared[int(value)] if 't="s"' in cell[0] and value.isdigit() and int(value) < len(shared) else value)
    rows.append(held)
  return rows


def readTraitDictionary(path: str | Path) -> list[TraitVariable]:
  """The variables of a dictionary file, in the order it holds them; a file that is no dictionary is refused by the columns it lacks."""
  content = Path(path).read_bytes()
  if len(content) > longestFile:
    raise TraitDictionaryError(f"'{Path(path).name}' is {len(content)} bytes, more than the {longestFile} a dictionary is read from")
  if content[:2] == b"PK":
    rows = _rowsOfWorkbook(content)
  else:
    rows = [row for row in csv.reader(io.StringIO(content.decode("utf-8-sig", "replace")))]
  if not rows:
    raise TraitDictionaryError(f"'{Path(path).name}' is empty")
  header = [one.strip() for one in rows[0]]
  lacking = [name for name in needed if name not in header]
  if lacking:
    raise TraitDictionaryError(f"'{Path(path).name}' is no trait dictionary of Crop Ontology's template: it has no column {', '.join(lacking)}")
  places = {name: header.index(name) for name in header}
  held = []
  for number, row in enumerate(rows[1:], start=2):
    said = {name: (row[places[column]].strip() if places.get(column) is not None and places[column] < len(row) else "")
            for name, column in columns.items()}
    if not said["variableIdentifier"]:
      continue
    categories = [row[places[f"Category {index}"]].strip() for index in range(1, mostCategories + 1)
                  if places.get(f"Category {index}") is not None and places[f"Category {index}"] < len(row) and row[places[f"Category {index}"]].strip()]
    try:
      held.append(TraitVariable.model_validate(
        {name: value or None for name, value in said.items() if name not in ("decimalPlaces", "lowerLimit", "upperLimit", "scaleClass", "crop")}
        | {"crop": said["crop"] or "unnamed crop", "scaleClass": ScaleClass(said["scaleClass"] or "Text"),
           "decimalPlaces": int(float(said["decimalPlaces"])) if said["decimalPlaces"] else None,
           "lowerLimit": float(said["lowerLimit"]) if said["lowerLimit"] else None,
           "upperLimit": float(said["upperLimit"]) if said["upperLimit"] else None,
           "categories": categories}))
    except ValueError as error:
      raise TraitDictionaryError(f"row {number} of '{Path(path).name}': {error}") from error
  if not held:
    raise TraitDictionaryError(f"'{Path(path).name}' holds no variable")
  return held
