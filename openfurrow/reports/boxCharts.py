# SPDX-License-Identifier: Apache-2.0
"""Box plots of the treatments' values, drawn as SVG with every plot beside its box."""

from __future__ import annotations

import html
import math

from pydantic import BaseModel, ConfigDict

from openfurrow.i18n import Translator
from openfurrow.reports.charts import leftMargin, niceStep, plotHeight, rightMargin, tickDecimals, topMargin

bandWidth = 72.0
boxWidth = 26.0
capWidth = 12.0
dotRadius = 3.5
mostDots = 40
mostAside = 6


class BoxPoint(BaseModel):
  """A plot's value, and whether it lies beyond the whiskers."""

  model_config = ConfigDict(extra="forbid")

  label: str
  value: float
  outside: bool


class ChartBox(BaseModel):
  """A treatment's quartiles and whiskers, and its plots."""

  model_config = ConfigDict(extra="forbid")

  label: str
  lowerWhisker: float
  lowerQuartile: float
  median: float
  upperQuartile: float
  upperWhisker: float
  points: list[BoxPoint]


class BoxChart(BaseModel):
  """The box plots of one assessment, the treatments in the trial's order."""

  model_config = ConfigDict(extra="forbid")

  title: str
  axisTitle: str
  caption: str
  decimals: int
  boxes: list[ChartBox]


def boxAxisRange(chart: BoxChart) -> tuple[float, float, float]:
  """The value axis: around the values, on whole steps, as a box is read by its place and not by its height from zero."""
  values = [point.value for box in chart.boxes for point in box.points]
  low, high = min(values), max(values)
  if high == low:
    high = low + 1.0
  step = niceStep(high - low)
  return math.floor(low / step + 1e-9) * step, math.ceil(high / step - 1e-9) * step, step


def _dotPlaces(heights: list[float]) -> list[float]:
  """How far to the side each dot stands: dots at about one height go side by side, as many as there is room for."""
  placed: list[tuple[float, int]] = []
  for height in heights:
    taken = [column for other, column in placed if abs(height - other) < 2 * dotRadius]
    placed.append((height, next((column for column in range(mostAside) if column not in taken), len(taken) % mostAside)))
  return [2 * dotRadius * column for _, column in placed]


def boxChartSVG(chart: BoxChart, translator: Translator) -> str:
  """The chart as an inline SVG element, styled by the page's chart classes."""
  if not chart.boxes:
    raise ValueError("a chart needs at least one box")
  bottom, top, step = boxAxisRange(chart)

  def y(value: float) -> float:
    return topMargin + plotHeight * (top - value) / (top - bottom)

  shown = [box.points if len(box.points) <= mostDots else [point for point in box.points if point.outside] for box in chart.boxes]
  sides = [_dotPlaces([y(point.value) for point in points]) for points in shown]
  band = max(bandWidth, boxWidth + 26.0 + max((max(side, default=0.0) for side in sides), default=0.0))
  rotate = any(len(box.label) > 8 for box in chart.boxes)
  labelSpace = 12.0 + (6.5 * max(len(box.label) for box in chart.boxes) * 0.7 if rotate else 16.0)
  width, height = leftMargin + band * len(chart.boxes) + rightMargin, topMargin + plotHeight + labelSpace + 24.0
  escape, number = html.escape, lambda value: translator.number(value, decimals=chart.decimals)
  parts = [
    f'<svg class="means-chart box-chart" role="img" aria-label="{escape(chart.title)}" viewBox="0 0 {width:.0f} {height:.0f}" '
    f'width="{width:.0f}" height="{height:.0f}" direction="ltr" xmlns="http://www.w3.org/2000/svg">',
    f"<title>{escape(chart.title)}</title>",
  ]
  decimals = tickDecimals(step)
  for index in range(round((top - bottom) / step) + 1):
    value = bottom + index * step
    parts.append(f'<line class="chart-grid" x1="{leftMargin:.1f}" x2="{width - rightMargin:.1f}" y1="{y(value):.1f}" y2="{y(value):.1f}"/>'
                 f'<text class="chart-tick" x="{leftMargin - 8:.1f}" y="{y(value) + 4:.1f}" text-anchor="end">{escape(translator.number(value, decimals=decimals))}</text>')
  parts.append(f'<text class="chart-axis-title" transform="translate(14 {topMargin + plotHeight / 2:.1f}) rotate(-90)" text-anchor="middle">{escape(chart.axisTitle)}</text>')
  for index, (box, points, side) in enumerate(zip(chart.boxes, shown, sides)):
    start = leftMargin + band * index
    left, middle = start + 10.0, start + 10.0 + boxWidth / 2
    upper, lower = y(box.upperQuartile), y(box.lowerQuartile)
    tip = f"{box.label}: {number(box.median)} ({number(box.lowerQuartile)} - {number(box.upperQuartile)})"
    parts.append(
      f'<g class="chart-mark"><title>{escape(tip)}</title><rect class="chart-hit" x="{start:.1f}" y="{topMargin:.1f}" width="{band:.1f}" height="{plotHeight:.1f}"/>'
      f'<path class="chart-error" d="M{middle:.1f} {upper:.1f}V{y(box.upperWhisker):.1f}M{middle - capWidth / 2:.1f} {y(box.upperWhisker):.1f}h{capWidth:.1f}'
      f'M{middle:.1f} {lower:.1f}V{y(box.lowerWhisker):.1f}M{middle - capWidth / 2:.1f} {y(box.lowerWhisker):.1f}h{capWidth:.1f}"/>'
      f'<rect class="chart-box" x="{left:.1f}" y="{upper:.1f}" width="{boxWidth:.1f}" height="{max(lower - upper, 0.5):.1f}"/>'
      f'<path class="chart-median" d="M{left:.1f} {y(box.median):.1f}h{boxWidth:.1f}"/></g>')
    for point, aside in zip(points, side):
      parts.append(f'<g class="chart-mark"><title>{escape(point.label)}: {escape(number(point.value))}</title>'
                   f'<circle class="chart-dot{" chart-dot-outside" if point.outside else ""}" cx="{left + boxWidth + 8.0 + aside:.1f}" cy="{y(point.value):.1f}" r="{dotRadius}"/></g>')
    labelY, center = topMargin + plotHeight + 18.0, start + band / 2
    parts.append(
      f'<text class="chart-label" transform="translate({center + 4:.1f} {labelY - 4:.1f}) rotate(-35)" text-anchor="end">{escape(box.label)}</text>' if rotate else
      f'<text class="chart-label" x="{center:.1f}" y="{labelY:.1f}" text-anchor="middle">{escape(box.label)}</text>')
  return "".join(parts) + "</svg>"


def boxFigure(chart: BoxChart, translator: Translator) -> str:
  """The chart with its caption, as a figure element."""
  return f'<figure class="chart">{boxChartSVG(chart, translator)}<figcaption>{html.escape(chart.caption)}</figcaption></figure>'
