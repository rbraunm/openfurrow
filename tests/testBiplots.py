# SPDX-License-Identifier: Apache-2.0
"""The AMMI biplot: both axes at one scale, every score where it belongs, and the picture in the report and the Word file."""

import io
import re
import zipfile

import pytest

from openfurrow.i18n import translatorFor
from openfurrow.interop.wordDocument import reportDocument
from openfurrow.reports.biplots import Biplot, BiplotPoint, biplotRange, biplotSVG
from openfurrow.reports.figures import figureOf
from testStability import combined, stabilityOf

english = translatorFor("en-US")


def chart(**changes):
  return Biplot(**({"title": "The interaction", "caption": "c", "xTitle": "PC1 (60.0%)", "yTitle": "PC2 (30.0%)", "decimals": 3,
                    "treatments": [BiplotPoint(label="A", x=0.4, y=-0.2), BiplotPoint(label="B", x=-0.3, y=0.5)],
                    "environments": [BiplotPoint(label="North", x=0.6, y=0.3), BiplotPoint(label="South", x=-0.5, y=-0.4)]} | changes))


def places(svg, kind):
  if kind == "point":
    return [(float(x), float(y)) for x, y in re.findall(r'class="chart-point" cx="([-\d.]+)" cy="([-\d.]+)"', svg)]
  return [(float(x1), float(y1), float(x2), float(y2)) for x1, y1, x2, y2 in
          re.findall(r'class="chart-ray-line"[^>]*d="M([-\d.]+) ([-\d.]+)L([-\d.]+) ([-\d.]+)"', svg)]


def testBothAxesCarryTheSameUnitsSoDistancesAndAnglesAreReadAsDrawn():
  svg = biplotSVG(chart(), english)
  (middleX, middleY, firstX, firstY), (_, _, secondX, secondY) = places(svg, "ray")
  acrossPerUnit = (firstX - middleX) / 0.6
  upPerUnit = (middleY - firstY) / 0.3
  assert acrossPerUnit == pytest.approx(upPerUnit, rel=1e-9), "one unit of PC1 is one unit of PC2 on the page"
  assert (secondX - middleX) / -0.5 == pytest.approx(acrossPerUnit, rel=1e-9) and (middleY - secondY) / -0.4 == pytest.approx(upPerUnit, rel=1e-9)
  first, second = places(svg, "point")
  assert first[0] > middleX and first[1] > middleY, "a treatment with a positive PC1 and a negative PC2 stands right of the middle and below it"
  assert second[0] < middleX and second[1] < middleY
  assert (first[0] - middleX) / 0.4 == pytest.approx(acrossPerUnit, rel=1e-9)


def testEveryScoreIsNamedAndToldInItsOwnTitle():
  svg = biplotSVG(chart(), english)
  assert "<title>North: 0.600, 0.300</title>" in svg and "<title>A: 0.400, -0.200</title>" in svg
  assert ">A<" in svg and ">North<" in svg and "PC1 (60.0%)" in svg and "PC2 (30.0%)" in svg
  assert svg.count("marker-end") == 2, "each environment is a ray with an arrow"


def testTheAxesReachAsFarEachWayAndOnWholeSteps():
  reach, step = biplotRange(chart())
  assert reach >= 0.6 and reach % step == pytest.approx(0.0, abs=1e-9)
  assert biplotRange(chart(treatments=[BiplotPoint(label="A", x=0.0, y=0.0)]))[0] >= 0.6
  with pytest.raises(ValueError, match="a score that is not zero"):
    biplotRange(chart(treatments=[BiplotPoint(label="A", x=0.0, y=0.0)], environments=[BiplotPoint(label="N", x=0.0, y=0.0)]))
  with pytest.raises(ValueError, match="takes the treatments and the environments"):
    biplotSVG(chart(environments=[]), english)


def testTheFigureAndTheWordFileDrawIt():
  held = chart()
  figure = figureOf(held, english)
  assert figure.startswith('<figure class="chart">') and 'class="biplot-chart"' in figure and "<figcaption>c</figcaption>" in figure
  document = reportDocument("<h1>T</h1><p>MARK0</p>", [held], ["MARK0"], "T", english)
  with zipfile.ZipFile(io.BytesIO(document)) as bundle:
    [name] = [one for one in bundle.namelist() if one.startswith("word/charts/chart")]
    part = bundle.read(name).decode("utf-8")
  assert "<c:scatterChart>" in part and part.count("<c:ser>") == 3, "the treatments as one series and each environment as its own"
  assert part.count("<c:crossesAt val=\"0\"/>") == 2, "both axes cross at the middle"


def testACombinedReportDrawsTheTrialsOwnBiplot():
  trials, result = combined(codes=("N", "S", "W", "E"), replications=3)
  held = stabilityOf(result, trials)
  from openfurrow.reports.acrossTrials import _biplotOf
  drawn = _biplotOf(held, english)
  assert [one.label for one in drawn.treatments] == list(held.treatmentScores)
  assert [one.label for one in drawn.environments] == list(held.environmentScores) == held.environments
  assert drawn.treatments[0].x == pytest.approx(held.treatmentScores[drawn.treatments[0].label][0])
  assert drawn.treatments[0].y == pytest.approx(held.treatmentScores[drawn.treatments[0].label][1])
  assert f"{held.components[0].sharePercent:.1f}%" in drawn.xTitle and f"{held.components[1].sharePercent:.1f}%" in drawn.yTitle
  biplotSVG(drawn, english)
