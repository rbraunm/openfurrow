# SPDX-License-Identifier: Apache-2.0
"""The files for R, SAS and Excel say what the trial says, and R computes from them what OpenFurrow computes."""

import csv
import io
import re
import subprocess
import zipfile

import openpyxl
import pytest

from analysisDocuments import documentOf, codes, kinds, rscript
from openfurrow.cli.main import main
from openfurrow.identity import Actor
from openfurrow.service import createApp
from openfurrow.workspace import Workspace
from storeHelpers import standardStudy
from openfurrow.analysis import analyzeCrd, analyzeFactorial, analyzeRcbd, analyzeSplitPlot
from openfurrow.analysis.missingPlots import MissingPlotPolicy
from openfurrow.interop.analysisFiles import analysisFiles, safeName, trialWorkbook
from openfurrow.interop.workbook import Sheet, columnLetters, workbookBytes
from openfurrow.schema import TrialLayout
from openfurrow.schema.document import contentHash

settings = {"analysis.significanceLevel": 0.05, "analysis.meanComparison": "protectedLSD", "analysis.missingPlots": "leastSquares"}


def files(document, **changed):
  with zipfile.ZipFile(io.BytesIO(analysisFiles(document, settings | changed))) as archive:
    return {name: archive.read(name) for name in archive.namelist()}


def rows(content):
  return list(csv.DictReader(io.StringIO(content.decode("utf-8"), newline="")))


@pytest.mark.parametrize("kind", kinds)
def testRComputesTheSameTablesFromTheFiles(kind, tmp_path):
  if rscript() is None:
    pytest.skip("R is not on this machine")
  document = kinds[kind]()
  for name, content in files(document).items():
    (tmp_path / name).write_bytes(content)
  done = subprocess.run([rscript(), "analysis.R"], cwd=tmp_path, capture_output=True, text=True, encoding="utf-8", timeout=300)
  assert done.returncode == 0, done.stderr
  told = {(row["column"], row["model"], row["source"]): row for row in rows((tmp_path / "r-results.csv").read_bytes())}
  package, layout = document.package, TrialLayout.forPackage(document.package, document.layout, document.checkPlots)
  held = (package, layout, document.observations)

  def same(key, row):
    found = told[key]
    assert int(found["df"]) == row.degreesOfFreedom
    assert float(found["sumOfSquares"]) == pytest.approx(row.sumOfSquares, rel=1e-8)
    if row.fStatistic is not None:
      assert float(found["f"]) == pytest.approx(row.fStatistic, rel=1e-8)
      assert float(found["p"]) == pytest.approx(row.pValue, rel=1e-6)

  compared = 0
  for entry in rows(files(document)["columns.csv"]):
    if entry["holds"] != "value" or entry["dataType"] != "numeric":
      continue
    column, code = entry["column"], entry["assessmentCode"]
    if package.design.designType.value == "splitPlot":
      analysed = analyzeSplitPlot(code, *held)
      result, main, sub = {row.source: row for row in analysed.table}, analysed.mainPlotFactor, analysed.subPlotFactor
      for key, source in ((("Error: block", "Residuals"), "block"), ((f"Error: block:{main}", main), "mainPlot"),
                          ((f"Error: block:{main}", "Residuals"), "mainPlotError"), (("Error: Within", sub), "subPlot"),
                          (("Error: Within", f"{main}:{sub}"), "interaction"), (("Error: Within", "Residuals"), "subPlotError")):
        same((column, *key), result[source])
        compared += 1
      continue
    analyze = analyzeCrd if package.design.designType.value == "crd" else analyzeRcbd
    result = {row.source: row for row in analyze(code, *held, MissingPlotPolicy.leastSquares).table}
    same((column, "treatments", "treatment"), result["treatment"])
    same((column, "treatments", "error"), result["error"])
    compared += 2
    if package.factors:
      for row in analyzeFactorial(code, *held, MissingPlotPolicy.leastSquares).table:
        if row.factors:
          same((column, "factorial", ":".join(row.factors)), row)
          compared += 1
  assert compared >= 2


def testThePlotTableHoldsEachPlotOnceWithItsValuesAndLeavesOutWhatDeviationsExclude():
  document = kinds["blocks with missing plots"]()
  table = rows(files(document)["plots.csv"])
  assert list(table[0]) == ["plot", "block", "position", "treatment", "YIELD"]
  held = {one.plotNumber: one.value for one in document.observations}
  assert {int(row["plot"]): row["YIELD"] for row in table} == {
    plot.plotNumber: str(held[plot.plotNumber]) if plot.plotNumber in held else "" for plot in document.layout}
  assert {(row["plot"], row["treatment"]) for row in table} == {(str(plot.plotNumber), plot.treatmentCode) for plot in document.layout}

  from openfurrow.schema.deviation import factsFrom, numbered
  gone = document.layout[0].plotNumber
  facts = factsFrom({"kind": "plotLostOrDamaged", "noticedOn": "2026-06-01", "noticedBy": "Ana", "description": "Flooded", "extent": "plots",
                     "plotNumbers": [gone], "consequence": "valuesExcluded", "excludedAssessmentCodes": ["YIELD"]})
  excluding = document.model_copy(update={"deviations": [numbered(1, facts)]})
  told = files(excluding)
  assert [row["YIELD"] for row in rows(told["plots.csv"]) if row["plot"] == str(gone)] == [""]
  assert [(row["value"], row["excludedByDeviations"]) for row in rows(told["values.csv"]) if row["plot"] == str(gone)] == [(str(held[gone]), "1")]


def testNamesFitRAndSASAndNoTwoAreTheSame():
  taken = {"plot"}
  assert [safeName(code, taken) for code in ("SEV 14", "SEV-14", "sev_14", "14 DAA", "Plot", "if", "\u00e9", "Y" * 40, "Y" * 41)] == [
    "SEV_14", "SEV_14_2", "sev_14_3", "x14_DAA", "Plot_2", "if_", "x", "Y" * 28, "Y" * 26 + "_2"]
  document = kinds["transformed, the untreated left out"]()
  named = {row["assessmentCode"]: row["column"] for row in rows(files(document)["columns.csv"]) if row["assessmentCode"]}
  assert named == {"SEV 14": "SEV_14", "SEV-14": "SEV_14_2", "function": "function_"}


def testTheSASProgramReadsTheColumnsInOrderAndAnalysesOnTheTrialsScale():
  told = files(kinds["transformed, the untreated left out"]())
  program = told["analysis.sas"].decode("utf-8")
  read = re.search(r"\n  input (.*);", program).group(1).replace(" $", "").split()
  assert read == told["plots.csv"].decode("utf-8").splitlines()[0].split(",")
  assert "SEV_14_t = log10(SEV_14 + 0.5);" in program and "model SEV_14_t = block treatment / ss3;" in program
  assert program.count("where treatment ne 'UTC';") == 1 and "model function_" not in program
  assert program.startswith("/* KIT-1: Seed treatments, \"early\" & late * / */")
  split = files(kinds["split plot"]())["analysis.sas"].decode("utf-8")
  assert "test h=N e=block*N;" in split and "random block block*N;" in split
  dunnett = files(kinds["blocks"](), **{"analysis.meanComparison": "dunnett"})["analysis.sas"].decode("utf-8")
  assert "means treatment / dunnett('UTC') alpha=0.05;" in dunnett


def testTheWorkbookOpensWithNumbersDatesAndTextAsSuch():
  document = kinds["blocks"]()
  book = openpyxl.load_workbook(io.BytesIO(trialWorkbook(document)))
  assert book.sheetnames == ["Trial", "Treatments", "Plots", "Values", "Columns"]
  assert dict(row for row in book["Trial"].iter_rows(values_only=True))["contentHash"] == contentHash(document)
  plots = list(book["Plots"].iter_rows(values_only=True))
  assert plots[0] == ("plot", "block", "position", "treatment", "YIELD") and len(plots) == 17
  assert {row[0]: row[4] for row in plots[1:]} == {one.plotNumber: one.value for one in document.observations}
  assert book["Plots"].freeze_panes == "A2" and book["Plots"]["A1"].font.bold


def testACellKeepsItsKindAndTextThatXMLCannotHoldIsEscaped():
  import datetime
  made = workbookBytes([Sheet("One & two", [["name", "n", "day"], ["=1+1 <b>\x0b", 1.5, datetime.date(2026, 2, 28)], ["  two  ", -3, None]])])
  [sheet] = openpyxl.load_workbook(io.BytesIO(made)).worksheets
  assert sheet.title == "One & two"
  assert [[cell.value for cell in row] for row in sheet.iter_rows(min_row=2)] == [
    ["=1+1 <b>_x000B_", 1.5, datetime.datetime(2026, 2, 28)], ["  two  ", -3, None]]
  assert sheet["A2"].data_type == "s"
  assert [columnLetters(index) for index in (0, 25, 26, 701, 702)] == ["A", "Z", "AA", "ZZ", "AAA"]
  with pytest.raises(ValueError, match="cannot name a sheet"):
    Sheet("a/b", [])
  with pytest.raises(ValueError, match="is no number a workbook takes"):
    workbookBytes([Sheet("One", [["n"], [float("nan")]])])


def testThePageTheAPIAndTheCommandGiveTheSameFiles(newStore, tmp_path, capsys):
  location = newStore("kit")
  workspace = Workspace.create(location, Actor.operator("test"))
  trialCode = workspace.addDocument(kinds["blocks"](), standardStudy(workspace))
  workspace.setSetting("server", "analysis.significanceLevel", 0.1)
  wanted = workspace.analysisFiles(trialCode)
  workspace.close()
  assert "analysis.significanceLevel = 0.1" in zipfile.ZipFile(io.BytesIO(wanted)).read("README.txt").decode()
  assert main(["export", location, trialCode, "--analysis", str(tmp_path / "kit.zip"), "--xlsx", str(tmp_path / "trial.xlsx")]) == 0
  assert (tmp_path / "kit.zip").read_bytes() == wanted
  client = createApp(location).test_client()
  assert client.get(f"/api/trials/{trialCode}/analysis-files").data == wanted
  page = client.get(f"/trials/{trialCode}/analysis-files")
  assert page.data == wanted and "KIT-1-analysis-files.zip" in page.headers["Content-Disposition"]
  assert client.get(f"/trials/{trialCode}/workbook").data == (tmp_path / "trial.xlsx").read_bytes()
  body = client.get(f"/trials/{trialCode}").get_data(as_text=True)
  assert f"/trials/{trialCode}/analysis-files" in body and f"/trials/{trialCode}/workbook" in body


def testPercentControlAndTheChecksBesideThePlotsAreColumns():
  ratings = [{"ratingCode": "SEV", "name": "Severity", "dataType": "numeric", "unit": "%"}]
  document = documentOf({"designType": "rcbd", "replications": 3, "checkArrangement": "paired"}, treatments=codes[1:], ratings=ratings,
                        assessments=[{"assessmentCode": "SEV", "ratingCode": "SEV", "efficacy": {"method": "abbott"}}])
  from openfurrow.schema import Observation
  checked = document.model_copy(update={"observations": document.observations + [
    Observation(plotNumber=check.plotNumber, assessmentCode="SEV", value=40.0) for check in document.checkPlots]})
  told = files(checked)
  table = rows(told["plots.csv"])
  assert list(table[0])[-3:] == ["SEV", "SEV_check", "SEV_control"]
  for row in table:
    assert float(row["SEV_check"]) == 40.0
    assert float(row["SEV_control"]) == pytest.approx(100 * (1 - float(row["SEV"]) / 40.0), rel=1e-12)
  assert "model SEV_control = block treatment" in told["analysis.sas"].decode()
