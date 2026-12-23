# SPDX-License-Identifier: Apache-2.0
"""A report as a Word file (.docx): real headings, tables and charts that Word and LibreOffice can edit."""

from __future__ import annotations

import io
import math
import zipfile
from html.parser import HTMLParser
from xml.sax.saxutils import escape

from openfurrow.i18n import Translator
from openfurrow.interop.workbook import plainText
from openfurrow.reports.biplots import Biplot, biplotRange
from openfurrow.reports.boxCharts import BoxChart, boxAxisRange
from openfurrow.reports.charts import MeansChart, axisRange, tickDecimals
from openfurrow.reports.paper import PaperSize
from openfurrow.reports.curveCharts import CurveChart, curveAxisRange, standIn
from openfurrow.reports.figures import Chart
from openfurrow.reports.lineCharts import LineChart, lineAxisRange

contentType = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
_declaration = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
_office = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_packageRelations = "http://schemas.openxmlformats.org/package/2006/relationships"
_word = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_drawing = "http://schemas.openxmlformats.org/drawingml/2006"
_wordParts = "application/vnd.openxmlformats-officedocument.wordprocessingml"
_ink, _line, _accent = "17231D", "8A938C", "2F6E7E"
_seriesColors = ("005DB9", "D17400", "005D17", "17A28B", "8B2E74", "748BE8")
_markers = ("circle", "square", "triangle", "diamond", "x", "plus")
_emuPerInch = 914400


def _t(text: str) -> str:
  return escape(plainText(text))


class _Body(HTMLParser):
  """Turns the report's HTML, which holds only what Markdown makes, into the paragraphs and tables of a Word document."""

  def __init__(self, isRightToLeft: bool, chartsAt: dict[str, str]) -> None:
    super().__init__(convert_charrefs=True)
    self.parts: list[str] = []
    self._rtl = isRightToLeft
    self._chartsAt = chartsAt
    self._runs: list[str] = []
    self._bold = self._code = self._italic = 0
    self._lists: list[str] = []
    self._inTable = False
    self._row: list[str] | None = None
    self._isHeader = False
    self._alignment: str | None = None

  def handle_starttag(self, tag: str, attributes: list[tuple[str, str | None]]) -> None:
    if tag in ("strong", "b"):
      self._bold += 1
    elif tag in ("em", "i"):
      self._italic += 1
    elif tag == "code":
      self._code += 1
    elif tag in ("ul", "ol"):
      self._flush("ListBullet")
      self._lists.append(tag)
    elif tag == "table":
      self._inTable = True
      visual = "<w:bidiVisual/>" if self._rtl else ""
      self.parts.append(f'<w:tbl><w:tblPr><w:tblStyle w:val="ReportTable"/>{visual}<w:tblW w:w="5000" w:type="pct"/><w:tblLook w:firstRow="1" w:noVBand="1"/></w:tblPr>')
    elif tag == "tr":
      self._row = []
    elif tag in ("th", "td"):
      self._isHeader = tag == "th"
      style = dict(attributes).get("style") or ""
      self._alignment = "end" if "right" in style else "center" if "center" in style else None
    elif tag == "br":
      self._runs.append("<w:r><w:br/></w:r>")

  def handle_endtag(self, tag: str) -> None:
    if tag in ("strong", "b"):
      self._bold -= 1
    elif tag in ("em", "i"):
      self._italic -= 1
    elif tag == "code":
      self._code -= 1
    elif tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
      self._flush({"h1": "Title"}.get(tag, f"Heading{min(int(tag[1]) - 1, 4)}"))
    elif tag == "p":
      self._flush("ListBullet" if self._lists else "Normal")
    elif tag == "li":
      self._flush("ListBullet")
    elif tag in ("ul", "ol"):
      self._lists.pop()
    elif tag in ("th", "td"):
      runs, self._runs = "".join(self._runs), []
      alignment = f'<w:jc w:val="{self._alignment}"/>' if self._alignment else ""
      self._row.append(f'<w:tc><w:tcPr><w:tcW w:w="0" w:type="auto"/></w:tcPr>{self._paragraph("TableText", runs, alignment)}</w:tc>')
    elif tag == "tr":
      repeated = "<w:trPr><w:cantSplit/><w:tblHeader/></w:trPr>" if self._isHeader else "<w:trPr><w:cantSplit/></w:trPr>"
      if not self._gridKnown():
        self.parts.append("<w:tblGrid>" + "<w:gridCol/>" * len(self._row) + "</w:tblGrid>")
      self.parts.append(f"<w:tr>{repeated}{''.join(self._row)}</w:tr>")
      self._row = None
    elif tag == "table":
      self._inTable = False
      self.parts.append("</w:tbl>" + self._paragraph("AfterTable", ""))

  def _gridKnown(self) -> bool:
    return self.parts[-1].startswith(("<w:tr>", "<w:tblGrid>"))

  def handle_data(self, data: str) -> None:
    if self._inTable and self._row is None or not data.strip() and not self._runs:
      return
    looks = ("<w:rStyle w:val=\"Code\"/>" if self._code else "") + ("<w:b/><w:bCs/>" if self._bold or (self._isHeader and self._row is not None) else "")
    looks += ("<w:i/><w:iCs/>" if self._italic else "") + ("<w:rtl/>" if self._rtl else "")
    properties = f"<w:rPr>{looks}</w:rPr>" if looks else ""
    self._runs.append(f'<w:r>{properties}<w:t xml:space="preserve">{_t(data.replace(chr(10), " "))}</w:t></w:r>')

  def _flush(self, style: str) -> None:
    runs, self._runs = self._runs, []
    text = "".join(runs)
    if not text:
      return
    for marker, chart in self._chartsAt.items():
      if f">{marker}</w:t>" in text:
        self.parts.append(chart)
        return
    self.parts.append(self._paragraph(style, text))

  def _paragraph(self, style: str, runs: str, more: str = "") -> str:
    direction = "<w:bidi/>" if self._rtl else ""
    return f'<w:p><w:pPr><w:pStyle w:val="{style}"/>{direction}{more}</w:pPr>{runs}</w:p>'


def _numbers(values: list[float | None]) -> str:
  points = "".join(f'<c:pt idx="{index}"><c:v>{value!r}</c:v></c:pt>' for index, value in enumerate(values) if value is not None)
  return f'<c:numLit><c:formatCode>General</c:formatCode><c:ptCount val="{len(values)}"/>{points}</c:numLit>'


def _names(names: list[str]) -> str:
  points = "".join(f'<c:pt idx="{index}"><c:v>{_t(name)}</c:v></c:pt>' for index, name in enumerate(names))
  return f'<c:cat><c:strLit><c:ptCount val="{len(names)}"/>{points}</c:strLit></c:cat>'


def _outline(color: str | None, width: int = 9525) -> str:
  return "<a:ln><a:noFill/></a:ln>" if color is None else f'<a:ln w="{width}"><a:solidFill><a:srgbClr val="{color}"/></a:solidFill></a:ln>'


def _labels(texts: list[str]) -> str:
  shown = '<c:showLegendKey val="0"/><c:showVal val="{}"/><c:showCatName val="0"/><c:showSerName val="0"/><c:showPercent val="0"/><c:showBubbleSize val="0"/>'
  each = "".join(
    f'<c:dLbl><c:idx val="{index}"/>' + (
      f'<c:tx><c:rich><a:bodyPr/><a:p><a:r><a:rPr lang="en-US" sz="1000" b="1"/><a:t>{_t(text)}</a:t></a:r></a:p></c:rich></c:tx><c:dLblPos val="t"/>{shown.format(1)}'
      if text else '<c:delete val="1"/>') + "</c:dLbl>"
    for index, text in enumerate(texts))
  return f'<c:dLbls>{each}<c:dLblPos val="t"/>{shown.format(0)}</c:dLbls>'


def _axes(axisTitle: str, bottom: float, top: float, step: float) -> str:
  text = f'<c:txPr><a:bodyPr/><a:p><a:pPr><a:defRPr sz="900"><a:solidFill><a:srgbClr val="{_ink}"/></a:solidFill></a:defRPr></a:pPr><a:endParaRPr lang="en-US"/></a:p></c:txPr>'
  title = (f'<c:title><c:tx><c:rich><a:bodyPr rot="-5400000" vert="horz"/><a:p><a:r><a:rPr lang="en-US" sz="900" b="0"/><a:t>{_t(axisTitle)}</a:t></a:r></a:p>'
           '</c:rich></c:tx><c:overlay val="0"/></c:title>')
  code = "0" + ("." + "0" * tickDecimals(step) if tickDecimals(step) else "")
  return (
    '<c:catAx><c:axId val="1"/><c:scaling><c:orientation val="minMax"/></c:scaling><c:delete val="0"/><c:axPos val="b"/>'
    '<c:numFmt formatCode="General" sourceLinked="0"/><c:majorTickMark val="none"/><c:minorTickMark val="none"/><c:tickLblPos val="low"/>'
    f'<c:spPr>{_outline(_line)}</c:spPr>{text}<c:crossAx val="2"/><c:crosses val="autoZero"/><c:auto val="0"/><c:lblAlgn val="ctr"/><c:lblOffset val="100"/><c:noMultiLvlLbl val="1"/></c:catAx>'
    f'<c:valAx><c:axId val="2"/><c:scaling><c:orientation val="minMax"/><c:max val="{top!r}"/><c:min val="{bottom!r}"/></c:scaling><c:delete val="0"/><c:axPos val="l"/>'
    f'<c:majorGridlines><c:spPr>{_outline("E4E0D6")}</c:spPr></c:majorGridlines>{title}<c:numFmt formatCode="{code}" sourceLinked="0"/>'
    f'<c:majorTickMark val="none"/><c:minorTickMark val="none"/><c:tickLblPos val="nextTo"/><c:spPr>{_outline(None)}</c:spPr>{text}<c:crossAx val="1"/>'
    f'<c:crosses val="min"/><c:crossBetween val="between"/><c:majorUnit val="{step!r}"/></c:valAx>')


def _meansPlot(chart: MeansChart) -> str:
  bars = chart.bars
  names = _names([bar.label for bar in bars])
  errors = (f'<c:errBars><c:errBarType val="both"/><c:errValType val="cust"/><c:noEndCap val="0"/><c:plus>{_numbers([bar.high - bar.mean for bar in bars])}</c:plus>'
            f'<c:minus>{_numbers([bar.mean - bar.low for bar in bars])}</c:minus><c:spPr>{_outline(_ink, 12700)}</c:spPr></c:errBars>')
  means = (f'<c:barChart><c:barDir val="col"/><c:grouping val="clustered"/><c:varyColors val="0"/><c:ser><c:idx val="0"/><c:order val="0"/><c:tx><c:v>{_t(chart.axisTitle)}</c:v></c:tx>'
           f'<c:spPr><a:solidFill><a:srgbClr val="{_accent}"/></a:solidFill></c:spPr><c:invertIfNegative val="0"/>{errors}{names}<c:val>{_numbers([bar.mean for bar in bars])}</c:val></c:ser>'
           '<c:gapWidth val="110"/><c:axId val="1"/><c:axId val="2"/></c:barChart>')
  # The letters stand above the error bars: they are the labels of a line at the bars' upper ends that is not drawn.
  letters = "" if not any(bar.group for bar in bars) else (
    f'<c:lineChart><c:grouping val="standard"/><c:varyColors val="0"/><c:ser><c:idx val="1"/><c:order val="1"/><c:tx><c:v> </c:v></c:tx><c:spPr>{_outline(None)}</c:spPr>'
    f'<c:marker><c:symbol val="none"/></c:marker>{_labels([bar.group or "" for bar in bars])}{names}<c:val>{_numbers([max(bar.high, bar.mean) for bar in bars])}</c:val>'
    '<c:smooth val="0"/></c:ser><c:marker val="1"/><c:axId val="1"/><c:axId val="2"/></c:lineChart>')
  return means + letters + _axes(chart.axisTitle, *axisRange(chart))


def _linePlot(chart: LineChart) -> str:
  series = "".join(
    f'<c:ser><c:idx val="{index}"/><c:order val="{index}"/><c:tx><c:v>{_t(one.label)}</c:v></c:tx><c:spPr>{_outline(_seriesColors[index], 22225)}</c:spPr>'
    f'<c:marker><c:symbol val="{_markers[index]}"/><c:size val="7"/><c:spPr><a:solidFill><a:srgbClr val="{_seriesColors[index]}"/></a:solidFill>{_outline(_seriesColors[index])}</c:spPr></c:marker>'
    f'{_names(chart.places)}<c:val>{_numbers(one.means)}</c:val><c:smooth val="0"/></c:ser>' for index, one in enumerate(chart.series))
  return (f'<c:lineChart><c:grouping val="standard"/><c:varyColors val="0"/>{series}<c:marker val="1"/><c:axId val="1"/><c:axId val="2"/></c:lineChart>'
          + _axes(chart.axisTitle, *lineAxisRange(chart)))


def _boxPlot(chart: BoxChart) -> str:
  """The boxes as the shown parts of stacked bars, which stack apart above and below zero; whiskers, median and plots hang on lines that are not drawn."""
  boxes, names = chart.boxes, _names([box.label for box in chart.boxes])
  hidden = [box.lowerQuartile if box.lowerQuartile > 0.0 else min(box.upperQuartile, 0.0) for box in boxes]
  above = [max(box.upperQuartile, 0.0) - max(box.lowerQuartile, 0.0) for box in boxes]
  below = [min(box.lowerQuartile, 0.0) - min(box.upperQuartile, 0.0) for box in boxes]
  filled = lambda color: f'<a:solidFill><a:srgbClr val="{color}"/></a:solidFill>'
  bars = "".join(
    f'<c:ser><c:idx val="{index}"/><c:order val="{index}"/><c:tx><c:v> </c:v></c:tx><c:spPr>{paint}</c:spPr><c:invertIfNegative val="0"/>{names}<c:val>{_numbers(values)}</c:val></c:ser>'
    for index, (values, paint) in enumerate(((hidden, "<a:noFill/>" + _outline(None)), (above, filled("BBD3D9") + _outline(_accent)), (below, filled("BBD3D9") + _outline(_accent)))))

  def line(index: int, values: list[float | None], mark: str, whiskers: str = "") -> str:
    return (f'<c:ser><c:idx val="{index}"/><c:order val="{index}"/><c:tx><c:v> </c:v></c:tx><c:spPr>{_outline(None)}</c:spPr><c:marker>{mark}</c:marker>'
            f'{whiskers}{names}<c:val>{_numbers(values)}</c:val><c:smooth val="0"/></c:ser>')

  def whisker(kind: str, lengths: list[float]) -> str:
    return (f'<c:errBars><c:errDir val="y"/><c:errBarType val="{kind}"/><c:errValType val="cust"/><c:noEndCap val="0"/><c:{kind}>{_numbers(lengths)}</c:{kind}>'
            f'<c:spPr>{_outline(_ink, 12700)}</c:spPr></c:errBars>')

  unmarked, marked = '<c:symbol val="none"/>', lambda symbol, size, color: f'<c:symbol val="{symbol}"/><c:size val="{size}"/><c:spPr>{filled(color)}{_outline(color)}</c:spPr>'
  lines = [line(3, [box.upperQuartile for box in boxes], unmarked, whisker("plus", [box.upperWhisker - box.upperQuartile for box in boxes])),
           line(4, [box.lowerQuartile for box in boxes], unmarked, whisker("minus", [box.lowerQuartile - box.lowerWhisker for box in boxes])),
           line(5, [box.median for box in boxes], marked("dash", 17, _ink))]
  lines += [line(6 + place, [box.points[place].value if place < len(box.points) else None for box in boxes], marked("circle", 4, _accent)) for place in range(max(len(box.points) for box in boxes))]
  return (f'<c:barChart><c:barDir val="col"/><c:grouping val="stacked"/><c:varyColors val="0"/>{bars}<c:gapWidth val="110"/><c:overlap val="100"/><c:axId val="1"/><c:axId val="2"/></c:barChart>'
          f'<c:lineChart><c:grouping val="standard"/><c:varyColors val="0"/>{"".join(lines)}<c:marker val="1"/><c:axId val="1"/><c:axId val="2"/></c:lineChart>'
          + _axes(chart.axisTitle, *boxAxisRange(chart)))


def _curvePlot(chart: CurveChart) -> str:
  """The curve and the means over a logarithmic axis, on which rate 0 stands in for itself left of the others."""
  zero = standIn(chart)
  places = lambda points: [point.dose or zero for point in points]

  def series(index: int, points, line: str, mark: str) -> str:
    return (f'<c:ser><c:idx val="{index}"/><c:order val="{index}"/><c:tx><c:v> </c:v></c:tx><c:spPr>{line}</c:spPr><c:marker>{mark}</c:marker>'
            f'<c:xVal>{_numbers(places(points))}</c:xVal><c:yVal>{_numbers([point.value for point in points])}</c:yVal><c:smooth val="0"/></c:ser>')

  color = _seriesColors[0]
  drawn = series(0, [point for point in chart.curve if point.dose > 0.0], _outline(color, 22225), '<c:symbol val="none"/>')
  drawn += series(1, chart.means, _outline(None), f'<c:symbol val="circle"/><c:size val="7"/><c:spPr><a:solidFill><a:srgbClr val="{color}"/></a:solidFill>{_outline(color)}</c:spPr>')
  decades = [math.floor(math.log10(zero)), math.ceil(math.log10(max(places(chart.means))) - 1e-9)]
  bottom, top, step = curveAxisRange(chart)
  title = lambda words, turned: (f'<c:title><c:tx><c:rich><a:bodyPr{" rot=" + chr(34) + "-5400000" + chr(34) + " vert=" + chr(34) + "horz" + chr(34) if turned else ""}/><a:p><a:r><a:rPr lang="en-US" sz="900" b="0"/>'
                                 f'<a:t>{_t(words)}</a:t></a:r></a:p></c:rich></c:tx><c:overlay val="0"/></c:title>')
  shape = '<c:majorTickMark val="out"/><c:minorTickMark val="none"/><c:tickLblPos val="low"/>'
  return (f'<c:scatterChart><c:scatterStyle val="lineMarker"/><c:varyColors val="0"/>{drawn}<c:axId val="1"/><c:axId val="2"/></c:scatterChart>'
          f'<c:valAx><c:axId val="1"/><c:scaling><c:logBase val="10"/><c:orientation val="minMax"/><c:max val="{10.0 ** decades[1]!r}"/><c:min val="{10.0 ** decades[0]!r}"/></c:scaling><c:delete val="0"/>'
          f'<c:axPos val="b"/>{title(chart.doseTitle, False)}<c:numFmt formatCode="General" sourceLinked="0"/>{shape}<c:spPr>{_outline(_line)}</c:spPr><c:crossAx val="2"/><c:crosses val="min"/></c:valAx>'
          f'<c:valAx><c:axId val="2"/><c:scaling><c:orientation val="minMax"/><c:max val="{top!r}"/><c:min val="{bottom!r}"/></c:scaling><c:delete val="0"/><c:axPos val="l"/>'
          f'<c:majorGridlines><c:spPr>{_outline("E4E0D6")}</c:spPr></c:majorGridlines>{title(chart.axisTitle, True)}<c:numFmt formatCode="General" sourceLinked="0"/>{shape}<c:spPr>{_outline(None)}</c:spPr>'
          f'<c:crossAx val="1"/><c:crosses val="min"/><c:majorUnit val="{step!r}"/></c:valAx>')


def _biplotPlot(chart: Biplot) -> str:
  """The treatments as marks and each environment as a ray from the middle, on two axes of the same reach so that distances and angles are read as drawn."""
  reach, step = biplotRange(chart)
  filled = lambda color: f'<a:solidFill><a:srgbClr val="{color}"/></a:solidFill>'
  treatments, environments = _seriesColors[0], _seriesColors[1]
  held = [f'<c:ser><c:idx val="0"/><c:order val="0"/><c:tx><c:v>{_t(chart.title)}</c:v></c:tx><c:spPr>{_outline(None)}</c:spPr>'
          f'<c:marker><c:symbol val="circle"/><c:size val="6"/><c:spPr>{filled(treatments)}{_outline(treatments)}</c:spPr></c:marker>'
          f'{_labels([one.label for one in chart.treatments])}<c:xVal>{_numbers([one.x for one in chart.treatments])}</c:xVal>'
          f'<c:yVal>{_numbers([one.y for one in chart.treatments])}</c:yVal><c:smooth val="0"/></c:ser>']
  for index, one in enumerate(chart.environments, start=1):
    held.append(f'<c:ser><c:idx val="{index}"/><c:order val="{index}"/><c:tx><c:v>{_t(one.label)}</c:v></c:tx><c:spPr>{_outline(environments, 19050)}</c:spPr>'
                f'<c:marker><c:symbol val="square"/><c:size val="5"/><c:spPr>{filled(environments)}{_outline(environments)}</c:spPr></c:marker>'
                f'{_labels(["", one.label])}<c:xVal>{_numbers([0.0, one.x])}</c:xVal><c:yVal>{_numbers([0.0, one.y])}</c:yVal><c:smooth val="0"/></c:ser>')
  axis = lambda identifier, other, words, turned, position: (
    f'<c:valAx><c:axId val="{identifier}"/><c:scaling><c:orientation val="minMax"/><c:max val="{reach!r}"/><c:min val="{-reach!r}"/></c:scaling><c:delete val="0"/>'
    f'<c:axPos val="{position}"/><c:majorGridlines><c:spPr>{_outline("E4E0D6")}</c:spPr></c:majorGridlines>'
    f'<c:title><c:tx><c:rich><a:bodyPr{chr(32) + chr(114) + "ot=" + chr(34) + "-5400000" + chr(34) + " vert=" + chr(34) + "horz" + chr(34) if turned else ""}/>'
    f'<a:p><a:r><a:rPr lang="en-US" sz="900" b="0"/><a:t>{_t(words)}</a:t></a:r></a:p></c:rich></c:tx><c:overlay val="0"/></c:title>'
    f'<c:numFmt formatCode="General" sourceLinked="0"/><c:majorTickMark val="out"/><c:minorTickMark val="none"/><c:tickLblPos val="low"/>'
    f'<c:spPr>{_outline(_line)}</c:spPr><c:crossAx val="{other}"/><c:crossesAt val="0"/><c:majorUnit val="{step!r}"/></c:valAx>')
  return (f'<c:scatterChart><c:scatterStyle val="lineMarker"/><c:varyColors val="0"/>{"".join(held)}<c:axId val="1"/><c:axId val="2"/></c:scatterChart>'
          + axis(1, 2, chart.xTitle, False, "b") + axis(2, 1, chart.yTitle, True, "l"))


def _chartPart(chart: Chart) -> str:
  plot = {MeansChart: _meansPlot, LineChart: _linePlot, BoxChart: _boxPlot, CurveChart: _curvePlot, Biplot: _biplotPlot}[type(chart)](chart)
  legend = '<c:legend><c:legendPos val="b"/><c:overlay val="0"/></c:legend>' if isinstance(chart, LineChart) else ""
  return (f'<c:chartSpace xmlns:c="{_drawing}/chart" xmlns:a="{_drawing}/main" xmlns:r="{_office}"><c:roundedCorners val="0"/><c:chart><c:autoTitleDeleted val="1"/>'
          f'<c:plotArea><c:layout/>{plot}</c:plotArea>{legend}<c:plotVisOnly val="1"/><c:dispBlanksAs val="gap"/></c:chart>'
          f'<c:spPr><a:noFill/>{_outline(None)}</c:spPr></c:chartSpace>')


def _chartInText(chart: Chart, number: int, isRightToLeft: bool) -> str:
  places = 8 if isinstance(chart, (CurveChart, Biplot)) else len(chart.places if isinstance(chart, LineChart) else chart.boxes if isinstance(chart, BoxChart) else chart.bars)
  width, height = int(min(6.4, max(3.4, 1.1 + 0.52 * places)) * _emuPerInch), int(2.9 * _emuPerInch)
  described = _t(f"{chart.title}. {chart.caption}").replace('"', "&quot;")
  name = _t(chart.title).replace('"', "&quot;")
  picture = (
    f'<w:p><w:pPr><w:pStyle w:val="Figure"/></w:pPr><w:r><w:drawing><wp:inline distT="0" distB="0" distL="0" distR="0"><wp:extent cx="{width}" cy="{height}"/>'
    f'<wp:docPr id="{number}" name="{name}" descr="{described}"/><wp:cNvGraphicFramePr/><a:graphic xmlns:a="{_drawing}/main"><a:graphicData uri="{_drawing}/chart">'
    f'<c:chart xmlns:c="{_drawing}/chart" r:id="chart{number}"/></a:graphicData></a:graphic></wp:inline></w:drawing></w:r></w:p>')
  direction = "<w:bidi/>" if isRightToLeft else ""
  run = "<w:rPr><w:rtl/></w:rPr>" if isRightToLeft else ""
  return picture + f'<w:p><w:pPr><w:pStyle w:val="Caption"/>{direction}</w:pPr><w:r>{run}<w:t xml:space="preserve">{_t(chart.caption)}</w:t></w:r></w:p>'


def _styles(locale: str) -> str:
  def style(name: str, title: str, paragraph: str, run: str, based: str = "Normal", following: str = "Normal", heading: int | None = None) -> str:
    level = "" if heading is None else f'<w:outlineLvl w:val="{heading}"/>'
    return (f'<w:style w:type="paragraph" w:styleId="{name}"><w:name w:val="{title}"/><w:basedOn w:val="{based}"/><w:next w:val="{following}"/><w:qFormat/>'
            f'<w:pPr>{paragraph}{level}</w:pPr><w:rPr>{run}</w:rPr></w:style>')

  def size(points: float) -> str:
    return f'<w:sz w:val="{int(points * 2)}"/><w:szCs w:val="{int(points * 2)}"/>'

  heading = '<w:keepNext/><w:keepLines/><w:spacing w:before="{}" w:after="{}"/>'
  borders = "".join(f'<w:{side} w:val="single" w:sz="4" w:space="0" w:color="B9C1BB"/>' for side in ("top", "bottom", "insideH"))
  language = f'<w:lang w:val="{locale}" w:bidi="{locale}"/>'
  return (
    f'<w:styles xmlns:w="{_word}"><w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:cs="Arial"/>{size(10.5)}{language}</w:rPr></w:rPrDefault>'
    '<w:pPrDefault><w:pPr><w:spacing w:after="120" w:line="264" w:lineRule="auto"/></w:pPr></w:pPrDefault></w:docDefaults>'
    '<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/><w:qFormat/></w:style>'
    '<w:style w:type="table" w:default="1" w:styleId="TableNormal"><w:name w:val="Normal Table"/><w:tblPr><w:tblCellMar><w:left w:w="80" w:type="dxa"/><w:right w:w="80" w:type="dxa"/></w:tblCellMar></w:tblPr></w:style>'
    + style("Title", "Title", '<w:keepNext/><w:spacing w:after="160"/>', f'<w:b/><w:bCs/><w:color w:val="{_ink}"/>{size(20)}')
    + style("Heading1", "heading 1", heading.format(360, 100), f'<w:b/><w:bCs/><w:color w:val="{_accent}"/>{size(15)}', heading=0)
    + style("Heading2", "heading 2", heading.format(260, 80), f'<w:b/><w:bCs/><w:color w:val="{_ink}"/>{size(12.5)}', heading=1)
    + style("Heading3", "heading 3", heading.format(200, 60), f"<w:b/><w:bCs/>{size(11)}", heading=2)
    + style("Heading4", "heading 4", heading.format(160, 60), f"<w:i/><w:iCs/>{size(10.5)}", heading=3)
    + style("ListBullet", "List Bullet", '<w:numPr><w:ilvl w:val="0"/><w:numId w:val="1"/></w:numPr><w:spacing w:after="40"/><w:ind w:left="360" w:hanging="260"/>', "", following="ListBullet")
    + style("TableText", "Table Text", '<w:spacing w:before="20" w:after="20" w:line="240" w:lineRule="auto"/>', size(9))
    + style("AfterTable", "After Table", '<w:spacing w:after="60" w:line="120" w:lineRule="exact"/>', "")
    + style("Figure", "Figure", '<w:keepNext/><w:spacing w:before="120" w:after="40"/>', "", following="Caption")
    + style("Caption", "caption", '<w:spacing w:after="200"/>', f'<w:color w:val="56655B"/>{size(9)}')
    + style("Footer", "footer", '<w:jc w:val="center"/>', f'<w:color w:val="56655B"/>{size(8.5)}')
    + '<w:style w:type="character" w:styleId="Code"><w:name w:val="Code"/><w:rPr><w:rFonts w:ascii="Consolas" w:hAnsi="Consolas" w:cs="Consolas"/></w:rPr></w:style>'
    '<w:style w:type="table" w:styleId="ReportTable"><w:name w:val="Report Table"/><w:basedOn w:val="TableNormal"/>'
    f'<w:tblPr><w:tblBorders>{borders}</w:tblBorders></w:tblPr><w:tblStylePr w:type="firstRow"><w:rPr><w:b/><w:bCs/></w:rPr>'
    '<w:tcPr><w:shd w:val="clear" w:color="auto" w:fill="E9EFF0"/></w:tcPr></w:tblStylePr></w:style></w:styles>')


def reportDocument(html: str, charts: list[Chart], markers: list[str], title: str, translator: Translator,
                   paperSize: PaperSize = PaperSize.letter) -> bytes:
  """The Word file of a report given as the HTML its Markdown makes, with each chart where its marker stands; the same report gives the same bytes."""
  isRightToLeft = translator.direction == "rtl"
  placed = {marker: _chartInText(chart, number, isRightToLeft) for number, (marker, chart) in enumerate(zip(markers, charts, strict=True), start=1)}
  body = _Body(isRightToLeft, placed)
  body.feed(html)
  body.close()
  content = "".join(body.parts)
  if content.count("<w:drawing>") != len(charts):
    raise RuntimeError(f"{content.count('<w:drawing>')} of the report's {len(charts)} charts found their place")
  direction = "<w:bidi/>" if isRightToLeft else ""
  width, height = paperSize.twips
  section = (f'<w:sectPr><w:footerReference w:type="default" r:id="footer"/><w:pgSz w:w="{width}" w:h="{height}"/>'
             f'<w:pgMar w:top="1200" w:right="1200" w:bottom="1100" w:left="1200" w:header="600" w:footer="500" w:gutter="0"/>{direction}</w:sectPr>')
  numbers = range(1, len(charts) + 1)
  page = '<w:r><w:fldChar w:fldCharType="begin"/></w:r><w:r><w:instrText xml:space="preserve"> {} </w:instrText></w:r><w:r><w:fldChar w:fldCharType="separate"/></w:r><w:r><w:t>1</w:t></w:r><w:r><w:fldChar w:fldCharType="end"/></w:r>'
  parts = {
    "[Content_Types].xml": (
      '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
      f'<Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" ContentType="{_wordParts}.document.main+xml"/>'
      f'<Override PartName="/word/styles.xml" ContentType="{_wordParts}.styles+xml"/><Override PartName="/word/numbering.xml" ContentType="{_wordParts}.numbering+xml"/>'
      f'<Override PartName="/word/footer.xml" ContentType="{_wordParts}.footer+xml"/><Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>'
      + "".join(f'<Override PartName="/word/charts/chart{number}.xml" ContentType="application/vnd.openxmlformats-officedocument.drawingml.chart+xml"/>' for number in numbers) + "</Types>"),
    "_rels/.rels": (
      f'<Relationships xmlns="{_packageRelations}"><Relationship Id="rId1" Type="{_office}/officeDocument" Target="word/document.xml"/>'
      '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/></Relationships>'),
    "docProps/core.xml": (
      '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/">'
      f"<dc:title>{_t(title)}</dc:title><dc:creator>OpenFurrow</dc:creator><dc:language>{translator.locale}</dc:language></cp:coreProperties>"),
    "word/document.xml": (
      f'<w:document xmlns:w="{_word}" xmlns:r="{_office}" xmlns:wp="{_drawing}/wordprocessingDrawing"><w:body>{content}{section}</w:body></w:document>'),
    "word/styles.xml": _styles(translator.locale),
    "word/numbering.xml": (
      f'<w:numbering xmlns:w="{_word}"><w:abstractNum w:abstractNumId="0"><w:multiLevelType w:val="singleLevel"/><w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="bullet"/>'
      f'<w:lvlText w:val="{chr(0x2022)}"/><w:lvlJc w:val="left"/></w:lvl></w:abstractNum><w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num></w:numbering>'),
    "word/footer.xml": (
      f'<w:ftr xmlns:w="{_word}"><w:p><w:pPr><w:pStyle w:val="Footer"/></w:pPr><w:r><w:t xml:space="preserve">{_t(title)}   </w:t></w:r>{page.format("PAGE")}'
      f'<w:r><w:t xml:space="preserve"> / </w:t></w:r>{page.format("NUMPAGES")}</w:p></w:ftr>'),
    "word/_rels/document.xml.rels": (
      f'<Relationships xmlns="{_packageRelations}"><Relationship Id="styles" Type="{_office}/styles" Target="styles.xml"/><Relationship Id="numbering" Type="{_office}/numbering" Target="numbering.xml"/>'
      f'<Relationship Id="footer" Type="{_office}/footer" Target="footer.xml"/>'
      + "".join(f'<Relationship Id="chart{number}" Type="{_office}/chart" Target="charts/chart{number}.xml"/>' for number in numbers) + "</Relationships>"),
    **{f"word/charts/chart{number}.xml": _chartPart(chart) for number, chart in zip(numbers, charts)},
  }
  out = io.BytesIO()
  with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
    for name, text in parts.items():
      info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
      info.compress_type, info.create_system = zipfile.ZIP_DEFLATED, 3
      archive.writestr(info, (_declaration + text).encode("utf-8"))
  return out.getvalue()
