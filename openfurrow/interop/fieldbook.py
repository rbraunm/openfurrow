# SPDX-License-Identifier: Apache-2.0
"""Field Book (PhenoApps) file interop -- format-based round-trip."""

from __future__ import annotations

import csv
from collections.abc import Sequence
from pathlib import Path

from openfurrow.config.profile import ImportFormat, ImportProfile
from openfurrow.schema.assessment import AssessmentDataType, Rating
from openfurrow.schema.deviation import Deviation, deviationsByPlot
from openfurrow.schema.trialPackage import Knowledge, TrialPackage
from openfurrow.schema.layout import TrialLayout

fieldUniqueIDColumn = "plotNumber"
fieldPrimaryColumn = "block"
fieldSecondaryColumn = "positionInBlock"
fieldTreatmentColumn = "treatment"
fieldDeviationsColumn = "deviations"
fieldPlaceColumns = ["row", "column"]

fieldBookTraitColumn = "trait"
fieldBookValueColumn = "value"

_traitHeader = [
  "trait", "format", "defaultValue", "minimum", "maximum",
  "details", "categories", "isVisible", "realPosition",
]

_forbiddenHeaderChars = set('/?<>\\*|"')


def writeFieldImport(
  package: TrialPackage, layout: TrialLayout, path: str | Path, deviations: Sequence[Deviation] = (),
) -> None:
  """Write the Field Book field-import CSV: one row per plot and per check plot, by plot number.

  A trial run blind carries no treatment in this file whoever exports it: the file exists to be loaded into the tablet
  of whoever rates the plots, and they are not told.
  """
  shows = package.trial.assessmentKnowledge is Knowledge.open
  placed = any(plot.row is not None for plot in layout.plots)
  header = [fieldUniqueIDColumn, fieldPrimaryColumn, fieldSecondaryColumn, fieldTreatmentColumn, fieldDeviationsColumn]
  header += fieldPlaceColumns if placed else []
  _rejectForbiddenHeaders(header)
  concerning = deviationsByPlot(layout, deviations)
  with open(path, "w", encoding="utf-8", newline="") as handle:
    writer = csv.writer(handle)
    writer.writerow(header)
    positionOf = {plot.plotNumber: plot.positionInBlock for plot in layout.plots}
    rows = [[plot.plotNumber, plot.block, plot.positionInBlock, plot.treatmentCode if shows else ""] for plot in layout.plots]
    placeOf = {plot.plotNumber: [plot.row or "", plot.column or ""] for plot in [*layout.plots, *layout.checkPlots]}
    rows += [
      [check.plotNumber, check.block, positionOf[check.pairedPlots[0]],
       "untreated check of " + " ".join(str(number) for number in check.pairedPlots) if shows else ""]
      for check in layout.checkPlots
    ]
    for row in sorted(rows, key=lambda row: row[0]):
      deviating = " ".join(str(deviation.number) for deviation in concerning.get(row[0], []))
      writer.writerow(row + [deviating] + (placeOf[row[0]] if placed else []))


def writeTraitFile(package: TrialPackage, path: str | Path) -> None:
  """Write the legacy `.trt` trait list: one fully-quoted row per assessment."""
  with open(path, "w", encoding="utf-8", newline="") as handle:
    writer = csv.writer(handle, quoting=csv.QUOTE_ALL)
    writer.writerow(_traitHeader)
    for position, assessment in enumerate(package.recordedAssessments, start=1):
      writer.writerow(_traitRow(assessment.assessmentCode, package.ratingFor(assessment.assessmentCode), position))


def fieldBookImportProfile(header: list[str]) -> ImportProfile:
  """The import profile mapping a Field Book database (long) export onto observations; who, when and where if it says so."""
  observed = {"observedAt": "timestamp", "observedBy": "person", "observedWhere": "location"}
  return ImportProfile(
    format=ImportFormat.long,
    long={
      "plotNumber": fieldUniqueIDColumn,
      "assessmentCode": fieldBookTraitColumn,
      "value": fieldBookValueColumn,
      **{role: column for role, column in observed.items() if column in header},
    },
  )


def _traitRow(assessmentCode: str, rating: Rating, position: int) -> list[str]:
  numeric = rating.dataType is AssessmentDataType.numeric
  traitFormat = "numeric" if numeric else rating.dataType.value if rating.dataType in (AssessmentDataType.date, AssessmentDataType.text) else "categorical"
  minimum = _number(rating.minValue) if numeric else ""
  maximum = _number(rating.maxValue) if numeric else ""
  details = (rating.unit or rating.name) if numeric else rating.name
  if rating.scores:
    details += ": " + ", ".join(f"{score} {meaning}" for score, meaning in rating.scores.items())
  categories = "/".join(rating.allowedValues) if rating.allowedValues else ""
  return [
    assessmentCode, traitFormat, "", minimum, maximum,
    details, categories, "true", str(position),
  ]


def _number(value: float | None) -> str:
  """Render a bound without a trailing '.0' for whole numbers, '' for None."""
  if value is None:
    return ""
  return str(int(value)) if float(value).is_integer() else str(value)


def _rejectForbiddenHeaders(header: list[str]) -> None:
  for column in header:
    bad = _forbiddenHeaderChars & set(column)
    if bad:
      raise ValueError(
        f"field-import column '{column}' contains characters Field Book forbids: {sorted(bad)}"
      )
