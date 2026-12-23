# SPDX-License-Identifier: Apache-2.0
"""The AMMI biplot: the treatments and the environments of a combined analysis on the first two components of their interaction, drawn as SVG.

The two axes carry the same number of units to the millimetre, because a biplot is read by distances and angles: how far a treatment lies from the middle,
and whether two environments point the same way. Each environment is a ray from the origin, each treatment a mark where its two scores put it.
"""

from __future__ import annotations

import html
import math

from pydantic import BaseModel, ConfigDict

from openfurrow.i18n import Translator
from openfurrow.reports.charts import niceStep, tickDecimals

plotSide = 300.0
topMargin = 16.0
leftMargin = 56.0
rightMargin = 24.0
bottomMargin = 38.0
markerRadius = 4.0
characterWidth = 6.7
labelGap = 6.0
arrowLength = 7.0


class BiplotPoint(BaseModel):
  """One treatment or one environment: what it is called and where its two scores put it."""

  model_config = ConfigDict(extra="forbid")

  label: str
  x: float
  y: float


class Biplot(BaseModel):
  """The picture of an interaction: treatments as marks, environments as rays, on one pair of axes."""

  model_config = ConfigDict(extra="forbid")

  title: str
  caption: str
  xTitle: str
  yTitle: str
  decimals: int
  treatments: list[BiplotPoint]
  environments: list[BiplotPoint]


def biplotRange(chart: Biplot) -> tuple[float, float]:
  """How far the axes reach from the middle, the same both ways, and the step between their ticks."""
  reach = max((abs(value) for one in (*chart.treatments, *chart.environments) for value in (one.x, one.y)), default=0.0)
  if reach <= 0.0:
    raise ValueError("a biplot needs a score that is not zero")
  step = niceStep(2.0 * reach, 6)
  return math.ceil(reach / step - 1e-9) * step, step


def biplotSVG(chart: Biplot, translator: Translator) -> str:
  """The chart as an inline SVG element, styled by the page's chart classes."""
  if not chart.treatments or not chart.environments:
    raise ValueError("a biplot takes the treatments and the environments of one interaction")
  reach, step = biplotRange(chart)
  width = leftMargin + plotSide + rightMargin
  height = topMargin + plotSide + bottomMargin
  middleX, middleY = leftMargin + plotSide / 2.0, topMargin + plotSide / 2.0
  scale = (plotSide / 2.0) / reach

  def place(one: BiplotPoint) -> tuple[float, float]:
    return middleX + one.x * scale, middleY - one.y * scale

  escape = html.escape
  decimals = tickDecimals(step)
  parts = [
    f'<svg class="biplot-chart" role="img" aria-label="{escape(chart.title)}" viewBox="0 0 {width:.0f} {height:.0f}" '
    f'width="{width:.0f}" height="{height:.0f}" direction="ltr" xmlns="http://www.w3.org/2000/svg">',
    f"<title>{escape(chart.title)}</title>",
    '<defs><marker id="biplotArrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="5" markerHeight="5" orient="auto-start-reverse">'
    '<path class="chart-ray-head" d="M0 0L10 5L0 10Z"/></marker></defs>',
  ]
  ticks = round(reach / step)
  for index in range(-ticks, ticks + 1):
    value = index * step
    at = middleX + value * scale
    down = middleY - value * scale
    parts.append(f'<line class="chart-grid" x1="{at:.1f}" x2="{at:.1f}" y1="{topMargin:.1f}" y2="{topMargin + plotSide:.1f}"/>'
                 f'<line class="chart-grid" x1="{leftMargin:.1f}" x2="{leftMargin + plotSide:.1f}" y1="{down:.1f}" y2="{down:.1f}"/>')
    if index:
      parts.append(f'<text class="chart-tick" x="{at:.1f}" y="{topMargin + plotSide + 16:.1f}" text-anchor="middle">'
                   f"{escape(translator.number(value, decimals=decimals))}</text>"
                   f'<text class="chart-tick" x="{leftMargin - 8:.1f}" y="{down + 4:.1f}" text-anchor="end">'
                   f"{escape(translator.number(value, decimals=decimals))}</text>")
  parts.append(f'<line class="chart-axis" x1="{leftMargin:.1f}" x2="{leftMargin + plotSide:.1f}" y1="{middleY:.1f}" y2="{middleY:.1f}"/>'
               f'<line class="chart-axis" x1="{middleX:.1f}" x2="{middleX:.1f}" y1="{topMargin:.1f}" y2="{topMargin + plotSide:.1f}"/>')
  parts.append(f'<text class="chart-axis-title" x="{middleX:.1f}" y="{height - 8:.1f}" text-anchor="middle">{escape(chart.xTitle)}</text>'
               f'<text class="chart-axis-title" transform="translate(14 {middleY:.1f}) rotate(-90)" text-anchor="middle">{escape(chart.yTitle)}</text>')
  for one in chart.environments:
    endX, endY = place(one)
    tip = f"{one.label}: {translator.number(one.x, decimals=chart.decimals)}, {translator.number(one.y, decimals=chart.decimals)}"
    away = math.hypot(endX - middleX, endY - middleY)
    labelX = endX + labelGap * (endX - middleX) / away if away > 0.0 else endX + labelGap
    labelY = endY + labelGap * (endY - middleY) / away if away > 0.0 else endY
    anchor = "start" if endX >= middleX else "end"
    parts.append(f'<g class="chart-ray"><title>{escape(tip)}</title>'
                 f'<path class="chart-ray-line" marker-end="url(#biplotArrow)" d="M{middleX:.1f} {middleY:.1f}L{endX:.1f} {endY:.1f}"/></g>'
                 f'<text class="chart-label chart-ray-label" x="{labelX:.1f}" y="{labelY + 4:.1f}" text-anchor="{anchor}">{escape(one.label)}</text>')
  for one in chart.treatments:
    atX, atY = place(one)
    tip = f"{one.label}: {translator.number(one.x, decimals=chart.decimals)}, {translator.number(one.y, decimals=chart.decimals)}"
    parts.append(f'<g class="chart-mark"><title>{escape(tip)}</title><circle class="chart-hit" cx="{atX:.1f}" cy="{atY:.1f}" r="12"/>'
                 f'<circle class="chart-point" cx="{atX:.1f}" cy="{atY:.1f}" r="{markerRadius:.1f}"/></g>'
                 f'<text class="chart-label" x="{atX + markerRadius + 3:.1f}" y="{atY - markerRadius:.1f}">{escape(one.label)}</text>')
  return "".join(parts) + "</svg>"


def biplotFigure(chart: Biplot, translator: Translator) -> str:
  """The chart with its caption, as a figure element."""
  return f'<figure class="chart">{biplotSVG(chart, translator)}<figcaption>{html.escape(chart.caption)}</figcaption></figure>'
