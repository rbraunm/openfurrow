# SPDX-License-Identifier: Apache-2.0
"""Dose-response curves with the mean at every rate, drawn as SVG over the logarithm of the rate."""

from __future__ import annotations

import html
import math

from pydantic import BaseModel, ConfigDict, Field

from openfurrow.i18n import Translator
from openfurrow.reports.charts import leftMargin, niceStep, plotHeight, tickDecimals, topMargin

plotWidth = 460.0
zeroGap = 56.0
rightMargin = 24.0
closestLabels = 34.0


class CurvePoint(BaseModel):
  """A rate and a value; rate 0 stands left of the others, which have a logarithm."""

  model_config = ConfigDict(extra="forbid")

  dose: float = Field(ge=0)
  value: float


class CurveChart(BaseModel):
  """The means a curve was fitted to, points along the curve, and the rate with half of the effect."""

  model_config = ConfigDict(extra="forbid")

  title: str
  axisTitle: str
  doseTitle: str
  caption: str
  decimals: int
  means: list[CurvePoint]
  curve: list[CurvePoint]
  half: CurvePoint | None = None
  halfLabel: str = ""


def curveAxisRange(chart: CurveChart) -> tuple[float, float, float]:
  """The value axis: from zero or below to the highest point, on whole steps."""
  values = [point.value for point in (*chart.means, *chart.curve)]
  low, high = min(0.0, *values), max(0.0, *values)
  if high == low:
    high = low + 1.0
  step = niceStep(high - low)
  return math.floor(low / step + 1e-9) * step, math.ceil(high / step - 1e-9) * step, step


def standIn(chart: CurveChart) -> float:
  """Where rate 0 stands on a logarithmic axis: left of the lowest rate by a sixth of the way the rates span."""
  given = [point.dose for point in chart.means if point.dose > 0.0]
  return min(given) * (min(given) / max(given)) ** (1.0 / 6.0)


def curveChartSVG(chart: CurveChart, translator: Translator) -> str:
  """The chart as an inline SVG element, styled by the page's chart classes."""
  drawn = [point.dose for point in (*chart.means, *chart.curve) if point.dose > 0.0]
  if len(set(drawn)) < 2:
    raise ValueError("a curve needs two rates above 0")
  low, high = math.log(min(drawn)), math.log(max(drawn))
  bottom, top, step = curveAxisRange(chart)
  hasZero = any(point.dose == 0.0 for point in chart.means)
  start = leftMargin + 16.0 + (zeroGap if hasZero else 0.0)
  width, height = start + plotWidth + rightMargin, topMargin + plotHeight + 52.0
  x = lambda dose: leftMargin + 24.0 if dose == 0.0 else start + plotWidth * (math.log(dose) - low) / (high - low)
  y = lambda value: topMargin + plotHeight * (top - value) / (top - bottom)
  escape, number = html.escape, lambda value: translator.number(value, decimals=chart.decimals)
  dose = lambda value: translator.number(value, decimals=max(0, min(6, 2 - math.floor(math.log10(value)))) if value > 0.0 and value != int(value) else 0)
  parts = [
    f'<svg class="line-chart curve-chart" role="img" aria-label="{escape(chart.title)}" viewBox="0 0 {width:.0f} {height:.0f}" '
    f'width="{width:.0f}" height="{height:.0f}" direction="ltr" xmlns="http://www.w3.org/2000/svg">',
    f"<title>{escape(chart.title)}</title>",
  ]
  decimals = tickDecimals(step)
  for index in range(round((top - bottom) / step) + 1):
    value = bottom + index * step
    parts.append(f'<line class="chart-grid" x1="{leftMargin:.1f}" x2="{width - rightMargin:.1f}" y1="{y(value):.1f}" y2="{y(value):.1f}"/>'
                 f'<text class="chart-tick" x="{leftMargin - 8:.1f}" y="{y(value) + 4:.1f}" text-anchor="end">{escape(translator.number(value, decimals=decimals))}</text>')
  parts.append(f'<text class="chart-axis-title" transform="translate(14 {topMargin + plotHeight / 2:.1f}) rotate(-90)" text-anchor="middle">{escape(chart.axisTitle)}</text>'
               f'<text class="chart-axis-title" x="{start + plotWidth / 2:.1f}" y="{height - 6:.1f}" text-anchor="middle">{escape(chart.doseTitle)}</text>')
  taken = -math.inf
  for given in sorted({point.dose for point in chart.means}):
    parts.append(f'<path class="chart-error" d="M{x(given):.1f} {topMargin + plotHeight:.1f}v5"/>')
    if x(given) - taken >= closestLabels:
      parts.append(f'<text class="chart-tick" x="{x(given):.1f}" y="{topMargin + plotHeight + 19:.1f}" text-anchor="middle">{escape(dose(given))}</text>')
      taken = x(given)
  if chart.half is not None:
    parts.append(f'<g class="chart-mark"><title>{escape(chart.halfLabel)}</title><path class="chart-half" d="M{x(chart.half.dose):.1f} {topMargin + plotHeight:.1f}V{y(chart.half.value):.1f}"/>'
                 f'<text class="chart-label" x="{x(chart.half.dose) + 6:.1f}" y="{topMargin + plotHeight - 6:.1f}">{escape(chart.halfLabel)}</text></g>')
  line = [point for point in chart.curve if point.dose > 0.0]
  parts.append('<g class="series-1"><path class="chart-line" d="M' + "L".join(f"{x(point.dose):.1f} {y(point.value):.1f}" for point in line) + '"/>')
  parts += [f'<path class="chart-line" d="M{x(0.0) - 12:.1f} {y(point.value):.1f}h24"/>' for point in chart.curve if point.dose == 0.0]
  for point in chart.means:
    parts.append(f'<g class="chart-mark"><title>{escape(dose(point.dose))}: {escape(number(point.value))}</title><circle class="chart-hit" cx="{x(point.dose):.1f}" cy="{y(point.value):.1f}" r="14"/>'
                 f'<circle class="chart-point" cx="{x(point.dose):.1f}" cy="{y(point.value):.1f}" r="5"/></g>')
  return "".join(parts) + "</g></svg>"


def curveFigure(chart: CurveChart, translator: Translator) -> str:
  """The chart with its caption, as a figure element."""
  return f'<figure class="chart">{curveChartSVG(chart, translator)}<figcaption>{html.escape(chart.caption)}</figcaption></figure>'
