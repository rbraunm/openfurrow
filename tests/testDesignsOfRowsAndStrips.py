# SPDX-License-Identifier: Apache-2.0
"""Latin squares and strip plots, and where plots stand in the field."""

import math
from itertools import product

import numpy
import pandas
import pytest
from pydantic import ValidationError
from scipy import stats
from statsmodels.formula.api import ols
from statsmodels.stats.anova import anova_lm

from analysisDocuments import documentOf, kinds
from openfurrow.analysis import AnalysisError, analyzeLatinSquare, analyzeSplitPlot, differenceStandardError, separateFactorMeans, separateMeans, splitPlotInteractionComparisons
from openfurrow.analysis.missingPlots import MissingPlotPolicy
from openfurrow.config import ImportProfile
from openfurrow.design import generateLayout
from openfurrow.identity import Actor
from openfurrow.importers.layoutCsv import LayoutFileError, readLayoutCsv
from openfurrow.reports import buildReport
from openfurrow.schema import TrialLayout
from openfurrow.schema.layout import PlotAssignment
from openfurrow.service import createApp
from openfurrow.validation import cases
from openfurrow.workspace import Workspace
from storeHelpers import standardStudy


def held(document):
  return "YIELD", document.package, TrialLayout.forPackage(document.package, document.layout, document.checkPlots), document.observations


def published(title):
  document = next(case.document for case in cases if case.title.startswith(title))()
  return "Y", document.package, TrialLayout.forPackage(document.package, document.layout, document.checkPlots), document.observations


@pytest.mark.parametrize("size", [3, 4, 7, 12])
def testAGeneratedLatinSquareHoldsEveryTreatmentOnceInEachRowAndColumn(size):
  seen = set()
  for seed in range(8):
    document = documentOf({"designType": "latinSquare", "replications": size},
                          treatments=[{"treatmentCode": f"T{index}", "name": "x"} for index in range(size)], seed=seed)
    square = numpy.array([[None] * size for _ in range(size)])
    for plot in document.layout:
      square[plot.row - 1, plot.column - 1] = plot.treatmentCode
      assert (plot.block, plot.positionInBlock, plot.plotNumber) == (plot.row, plot.column, plot.row * 100 + plot.column)
    codes = sorted(f"T{index}" for index in range(size))
    assert all(sorted(line) == codes for line in [*square, *square.T])
    seen.add(tuple(square.ravel()))
  assert len(seen) == 8 if size > 3 else len(seen) > 3


def testASquareThatRepeatsATreatmentInAColumnIsRefused():
  document = kinds["Latin square"]()
  layout = [plot.model_copy() for plot in document.layout]
  first, second = [plot for plot in layout if plot.row == 1][:2]
  first.treatmentCode, second.treatmentCode = second.treatmentCode, first.treatmentCode
  with pytest.raises(ValidationError, match="column 1 does not hold every treatment once"):
    TrialLayout.forPackage(document.package, layout, [])


@pytest.mark.parametrize("design, message", [
  ({"replications": 4}, "a Latin square has as many rows and columns as treatments: replications is 5, not 4"),
  ({"replications": 5, "checkArrangement": "paired"}, "not to a Latin square"),
  ({"replications": 5, "fieldMap": {"plotsAcross": 5}}, "has its own rows and columns"),
  ({"replications": 5, "firstBlockInTreatmentOrder": True}, "none is kept in treatment order"),
])
def testADesignALatinSquareCannotHaveIsRefused(design, message):
  with pytest.raises(ValidationError, match=message):
    documentOf({"designType": "latinSquare"} | design, treatments=[{"treatmentCode": f"T{index}", "name": "x"} for index in range(5)])


@pytest.mark.parametrize("kind", ["Latin square", "Latin square with missing plots"])
def testTheLatinSquareAgreesWithStatsmodels(kind):
  code, package, layout, observations = held(kinds[kind]())
  result = analyzeLatinSquare(code, package, layout, observations, MissingPlotPolicy.leastSquares)
  plots = {plot.plotNumber: plot for plot in layout.plots}
  frame = pandas.DataFrame([{"r": plots[one.plotNumber].row, "c": plots[one.plotNumber].column, "t": plots[one.plotNumber].treatmentCode, "y": one.value}
                            for one in observations])
  fit = ols("y ~ C(r, Sum) + C(c, Sum) + C(t, Sum)", frame).fit()
  table = anova_lm(fit, typ=3)
  rows = {row.source: row for row in result.table}
  for source, term in (("row", "C(r, Sum)"), ("column", "C(c, Sum)"), ("treatment", "C(t, Sum)")):
    assert rows[source].sumOfSquares == pytest.approx(table.loc[term, "sum_sq"], rel=1e-9)
    assert rows[source].pValue == pytest.approx(table.loc[term, "PR(>F)"], rel=1e-6)
  assert (result.errorDegreesOfFreedom, result.errorMeanSquare) == (fit.df_resid, pytest.approx(fit.mse_resid, rel=1e-9))
  grid = pandas.DataFrame([{"r": r, "c": c, "t": mean.treatmentCode} for mean in result.treatmentMeans for r, c in product(range(1, 6), repeat=2)])
  expected = grid.assign(y=fit.predict(grid)).groupby("t").y.mean()
  assert {mean.treatmentCode: mean.mean for mean in result.treatmentMeans} == pytest.approx(expected.to_dict(), rel=1e-9)
  codes = [treatment.treatmentCode for treatment in package.treatments]
  first, second = codes[0], codes[1]
  contrast = fit.t_test(numpy.asarray(_meansRow(fit, grid, first) - _meansRow(fit, grid, second)))
  assert differenceStandardError(result, 0, 1) == pytest.approx(float(contrast.sd.item()), rel=1e-9)


def _meansRow(fit, grid, treatmentCode):
  import patsy
  data = fit.model.data
  design = numpy.asarray(patsy.dmatrix(data.model_spec if hasattr(data, "model_spec") else data.design_info, grid))
  return design[(grid.t == treatmentCode).to_numpy()].mean(axis=0)


def testAMissingPlotOfASquareIsRefusedUnlessLeastSquaresHandlesIt():
  inputs = held(kinds["Latin square with missing plots"]())
  with pytest.raises(AnalysisError, match="requires every plot while the setting analysis.missingPlots is 'refuse'"):
    analyzeLatinSquare(*inputs)
  with pytest.raises(AnalysisError, match="'leastSquares' analyses a design of this kind without them"):
    analyzeLatinSquare(*inputs, MissingPlotPolicy.estimate)
  assert len(analyzeLatinSquare(*inputs, MissingPlotPolicy.leastSquares).missingCells) == 2


def testGomezLatinSquareMeansAreComparedOnTheErrorOfTheSquare():
  result = analyzeLatinSquare(*published("Latin square"))
  assert {mean.treatmentCode: round(mean.mean, 3) for mean in result.treatmentMeans} == {"A": 1.464, "B": 1.471, "C": 1.068, "D": 1.339}
  separation = separateMeans(result, 0.05)
  assert separation.criticalDifference == pytest.approx(stats.t.ppf(0.975, 6) * math.sqrt(2 * result.errorMeanSquare / 4), rel=1e-6)
  assert {group.treatmentCode: group.group for group in separation.groups} == {"B": "a", "A": "a", "D": "a", "C": "b"}


def testAGeneratedStripPlotRunsBothFactorsStraightThroughEachBlock():
  document = kinds["strip plot"]()
  levels = {treatment.treatmentCode: treatment.factorLevels for treatment in document.package.treatments}
  orders = set()
  for block in range(1, 5):
    plots = [plot for plot in document.layout if plot.block == block]
    assert {plot.row for plot in plots} == {(block - 1) * 3 + strip for strip in (1, 2, 3)} and {plot.column for plot in plots} == {1, 2, 3}
    for row in {plot.row for plot in plots}:
      assert len({levels[plot.treatmentCode]["N"] for plot in plots if plot.row == row}) == 1
    for column in (1, 2, 3):
      assert len({levels[plot.treatmentCode]["V"] for plot in plots if plot.column == column}) == 1
    orders.add(tuple(plot.treatmentCode for plot in sorted(plots, key=lambda plot: plot.plotNumber)))
  assert len(orders) > 1
  broken = [plot.model_copy() for plot in document.layout]
  first, second = [plot for plot in broken if plot.row == 1][:2]
  first.treatmentCode, second.treatmentCode = second.treatmentCode, first.treatmentCode
  with pytest.raises(ValidationError, match="block 1: the strips across do not run straight through every strip along"):
    TrialLayout.forPackage(document.package, broken, [])


def testStripPlotComparisonsUseTheErrorsGomezNames():
  inputs = published("Strip plot")
  result = analyzeSplitPlot(*inputs)
  errorA, errorB, errorC = result.mainPlotErrorMeanSquare, result.subPlotErrorMeanSquare, result.interactionErrorMeanSquare
  assert (round(errorA), round(errorB), round(errorC)) == (1492262, 743727, 411646)
  assert (result.mainPlotErrorDegreesOfFreedom, result.subPlotErrorDegreesOfFreedom, result.interactionErrorDegreesOfFreedom) == (10, 4, 20)
  variety, nitrogen = separateFactorMeans(result, "V"), separateFactorMeans(result, "N")
  assert variety.criticalDifference == pytest.approx(stats.t.ppf(0.975, 10) * math.sqrt(2 * errorA / 9), rel=1e-6)
  assert nitrogen.criticalDifference == pytest.approx(stats.t.ppf(0.975, 4) * math.sqrt(2 * errorB / 18), rel=1e-6)
  levels = {treatment.treatmentCode: treatment.factorLevels for treatment in inputs[1].treatments}
  means = {(levels[mean.treatmentCode]["V"], levels[mean.treatmentCode]["N"]): mean.mean for mean in result.treatmentMeans}
  inside = splitPlotInteractionComparisons(result, means, 0.05)
  # Two varieties at one nitrogen rate, and the weighted t the book works out for it: 2.178.
  assert inside.firstWithinSecond.standardError == pytest.approx(math.sqrt(2 * (2 * errorC + errorA) / 9), rel=1e-12)
  assert round(inside.firstWithinSecond.criticalValue, 3) == 2.178
  assert inside.secondWithinFirst.standardError == pytest.approx(math.sqrt(2 * (5 * errorC + errorB) / 18), rel=1e-12)
  weighted = (5 * errorC * stats.t.ppf(0.975, 20) + errorB * stats.t.ppf(0.975, 4)) / (5 * errorC + errorB)
  assert inside.secondWithinFirst.criticalValue == pytest.approx(weighted, rel=1e-6)


@pytest.mark.parametrize("title, words", [
  ("Strip plot", ["Strip-plot design", "Error of the strips along (a) | 10 |", "Error of the strips across (b) | 4 |", "Error of the interaction (c) | 20 |",
                  "Strip-plot ANOVA with three errors"]),
  ("Latin square", ["| Row | 3 |", "| Column | 3 |", "Rows and columns: 4", "Latin square ANOVA (rows, columns, treatments)"]),
])
def testTheReportNamesTheDesignsLinesInEveryLanguage(title, words):
  _, package, layout, observations = published(title)
  report = buildReport(package, layout, observations)
  assert [word for word in words if word not in report] == []
  for locale in ("en-GB", "es", "fr", "ar"):
    assert "Not analyzed" not in buildReport(package, layout, observations, locale=locale)


@pytest.mark.parametrize("walking, rows", [
  ("serpentine", [[101, 102, 103], [None, 105, 104], [201, 202, 203], [None, 205, 204]]),
  ("straight", [[101, 102, 103], [104, 105, None], [201, 202, 203], [204, 205, None]]),
])
def testBlocksFillWholeRowsOfTheFieldBackAndForthOrTheSameWay(walking, rows):
  document = documentOf({"designType": "rcbd", "replications": 2, "fieldMap": {"plotsAcross": 3, "walking": walking}},
                        treatments=[{"treatmentCode": f"T{index}", "name": "x"} for index in range(5)])
  placed = {(plot.row, plot.column): plot.plotNumber for plot in document.layout}
  assert [[placed.get((row, column)) for column in (1, 2, 3)] for row in (1, 2, 3, 4)] == rows
  plain = documentOf({"designType": "rcbd", "replications": 2}, treatments=[{"treatmentCode": f"T{index}", "name": "x"} for index in range(5)])
  assert [(plot.plotNumber, plot.treatmentCode) for plot in plain.layout] == [(plot.plotNumber, plot.treatmentCode) for plot in document.layout]


@pytest.mark.parametrize("change, message", [
  ({102: {"row": None}}, r"plots \[102\] have a row or a column without the other"),
  ({102: {"row": None, "column": None}}, r"plots \[102\] have no row and column, and the others have"),
  ({102: {"row": 1, "column": 1}}, "plots 101 and 102 both stand at row 1, column 1"),
])
def testPlacesAreWholeAndNoTwoPlotsShareOne(change, message):
  document = documentOf({"designType": "rcbd", "replications": 2, "fieldMap": {"plotsAcross": 3, "walking": "straight"}},
                        treatments=[{"treatmentCode": f"T{index}", "name": "x"} for index in range(3)])
  with pytest.raises(ValidationError, match=message):
    TrialLayout.forPackage(document.package, [plot.model_copy(update=change.get(plot.plotNumber, {})) for plot in document.layout], [])


def testALayoutFileMayGivePlacesAndMainPlots():
  text = "plotNumber,block,positionInBlock,treatmentCode,row,column,mainPlot,soil\n1,1,1,A,2,5,,x\n2,1,2,B,3,5,,y\n"
  read = readLayoutCsv(text.encode())
  assert read.plots == [PlotAssignment(plotNumber=1, block=1, positionInBlock=1, treatmentCode="A", row=2, column=5),
                        PlotAssignment(plotNumber=2, block=1, positionInBlock=2, treatmentCode="B", row=3, column=5)]
  assert read.unreadColumns == ["soil"]
  with pytest.raises(LayoutFileError, match="row 2: row is a whole number from 1, not 'x'"):
    readLayoutCsv(text.replace("A,2", "A,x").encode())


def testThePageDrawsTheFieldTheFormSetsItUpAndFieldBookGetsThePlaces(newStore, tmp_path):
  location = newStore("places")
  workspace = Workspace.create(location, Actor.operator("test"))
  place = standardStudy(workspace)
  client = createApp(location).test_client()
  typed = {"trialCode": "MAP-1", "title": "Map", "crop": "Wheat", "season": "Winter", "year": "2026", "site": "North", "objective": "See it", "place": place,
           "treatments-0-code": "A", "treatments-0-name": "A", "treatments-1-code": "B", "treatments-1-name": "B", "treatments-2-code": "C", "treatments-2-name": "C",
           "assessments-0-code": "Y", "assessments-0-name": "Yield", "assessments-0-dataType": "numeric", "replications": "2", "designType": "rcbd",
           "seed": "3", "plotsAcross": "2", "create": "yes"}
  sent = client.post("/trials/form", data=typed)
  assert sent.status_code == 302, sent.get_data(as_text=True)
  package = workspace.loadPackage("MAP-1")
  assert package.trial.year == 2026 and package.design.fieldMap.plotsAcross == 2
  page = client.get("/trials/MAP-1").get_data(as_text=True)
  assert 'class="field-map"' in page and page.count('<th scope="row">') >= 4
  workspace.exportFieldBook("MAP-1", str(tmp_path / "field.csv"), str(tmp_path / "traits.trt"))
  lines = (tmp_path / "field.csv").read_text(encoding="utf-8").splitlines()
  assert lines[0] == "plotNumber,block,positionInBlock,treatment,deviations,row,column" and lines[1].endswith(",1,1") and lines[3].endswith(",2,2")
  assert client.post("/trials/form", data=typed | {"trialCode": "SQ-1", "designType": "latinSquare", "replications": "3"}).status_code == 302
  assert "Rows and columns" in client.get("/trials/SQ-1").get_data(as_text=True)
  workspace.importObservationFile("SQ-1", "v.csv", ("plotNumber,assessmentCode,value\n" + "\n".join(
    f"{plot.plotNumber},Y,{plot.plotNumber % 7 + plot.block}" for plot in workspace.layoutFor("SQ-1").plots)).encode(), ImportProfile())
  assert "| Row | 2 |" in workspace.buildReport("SQ-1")
  assert generateLayout(workspace.loadPackage("SQ-1")).plots == workspace.layoutFor("SQ-1").plots
  workspace.close()
