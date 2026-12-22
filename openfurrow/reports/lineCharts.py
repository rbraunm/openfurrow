# SPDX-License-Identifier: Apache-2.0
"""Interaction plots: a line for each level of one factor over the levels of another, drawn as SVG."""

from __future__ import annotations

import html
import math

from pydantic import BaseModel, ConfigDict

from openfurrow.i18n import Translator
from openfurrow.reports.charts import MeansChart, meansFigure, niceStep, tickDecimals

plotHeight = 240.0
narrowestBand = 84.0
topMargin = 16.0
leftMargin = 64.0
labelGap = 14.0
characterWidth = 6.7
markerRadius = 4.5
mostSeries = 6
directLabels = 4


class ChartSeries(BaseModel):
  """One line: a level's name and its mean at each place along the axis."""

  model_config = ConfigDict(extra="forbid")

  label: str
  means: list[float]


class LineChart(BaseModel):
  """The means of a two-way table as lines; `difference` is what two means must be apart to differ, where one figure says it."""

  model_config = ConfigDict(extra="forbid")

  title: str
  axisTitle: str
  caption: str
  decimals: int
  places: list[str]
  series: list[ChartSeries]
  difference: float | None = None
  differenceLabel: str = ""


def marker(kind: int, x: float, y: float) -> str:
  """The mark of the series at an index: each has a shape of its own, so none is told by its color alone."""
  r = markerRadius
  shapes = (
    f"M{x - r:.1f} {y:.1f}a{r:.1f} {r:.1f} 0 1 0 {2 * r:.1f} 0a{r:.1f} {r:.1f} 0 1 0 {-2 * r:.1f} 0Z",
    f"M{x - r:.1f} {y - r:.1f}h{2 * r:.1f}v{2 * r:.1f}h{-2 * r:.1f}Z",
    f"M{x:.1f} {y - 1.2 * r:.1f}l{1.2 * r:.1f} {2.1 * r:.1f}h{-2.4 * r:.1f}Z",
    f"M{x:.1f} {y - 1.35 * r:.1f}l{1.35 * r:.1f} {1.35 * r:.1f}l{-1.35 * r:.1f} {1.35 * r:.1f}l{-1.35 * r:.1f} {-1.35 * r:.1f}Z",
    f"M{x:.1f} {y + 1.2 * r:.1f}l{1.2 * r:.1f} {-2.1 * r:.1f}h{-2.4 * r:.1f}Z",
    f"M{x - 1.2 * r:.1f} {y - r / 3:.1f}h{2.4 * r:.1f}v{2 * r / 3:.1f}h{-2.4 * r:.1f}Z",
  )
  return shapes[kind % len(shapes)]


def _apart(positions: list[float], gap: float) -> list[float]:
  """The positions moved as little as keeps each `gap` from the next, in their order."""
  order = sorted(range(len(positions)), key=lambda index: positions[index])
  moved = [positions[index] for index in order]
  for _ in range(60):
    settled = True
    for index in range(len(moved) - 1):
      short = gap - (moved[index + 1] - moved[index])
      if short > 1e-6:
        moved[index] -= short / 2
        moved[index + 1] += short / 2
        settled = False
    if settled:
      break
  result = [0.0] * len(positions)
  for place, index in enumerate(order):
    result[index] = moved[place]
  return result


def lineAxisRange(chart: LineChart) -> tuple[float, float, float]:
  """The value axis: around the means, on whole steps, with room for the difference where one is drawn."""
  values = [value for one in chart.series for value in one.means]
  low, high = min(values), max(values)
  if chart.difference is not None:
    high = max(high, low + chart.difference)
  if high == low:
    high = low + 1.0
  step = niceStep(high - low)
  return math.floor(low / step + 1e-9) * step, math.ceil(high / step - 1e-9) * step, step


def lineChartSVG(chart: LineChart, translator: Translator) -> str:
  """The chart as an inline SVG element, styled by the page's chart classes."""
  if not 1 <= len(chart.series) <= mostSeries or len(chart.places) < 2:
    raise ValueError(f"an interaction plot takes 1 to {mostSeries} lines over two places or more")
  bottom, top, step = lineAxisRange(chart)
  band = max(narrowestBand, characterWidth * max(len(place) for place in chart.places) + 12.0)
  labelled = len(chart.series) <= directLabels
  rightMargin = 24.0 + (labelGap + characterWidth * max(len(one.label) for one in chart.series) if labelled else 0.0)
  differenceSpace = 44.0 if chart.difference is not None else 0.0
  legendRows, legendX = _legend(chart, leftMargin + band * len(chart.places) + rightMargin + differenceSpace)
  legendHeight = 20.0 * legendRows + 8.0
  width = leftMargin + differenceSpace + band * len(chart.places) + rightMargin
  above = topMargin + legendHeight
  height = above + plotHeight + 34.0

  def y(value: float) -> float:
    return above + plotHeight * (top - value) / (top - bottom)

  def x(place: int) -> float:
    return leftMargin + differenceSpace + band * (place + 0.5)

  escape = html.escape
  parts = [
    f'<svg class="line-chart" role="img" aria-label="{escape(chart.title)}" viewBox="0 0 {width:.0f} {height:.0f}" '
    f'width="{width:.0f}" height="{height:.0f}" direction="ltr" xmlns="http://www.w3.org/2000/svg">',
    f"<title>{escape(chart.title)}</title>",
  ]
  for index, (one, (column, row)) in enumerate(zip(chart.series, legendX)):
    at = topMargin + 20.0 * row
    parts.append(f'<g class="series-{index + 1}"><path class="chart-line" d="M{column:.1f} {at:.1f}h22"/>'
                 f'<path class="chart-point" d="{marker(index, column + 11, at)}"/></g>'
                 f'<text class="chart-label" x="{column + 28:.1f}" y="{at + 4:.1f}">{escape(one.label)}</text>')
  decimals = tickDecimals(step)
  for index in range(round((top - bottom) / step) + 1):
    value = bottom + index * step
    parts.append(f'<line class="chart-grid" x1="{leftMargin:.1f}" x2="{width - rightMargin:.1f}" y1="{y(value):.1f}" y2="{y(value):.1f}"/>'
                 f'<text class="chart-tick" x="{leftMargin - 8:.1f}" y="{y(value) + 4:.1f}" text-anchor="end">'
                 f"{escape(translator.number(value, decimals=decimals))}</text>")
  parts.append(f'<text class="chart-axis-title" transform="translate(14 {above + plotHeight / 2:.1f}) rotate(-90)" '
               f'text-anchor="middle">{escape(chart.axisTitle)}</text>')
  if chart.difference is not None:
    middle, from_ = leftMargin + 20.0, y(bottom + (top - bottom) / 2 + chart.difference / 2)
    to = from_ + plotHeight * chart.difference / (top - bottom)
    parts.append(f'<path class="chart-error" d="M{middle:.1f} {from_:.1f}V{to:.1f}M{middle - 5:.1f} {from_:.1f}h10M{middle - 5:.1f} {to:.1f}h10"/>'
                 f'<text class="chart-label" x="{middle:.1f}" y="{from_ - 6:.1f}" text-anchor="middle">{escape(chart.differenceLabel)}</text>')
  for place, name in enumerate(chart.places):
    parts.append(f'<text class="chart-label" x="{x(place):.1f}" y="{above + plotHeight + 20:.1f}" text-anchor="middle">{escape(name)}</text>')
  for index, one in enumerate(chart.series):
    points = [(x(place), y(mean)) for place, mean in enumerate(one.means)]
    parts.append(f'<g class="series-{index + 1}"><path class="chart-line" d="M' + "L".join(f"{px:.1f} {py:.1f}" for px, py in points) + '"/>')
    for (px, py), name, mean in zip(points, chart.places, one.means):
      tip = f"{one.label}, {name}: {translator.number(mean, decimals=chart.decimals)}"
      parts.append(f'<g class="chart-mark"><title>{escape(tip)}</title><circle class="chart-hit" cx="{px:.1f}" cy="{py:.1f}" r="14"/>'
                   f'<path class="chart-point" d="{marker(index, px, py)}"/></g>')
    parts.append("</g>")
  if labelled:
    ends = _apart([y(one.means[-1]) for one in chart.series], 15.0)
    for one, end in zip(chart.series, ends):
      parts.append(f'<text class="chart-label" x="{x(len(chart.places) - 1) + labelGap:.1f}" y="{end + 4:.1f}">{escape(one.label)}</text>')
  return "".join(parts) + "</svg>"


def _legend(chart: LineChart, width: float) -> tuple[int, list[tuple[float, int]]]:
  """How many rows the legend takes in the width, and each entry's place in it."""
  places, column, row = [], leftMargin, 0
  for one in chart.series:
    needed = 44.0 + characterWidth * len(one.label)
    if column > leftMargin and column + needed > width:
      column, row = leftMargin, row + 1
    places.append((column, row))
    column += needed
  return row + 1, places


def figureOf(chart: MeansChart | LineChart, translator: Translator) -> str:
  """A report's chart, of either kind, as a figure element."""
  return meansFigure(chart, translator) if isinstance(chart, MeansChart) else lineFigure(chart, translator)


def lineFigure(chart: LineChart, translator: Translator) -> str:
  """The chart with its caption, as a figure element."""
  return f'<figure class="chart">{lineChartSVG(chart, translator)}<figcaption>{html.escape(chart.caption)}</figcaption></figure>'
