# SPDX-License-Identifier: Apache-2.0
"""The kinds of chart a report has, and each as a figure element."""

from __future__ import annotations

from openfurrow.i18n import Translator
from openfurrow.reports.biplots import Biplot, biplotFigure
from openfurrow.reports.boxCharts import BoxChart, boxFigure
from openfurrow.reports.charts import MeansChart, meansFigure
from openfurrow.reports.curveCharts import CurveChart, curveFigure
from openfurrow.reports.lineCharts import LineChart, lineFigure

Chart = MeansChart | LineChart | BoxChart | CurveChart | Biplot


def figureOf(chart: Chart, translator: Translator) -> str:
  """A report's chart, of any kind, as a figure element."""
  draw = {MeansChart: meansFigure, LineChart: lineFigure, BoxChart: boxFigure, CurveChart: curveFigure, Biplot: biplotFigure}[type(chart)]
  return draw(chart, translator)
