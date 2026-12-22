# SPDX-License-Identifier: Apache-2.0
"""Interaction plots: every mean where it belongs, told apart without color, and never too many lines."""

import re

import pytest

from analysisDocuments import kinds
from openfurrow.i18n import translatorFor
from openfurrow.reports.lineCharts import ChartSeries, LineChart, _apart, lineChartSVG, marker
from openfurrow.reports.report import buildReportWithCharts, interactionChart
from openfurrow.schema import TrialLayout

english = translatorFor("en-US")


def chart(**changes):
  return LineChart(**({"title": "Yield <by> site", "axisTitle": "Mean", "caption": "c", "decimals": 1, "places": ["N", "S"],
                       "series": [ChartSeries(label="A", means=[10.0, 20.0]), ChartSeries(label="B", means=[15.0, 12.0])]} | changes))


def testEveryMeanStandsAtItsHeightAndPlace():
  svg = lineChartSVG(chart(), english)
  lines = re.findall(r'class="chart-line" d="M([\d.]+) ([\d.]+)L([\d.]+) ([\d.]+)"', svg)
  assert len(lines) == 2
  (x1, a1, x2, a2), (_, b1, _, b2) = [tuple(map(float, line)) for line in lines]
  assert x1 < x2 and (a1 - a2) / (b1 - a2) == pytest.approx((20 - 10) / (20 - 15), rel=0.01) and a2 < b1 < b2 < a1
  assert "<title>A, S: 20.0</title>" in svg and "Yield &lt;by&gt; site" in svg


def testEachLineHasAMarkOfItsOwnAndALabel():
  assert len({marker(index, 0, 0) for index in range(6)}) == 6
  svg = lineChartSVG(chart(), english)
  assert svg.count(">A</text>") == 2 and svg.count(">B</text>") == 2
  many = chart(series=[ChartSeries(label=f"T{index}", means=[index, index + 1]) for index in range(6)])
  assert lineChartSVG(many, english).count(">T5</text>") == 1
  with pytest.raises(ValueError, match="takes 1 to 6 lines"):
    lineChartSVG(chart(series=[ChartSeries(label="x", means=[1, 2])] * 7), english)


def testTheDifferenceIsDrawnToTheScaleOfTheAxis():
  svg = lineChartSVG(chart(difference=5.0, differenceLabel="LSD"), english)
  top, bottom = map(float, re.search(r'class="chart-error" d="M[\d.]+ ([\d.]+)V([\d.]+)', svg).groups())
  grid = [float(y) for y in re.findall(r'class="chart-grid" x1="[\d.]+" x2="[\d.]+" y1="([\d.]+)"', svg)]
  ticks = [float(value) for value in re.findall(r'class="chart-tick"[^>]*>([\d.]+)<', svg)]
  assert (bottom - top) == pytest.approx(5.0 * (grid[0] - grid[-1]) / (ticks[-1] - ticks[0]), rel=0.01)


def testLabelsAreMovedApartInTheirOrder():
  moved = _apart([100.0, 101.0, 99.0, 200.0], 15.0)
  assert moved[2] < moved[0] < moved[1] < moved[3] == 200.0
  assert moved[0] - moved[2] >= 14.99 and moved[1] - moved[0] >= 14.99 and sum(moved[:3]) == pytest.approx(300.0)


def testLinesRunAlongTheLongerSideAndTooManyAreNotDrawn():
  def made(rows, columns):
    return interactionChart("t", "a", [f"r{i}" for i in range(rows)], [f"c{i}" for i in range(columns)], [[10 * i + j for j in range(columns)] for i in range(rows)],
                            (1.0, 2.0), "LSD", "0.05", english)
  wide, tall = made(2, 4), made(4, 2)
  assert ([one.label for one in wide.series], wide.places, wide.difference, wide.series[1].means) == (["r0", "r1"], ["c0", "c1", "c2", "c3"], 1.0, [10, 11, 12, 13])
  assert ([one.label for one in tall.series], tall.difference, tall.series[1].means) == (["c0", "c1"], 2.0, [1, 11, 21, 31])
  assert made(9, 7) is None and made(9, 6) is not None


@pytest.mark.parametrize("kind", ["two factors", "split plot", "strip plot"])
def testAFactorialsReportHasItsInteractionPlot(kind):
  document = kinds[kind]()
  layout = TrialLayout.forPackage(document.package, document.layout, document.checkPlots)
  built = buildReportWithCharts(document.package, layout, document.observations, "MARK")
  [lines] = [one for one in built.charts if isinstance(one, LineChart)]
  assert lines.places == ["0", "60", "120"] or lines.places == ["early", "late", "x"]
  assert lines.difference is not None and built.markdown.count("MARK") == len(built.charts)
