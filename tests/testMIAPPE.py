# SPDX-License-Identifier: Apache-2.0
"""A trial after MIAPPE 1.2, against the fields and cardinalities of the checklist itself."""

import csv
import datetime
import io
from pathlib import Path

import openpyxl
import pytest

from analysisDocuments import documentOf, kinds
from openfurrow import TrialDocument, TrialPackage, Workspace
from openfurrow.cli.main import main
from openfurrow.design import generateLayout
from openfurrow.identity import Actor
from openfurrow.interop.miappe import columns, miappeOf, miappeWorkbook, notRecorded, required
from openfurrow.service import createApp
from storeHelpers import standardStudy
from testDataset import facts
from testPersistenceCompleteness import _maximalPackage

linking = {"studyId", "obsUnitId", "biologicalMaterialId"}


def testTheColumnsAreTheChecklists():
  with (Path(__file__).parent / "fixtures" / "miappeFields.csv").open(encoding="utf-8", newline="") as handle:
    rows = list(csv.DictReader(handle))
  assert {sheet.upper() for sheet in columns} == {row["section"] for row in rows}
  for sheet, own in columns.items():
    fields = {row["field"]: row["cardinality"] for row in rows if row["section"] == sheet.upper()}
    assert set(own) - linking == set(fields) - linking, sheet
    assert set(required[sheet]) == {name for name, cardinality in fields.items() if cardinality[0] in "12"}, sheet


def maximalDocument():
  package = TrialPackage.model_validate(_maximalPackage)
  layout = generateLayout(package)
  return TrialDocument(package=package, layout=layout.plots, checkPlots=layout.checkPlots)


def testARecordedTrialLacksNothingItRecords():
  told = miappeOf(maximalDocument())
  study, [person], [material] = told.rows["Study"][0], told.rows["Person"], told.rows["Biological Material"]
  assert (study["locationCountry"], study["locationLatitude"], study["locationAltitude"], study["growthFacilityDesc"]) == ("GB", 52.1234, "85 m", "field")
  assert study["studyStartDate"] == datetime.date(2025, 3, 20) and study["contactInst"] == "Institute Z"
  assert (person["personName"], person["personRole"], person["personAffiliation"]) == ("Dr. Q", "investigator", "Institute Z")
  assert (material["biologicalMaterialId"], material["organism"], material["infraspecificName"]) == ("Laureate", "EPPO:HORVX", "cultivar:Laureate")
  assert {"envParam": "sowing rate", "envParamValue": "350 seeds/m2", "studyId": "MAX-1"} in told.rows["Environment"]
  assert told.rows["Event"][0] == {"eventType": "Sowing", "eventDate": "2025-03-20", "studyId": "MAX-1"}
  assert told.rows["Data file"] == [] and study["expeDesignMap"] is None
  assert {(sheet, name, of) for sheet, name, of, _ in told.missing if sheet != "Observed Variable"} == {("Event", "eventDate", "Application A")}


@pytest.mark.parametrize("kind", kinds)
def testEveryRequiredFieldIsFilledOrNamedAsMissing(kind):
  document = kinds[kind]()
  told = miappeOf(document)
  for sheet, rows in told.rows.items():
    for row in rows:
      assert set(row) <= set(columns[sheet]), sheet
      assert all(row[name] not in (None, "") for name in required[sheet]), sheet
  unreported = sum(row[name] == notRecorded for sheet, rows in told.rows.items() for row in rows for name in required[sheet])
  assert unreported == len(told.missing) and ("Study", "locationCountry", document.package.trial.title, "Country (Site and plot dimensions)") in told.missing
  units = told.rows["Observation Unit"]
  assert [unit["obsUnitId"] for unit in units] == sorted(plot.plotNumber for plot in document.layout) and len({unit["obsUnitId"] for unit in units}) == len(units)
  treatmentOf = {plot.plotNumber: plot.treatmentCode for plot in document.layout}
  factors = document.package.factors
  if not factors:
    assert {unit["obsUnitId"]: unit["obsUnitFactorValue"] for unit in units} == treatmentOf
  else:
    levels = {one.treatmentCode: "; ".join(one.factorLevels[factor.factorCode] for factor in factors) for one in document.package.treatments}
    assert {unit["obsUnitId"]: unit["obsUnitFactorValue"] for unit in units} == {plot: levels[code] for plot, code in treatmentOf.items()}
  materials = {row["biologicalMaterialId"] for row in told.rows["Biological Material"]}
  assert {unit["biologicalMaterialId"] for unit in units} == materials


def testInAVarietyTrialTheTreatmentsAreTheMaterial():
  document = documentOf({"designType": "rcbd", "replications": 2}, treatments=[{"treatmentCode": code, "name": name} for code, name in (("V1", "Manchuria"), ("V2", "Trebi"))])
  assert [(row["biologicalMaterialId"], row["infraspecificName"]) for row in miappeOf(document).rows["Biological Material"]] == [("V1", "cultivar:Manchuria"), ("V2", "cultivar:Trebi")]


def testInADatasetThePeopleAreItsCreators():
  told = miappeOf(maximalDocument(), facts)
  assert told.rows["Person"] == [{"personName": "Doe, Jane", "personId": "orcid.org/0000-0002-1825-0097", "personRole": "author", "personAffiliation": "State University", "studyId": "MAX-1"}]
  assert told.rows["Investigation"][0]["license"] == facts.licence.value and told.rows["Study"][0]["expeDesignMap"] == "data/plots.csv"
  assert [row["dataFileLink"] for row in told.rows["Data file"]] == ["data/values.csv", "data/plots.csv"]


def testTheWorkbookIsTheSameFromEverySurface(newStore, tmp_path):
  location = newStore("miappe")
  workspace = Workspace.create(location, Actor.operator("t"))
  workspace.addPackage(TrialPackage.model_validate(_maximalPackage), standardStudy(workspace))
  written = workspace.miappe("MAX-1")
  workspace.close()
  book = openpyxl.load_workbook(io.BytesIO(written))
  assert book.sheetnames == ["README", *columns]
  for sheet, own in columns.items():
    assert tuple(cell.value for cell in book[sheet][1]) == own
  assert main(["export", location, "MAX-1", "--miappe", str(tmp_path / "miappe.xlsx")]) == 0
  assert (tmp_path / "miappe.xlsx").read_bytes() == written == miappeWorkbook(miappeOf(maximalDocument()))
  client = createApp(location).test_client()
  assert client.get("/api/v1/trials/MAX-1/miappe").data == written == client.get("/trials/MAX-1/miappe").data
  assert 'href="/trials/MAX-1/miappe"' in client.get("/trials/MAX-1").text
