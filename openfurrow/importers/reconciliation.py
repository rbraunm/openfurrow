# SPDX-License-Identifier: Apache-2.0
"""Every row of an imported file beside what became of it."""

from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, ConfigDict

from openfurrow.config.profile import ImportProfile
from openfurrow.importers.observations import ColumnMapping, importTable, readRows
from openfurrow.importers.spreadsheet import SheetTable
from openfurrow.schema.layout import TrialLayout
from openfurrow.schema.trialPackage import TrialPackage


class Outcome(str, Enum):
  imported = "imported"
  missing = "missing"
  notInFile = "notInFile"


class ReconciledRow(BaseModel):
  """One value the file held for a plot, or a plot the file had no row for."""

  model_config = ConfigDict(extra="forbid")

  rowNumber: int | None
  plotNumber: int
  assessmentCode: str
  subsample: int | None
  sourceText: str | None
  value: float | str | None
  outcome: Outcome


def profileOf(mapping: dict) -> ImportProfile:
  """The import profile that reads a file as an earlier import resolved its columns."""
  resolved = ColumnMapping.model_validate(mapping)
  columns = {"plotNumber": resolved.plotNumber}
  if resolved.format.value == "long":
    columns |= {name: getattr(resolved, name) for name in ("assessmentCode", "value", "subsample", "observedAt", "observedBy", "observedWhere")}
  else:
    columns |= {"assessmentColumns": {column.column: column.assessmentCode for column in resolved.assessmentColumns}, "ignoreColumns": []}
  return ImportProfile().withOverrides(
    format=resolved.format, parsing={"decimalSeparator": resolved.decimalSeparator, "naTokens": resolved.naTokens},
    **{resolved.format.value: columns})


def sameColumns(mapping: dict, header: list[str]) -> bool:
  """Whether a file with this header has exactly the columns an earlier import read or left unread."""
  read = [mapping["plotNumber"], *(mapping[name] for name in (
    "assessmentCode", "value", "subsample", "observedAt", "observedBy", "observedWhere") if mapping.get(name))]
  return sorted(read + [column["column"] for column in mapping["assessmentColumns"]] + mapping["unreadColumns"]) == sorted(header)


def reconcile(table: SheetTable, package: TrialPackage, layout: TrialLayout, mapping: dict) -> list[ReconciledRow]:
  """Each value read from the file in the file's order, then what the file had no row for, by assessment and plot."""
  profile = profileOf(mapping)
  parsed, _ = readRows(table, package, profile)
  observations = importTable(table, package, layout, profile).observations
  rows = [
    ReconciledRow(
      rowNumber=row[0], plotNumber=observation.plotNumber, assessmentCode=observation.assessmentCode,
      subsample=observation.subsample, sourceText=(row[4] or "").strip(), value=observation.value,
      outcome=Outcome.missing if observation.value is None else Outcome.imported)
    for row, observation in zip(parsed, observations, strict=True)
  ]
  held = {(row.assessmentCode, row.plotNumber) for row in rows}
  plots = sorted([plot.plotNumber for plot in layout.plots] + [check.plotNumber for check in layout.checkPlots])
  return rows + [
    ReconciledRow(rowNumber=None, plotNumber=plot, assessmentCode=code, subsample=None, sourceText=None, value=None,
                  outcome=Outcome.notInFile)
    for code in dict.fromkeys(row.assessmentCode for row in rows) for plot in plots if (code, plot) not in held
  ]
