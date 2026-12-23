# SPDX-License-Identifier: Apache-2.0
"""Tests for Field Book export (E1a): the field-import CSV and the legacy .trt file."""

import csv
import io
import zipfile
from pathlib import Path

import pytest

from openfurrow import schemaVersion
from openfurrow.design import generateRcbdLayout
from openfurrow.interop.fieldbook import (
  _rejectForbiddenHeaders,
  _traitHeader,
  writeFieldImport,
  writeTraitFile,
)
from openfurrow.cli.main import main
from openfurrow.schema import TrialPackage
from openfurrow.service import createApp
from openfurrow.workspace import Workspace
from storeHelpers import standardStudy

_packageDict = {
  "schemaVersion": schemaVersion,
  "trial": {"trialCode": "FB-1", "title": "Field Book export", "crop": "Barley", "season": "2025",
            "site": "Field A", "objective": "Compare treatments"},
  "treatments": [{"treatmentCode": code, "name": code} for code in ["A", "B", "C", "D"]],
  "design": {"designType": "rcbd", "replications": 3, "randomizationMethod": "sha256FisherYates1", "randomizationSeed": 7},
  "ratings": [
    {"ratingCode": "YIELD", "name": "Grain yield", "dataType": "numeric", "unit": "kg/ha", "minValue": 0, "maxValue": 200},
    {"ratingCode": "SEV", "name": "Disease severity", "dataType": "ordinal", "allowedValues": ["none", "low", "moderate", "high"]}
  ],
  "assessments": [
    {"assessmentCode": "YIELD", "ratingCode": "YIELD"},
    {"assessmentCode": "SEV", "ratingCode": "SEV"}
  ],
}


@pytest.fixture
def package():
  return TrialPackage.model_validate(_packageDict)


def _readCsv(path):
  with open(path, encoding="utf-8") as handle:
    return list(csv.reader(handle))


def testFieldImportHeaderAndRowCount(package, tmp_path):
  path = tmp_path / "field.csv"
  writeFieldImport(package, generateRcbdLayout(package), path)
  rows = _readCsv(path)
  assert rows[0] == ["plotNumber", "block", "positionInBlock", "treatment", "deviations"]
  assert len(rows) - 1 == len(package.treatments) * package.design.replications


def testFieldImportRowsCoverEveryPlotOrdered(package, tmp_path):
  path = tmp_path / "field.csv"
  layout = generateRcbdLayout(package)
  writeFieldImport(package, layout, path)
  body = _readCsv(path)[1:]
  plotNumbers = [int(row[0]) for row in body]
  assert plotNumbers == sorted(plotNumbers)
  assert set(plotNumbers) == {plot.plotNumber for plot in layout.plots}
  codes = {treatment.treatmentCode for treatment in package.treatments}
  assert all(row[3] in codes for row in body)


def testFieldImportRowMatchesLayout(package, tmp_path):
  path = tmp_path / "field.csv"
  layout = generateRcbdLayout(package)
  writeFieldImport(package, layout, path)
  byPlot = {plot.plotNumber: plot for plot in layout.plots}
  for row in _readCsv(path)[1:]:
    plot = byPlot[int(row[0])]
    assert [int(row[1]), int(row[2]), row[3]] == [plot.block, plot.positionInBlock, plot.treatmentCode]


def testForbiddenFieldHeaderFailsLoud():
  with pytest.raises(ValueError):
    _rejectForbiddenHeaders(["plot/number"])


def testTraitFileHeaderAndOneRowPerAssessment(package, tmp_path):
  path = tmp_path / "traits.trt"
  writeTraitFile(package, path)
  rows = _readCsv(path)
  assert rows[0] == _traitHeader
  assert len(rows) - 1 == len(package.assessments)


def testNumericTraitRow(package, tmp_path):
  path = tmp_path / "traits.trt"
  writeTraitFile(package, path)
  yieldRow = next(row for row in _readCsv(path)[1:] if row[0] == "YIELD")
  assert yieldRow == ["YIELD", "numeric", "", "0", "200", "kg/ha", "", "true", "1"]


def testCategoricalTraitRow(package, tmp_path):
  path = tmp_path / "traits.trt"
  writeTraitFile(package, path)
  sevRow = next(row for row in _readCsv(path)[1:] if row[0] == "SEV")
  assert sevRow == ["SEV", "categorical", "", "", "", "Disease severity",
                    "none/low/moderate/high", "true", "2"]


def testTraitFileIsFullyQuoted(package, tmp_path):
  path = tmp_path / "traits.trt"
  writeTraitFile(package, path)
  firstLine = Path(path).read_text(encoding="utf-8").splitlines()[0]
  assert firstLine.startswith('"trait"')


def testFacadeExportWritesBothFiles(package, tmp_path, newStore):
  workspace = Workspace.create(newStore("trials"))
  workspace.addPackage(package, standardStudy(workspace))
  fieldPath = tmp_path / "f.csv"
  traitPath = tmp_path / "t.trt"
  workspace.exportFieldBook("FB-1", str(fieldPath), str(traitPath))
  directField = tmp_path / "f_direct.csv"
  directTrait = tmp_path / "t_direct.trt"
  writeFieldImport(package, generateRcbdLayout(package), directField)
  writeTraitFile(package, directTrait)
  assert fieldPath.read_text(encoding="utf-8") == directField.read_text(encoding="utf-8")
  assert traitPath.read_text(encoding="utf-8") == directTrait.read_text(encoding="utf-8")


def testTheFilesComeOutOfEverySurface(package, tmp_path, newStore, capsys):
  """A researcher who collects in Field Book gets the files from the page, the command line or the API."""
  location = newStore("fieldBookOut")
  workspace = Workspace.create(location)
  workspace.addPackage(package, standardStudy(workspace))
  client = createApp(location).test_client()
  answer = client.get("/api/v1/trials/FB-1/field-book")
  assert answer.status_code == 200 and answer.mimetype == "application/zip"
  with zipfile.ZipFile(io.BytesIO(answer.data)) as archive:
    assert archive.namelist() == ["FB-1-field.csv", "FB-1-traits.trt"]
    field = archive.read("FB-1-field.csv").decode("utf-8")
    traits = archive.read("FB-1-traits.trt").decode("utf-8")
  page = client.get("/trials/FB-1/field-book")
  assert page.status_code == 200 and page.headers["Content-Disposition"].endswith('filename=FB-1-field-book.zip')
  assert main(["export", location, "FB-1", "--field-book", str(tmp_path)]) == 0
  assert "FB-1-traits.trt" in capsys.readouterr().out
  assert (tmp_path / "FB-1-field.csv").read_bytes().decode("utf-8") == field
  assert (tmp_path / "FB-1-traits.trt").read_bytes().decode("utf-8") == traits
  assert field.endswith(chr(13) + chr(10)), "Field Book reads the rows Windows-style, as its own export writes them"
  workspace.close()
