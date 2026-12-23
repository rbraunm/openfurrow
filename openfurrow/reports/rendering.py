# SPDX-License-Identifier: Apache-2.0
"""A report's Markdown as HTML, its charts in place, and as a Word file."""

from __future__ import annotations

import html
import re

import markdown as markdownLibrary

from openfurrow.i18n import Translator
from openfurrow.interop.wordDocument import reportDocument
from openfurrow.reports.paper import PaperSize
from openfurrow.reports.figures import figureOf
from openfurrow.reports.report import ReportWithCharts


def renderMarkdown(text: str) -> str:
  """The generated Markdown report as HTML; what someone typed in the trial makes no tag, link or image."""
  renderer = markdownLibrary.Markdown(extensions=["tables"], output_format="html")
  for pattern in ("reference", "link", "image_link", "image_reference", "short_reference", "short_image_ref", "autolink", "automail", "html"):
    renderer.inlinePatterns.deregister(pattern)
  renderer.parser.blockprocessors.deregister("reference")
  return renderer.convert(html.escape(text))


def reportHTML(built: ReportWithCharts, translator: Translator) -> str:
  """A report as HTML, each chart in its place.

  Every table is focusable: a narrow screen makes a wide one a scrollable region, and a region nobody can focus is
  one a keyboard cannot scroll (WCAG 2.1.1).
  """
  body = renderMarkdown(built.markdown).replace("<table>", '<table tabindex="0">')
  for index, chart in enumerate(built.charts):
    paragraph = f"<p>{built.markerFor(index)}</p>"
    if body.count(paragraph) != 1:
      raise RuntimeError(f"chart {index} has {body.count(paragraph)} places in the rendered report")
    body = body.replace(paragraph, figureOf(chart, translator))
  return body


def reportInWord(built: ReportWithCharts, translator: Translator, paperSize: PaperSize = PaperSize.letter) -> bytes:
  """A report as a .docx file."""
  heading = re.search(r"^# (.+)$", built.markdown, re.M)
  markers = [built.markerFor(index) for index in range(len(built.charts))]
  return reportDocument(renderMarkdown(built.markdown), built.charts, markers,
                        heading.group(1) if heading else "OpenFurrow", translator, paperSize)
