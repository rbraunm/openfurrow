# SPDX-License-Identifier: Apache-2.0
"""An assessment's values at a glance: the spreads against Python's statistics module and R's box plot, and the pictures against the numbers."""

import io
import re
import statistics
import xml.etree.ElementTree as ElementTree
import zipfile

import pytest

from analysisDocuments import codes, documentOf, kinds
from openfurrow.analysis import AnalysisError, summarizeValues
from openfurrow.i18n import translatorFor
from openfurrow.identity import Actor
from openfurrow.reports import buildReport
from openfurrow.reports.boxCharts import _dotPlaces, boxAxisRange, boxChartSVG, dotRadius
from openfurrow.reports.rendering import reportInWord
from openfurrow.reports.report import boxChartOf, buildReportWithCharts
from openfurrow.schema import Observation, TrialLayout
from openfurrow.service import createApp
from openfurrow.workspace import Workspace
from storeHelpers import standardStudy
from testDeviations import excluding

svg = "{http://www.w3.org/2000/svg}"
chart = "{http://schemas.openxmlformats.org/drawingml/2006/chart}"
# As R 4.6 gives them with quantile(type = 7): lowest, lower whisker, quartiles, upper whisker, highest, and what lies beyond the whiskers.
shapes = {(1, 2, 3, 4, 5, 6, 7, 8, 9, 30): (1, 1, 3.25, 5.5, 7.75, 9, 30, [30]), (5, 5, 5, 5, 9): (5, 5, 5, 5, 5, 5, 9, [9]), (2, 4): (2, 2, 2.5, 3, 3.5, 4, 4, [])}


def summaryOf(document, code="YIELD"):
  return summarizeValues(code, document.package, TrialLayout.forPackage(document.package, document.layout, document.checkPlots), document.observations, document.deviations)


def trialHolding(values):
  """A completely randomized trial whose first treatment has these values."""
  document, held = documentOf({"designType": "crd", "replications": max(2, len(values))}, treatments=codes), list(values)
  first = [plot.plotNumber for plot in document.layout if plot.treatmentCode == "UTC"][:len(values)]
  return document.model_copy(update={"observations": [Observation(plotNumber=number, assessmentCode="YIELD", value=float(value)) for number, value in zip(first, held)]})


@pytest.mark.parametrize("values", shapes)
def testTheFiguresOfABoxAreThoseOfR(values):
  found = summaryOf(trialHolding(values))
  [one] = found.treatments
  valueOf = {plot.plotNumber: plot.value for plot in found.plots}
  assert (one.lowest, one.lowerWhisker, one.lowerQuartile, one.median, one.upperQuartile, one.upperWhisker, one.highest, [valueOf[number] for number in one.outside]) == shapes[values]


@pytest.mark.parametrize("seed", range(3))
def testTheQuartilesAreThoseOfPythonsStatistics(seed):
  document = documentOf({"designType": "rcbd", "replications": 7}, treatments=codes, seed=seed)
  of = {plot.plotNumber: plot.treatmentCode for plot in document.layout}
  for one in summaryOf(document).treatments:
    held = [row.value for row in document.observations if of[row.plotNumber] == one.treatmentCode]
    assert (one.lowerQuartile, one.median, one.upperQuartile) == pytest.approx(tuple(statistics.quantiles(held, n=4, method="inclusive")))
    apart = [plot.difference for plot in summaryOf(document).plots if plot.treatmentCode == one.treatmentCode]
    assert sum(apart) == pytest.approx(0, abs=1e-9) and max(apart) == pytest.approx(max(held) - statistics.fmean(held))


def testWhatADeviationExcludesIsShownAndDoesNotCount():
  whole = documentOf({"designType": "rcbd", "replications": 4}, treatments=codes)
  plot = next(plot for plot in whole.layout if plot.treatmentCode == "a-1")
  layout = TrialLayout.forPackage(whole.package, whole.layout, [])
  document = whole.model_copy(update={"deviations": [excluding(layout, {("a-1", plot.block)}, excludedAssessmentCodes=["YIELD"])]})
  before, after = summaryOf(whole), summaryOf(document)
  [shown] = [one for one in after.plots if one.excluded]
  held = [one.value for one in after.plots if one.treatmentCode == "a-1" and not one.excluded]
  assert (shown.plotNumber, shown.value) == (plot.plotNumber, next(one.value for one in before.plots if one.plotNumber == plot.plotNumber))
  assert shown.difference == pytest.approx(shown.value - statistics.fmean(held))
  assert [one.plotCount for one in after.treatments] == [4, 3, 4, 4]


def testWordsHaveNoBoxAndAnUnknownAssessmentIsRefused():
  document = kinds["transformed, the untreated left out"]()
  found = summaryOf(document, "function")
  assert found.treatments == [] and {plot.value for plot in found.plots} == {"poor", "good"}
  with pytest.raises(AnalysisError, match="NOPE"):
    summaryOf(document, "NOPE")


def testTheChartDrawsEachBoxAndEveryPlotAtItsHeight():
  document = documentOf({"designType": "rcbd", "replications": 6}, treatments=codes)
  found, translator = summaryOf(document), translatorFor("en-US")
  boxChart = boxChartOf("YIELD", document.package, found, translator)
  drawn = ElementTree.fromstring(boxChartSVG(boxChart, translator))
  bottom, top, _ = boxAxisRange(boxChart)
  height = lambda value: 24 + 220 * (top - value) / (top - bottom)
  boxes, dots = drawn.findall(f".//{svg}rect[@class='chart-box']"), drawn.findall(f".//{svg}circle")
  assert [float(box.get("y")) for box in boxes] == pytest.approx([height(one.upperQuartile) for one in found.treatments], abs=0.06)
  assert [float(box.get("height")) for box in boxes] == pytest.approx([height(one.lowerQuartile) - height(one.upperQuartile) for one in found.treatments], abs=0.06)
  assert sorted(float(dot.get("cy")) for dot in dots) == pytest.approx(sorted(height(one.value) for one in document.observations), abs=0.06)
  assert sum("outside" in dot.get("class") for dot in dots) == sum(len(one.outside) for one in found.treatments)


def testDotsAtOneHeightStandSideBySide():
  assert _dotPlaces([10.0, 10.0, 12.0, 40.0]) == [0.0, 2 * dotRadius, 4 * dotRadius, 0.0]


def testTheReportHasTheFiguresWhereAskedAndTheChartWhereItDraws():
  document = documentOf({"designType": "rcbd", "replications": 6}, treatments=codes)
  held = (document.package, TrialLayout.forPackage(document.package, document.layout, []), document.observations)
  assert "### Values by treatment" not in buildReport(*held)
  one = summaryOf(document).treatments[0]
  row = f"| Treatment UTC | 6 | {one.lowest:.2f} | {one.lowerQuartile:.3f} | {one.median:.3f} | {one.upperQuartile:.3f} | {one.highest:.2f} |"
  assert row in buildReport(*held, boxPlots=True)
  charts = buildReportWithCharts(*held, marker="chartHere", boxPlots=True).charts
  assert [type(one).__name__ for one in charts] == ["BoxChart", "MeansChart"]


@pytest.fixture
def served(newStore):
  location = newStore("values")
  workspace = Workspace.create(location, Actor.operator("t"))
  yield workspace, createApp(location).test_client(), standardStudy(workspace)
  workspace.close()


@pytest.mark.parametrize("kind", ["blocks with missing plots", "Latin square", "split plot", "strip plot", "alpha-lattice", "completely randomized"])
def testThePageShadesEveryPlotByItsValue(served, kind):
  workspace, client, place = served
  document = kinds[kind]()
  code = workspace.addDocument(document, place)
  page = client.get(f"/trials/{code}/values")
  assert page.status_code == 200 and page.text.count("<svg") == 1
  byValue, byDifference = page.text.split('id="values-difference"')
  shades = [int(part) for part in re.findall(r"--shade: color-mix\(in srgb, var\(--accent\) (\d+)%", byValue)]
  assert len(shades) == len(document.observations) and (min(shades), max(shades)) == (0, 65)
  assert len(re.findall("--shade", byDifference)) == len(document.observations)
  assert byValue.count("plot-empty") == len(document.layout) - len(document.observations)
  assert client.get(f"/trials/{code}/values?locale=ar").status_code == 200
  assert f"/trials/{code}/values?assessment=YIELD" in client.get(f"/trials/{code}/quality").text


def testThePageOfARatingInWordsAndOfOneThatIsNotThere(served):
  workspace, client, place = served
  code = workspace.addDocument(kinds["transformed, the untreated left out"](), place)
  page = client.get(f"/trials/{code}/values?assessment=function").text
  assert "<svg" not in page and "values-difference" not in page and {int(part) for part in re.findall(r"var\(--accent\) (\d+)%, var\(--panel\)\)\"", page)} == {0, 65}
  assert client.get(f"/trials/{code}/values?assessment=NOPE").status_code == 404
  assert client.get(f"/api/v1/trials/{code}/values/function/summary").json["treatments"] == []


@pytest.mark.parametrize("shift", [0, -14, -40])
def testTheWordFileStacksEachBoxFromItsQuartiles(shift):
  """Above zero, across it and below it: the shown parts of the stacked bars reach from the lower quartile to the upper."""
  document = documentOf({"designType": "rcbd", "replications": 6}, treatments=codes)
  document = document.model_copy(update={"observations": [one.model_copy(update={"value": round(one.value + shift, 2)}) for one in document.observations]})
  held = (document.package, TrialLayout.forPackage(document.package, document.layout, []), document.observations)
  data = reportInWord(buildReportWithCharts(*held, marker="chartHere", boxPlots=True), translatorFor("en-US"))
  with zipfile.ZipFile(io.BytesIO(data)) as archive:
    drawn = ElementTree.fromstring(archive.read("word/charts/chart1.xml"))
  numbersOf = lambda series, part="val": [float(point.text) for point in series.findall(f"{chart}{part}//{chart}pt/{chart}v")]
  hidden, above, below = (numbersOf(series) for series in drawn.findall(f".//{chart}barChart/{chart}ser"))
  upper, lower, median = drawn.findall(f".//{chart}lineChart/{chart}ser")[:3]
  for place, one in enumerate(summaryOf(document).treatments):
    base = hidden[place]
    assert (base + below[place], base + above[place]) == pytest.approx((one.lowerQuartile, one.upperQuartile))
    assert base * above[place] >= 0 and base * below[place] >= 0, "bars stack apart on the two sides of zero"
    assert numbersOf(upper)[place] + numbersOf(upper, "errBars/{0}plus".format(chart))[place] == pytest.approx(one.upperWhisker)
    assert numbersOf(lower)[place] - numbersOf(lower, "errBars/{0}minus".format(chart))[place] == pytest.approx(one.lowerWhisker)
    assert numbersOf(median)[place] == one.median
