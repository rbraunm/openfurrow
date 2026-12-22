# SPDX-License-Identifier: Apache-2.0
"""An Excel workbook (Office Open XML) of plain tables: a header row, then values, numbers and dates kept as such."""

from __future__ import annotations

import datetime
import io
import math
import re
import zipfile
from dataclasses import dataclass, field
from typing import Any
from xml.sax.saxutils import escape

_main = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_relations = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_packageRelations = "http://schemas.openxmlformats.org/package/2006/relationships"
_declaration = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
_firstDay = datetime.date(1899, 12, 30)
_unwritable = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f￾￿]")
_header, _date = 1, 2
longestSheetName = 31
_notInSheetNames = set("[]:*?/" + chr(92))
widest = 60


@dataclass
class Sheet:
  """One table: its first row is the header."""

  name: str
  rows: list[list[Any]] = field(default_factory=list)

  def __post_init__(self) -> None:
    if not 0 < len(self.name) <= longestSheetName or set(self.name) & _notInSheetNames:
      raise ValueError(f"{self.name!r} cannot name a sheet")


def columnLetters(index: int) -> str:
  """The letters of a column counted from 0: A, B, ... Z, AA."""
  letters = ""
  index += 1
  while index:
    index, rest = divmod(index - 1, 26)
    letters = chr(65 + rest) + letters
  return letters


def plainText(value: str) -> str:
  """The text with a mark in place of each character no XML file can hold."""
  return _unwritable.sub(chr(0xFFFD), value)


def _text(value: str) -> str:
  return escape(_unwritable.sub(lambda found: f"_x{ord(found.group()):04X}_", value))


def _cell(place: str, value: Any, style: int) -> str:
  if value is None or value == "":
    return ""
  styled = f' s="{style}"' if style else ""
  if isinstance(value, (int, float)) and not isinstance(value, bool):
    if not math.isfinite(value):
      raise ValueError(f"cell {place}: {value} is no number a workbook takes")
    return f'<c r="{place}"{styled}><v>{value!r}</v></c>'
  if isinstance(value, datetime.date) and not isinstance(value, datetime.datetime):
    return f'<c r="{place}" s="{_date}"><v>{(value - _firstDay).days}</v></c>'
  return f'<c r="{place}"{styled} t="inlineStr"><is><t xml:space="preserve">{_text(str(value))}</t></is></c>'


def _worksheet(sheet: Sheet) -> str:
  columns = max((len(row) for row in sheet.rows), default=0)
  widths = [min(widest, max([8] + [len(str(row[index])) + 2 for row in sheet.rows if index < len(row) and row[index] is not None]))
            for index in range(columns)]
  body = "".join(
    f'<row r="{number}">{"".join(_cell(f"{columnLetters(index)}{number}", value, _header if number == 1 else 0) for index, value in enumerate(row))}</row>'
    for number, row in enumerate(sheet.rows, start=1))
  widthsXML = "".join(f'<col min="{index}" max="{index}" width="{width}" customWidth="1"/>' for index, width in enumerate(widths, start=1))
  frozen = '<pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/>'
  return (f'{_declaration}<worksheet xmlns="{_main}"><sheetViews><sheetView workbookViewId="0">{frozen}</sheetView></sheetViews>'
          + (f"<cols>{widthsXML}</cols>" if widths else "") + f"<sheetData>{body}</sheetData></worksheet>")


_styles = (
  f'{_declaration}<styleSheet xmlns="{_main}">'
  '<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font><font><b/><sz val="11"/><name val="Calibri"/></font></fonts>'
  '<fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills>'
  '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
  '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
  '<cellXfs count="3"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
  '<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/>'
  '<xf numFmtId="14" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/></cellXfs>'
  '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>')


def workbookBytes(sheets: list[Sheet]) -> bytes:
  """The workbook's file; the same tables always give the same bytes."""
  names = [sheet.name for sheet in sheets]
  if not sheets or len({name.casefold() for name in names}) != len(names):
    raise ValueError("a workbook needs a sheet, each with a name of its own")
  numbers = range(1, len(sheets) + 1)
  spreadsheet = "application/vnd.openxmlformats-officedocument.spreadsheetml"
  parts = {
    "[Content_Types].xml": (
      '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
      '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
      f'<Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="{spreadsheet}.sheet.main+xml"/>'
      f'<Override PartName="/xl/styles.xml" ContentType="{spreadsheet}.styles+xml"/>'
      + "".join(f'<Override PartName="/xl/worksheets/sheet{number}.xml" ContentType="{spreadsheet}.worksheet+xml"/>' for number in numbers)
      + "</Types>"),
    "_rels/.rels": (f'<Relationships xmlns="{_packageRelations}"><Relationship Id="rId1" Type="{_relations}/officeDocument" '
                    'Target="xl/workbook.xml"/></Relationships>'),
    "xl/workbook.xml": (
      f'<workbook xmlns="{_main}" xmlns:r="{_relations}"><sheets>'
      + "".join(f'<sheet name="{escape(name, {chr(34): "&quot;"})}" sheetId="{number}" r:id="rId{number}"/>' for number, name in zip(numbers, names))
      + "</sheets></workbook>"),
    "xl/_rels/workbook.xml.rels": (
      f'<Relationships xmlns="{_packageRelations}">'
      + "".join(f'<Relationship Id="rId{number}" Type="{_relations}/worksheet" Target="worksheets/sheet{number}.xml"/>' for number in numbers)
      + f'<Relationship Id="rId{len(sheets) + 1}" Type="{_relations}/styles" Target="styles.xml"/></Relationships>'),
  }
  out = io.BytesIO()
  with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
    def add(name: str, content: str) -> None:
      info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
      info.compress_type = zipfile.ZIP_DEFLATED
      info.create_system = 3
      archive.writestr(info, content.encode("utf-8"))

    for name, content in parts.items():
      add(name, _declaration + content)
    add("xl/styles.xml", _styles)
    for number, sheet in zip(numbers, sheets):
      add(f"xl/worksheets/sheet{number}.xml", _worksheet(sheet))
  return out.getvalue()
