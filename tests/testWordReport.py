# SPDX-License-Identifier: Apache-2.0
"""The report as a Word file: every part well-formed and found, the tables, letters and charts of the report in it."""

import io
import re
import zipfile
from xml.etree import ElementTree

import pytest

from analysisDocuments import codes, documentOf, kinds
from openfurrow.cli.main import main
from openfurrow.identity import Actor
from openfurrow.reports.paper import PaperSize
from openfurrow.service import createApp
from openfurrow.workspace import Workspace
from storeHelpers import standardStudy

word = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
chart = "{http://schemas.openxmlformats.org/drawingml/2006/chart}"
drawing = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
hostile = "A" + chr(7) + " & <b>\"B\"</b> | C"


@pytest.fixture
def store(newStore):
  workspace = Workspace.create(newStore("word"), Actor.operator("test"))
  yield workspace
  workspace.close()


def added(workspace, document, trialCode="WORD-1", **trial):
  changed = document.package.trial.model_copy(update={"trialCode": trialCode, **trial})
  workspace.addDocument(document.model_copy(update={"package": document.package.model_copy(update={"trial": changed})}), standardStudy(workspace))
  return trialCode


def partsOf(data):
  with zipfile.ZipFile(io.BytesIO(data)) as archive:
    parts = {name: ElementTree.fromstring(archive.read(name)) for name in archive.namelist()}
  for name, root in parts.items():
    if name.endswith(".rels"):
      folder = name.replace("_rels/", "").rsplit("/", 1)[0] + "/" if name.startswith("word/") else ""
      assert {folder + one.get("Target") for one in root} <= set(parts)
  overrides = {one.get("PartName") for one in parts["[Content_Types].xml"] if one.get("PartName")}
  assert overrides == {f"/{name}" for name in parts if not name.endswith(".rels") and name != "[Content_Types].xml"}
  return parts


def textOf(element):
  return "".join(one.text or "" for one in element.iter(f"{word}t"))


def tablesOf(document):
  return [[[textOf(cell) for cell in row.iter(f"{word}tc")] for row in table.iter(f"{word}tr")] for table in document.iter(f"{word}tbl")]


def testTheFileHoldsTheReportsHeadingsTablesAndCharts(store):
  treatments = [{"treatmentCode": code, "name": name} for code, name in (("A", hostile), ("B", "Second"), ("C", "Third"), ("D", "Fourth"))]
  code = added(store, documentOf({"designType": "rcbd", "replications": 4}, treatments=treatments), title=hostile)
  data = store.wordReport(code)
  assert data == store.wordReport(code)
  parts = partsOf(data)
  document = parts["word/document.xml"]
  shown = hostile.replace(chr(7), chr(0xFFFD))
  styled = {(one.find(f"{word}pPr/{word}pStyle").get(f"{word}val"), textOf(one)) for one in document.iter(f"{word}p")}
  assert any(style == "Title" and shown in text for style, text in styled) and ("Heading1", "Treatments") in styled and ("Heading2", "Analysis of variance") in styled
  markdown = store.buildReport(code)
  tables = tablesOf(document)
  assert len(tables) == len(re.findall(r"^\|[-:|]+\|$", markdown, re.M))
  [means] = [table for table in tables if table[0][:2] == ["Treatment", "Name"]]
  wanted = [[cell.strip() for cell in line.strip("|").split(" | ")] for line in markdown.splitlines() if re.match(r"\| [ABCD] \| .* \| [\d.]+ \| [a-d]+ \|$", line)]
  assert [(row[0], row[2], row[3]) for row in means[1:]] == [(row[0], row[-2], row[-1]) for row in wanted] and shown in {row[1] for row in means}
  assert all(table.find(f"{word}tr/{word}trPr/{word}tblHeader") is not None for table in document.iter(f"{word}tbl"))
  plot = parts["word/charts/chart1.xml"]
  assert [one.text for one in plot.iter(f"{drawing}t")][:4] == [row[-1] for row in means[1:]]
  assert [f"{float(one.text):.3f}" for one in plot.findall(f".//{chart}barChart/{chart}ser/{chart}val//{chart}v")] == [row[2] for row in means[1:]]
  described = next(one for one in document.iter() if one.tag.endswith("docPr"))
  assert "whiskers are one standard error" in described.get("descr")


def testAnInteractionIsDrawnAsLinesEachWithAMarkOfItsOwn(store):
  parts = partsOf(store.wordReport(added(store, kinds["split plot"]())))
  drawn = [part for name, part in parts.items() if name.startswith("word/charts/")]
  lines = [[one.get("val") for one in part.iter(f"{chart}symbol")] for part in drawn if part.find(f".//{chart}legend") is not None]
  assert lines and all(len(set(marks)) == len(marks) > 1 for marks in lines)
  assert len(drawn) == sum(1 for one in parts["word/document.xml"].iter(f"{word}drawing"))


def testAnArabicReportRunsFromTheRight(store):
  code = added(store, documentOf({"designType": "rcbd", "replications": 3}, treatments=codes))
  parts = partsOf(store.wordReport(code, "ar"))
  document = parts["word/document.xml"]
  assert all(table.find(f"{word}tblPr/{word}bidiVisual") is not None for table in document.iter(f"{word}tbl"))
  assert all(one.find(f"{word}pPr/{word}bidi") is not None for one in document.iter(f"{word}p") if textOf(one))
  assert [one.get(f"{word}val") for one in parts["word/styles.xml"].iter(f"{word}lang")] == ["ar"]


def testItIsGivenByThePagesTheAPIAndTheCommandLine(store, newStore, tmp_path, capsys):
  code = added(store, documentOf({"designType": "rcbd", "replications": 3}, treatments=codes))
  wanted = store.wordReport(code)
  client = createApp(newStore("word")).test_client()
  assert f'href="/trials/{code}/report.docx"' in client.get(f"/trials/{code}/report").get_data(as_text=True)
  page = client.get(f"/trials/{code}/report.docx")
  assert page.get_data() == wanted == client.get(f"/api/v1/trials/{code}/report.docx").get_data() and f"{code}.docx" in page.headers["Content-Disposition"]
  assert main(["report", newStore("word"), code, "--output", str(tmp_path / "report.docx")]) == 0
  assert (tmp_path / "report.docx").read_bytes() == wanted


def testManyPairsWithUnequalReplicationAreToldByTheirCriticalDifference(store):
  treatments = [{"treatmentCode": f"T{number}", "name": f"T{number}"} for number in range(1, 10)]
  code = added(store, documentOf({"designType": "rcbd", "replications": 3}, treatments=treatments, without=(4,)))
  store.setSetting(f"trial:{code}", "analysis.missingPlots", "leastSquares")
  report = store.buildReport(code)
  short = next(plot.treatmentCode for plot in store.layoutFor(code).plots if plot.plotNumber not in {one.plotNumber for one in store.loadObservations(code)})
  section = report.split("#### Differences between pairs")[1].split("###")[0]
  rows = [line for line in section.splitlines() if re.match(r"\| [\d.]+ \|", line)]
  assert len(rows) == 2 and rows[0].endswith("| all other pairs |") and rows[1].endswith(f"| {short} with every other treatment |")
  assert float(rows[0].split("|")[1]) < float(rows[1].split("|")[1])


def testTheSheetFollowsTheSettingAndTheLetterSizeIsTheDefault(store):
  code = added(store, documentOf({"designType": "rcbd", "replications": 3}, treatments=codes))
  page = partsOf(store.wordReport(code))["word/document.xml"].iter(f"{word}pgSz")
  size = next(page)
  assert (size.get(f"{word}w"), size.get(f"{word}h")) == ("12240", "15840")
  store.setSetting(f"trial:{code}", "report.paperSize", "a4")
  size = next(partsOf(store.wordReport(code))["word/document.xml"].iter(f"{word}pgSz"))
  assert (size.get(f"{word}w"), size.get(f"{word}h")) == ("11906", "16838")
  assert store.paperSizeFor(code) is PaperSize.a4


def testThePagesThatPrintSayWhichSheetTheyAreLaidOutFor(store, newStore):
  code = added(store, documentOf({"designType": "rcbd", "replications": 3}, treatments=codes))
  client = createApp(newStore("word")).test_client()
  for address in (f"/trials/{code}/labels", f"/trials/{code}/field-sheet", f"/trials/{code}/signs",
                  f"/trials/{code}/report"):
    page = client.get(address).get_data(as_text=True)
    assert "@page { size: letter; }" in page, address
  store.setSetting(f"trial:{code}", "report.paperSize", "a4")
  assert "@page { size: A4; }" in client.get(f"/trials/{code}/labels").get_data(as_text=True)
  assert "@page" not in client.get("/").get_data(as_text=True)
