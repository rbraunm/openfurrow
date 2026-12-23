# SPDX-License-Identifier: Apache-2.0
"""Markdown trial report."""

from __future__ import annotations

import math
import platform
from collections import Counter
from collections.abc import Callable, Sequence
from contextvars import ContextVar
from dataclasses import dataclass
from decimal import Decimal
from itertools import combinations
from typing import Any

import numpy

from openfurrow.analysis import (
  AnalysisError,
  analyzeEfficacy,
  analyzeFactorial,
  analyzeTreatments,
  factorialInteractionComparisons,
  splitPlotInteractionComparisons,
  separateFactorialMeans,
  analyzeHalves,
  checkPairs,
  compareWithChecks,
  analyzeSplitPlot,
  compareWithControl,
  separateFactorMeans,
  BlockEffects,
  CorrelationTables,
  CountModel,
  DoseResponse,
  ValueSummary,
  analyzeGeneralized,
  analyzeDoseResponse,
  RankTests,
  analyzeCorrelations,
  summarizeValues,
  analyzeOverTime,
  analyzeRandomBlocks,
  analyzeRanks,
  areaCode,
  areaUnderCurve,
  assessAssumptions,
  EqualVarianceTest,
  estimateContrasts,
  methodKeyFor,
  separateMeans,
  seriesOf,
)
from openfurrow.analysis.anova import AnovaResult, differenceStandardError, exclusionsFor, meanStandardError, withoutExcluded
from openfurrow.analysis.distributions import tCriticalValue
from openfurrow.analysis.splitPlot import SplitPlotResult
from openfurrow.analysis.meanSeparation import MeanComparison, commonValue, multipleRange, ownTreatmentsOnly
from openfurrow.analysis.missingPlots import ExcludingDeviation, MissingPlotPolicy, SumsOfSquares
from openfurrow.analysis.splitPlot import FactorSeparation, InteractionComparisons
from openfurrow.analysis.doseResponse import DoseCurve, valueOn
from openfurrow.analysis.quantal import QuantalCurve, QuantalLink, analyzeQuantal, shareOn
from openfurrow.analysis.separable import DegreesOfFreedom, analyzeSeparableAR1
from openfurrow.analysis.spatial import SpatialMethod, analyzeSpatially
from openfurrow.analysis.generalized import CountFamily
from openfurrow.analysis.plotValues import missingSubsamples, plotValues
from openfurrow.analysis.transforms import backTransformInterval, backTransformMean
from openfurrow.attachments import Attachment
from openfurrow.design.alphaLattice import averageEfficiency, blocksOf
from openfurrow.i18n import Translator, sourceLocale, translatorFor
from openfurrow.schema.application import Application
from openfurrow.schema.batch import Batch
from openfurrow.interop.deposit import DepositRecord
from openfurrow.schema.approval import Approval
from openfurrow.schema.inspection import Inspection
from openfurrow.schema.deviation import AnalysisConsequence, Deviation, DeviationExtent
from openfurrow.schema.document import TrialDocument, contentHash
from openfurrow.schema.factor import Factor
from openfurrow.schema.layout import TrialLayout
from openfurrow.schema.observation import Observation
from openfurrow.schema.plotNote import PlotNote
from openfurrow.schema.sample import Sample, Submission, samplesAwaited, samplesHeld, submissionOfSample
from openfurrow.schema.quantity import Quantity
from openfurrow.schema.trialConditions import SoilLayer
from openfurrow.schema.treatment import ActiveSubstance, TreatmentLine, TreatmentRole
from openfurrow.schema.assessment import AssessmentDataType, EfficacyMethod, Rating, SubsampleRule, Transform, UntreatedCheck
from openfurrow.units import inOtherSystem
from openfurrow.schema.trialPackage import CheckArrangement, DesignType, Knowledge, RandomizationMethod, TrialPackage
from openfurrow.reports.cells import cellText
from openfurrow.reports.charts import ChartBar, MeansChart
from openfurrow.reports.boxCharts import BoxChart, BoxPoint, ChartBox
from openfurrow.reports.curveCharts import CurveChart, CurvePoint
from openfurrow.reports.figures import Chart
from openfurrow.reports.lineCharts import ChartSeries, LineChart, mostSeries
from openfurrow.settings import jsonValue
from openfurrow.reports.sections import sections as everySection
from openfurrow.version import softwareVersion

_chartSink: ContextVar[tuple[str, list[Chart]] | None] = ContextVar("chartSink", default=None)
_otherUnits: ContextVar[bool] = ContextVar("otherUnits", default=False)
_dunnettCheck: ContextVar[TreatmentRole] = ContextVar("dunnettCheck", default=TreatmentRole.untreatedControl)
_equalVariance: ContextVar[EqualVarianceTest] = ContextVar("equalVariance", default=EqualVarianceTest.levene)


class ReportWithCharts:
  """A report's Markdown with a marker line where each chart goes, and the charts in order."""

  def __init__(self, markdown: str, marker: str, charts: list[Chart]) -> None:
    self.markdown = markdown
    self.marker = marker
    self.charts = charts

  def markerFor(self, index: int) -> str:
    return f"{self.marker}{index}"

mostPairsListed = 28
_probabilityDecimals = 4
_probabilityThreshold = 10.0 ** -_probabilityDecimals

_scaleKeys = {
  Transform.sqrt: "report.scale.sqrt",
  Transform.log: "report.scale.log",
  Transform.log10: "report.scale.log10",
  Transform.arcsinSqrt: "report.scale.arcsinSqrt",
  Transform.logit: "report.scale.logit",
}


def buildReportWithCharts(package: TrialPackage, layout: TrialLayout, observations: list[Observation], marker: str, **options: Any) -> ReportWithCharts:
  """The report with a chart under each table of means, by the options `buildReport` takes; `marker` must not occur in the trial."""
  if not marker.isalnum():
    raise ValueError(f"a chart marker is letters and digits only, got {marker!r}")
  charts: list[Chart] = []
  token = _chartSink.set((marker, charts))
  try:
    markdown = buildReport(package, layout, observations, **options)
  finally:
    _chartSink.reset(token)
  return ReportWithCharts(markdown, marker, charts)


def _chartLines(chart: Chart) -> list[str]:
  sink = _chartSink.get()
  if sink is None:
    return []
  marker, charts = sink
  charts.append(chart)
  return [f"{marker}{len(charts) - 1}", ""]


def _meansChart(
  title: str, axisTitle: str, means: list[tuple[str, float, float, str | None]],
  transform: Transform, offset: float, decimals: int, closing: str, translator: Translator,
) -> MeansChart:
  """A chart of means given on the analysed scale as (label, mean, standard error, letters)."""
  bars = []
  for label, mean, standardError, group in means:
    low, high = backTransformInterval(transform, mean - standardError, mean + standardError, offset)
    bars.append(ChartBar(label=label, mean=backTransformMean(transform, mean, offset), low=low, high=high, group=group))
  errors = [standardError for _, _, standardError, _ in means]
  shared = commonValue(errors)
  if shared is not None:
    error = translator.number(shared, decimals=decimals)
    whiskers = (
      translator.text("report.chart.whiskers", error=error) if transform is Transform.none
      else translator.text("report.chart.whiskersTransformed", error=error, scale=_scaleName(transform, offset, translator))
    )
  else:
    low = translator.number(min(errors), decimals=decimals)
    high = translator.number(max(errors), decimals=decimals)
    whiskers = (
      translator.text("report.chart.whiskersEach", low=low, high=high) if transform is Transform.none
      else translator.text(
        "report.chart.whiskersEachTransformed", low=low, high=high, scale=_scaleName(transform, offset, translator),
      )
    )
  return MeansChart(title=title, axisTitle=axisTitle, caption=f"{whiskers} {closing}", decimals=decimals, bars=bars)


def buildReport(
  package: TrialPackage,
  layout: TrialLayout,
  observations: list[Observation],
  significanceLevel: float = 0.05,
  meanComparison: MeanComparison = MeanComparison.protectedLSD,
  dunnettCheck: TreatmentRole = TreatmentRole.untreatedControl,
  locale: str = sourceLocale,
  settingsUsed: list | None = None,
  missingPlots: MissingPlotPolicy = MissingPlotPolicy.refuse,
  deviations: Sequence[Deviation] = (),
  attachments: Sequence[Attachment] = (),
  protocolDifferences: list[str] | None = None,
  sections: Sequence[str] = everySection,
  letterhead: str | None = None,
  blocks: BlockEffects = BlockEffects.fixed,
  equalVariance: EqualVarianceTest = EqualVarianceTest.levene,
  rankTests: RankTests = RankTests.ordinal,
  correlations: CorrelationTables = CorrelationTables.none,
  boxPlots: bool = False,
  meanIntervals: bool = False,
  doseResponse: DoseResponse = DoseResponse.none,
  quantalCurve: QuantalLink = QuantalLink.none,
  spatial: SpatialMethod = SpatialMethod.none,
  countModels: CountModel = CountModel.none,
  otherUnits: bool = False,
  batches: Sequence[Batch] = (),
  inspections: Sequence[Inspection] = (),
  approvals: Sequence[Approval] = (),
  deposits: Sequence[DepositRecord] = (),
  plotNotes: Sequence[PlotNote] = (),
  samples: Sequence[Sample] = (),
  submissions: Sequence[Submission] = (),
) -> str:
  """Build the Markdown trial report, rendered in `locale`; `protocolDifferences` is None where no protocol is at hand."""
  if layout.trialCode != package.trial.trialCode:
    raise AnalysisError(
      f"layout trialCode '{layout.trialCode}' does not match package trial '{package.trial.trialCode}'"
    )
  translator = translatorFor(locale)
  token = _otherUnits.set(otherUnits)
  varianceToken = _equalVariance.set(equalVariance)
  checkToken = _dunnettCheck.set(dunnettCheck)
  withMissingPlots: list[AnovaResult] = []
  excludedValues: dict[str, _Exclusions] = {}

  def results() -> list[str]:
    lines: list[str] = []
    for assessment in package.assessments:
      if not assessment.analysed:
        continue
      exclusions = _exclusionsOf(assessment.assessmentCode, package, layout, deviations)
      if package.ratingFor(assessment.assessmentCode).dataType is AssessmentDataType.numeric:
        excludedValues[assessment.assessmentCode] = exclusions
      section, result = _assessmentSection(
        assessment, package, layout, observations, deviations, exclusions, significanceLevel, meanComparison,
        missingPlots, blocks, rankTests, boxPlots, doseResponse, countModels, quantalCurve, spatial, translator,
        meanIntervals,
      )
      lines += section
      if result is not None and result.missingCells:
        withMissingPlots.append(result)
    if correlations is CorrelationTables.numericRatings:
      lines += _correlationLines(package, layout, observations, deviations, significanceLevel, translator)
    return lines

  built = {
    "details": _metadataSection(package, translator),
    "protocol": _protocolSection(package, protocolDifferences, translator),
    "site": _siteSection(package, translator),
    "planting": _plantingSection(package, translator),
    "design": _designSection(package, layout, translator),
    "targets": _targetsSection(package, translator),
    "treatments": _treatmentsSection(package, translator),
    "substances": _substancesSection(batches, translator),
    "approvals": _approvalsSection(approvals, package, layout, observations, deviations, translator),
    "qualityAssurance": _qualityAssuranceSection(inspections, translator),
    "applications": _applicationsSection(package, translator),
    "soil": _soilSection(package, translator),
    "weather": _weatherSection(package, translator),
    "ratings": _ratingsSection(package, translator),
    "assessments": _assessmentsSection(package, translator),
    "contrasts": _contrastsSection(package, translator),
    "deviations": _deviationsSection(deviations, translator),
    "plotNotes": _plotNotesSection(plotNotes, translator),
    "samples": _samplesSection(samples, submissions, translator),
    "results": results(),
    "overTime": _overTimeSection(package, layout, observations, deviations, significanceLevel, meanComparison, missingPlots, blocks, translator) if "overTime" in sections else [],
    "attachments": _attachmentsSection(attachments, translator),
  }
  built["reproducibility"] = _reproducibilitySection(
    package, layout, observations, deviations, significanceLevel, meanComparison, translator, settingsUsed or [],
    missingPlots, withMissingPlots, excludedValues, deposits,
  )
  _otherUnits.reset(token)
  _dunnettCheck.reset(checkToken)
  _equalVariance.reset(varianceToken)
  lines = _titleLines(package, letterhead, translator) + [line for name in sections for line in built[name]]
  return "\n".join(lines).rstrip() + "\n"


def planMarkdown(package: TrialPackage, locale: str = sourceLocale) -> str:
  """What a package plans, as the report words it."""
  translator = translatorFor(locale)
  sections = (_targetsSection, _treatmentsSection, _applicationsSection, _ratingsSection, _assessmentsSection, _contrastsSection)
  return "\n".join([*_designSection(package, None, translator), *(line for section in sections for line in section(package, translator))]).rstrip() + "\n"


def _protocolSection(package: TrialPackage, differences: list[str] | None, translator: Translator) -> list[str]:
  """Whether the trial still does what its protocol says."""
  if package.trial.protocol is None or differences is None:
    return []
  if not differences:
    return [translator.text("report.protocol.followed"), ""]
  return [translator.text("report.protocol.differs"), "", *(f"- {cellText(difference)}" for difference in differences), ""]


def _attachmentsSection(attachments: Sequence[Attachment], translator: Translator) -> list[str]:
  if not attachments:
    return []
  header = [translator.text(f"report.attachments.column.{name}") for name in ("caption", "takenOn", "plot", "assessment", "file", "sha256")]
  rows = [[one.caption or None, None if one.takenOn is None else translator.date(one.takenOn), None if one.plotNumber is None else str(one.plotNumber),
           one.assessmentCode, one.fileName, one.sha256] for one in attachments]
  return [f"## {translator.text('report.heading.attachments')}", "", *_filledTable(header, rows, translator), ""]


def inputHash(
  package: TrialPackage, layout: TrialLayout, observations: list[Observation], deviations: Sequence[Deviation] = (),
) -> str:
  """A stable SHA-256 over the canonical inputs (package, layout, observations and deviations)."""
  return contentHash(
    TrialDocument(
      package=package, layout=layout.plots, checkPlots=layout.checkPlots, observations=list(observations),
      deviations=list(deviations),
    )
  )


@dataclass(frozen=True)
class _Exclusions:
  """One assessment's plots whose values a deviation excludes; or, when that cannot be told, why not."""

  byPlot: dict[int, list[ExcludingDeviation]]
  undetermined: str | None = None


def _exclusionsOf(assessmentCode: str, package, layout, deviations) -> _Exclusions:
  try:
    return _Exclusions(exclusionsFor(assessmentCode, package, layout, deviations))
  except AnalysisError as error:
    return _Exclusions({}, str(error))


def _deviationsSection(deviations: Sequence[Deviation], translator: Translator) -> list[str]:
  """Every deviation recorded, the withdrawn ones marked so."""
  lines = [f"## {translator.text('report.heading.deviations')}", ""]
  if not deviations:
    return lines + [translator.text("report.deviations.none"), ""]
  header = [
    translator.text(f"report.deviations.column.{column}")
    for column in ("number", "kind", "noticed", "concerns", "description", "consequence", "status")
  ]
  rows = [
    [
      translator.integer(deviation.number),
      translator.text(f"report.deviations.kind.{deviation.kind.value}"),
      translator.text("report.deviations.noticed", date=translator.date(deviation.noticedOn), by=deviation.noticedBy),
      _deviationConcerns(deviation, translator),
      deviation.description,
      _deviationConsequence(deviation, translator),
      translator.text("report.deviations.status.inForce") if deviation.inForce else translator.text(
        "report.deviations.status.withdrawn", date=translator.date(deviation.withdrawal.withdrawnOn),
        by=deviation.withdrawal.withdrawnBy, reason=deviation.withdrawal.reason,
      ),
    ]
    for deviation in sorted(deviations, key=lambda deviation: deviation.number)
  ]
  return lines + [translator.text("report.deviations.note"), "", *_table(header, rows, translator), ""]


def _plotNotesSection(notes: Sequence[PlotNote], translator: Translator) -> list[str]:
  """Every note written about a plot, in the order they were written."""
  lines = [f"## {translator.text('report.heading.plotNotes')}", ""]
  if not notes:
    return lines + [translator.text("report.notes.none"), ""]
  header = [translator.text(f"report.notes.column.{column}") for column in ("number", "plot", "written", "assessment", "what")]
  rows = [
    [
      translator.integer(note.number),
      translator.integer(note.plotNumber),
      translator.text("report.notes.written", date=translator.date(note.writtenOn), by=note.writtenBy),
      note.assessmentCode or "",
      note.text,
    ]
    for note in sorted(notes, key=lambda note: note.number)
  ]
  return lines + [translator.text("report.notes.note"), "", *_table(header, rows, translator), ""]


def _deviationConcerns(deviation: Deviation, translator: Translator) -> str:
  """What a deviation concerns: the trial, blocks or plots, then the application."""
  if deviation.extent is DeviationExtent.blocks:
    parts = [translator.text(
      "report.deviations.extent.blocks", blocks=", ".join(translator.integer(block) for block in deviation.blocks),
    )]
  elif deviation.extent is DeviationExtent.plots:
    parts = [translator.text(
      "report.deviations.extent.plots", plots=", ".join(str(number) for number in deviation.plotNumbers),
    )]
  else:
    parts = [translator.text("report.deviations.extent.trial")]
  if deviation.applicationCode is not None:
    parts.append(translator.text("report.deviations.application", code=deviation.applicationCode))
  if deviation.assessmentCode is not None:
    parts.append(translator.text("report.deviations.assessment", code=deviation.assessmentCode))
  if deviation.appliedTreatmentCode is not None:
    parts.append(translator.text("report.deviations.applied", treatment=deviation.appliedTreatmentCode))
  return "; ".join(parts)


def _deviationConsequence(deviation: Deviation, translator: Translator) -> str:
  if deviation.consequence is AnalysisConsequence.none:
    return translator.text("report.deviations.consequence.none")
  if deviation.excludedFrom is not None:
    return translator.text("report.deviations.consequence.excludedFrom", date=translator.date(deviation.excludedFrom))
  return translator.text(
    "report.deviations.consequence.excludedAssessments", assessments=", ".join(deviation.excludedAssessmentCodes),
  )


def _deviationNumbers(excluding: list[ExcludingDeviation], translator: Translator) -> str:
  return ", ".join(translator.integer(deviation.number) for deviation in excluding)


def _excludedValueLines(
  assessment, package, layout, observations, exclusions: _Exclusions, translator: Translator,
) -> list[str]:
  """The values a deviation leaves out of an assessment's analysis, as recorded, with the deviation."""
  if not exclusions.byPlot:
    return []
  recorded: dict[int, list[Observation]] = {}
  for observation in observations:
    if observation.assessmentCode == assessment.assessmentCode and observation.value is not None:
      recorded.setdefault(observation.plotNumber, []).append(observation)
  plots = {plot.plotNumber: (plot.treatmentCode, plot.block) for plot in layout.plots} | {
    check.plotNumber: (translator.text("report.excluded.untreatedCheck"), check.block) for check in layout.checkPlots
  }
  blocked = package.design.designType is not DesignType.crd
  header = [
    translator.text("report.missing.column.plot"), translator.text("report.means.column.treatment"),
    *([translator.text("report.anova.source.block")] if blocked else []),
    translator.text("report.excluded.column.recorded"), translator.text("report.excluded.column.deviation"),
  ]
  rows = []
  for plotNumber in sorted(exclusions.byPlot):
    treatment, block = plots[plotNumber]
    values = sorted(recorded.get(plotNumber, []), key=lambda observation: observation.subsample or 0)
    rows.append([
      str(plotNumber), treatment, *([translator.integer(block)] if blocked else []),
      "; ".join(translator.number(observation.value, decimals=_authoredDecimals(observation.value)) for observation in values)
      or None,
      ", ".join(
        translator.text(
          "report.excluded.deviation", number=translator.integer(deviation.number),
          kind=translator.text(f"report.deviations.kind.{deviation.kind.value}"),
        )
        for deviation in exclusions.byPlot[plotNumber]
      ),
    ])
  return [translator.text("report.excluded.note"), "", *_table(header, rows, translator), ""]


def _field(translator: Translator, key: str, value: object, /, **labelPlaceholders) -> str:
  label = translator.text(key, **labelPlaceholders)
  return f"- {translator.text('report.labelValue', label=label, value=value)}"


def _titleLines(package: TrialPackage, letterhead: str | None, translator: Translator) -> list[str]:
  lines = [f"# {translator.text('report.heading.trialReport', title=package.trial.title)}", ""]
  if letterhead is not None:
    lines += [f"**{cellText(letterhead)}**", ""]
  if not translator.isAuthoritative:
    lines += [f"_{translator.text('report.draftNotice')}_", ""]
  return lines


def _metadataSection(package: TrialPackage, translator: Translator) -> list[str]:
  trial = package.trial
  lines = []
  lines.append(_field(translator, "report.field.trialCode", trial.trialCode))
  lines.append(_field(translator, "report.field.crop", trial.crop))
  lines.append(_field(translator, "report.field.season", trial.season))
  if trial.year is not None:
    lines.append(_field(translator, "report.field.year", str(trial.year)))
  lines.append(_field(translator, "report.field.site", trial.site))
  lines.append(_field(translator, "report.field.objective", trial.objective))
  if trial.investigator:
    lines.append(_field(translator, "report.field.investigator", trial.investigator))
  if trial.organization:
    lines.append(_field(translator, "report.field.organization", trial.organization))
  if trial.protocol is not None:
    lines.append(_field(translator, "report.field.protocol", translator.text(
      "report.field.protocolVersion", code=trial.protocol.protocolCode, version=translator.integer(trial.protocol.version))))
  if trial.assessmentKnowledge is Knowledge.blind:
    lines += ["", translator.text("report.blind.statement")]
  lines.append("")
  return lines


def _siteSection(package: TrialPackage, translator: Translator) -> list[str]:
  site = package.siteDetails
  if site is None:
    return []

  def degrees(value: float) -> str:
    return translator.number(value, decimals=_authoredDecimals(value))

  facts = {
    "address": site.address,
    "country": site.country,
    "position": None if site.latitude is None else translator.text(
      "report.site.positionValue", latitude=degrees(site.latitude), longitude=degrees(site.longitude),
    ),
    "elevation": None if site.elevation is None else _quantityText(site.elevation, translator),
    "setting": None if site.setting is None else translator.text(f"report.site.setting.{site.setting.value}"),
    "exposure": site.exposure,
    "slope": site.slope,
  }
  return _factList("report.heading.site", "report.site.", facts, translator)


def _plantingSection(package: TrialPackage, translator: Translator) -> list[str]:
  planting = package.planting
  if planting is None:
    return []

  def amount(quantity: Quantity | None) -> str | None:
    return None if quantity is None else _quantityText(quantity, translator)

  def day(value) -> str | None:
    return None if value is None else translator.date(value)

  facts = {
    "cultivar": planting.cultivar,
    "cropEPPOCode": planting.cropEPPOCode,
    "sowingDate": day(planting.sowingDate),
    "seedingRate": amount(planting.seedingRate),
    "plantDensity": amount(planting.plantDensity),
    "rowSpacing": amount(planting.rowSpacing),
    "inRowSpacing": amount(planting.inRowSpacing),
    "sowingDepth": amount(planting.sowingDepth),
    "emergenceDate": day(planting.emergenceDate),
    "precedingCrop": planting.precedingCrop,
    "tillage": planting.tillage,
    "trainingSystem": planting.trainingSystem,
    "rootstock": planting.rootstock,
    "plantedYear": None if planting.plantedYear is None else str(planting.plantedYear),
    "notes": planting.notes,
  }
  return _factList("report.heading.planting", "report.planting.", facts, translator)


def _soilSection(package: TrialPackage, translator: Translator) -> list[str]:
  soil = package.soil
  if soil is None:
    return []
  facts = {
    "soilType": soil.soilType,
    "texture": soil.texture,
    "pH": None if soil.pH is None else translator.number(soil.pH, decimals=_authoredDecimals(soil.pH)),
    "pHMethod": soil.pHMethod,
    "organicMatter": None if soil.organicMatter is None else translator.text(
      "report.value.percent",
      value=translator.number(soil.organicMatter, decimals=_authoredDecimals(soil.organicMatter)),
    ),
    "seedbedQuality": soil.seedbedQuality,
    "fertilizerRegime": soil.fertilizerRegime,
    "notes": soil.notes,
  }
  return _factList("report.heading.soil", "report.soil.", facts, translator) + _soilLayers(soil.layers, translator)


def _soilLayers(layers: list[SoilLayer], translator: Translator) -> list[str]:
  """The laboratory's results by depth; a result no layer has is left out."""
  if not layers:
    return []

  def percent(value: float | None) -> str | None:
    return None if value is None else translator.text("report.value.percent", value=translator.number(value, decimals=_authoredDecimals(value)))

  def amount(quantity: Quantity | None) -> str | None:
    return None if quantity is None else _quantityText(quantity, translator)

  names = ("depth", "sampledOn", "laboratory", "sand", "silt", "clay", "pH", "organicMatter", "electricalConductivity", "cationExchangeCapacity",
           "nitrate", "phosphorus", "potassium", "notes")
  rows = [[
    translator.text("report.soil.layer.range", top=translator.number(layer.top.value, decimals=_authoredDecimals(layer.top.value)),
                    bottom=_quantityText(layer.bottom, translator)),
    None if layer.sampledOn is None else translator.date(layer.sampledOn), layer.laboratory, percent(layer.sand), percent(layer.silt),
    percent(layer.clay), None if layer.pH is None else translator.number(layer.pH, decimals=_authoredDecimals(layer.pH)),
    percent(layer.organicMatter), amount(layer.electricalConductivity), amount(layer.cationExchangeCapacity), amount(layer.nitrate),
    amount(layer.phosphorus), amount(layer.potassium), layer.notes,
  ] for layer in layers]
  return [f"### {translator.text('report.soil.layers')}", "",
          *_filledTable([translator.text(f"report.soil.layer.{name}") for name in names], rows, translator), ""]


def _factList(headingKey: str, labelPrefix: str, facts: dict[str, str | None], translator: Translator) -> list[str]:
  """A heading and one line for each fact that is recorded."""
  return [
    f"## {translator.text(headingKey)}",
    "",
    *(_field(translator, labelPrefix + name, value) for name, value in facts.items() if value is not None),
    "",
  ]


def _weatherSection(package: TrialPackage, translator: Translator) -> list[str]:
  if not package.weather:
    return []
  header = [
    translator.text(f"report.weather.column.{column}")
    for column in ("date", "rainfall", "irrigation", "minimumTemperature", "maximumTemperature", "notes")
  ]

  def amount(quantity: Quantity | None) -> str | None:
    return None if quantity is None else _quantityText(quantity, translator)

  rows = [
    [
      translator.date(record.date),
      amount(record.rainfall),
      amount(record.irrigation),
      amount(record.minimumTemperature),
      amount(record.maximumTemperature),
      record.notes,
    ]
    for record in package.weather
  ]
  return [
    f"## {translator.text('report.heading.weather')}",
    "",
    *_filledTable(header, rows, translator),
    "",
  ]


def _designSection(package: TrialPackage, layout: TrialLayout | None, translator: Translator) -> list[str]:
  """The design; of a plan, which has no layout yet, only what follows from it."""
  design = package.design
  if layout is not None:
    plotCount = len(layout.plots)
  elif design.designType is DesignType.augmentedBlocks:
    plotCount = len(package.checkCodes) * (design.replications - 1) + len(package.treatments)
  elif design.designType is DesignType.partiallyReplicated:
    plotCount = len(package.treatments) + design.replicatedEntries
  else:
    plotCount = len(package.treatments) * design.replications
  lines = [
    f"## {translator.text('report.heading.design')}",
    "",
    _field(translator, "report.design.design", translator.text(f"report.design.{design.designType.value}")),
    _field(translator, "report.design.treatments", translator.integer(len(package.treatments))),
    _field(translator, "report.design.rowsAndColumns" if design.designType is DesignType.latinSquare else "report.design.blocks",
           translator.integer(design.replications)),
    _field(translator, "report.design.plots", translator.integer(plotCount)),
  ]
  if design.plotDimensions is not None:
    dimensions = design.plotDimensions
    for name in ("grossLength", "grossWidth", "netLength", "netWidth", "alleyWidth"):
      quantity = getattr(dimensions, name)
      if quantity is not None:
        lines.append(_field(translator, f"report.plot.{name}", _quantityText(quantity, translator)))
    if dimensions.notes is not None:
      lines.append(_field(translator, "report.plot.notes", dimensions.notes))
  if design.designType.hasStrata:
    factors = {factor.factorCode: factor for factor in package.factors}
    keys = ("alongFactor", "acrossFactor") if design.designType is DesignType.stripPlot else ("mainPlotFactor", "subPlotFactor")
    lines.append(_field(translator, f"report.design.{keys[0]}", factors[design.mainPlotFactor].name))
    lines.append(_field(translator, f"report.design.{keys[1]}", factors[design.subPlotFactor].name))
  if design.designType is DesignType.augmentedBlocks:
    lines.append(_field(translator, "report.design.checks", ", ".join(package.checkCodes)))
    lines.append(_field(translator, "report.design.entries", translator.integer(len(package.treatments) - len(package.checkCodes))))
  if design.designType is DesignType.rowColumn:
    lines.append(_field(translator, "report.design.rowsInReplicate", translator.integer(design.rowsInReplicate)))
    lines.append(_field(translator, "report.design.columnsInReplicate", translator.integer(len(package.treatments) // design.rowsInReplicate)))
  if design.designType is DesignType.partiallyReplicated:
    lines.append(_field(translator, "report.design.replicatedEntries", translator.integer(design.replicatedEntries)))
    lines.append(_field(translator, "report.design.singleEntries", translator.integer(len(package.treatments) - design.replicatedEntries)))
  if design.designType is DesignType.alphaLattice:
    lines.append(_field(translator, "report.design.incompleteBlocks", translator.integer(design.incompleteBlocks)))
  if design.designType is DesignType.alphaLattice and layout is not None:
    sizes = Counter((plot.block, plot.incompleteBlock) for plot in layout.plots).values()
    lines.append(_field(translator, "report.design.blockSize", translator.integer(max(sizes)) if min(sizes) == max(sizes) else translator.text(
      "report.value.range", low=translator.integer(min(sizes)), high=translator.integer(max(sizes)))))
    lines.append(_field(translator, "report.design.efficiency", translator.number(averageEfficiency(blocksOf(layout)), decimals=3)))
  if design.fieldMap is not None:
    lines.append(_field(translator, "report.design.fieldMap", translator.text(
      f"report.design.fieldMap.{design.fieldMap.walking.value}", across=translator.integer(design.fieldMap.plotsAcross))))
  if design.randomizationSeed is None:
    lines.append(
      _field(translator, "report.design.layout", translator.text("report.design.layoutSupplied"))
    )
  else:
    lines.append(
      _field(translator, "report.design.seed", translator.integer(design.randomizationSeed))
    )
  if design.randomizationMethod is RandomizationMethod.sha256SpatialBalance1:
    lines.append(
      _field(translator, "report.design.arrangement", translator.text("report.design.spatiallyBalanced"))
    )
  if design.firstBlockInTreatmentOrder:
    lines.append(
      _field(translator, "report.design.firstBlock", translator.text("report.design.firstBlockInOrder"))
    )
    lines += ["", translator.text("report.design.firstBlockConsequence")]
  lines.append("")
  return lines


def _treatmentsSection(package: TrialPackage, translator: Translator) -> list[str]:
  """One row for each product line; a treatment without lines has a row of its own."""
  header = [
    translator.text(f"report.treatments.column.{column}")
    for column in (
      "code", "name", "role", "product", "kind", "activeSubstances", "formulation", "rate",
      "applications",
    )
  ]
  rows: list[list[str | None]] = []
  for treatment in package.treatments:
    role = (
      None if treatment.role is None
      else translator.text(f"report.treatments.role.{treatment.role.value}")
    )
    if not treatment.lines:
      rows.append([treatment.treatmentCode, treatment.name, role, None, None, None, None, None, None])
    for position, line in enumerate(treatment.lines):
      described = [treatment.name, role] if position == 0 else ["", ""]
      rows.append([treatment.treatmentCode, *described, *_lineCells(line, translator)])
  return [
    f"## {translator.text('report.heading.treatments')}",
    "",
    *_filledTable(header, rows, translator),
    "",
  ]


def _lineCells(line: TreatmentLine, translator: Translator) -> list[str | None]:
  kind = None if line.kind is None else translator.text(f"report.treatments.kind.{line.kind.value}")
  substances = " + ".join(
    _substanceText(substance, translator) for substance in line.activeSubstances
  )
  rate = translator.text(
    f"report.treatments.rate.{line.rateBasis.value}", rate=_quantityText(line.rate, translator)
  )
  return [
    line.product,
    kind,
    substances or None,
    line.formulationType,
    rate,
    ", ".join(line.applicationCodes),
  ]


def _substanceText(substance: ActiveSubstance, translator: Translator) -> str:
  if substance.concentration is None:
    return substance.name
  return f"{substance.name} {_quantityText(substance.concentration, translator)}"


def _approvalsSection(
  approvals: Sequence[Approval], package: TrialPackage, layout: TrialLayout, observations, deviations, translator: Translator,
) -> list[str]:
  """Who approved what and when, of which text, and whether that text is still the trial's own (40 CFR 160.120(a)(14), 160.185(b))."""
  if not approvals and package.trial.protocol is None:
    return []
  lines = [f"## {translator.text('report.approvals.heading')}", ""]
  if not approvals:
    return lines + [translator.text("report.approvals.unapproved"), ""]
  held = contentHash(TrialDocument(package=package, layout=layout.plots, checkPlots=layout.checkPlots, observations=list(observations),
                                   deviations=list(deviations)))
  names = ("what", "approvedBy", "position", "approvedOn", "text")
  rows = []
  for one in sorted(approvals, key=lambda one: (one.approvedOn, one.approvalID)):
    what = translator.text(f"report.approvals.of.{one.what.value}")
    if one.protocolCode is not None:
      what += f" ({one.protocolCode} {translator.integer(one.protocolVersion)})"
    elif one.runNumber is not None:
      what += f" ({translator.integer(one.runNumber)})"
    rows.append([what, one.approvedBy, one.position, translator.date(one.approvedOn), f"`{one.contentHash}`"])
  lines += [translator.text("report.approvals.note"), "", *_table([translator.text(f"report.approvals.column.{name}") for name in names], rows, translator), ""]
  reports = [one for one in approvals if not one.what.isOfAProtocol]
  if reports:
    latest = max(reports, key=lambda one: (one.approvedOn, one.approvalID))
    lines += [translator.text("report.approvals.changedSince" if latest.contentHash != held else "report.approvals.stillTheText").capitalize() + ".", ""]
  for one in sorted((one for one in approvals if one.changes), key=lambda one: (one.approvedOn, one.approvalID)):
    lines += [translator.text("report.approvals.changes", changes=one.changes), ""]
  return lines


def _samplesSection(samples: Sequence[Sample], submissions: Sequence[Submission], translator: Translator) -> list[str]:
  """What was taken from a plot for a laboratory, where each went, and what has not come back."""
  if not samples:
    return []
  lines = [f"## {translator.text('report.samples.heading')}", "", translator.text("report.samples.note"), ""]
  names = ("sampleCode", "plot", "material", "takenOn", "takenBy", "amount", "determines", "laboratory", "reportedOn")
  rows = []
  for sample in sorted(samples, key=lambda one: (one.takenOn, one.sampleCode)):
    sent = submissionOfSample(sample.sampleCode, submissions)
    plot = translator.integer(sample.plotNumber)
    if sample.subsample is not None:
      plot = translator.text("report.samples.ofSubsample", plot=plot, subsample=translator.integer(sample.subsample))
    rows.append([
      sample.sampleCode, plot, sample.material, translator.date(sample.takenOn), sample.takenBy,
      None if sample.amount is None else _quantityText(sample.amount, translator),
      ", ".join(sample.assessmentCodes),
      None if sent is None else sent.laboratory,
      None if sent is None or sent.reportedOn is None else translator.date(sent.reportedOn),
    ])
  lines += [*_table([translator.text(f"report.samples.column.{name}") for name in names], rows, translator), ""]
  held, awaited = samplesHeld(samples, submissions), samplesAwaited(samples, submissions)
  for key, outstanding in (("held", held), ("awaited", awaited)):
    if outstanding:
      lines += [translator.text(f"report.samples.{key}", samples=", ".join(one.sampleCode for one in outstanding)), ""]
  for sent in sorted(submissions, key=lambda one: (one.sentOn, one.submissionCode)):
    if sent.reportReference is not None:
      lines += [translator.text("report.samples.reference", submission=sent.submissionCode,
                                laboratory=sent.laboratory, reference=sent.reportReference), ""]
  return lines


def _qualityAssuranceSection(inspections: Sequence[Inspection], translator: Translator) -> list[str]:
  """The statement 40 CFR 160.185(a)(14) asks for: which inspections were made, when, and when they were reported."""
  if not inspections:
    return []
  names = ("kind", "phase", "inspectedOn", "inspectedBy", "reportedToManagementOn", "reportedToDirectorOn")
  rows = [[translator.text(f"web.record.choice.InspectionKind.{one.kind.value}"), one.phase, translator.date(one.inspectedOn), one.inspectedBy,
           None if one.reportedToManagementOn is None else translator.date(one.reportedToManagementOn),
           None if one.reportedToDirectorOn is None else translator.date(one.reportedToDirectorOn)]
          for one in sorted(inspections, key=lambda one: (one.inspectedOn, one.inspectionID))]
  lines = [f"## {translator.text('report.heading.qualityAssurance')}", "", translator.text("report.quality.statement"), "",
           *_table([translator.text(f"report.quality.column.{name}") for name in names], rows, translator), ""]
  departures = [one for one in inspections if one.unauthorizedDeparture]
  if departures:
    lines += [translator.text("report.quality.departures", count=translator.integer(len(departures))), ""]
  waiting = [one for one in inspections if not one.reported]
  if waiting:
    lines += [translator.text("report.quality.notReported", count=translator.integer(len(waiting))), ""]
  return lines


def _substancesSection(batches: Sequence[Batch], translator: Translator) -> list[str]:
  """What each batch the trial's mixtures were made from was determined to be, as 40 CFR 160.185(a)(5) asks a report to say."""
  if not batches:
    return []
  names = ("product", "batchCode", "determinedOn", "determinedBy", "strength", "purity", "composition", "stableUntil", "documentReference")
  rows = []
  for batch in batches:
    told = batch.characterization
    rows.append([
      batch.product, batch.batchCode,
      None if told is None else translator.date(told.determinedOn), None if told is None else told.determinedBy,
      None if told is None or told.strength is None else _quantityText(told.strength, translator),
      None if told is None or told.purity is None else translator.text("report.value.percent", value=translator.number(told.purity, decimals=_authoredDecimals(told.purity))),
      None if told is None else told.composition,
      None if batch.stableUntil is None else translator.date(batch.stableUntil),
      None if told is None else told.documentReference,
    ])
  lines = [f"## {translator.text('report.heading.substances')}", "", *_table([translator.text(f"report.substances.column.{name}") for name in names], rows, translator), ""]
  if any(batch.characterization is None for batch in batches):
    lines += [translator.text("report.substances.notCharacterized"), ""]
  return lines


def _applicationsSection(package: TrialPackage, translator: Translator) -> list[str]:
  """What is recorded of each application: one column for each, one row for each fact."""
  if not package.applications:
    return []
  recorded = [_applicationFacts(application, translator) for application in package.applications]
  header = [
    translator.text("report.applications.column.application"),
    *(application.applicationCode for application in package.applications),
  ]
  rows = [
    [translator.text(f"report.applications.row.{fact}"), *(facts[fact] for facts in recorded)]
    for fact in recorded[0]
    if fact == "timing" or any(facts[fact] for facts in recorded)
  ]
  return [
    f"## {translator.text('report.heading.applications')}",
    "",
    *_table(header, rows, translator),
    "",
    *_actualDoses(package, translator),
  ]


def _actualDoses(package: TrialPackage, translator: Translator) -> list[str]:
  """The rates put on beside the rates planned, and how far apart they are."""
  linesOf = {treatment.treatmentCode: treatment.lines for treatment in package.treatments}
  rows = []
  for application in package.applications:
    for dose in application.actualDoses:
      planned = next(line.rate for line in linesOf[dose.treatmentCode]
                     if line.product == dose.product and application.applicationCode in line.applicationCodes)
      apart = 100.0 * (dose.rate.value - planned.value) / planned.value
      rows.append([application.applicationCode, dose.treatmentCode, dose.product, _quantityText(planned, translator),
                   _quantityText(dose.rate, translator), translator.text("report.value.percent", value=translator.number(apart, decimals=1)), dose.notes])
  if not rows:
    return []
  names = ("application", "treatment", "product", "planned", "applied", "apart", "notes")
  return [f"### {translator.text('report.actualDoses.heading')}", "",
          *_filledTable([translator.text(f"report.actualDoses.column.{name}") for name in names], rows, translator), ""]


def _contrastsSection(package: TrialPackage, translator: Translator) -> list[str]:
  """The comparisons planned in advance; left out when there are none."""
  if not package.contrasts:
    return []
  header = [translator.text(f"report.contrasts.column.{column}") for column in ("code", "question", "terms")]
  weight = lambda term: f"{term.treatmentCode} {translator.number(term.coefficient, decimals=_authoredDecimals(term.coefficient))}"
  rows = [[contrast.contrastCode, contrast.name, "; ".join(weight(term) for term in contrast.terms)] for contrast in package.contrasts]
  return [f"## {translator.text('report.heading.contrasts')}", "", *_filledTable(header, rows, translator), ""]


def _contrastLines(result, package: TrialPackage, significanceLevel: float, unit: str, translator: Translator) -> list[str]:
  """The planned contrasts of one assessment, each with its interval and its test."""
  if not package.contrasts:
    return []
  found = estimateContrasts(result, package, significanceLevel)
  names = {contrast.contrastCode: contrast.name for contrast in package.contrasts}
  number = lambda value: translator.number(value, decimals=3)
  computed = [one for one in found.contrasts if one.notComputed is None]
  lines = [f"### {translator.text('report.contrasts.heading')}", "", translator.text("report.contrasts.note", alpha=_alphaText(significanceLevel, translator)), ""]
  if result.transform is not Transform.none:
    lines += [translator.text("report.contrasts.onScale", scale=_scaleName(result.transform, result.transformOffset, translator)), ""]
    unit = ""
  if computed:
    level = translator.number(100 * (1 - significanceLevel), decimals=_authoredDecimals(round(100 * (1 - significanceLevel), 6)))
    header = [translator.text("report.contrasts.column.question"), translator.text("report.contrasts.column.difference", unit=unit),
              translator.text("report.contrasts.column.standardError"), translator.text("report.contrasts.column.interval", level=level),
              translator.text("report.anova.column.degreesOfFreedom"), "t", translator.text("report.anova.column.probability")]
    lines += [f"| {' | '.join(header)} |", "|---|---:|---:|---:|---:|---:|---:|"]
    for one in computed:
      freedom = translator.integer(int(one.degreesOfFreedom)) if one.degreesOfFreedom.is_integer() else translator.number(one.degreesOfFreedom, decimals=1)
      lines.append(f"| {cellText(names[one.contrastCode])} | {number(one.estimate)} | {number(one.standardError)} "
                   f"| {translator.text('report.contrasts.between', lower=number(one.lower), upper=number(one.upper))} | {freedom} "
                   f"| {translator.number(one.tStatistic, decimals=2)} | {_probabilityCell(one.pValue, translator)} |")
    lines.append("")
  for one in found.contrasts:
    if one.notComputed is not None:
      lines += [translator.text("report.contrasts.notComputed", contrast=names[one.contrastCode], reason=one.notComputed), ""]
  return lines


def _targetsSection(package: TrialPackage, translator: Translator) -> list[str]:
  """The organisms the trial is about; left out when it names none."""
  if not package.targets:
    return []
  header = [
    translator.text(f"report.targets.column.{column}")
    for column in ("code", "name", "scientificName", "eppoCode", "kind")
  ]
  rows = [
    [
      target.targetCode,
      target.name,
      target.scientificName,
      target.eppoCode,
      translator.text(f"report.targets.kind.{target.kind.value}"),
    ]
    for target in package.targets
  ]
  return [
    f"## {translator.text('report.heading.targets')}",
    "",
    *_filledTable(header, rows, translator),
    "",
  ]


def _ratingsSection(package: TrialPackage, translator: Translator) -> list[str]:
  """What is rated: one row for each rating, columns nothing is recorded in left out."""
  header = [
    translator.text(f"report.ratings.column.{column}")
    for column in ("code", "name", "type", "target", "partRated", "method", "unit", "values", "transform", "term")
  ]
  rows = [
    [
      rating.ratingCode,
      rating.name,
      rating.ratingType,
      rating.targetCode,
      rating.partRated,
      rating.method,
      rating.unit,
      _valuesText(rating, translator),
      None if rating.transform is Transform.none else _scaleName(rating.transform, rating.transformOffset, translator),
      None if rating.term is None else translator.text("report.ratings.term", label=rating.term.label, identifier=rating.term.identifier),
    ]
    for rating in package.ratings
  ]
  return [
    f"## {translator.text('report.heading.ratings')}",
    "",
    *_filledTable(header, rows, translator),
    "",
    *(line for rating in package.ratings if rating.scores for line in (
      translator.text("report.ratings.scores", rating=rating.name, scores=scoresText(rating, translator)), "")),
  ]


def _assessmentsSection(package: TrialPackage, translator: Translator) -> list[str]:
  """Each occasion a rating is taken, with the days after its application worked out."""
  header = [
    translator.text(f"report.assessments.column.{column}")
    for column in (
      "code", "rating", "timing", "date", "cropStage", "targetStage", "daysAfterApplication",
      "assessedBy", "sampleSize", "notes",
    )
  ] + [translator.text("web.record.label.Assessment.instrumentCode")]
  rows = []
  for assessment in package.assessments:
    days = package.daysAfterApplication(assessment.assessmentCode)
    rows.append([
      assessment.assessmentCode,
      assessment.ratingCode,
      assessment.timing,
      None if assessment.date is None else translator.date(assessment.date),
      assessment.cropStage,
      assessment.targetStage,
      None if days is None else translator.text(
        "report.assessments.daysAfter",
        days=translator.integer(days),
        application=assessment.timedFromApplicationCode,
      ),
      assessment.assessedBy,
      None if assessment.sampleSize is None else _quantityText(assessment.sampleSize, translator),
      assessment.notes,
      assessment.instrumentCode,
    ])
  return [
    f"## {translator.text('report.heading.assessments')}",
    "",
    *_filledTable(header, rows, translator),
    "",
    *(line for assessment in package.assessments if assessment.outOf is not None for line in (
      translator.text("report.assessments.outOf", assessment=assessment.assessmentCode, whole=f"`{assessment.outOf.told()}`"), "")),
    *(line for assessment in package.assessments if assessment.calculation is not None for line in (
      translator.text("report.assessments.calculated", assessment=assessment.assessmentCode, formula=f"`{assessment.calculation.told()}`"), "")),
    *([translator.text("report.assessments.notAnalysed", assessments=", ".join(
      assessment.assessmentCode for assessment in package.assessments if not assessment.analysed)), ""]
      if any(not assessment.analysed for assessment in package.assessments) else []),
  ]


def _valuesText(rating: Rating, translator: Translator) -> str | None:
  """A rating's allowed values: its categories, or the limits of a number."""
  if rating.allowedValues is not None:
    return " / ".join(rating.allowedValues)
  low, high = rating.minValue, rating.maxValue

  def number(value: float) -> str:
    return translator.number(value, decimals=_authoredDecimals(value))

  if low is not None and high is not None:
    return translator.text("report.ratings.range", low=number(low), high=number(high))
  if low is not None:
    return translator.text("report.ratings.atLeast", low=number(low))
  if high is not None:
    return translator.text("report.ratings.atMost", high=number(high))
  return None


def scoresText(rating: Rating, translator: Translator) -> str:
  """A rating's scores in one line: 0 = no symptoms; 1 = ..."""
  return "; ".join(f"{translator.integer(score)} = {meaning}" for score, meaning in rating.scores.items())


def _filledTable(header: list[str], rows: list[list[str | None]], translator: Translator) -> list[str]:
  """A table without the columns no row has anything in."""
  filled = [column for column in range(len(header)) if any(row[column] for row in rows)]
  return _table(
    [header[column] for column in filled],
    [[row[column] for column in filled] for row in rows],
    translator,
  )


def _applicationFacts(application: Application, translator: Translator) -> dict[str, str | None]:
  """An application's facts as display text, in the order the report lists them."""
  def amount(quantity: Quantity | None) -> str | None:
    return None if quantity is None else _quantityText(quantity, translator)

  def percent(value: float | None) -> str | None:
    if value is None:
      return None
    return translator.text(
      "report.value.percent", value=translator.number(value, decimals=_authoredDecimals(value))
    )

  return {
    "timing": application.timing,
    "date": None if application.date is None else translator.date(application.date),
    "time": None if application.time is None else translator.time(application.time),
    "method": application.method,
    "placement": application.placement,
    "equipment": application.equipment,
    "instrumentCode": application.instrumentCode,
    "nozzle": application.nozzle,
    "pressure": amount(application.pressure),
    "sprayQuality": application.sprayQuality,
    "travelSpeed": amount(application.travelSpeed),
    "sprayVolume": amount(application.sprayVolume),
    "cropStage": application.cropStage,
    "targetStage": application.targetStage,
    "airTemperature": amount(application.airTemperature),
    "relativeHumidity": percent(application.relativeHumidity),
    "windSpeed": amount(application.windSpeed),
    "cloudCover": percent(application.cloudCover),
    "soilMoisture": (
      None if application.soilMoisture is None
      else translator.text(f"report.applications.soilMoisture.{application.soilMoisture.value}")
    ),
    "mix": "; ".join(f"{one.product} {one.batchCode}" + ("" if one.amount is None else f" ({_quantityText(one.amount, translator)})")
                     for one in application.mix) or None,
    "notes": application.notes,
  }


def _table(header: list[str], rows: list[list[str | None]], translator: Translator) -> list[str]:
  """A pipe table of text cells."""
  absent = translator.text("report.value.absent")
  lines = [f"| {' | '.join(header)} |", "|" + "---|" * len(header)]
  for row in rows:
    cells = (absent if cell is None else cellText(cell) for cell in row)
    lines.append(f"| {' | '.join(cells)} |")
  return lines


def _quantityText(quantity: Quantity, translator: Translator) -> str:
  """A value and its unit, and the same in the other system of units where the report shows both."""
  text = _plainQuantity(quantity.value, quantity.unit, translator)
  other = inOtherSystem(quantity.value, quantity.unit) if _otherUnits.get() else None
  if other is None:
    return text
  value, unit = other
  return translator.text("report.value.alsoInUnits", amount=text, other=_plainQuantity(value, unit, translator, translator.significant(value)))


def _plainQuantity(value: float, unit: str, translator: Translator, written: str | None = None) -> str:
  text = f"{written or translator.number(value, decimals=_authoredDecimals(value))} {unit}"
  return f"\u2068{text}\u2069" if translator.direction == "rtl" else text


def _assessmentSection(
  assessment, package, layout, observations, deviations, exclusions: _Exclusions, significanceLevel, meanComparison,
  missingPlots, blocks: BlockEffects, rankTests: RankTests, boxPlots: bool, doseResponse: DoseResponse, countModels: CountModel, quantalCurve: QuantalLink,
  spatial: SpatialMethod, translator: Translator, meanIntervals: bool = False,
) -> tuple[list[str], AnovaResult | None]:
  """One assessment's section, and its single-error analysis when there is one."""
  withRandomBlocks = lambda: _randomBlocksLines(assessment.assessmentCode, package, layout, observations, deviations, significanceLevel, meanComparison, missingPlots, translator) if (
    blocks.analysed(package.design.designType)) else []
  overTheField = lambda: [] if spatial is SpatialMethod.none else _separableLines(
    assessment.assessmentCode, package, layout, observations, deviations, significanceLevel, missingPlots, unit, translator
  ) if spatial is SpatialMethod.separableAR1 else _spatialLines(
    assessment.assessmentCode, package, layout, observations, deviations, spatial, significanceLevel, meanComparison, missingPlots, unit, translator)
  rating = package.ratingFor(assessment.assessmentCode)
  lines = [
    f"## {translator.text('report.heading.assessment', name=rating.name, code=assessment.assessmentCode)}",
    "",
  ]
  if exclusions.undetermined is not None:
    lines.append(translator.text("report.assessment.notAnalyzed", reason=exclusions.undetermined))
    lines.append("")
    return lines, None
  ranks = lambda: _rankLines(assessment.assessmentCode, package, layout, observations, deviations, significanceLevel, missingPlots, translator) if rankTests.analysed(rating.dataType) else []
  counts = lambda: _countModelLines(assessment.assessmentCode, package, layout, observations, deviations, countModels, significanceLevel, meanComparison, missingPlots, translator) if (
    countModels.analysed(assessment, rating)) else []
  quantal = lambda: ([] if quantalCurve is QuantalLink.none or assessment.outOf is None else _quantalLines(
    assessment.assessmentCode, package, layout, observations, deviations, quantalCurve, significanceLevel, missingPlots, translator))
  byRanks = lambda: ranks() + counts() + quantal() + ([] if doseResponse is DoseResponse.none or rating.dataType is not AssessmentDataType.numeric else _doseResponseLines(
    assessment.assessmentCode, package, layout, observations, deviations, doseResponse, significanceLevel, missingPlots, translator))
  if rating.dataType is AssessmentDataType.text:
    return lines + _writtenLines(assessment, package, layout, observations, exclusions, translator), None
  if rating.dataType is AssessmentDataType.date:
    lines += _dayLines(assessment, package, layout, observations, exclusions, translator)
    sown = None if package.planting is None else package.planting.sowingDate
    if sown is None:
      return lines + [translator.text("report.days.notCounted"), ""], None
    lines += [translator.text("report.days.fromSowing", day=translator.date(sown)), ""]
  if rating.dataType.isEnumerated:
    return lines + _valueCountLines(assessment, package, layout, observations, exclusions, translator) + byRanks(), None
  if assessment.calculation is not None:
    lines += [translator.text("report.assessments.calculated", assessment=assessment.assessmentCode, formula=f"`{assessment.calculation.told()}`"), ""]
  lines += _excludedValueLines(assessment, package, layout, observations, exclusions, translator)
  lines += _subsampleLines(assessment, package, withoutExcluded(assessment.assessmentCode, observations, exclusions.byPlot), translator)
  if boxPlots:
    lines += _spreadLines(assessment.assessmentCode, package, layout, observations, deviations, translator)
  if package.design.designType.hasStrata:
    told, result = _splitPlotSubsections(
      assessment.assessmentCode, rating, package, layout, observations, deviations, significanceLevel, meanComparison,
      missingPlots, translator,
    )
    return lines + told + withRandomBlocks() + byRanks(), result
  try:
    result = analyzeTreatments(assessment.assessmentCode, package, layout, observations, missingPlots, deviations)
  except AnalysisError as error:
    lines.append(translator.text("report.assessment.notAnalyzed", reason=_reasonSaid(error, translator)))
    lines.append("")
    return lines + byRanks(), None

  unit = f" ({translator.text('report.days.unit')})" if rating.dataType is AssessmentDataType.date else f" ({rating.unit})" if rating.unit else ""

  lines.append(f"### {translator.text('report.heading.anova')}")
  lines.append("")
  lines += _excludedCheckLines(assessment, package, layout, observations, exclusions, translator)
  lines += _missingPlotLines(result, translator)
  lines += _lookedAtLines(assessment.assessmentCode, observations, translator)
  if result.transform is not Transform.none:
    lines.append(
      translator.text("report.anova.transformedScale", scale=_scaleName(result.transform, result.transformOffset, translator))
    )
    lines.append("")
  lines += _sumsOfSquaresLines(result, translator)
  anovaHeader = " | ".join(
    translator.text(key)
    for key in (
      "report.anova.column.source",
      "report.anova.column.degreesOfFreedom",
      "report.anova.column.sumOfSquares",
      "report.anova.column.meanSquare",
      "report.anova.column.fStatistic",
      "report.anova.column.probability",
    )
  )
  lines.append(f"| {anovaHeader} |")
  lines.append("|---|---:|---:|---:|---:|---:|")
  for row in result.table:
    lines.append(
      f"| {translator.text(f'report.anova.source.{row.source}')} "
      f"| {translator.integer(row.degreesOfFreedom)} "
      f"| {translator.number(row.sumOfSquares, decimals=4)} "
      f"| {translator.number(row.meanSquare, decimals=4)} "
      f"| {translator.number(row.fStatistic, decimals=2)} "
      f"| {_probabilityCell(row.pValue, translator)} |"
    )
  lines.append("")
  adjusted = result.meansAreAdjusted
  lines += _grandMeanLines(result, unit, translator, adjusted)
  if result.transform is not Transform.none:
    lines.append(_field(
      translator, "report.anova.coefficientOfVariationOnScale", _variationText(result.coefficientOfVariation, translator),
      scale=_scaleName(result.transform, result.transformOffset, translator)))
  else:
    lines.append(_field(
      translator, "report.anova.coefficientOfVariationAdjusted" if adjusted else "report.anova.coefficientOfVariation",
      _variationText(result.coefficientOfVariation, translator)))
  lines.append("")

  lines += _treatmentMeansLines(result, package, significanceLevel, meanComparison, unit, 3, translator, intervals=meanIntervals)
  if package.design.designType is DesignType.augmentedBlocks:
    lines += _augmentedDifferenceLines(result, package, layout, significanceLevel, translator)
  lines += _contrastLines(result, package, significanceLevel, unit, translator)

  if package.factors:
    lines += _factorialSubsections(
      assessment.assessmentCode, rating, package, layout, observations, deviations, significanceLevel, meanComparison,
      missingPlots, translator,
    )
  lines += _assumptionsSubsection(
    assessment.assessmentCode, package, layout, observations, deviations, significanceLevel, translator, missingPlots,
  )
  if package.design.checkArrangement is not CheckArrangement.none:
    lines += _checksSubsections(
      assessment, package, layout, observations, deviations, significanceLevel, meanComparison, missingPlots,
      translator,
    )
  elif assessment.efficacy is not None:
    lines += _efficacySubsection(assessment, package, layout, observations, deviations, significanceLevel, meanComparison, missingPlots, translator, "###")
  return lines + overTheField() + withRandomBlocks() + byRanks(), result


def _augmentedDifferenceLines(result: AnovaResult, package: TrialPackage, layout: TrialLayout, significanceLevel: float, translator: Translator) -> list[str]:
  """What a difference needs to be to count, by what is compared: two checks, a check and an entry, entries of one block or of two."""
  blockOf = {plot.treatmentCode: plot.block for plot in layout.plots if plot.treatmentCode not in package.checkCodes}
  codes = [mean.treatmentCode for mean in result.treatmentMeans]
  errors: dict[str, list[float]] = {"checks": [], "checkAndEntry": [], "entriesOfOneBlock": [], "entriesOfTwoBlocks": []}
  for (first, one), (second, other) in combinations(enumerate(codes), 2):
    places = [blockOf[code] for code in (one, other) if code in blockOf]
    kind = "checks" if not places else "checkAndEntry" if len(places) == 1 else "entriesOfOneBlock" if places[0] == places[1] else "entriesOfTwoBlocks"
    errors[kind].append(differenceStandardError(result, first, second))
  critical = tCriticalValue(significanceLevel / 2.0, result.errorDegreesOfFreedom)

  def shown(values: list[float]) -> str:
    low, high = (translator.number(value, decimals=3) for value in (min(values), max(values)))
    return low if low == high else translator.text("report.value.range", low=low, high=high)

  header = [translator.text(f"report.augmented.{column}") for column in ("comparison", "standardError")] + [
    translator.text("report.augmented.leastDifference", alpha=_alphaText(significanceLevel, translator))]
  return [f"### {translator.text('report.augmented.heading')}", "", f"| {' | '.join(header)} |", "|---|---:|---:|", *(
    f"| {translator.text(f'report.augmented.{kind}')} | {shown(held)} | {shown([critical * value for value in held])} |" for kind, held in errors.items() if held), ""]


def _countModelLines(
  assessmentCode: str, package: TrialPackage, layout, observations, deviations, model: CountModel, significanceLevel, meanComparison, missingPlots, translator: Translator,
) -> list[str]:
  """A count by its generalized linear model: the tests of deviance and the treatments' means."""
  text = lambda key, **values: translator.text(f"report.counts.{key}", **values)
  try:
    result = analyzeGeneralized(assessmentCode, package, layout, observations, model, missingPlots, deviations)
  except AnalysisError as error:
    return [f"### {text('heading')}", "", translator.text("report.assessment.notAnalyzed", reason=_reasonSaid(error, translator)), ""]
  number = lambda value, decimals: translator.number(value, decimals=decimals)
  square = package.design.designType is DesignType.latinSquare
  source = lambda name: translator.text(f"report.anova.source.{'row' if square and name == 'block' else name}")
  lines = [f"### {text(f'heading.{result.family.value}')}", "", text(f"note.{result.family.value}"), ""]
  if result.leftOutPlots:
    lines += [translator.text("report.ranks.leftOut", plots=", ".join(map(str, result.leftOutPlots))), ""]
  columns = [translator.text("report.anova.column.source"), translator.text("report.anova.column.degreesOfFreedom"), text("deviance"), translator.text("report.anova.column.fStatistic"),
             translator.text("report.anova.column.probability")]
  lines += [f"| {' | '.join(columns)} |", "|---|---:|---:|---:|---:|", *(
    f"| {source(row.source)} | {translator.integer(row.degreesOfFreedom)} | {number(row.sumOfSquares, 3)} | {number(row.fStatistic, 2)} | {_probabilityCell(row.pValue, translator)} |" for row in result.onLink.table), "",
    _field(translator, "report.counts.dispersion", number(result.dispersion, 3))]
  if result.shape is not None:
    lines.append(_field(translator, "report.counts.shape", number(result.shape, 3)))
  label = text("share") if result.family is CountFamily.binomial else None
  return lines + ["", *_treatmentMeansLines(result.onLink, package, significanceLevel, meanComparison, "", 3, translator, meanLabel=label, heading="####")]


def _doseResponseLines(assessmentCode: str, package: TrialPackage, layout, observations, deviations, model: DoseResponse, significanceLevel, missingPlots, translator: Translator) -> list[str]:
  """Each product's curve: its parameters, the rates with 10, 50 and 90 % of the effect, whether it fits, and the curve itself."""
  text = lambda key, **values: translator.text(f"report.dose.{key}", **values)
  heading = f"### {text('heading')}"
  try:
    result = analyzeDoseResponse(assessmentCode, package, layout, observations, model, missingPlots, deviations, significanceLevel)
  except AnalysisError as error:
    return [heading, "", translator.text("report.assessment.notAnalyzed", reason=_reasonSaid(error, translator)), ""]
  number, level = lambda value: translator.significant(value), translator.number(100 * (1 - significanceLevel), decimals=_authoredDecimals(round(100 * (1 - significanceLevel), 6)))
  lines = [heading, "", text(f"note.{model.value}"), ""]
  for curve in result.curves:
    rows = [(text("slope"), curve.slope.value, curve.slope), *([(text("lowerLimit"), curve.lowerLimit.value, curve.lowerLimit)] if curve.lowerLimit is not None else []),
            (text("upperLimit"), curve.upperLimit.value, curve.upperLimit),
            *((text("effective", percent=translator.integer(one.effectPercent), unit=curve.unit) + ("" if one.withinRates else f", {text('beyond')}"), one.dose, one) for one in curve.effectiveDoses)]
    lines += [f"#### {text('product', product=curve.product, unit=curve.unit)}", "",
              f"| {text('parameter')} | {text('estimate')} | {translator.text('report.means.column.standardError')} | {translator.text('report.contrasts.column.interval', level=level)} |", "|---|---:|---:|---:|",
              *(f"| {name} | {number(value)} | {number(one.standardError)} | {translator.text('report.contrasts.between', lower=number(one.low), upper=number(one.high))} |" for name, value, one in rows), ""]
    lines.append(_field(translator, "report.dose.effect", text("test", statistic=translator.number(curve.effectFStatistic, decimals=2), probability=_probabilityStatement(curve.effectPValue, translator))))
    if curve.lackOfFitPValue is not None:
      lines += [_field(translator, "report.dose.lackOfFit", text("test", statistic=translator.number(curve.lackOfFitFStatistic, decimals=2), probability=_probabilityStatement(curve.lackOfFitPValue, translator))),
                "", text("fits" if curve.lackOfFitPValue > significanceLevel else "fitsNot")]
    lines += ["", *_chartLines(_curveChartOf(assessmentCode, package, curve, translator))]
  return lines + [line for name, reason in result.leftOut.items() for line in (text("leftOut", product=name, reason=reason), "")]


def _quantalLines(assessmentCode: str, package: TrialPackage, layout, observations, deviations, link: QuantalLink, significanceLevel, missingPlots,
                  translator: Translator) -> list[str]:
  """Each product's quantal curve: the line it was fitted on, the rates at which 10, 50 and 90 per cent respond, and whether the counts fit it."""
  text = lambda key, **values: translator.text(f"report.quantal.{key}", **values)
  heading = f"### {text('heading')}"
  try:
    result = analyzeQuantal(assessmentCode, package, layout, observations, link, missingPlots, deviations, significanceLevel)
  except AnalysisError as error:
    return [heading, "", translator.text("report.assessment.notAnalyzed", reason=_reasonSaid(error, translator)), ""]
  number = lambda value: translator.significant(value)
  level = translator.number(100 * (1 - significanceLevel), decimals=_authoredDecimals(round(100 * (1 - significanceLevel), 6)))
  lines = [heading, "", text(f"note.{link.value}"), ""]
  for curve in result.curves:
    rows = [(text("intercept"), curve.intercept.value, curve.intercept), (text("slope"), curve.slope.value, curve.slope),
            *((text("lethal", percent=translator.integer(one.effectPercent), unit=curve.unit) + ("" if one.withinRates else f", {translator.text('report.dose.beyond')}"),
               one.dose, one) for one in curve.lethalDoses)]
    lines += [f"#### {translator.text('report.dose.product', product=curve.product, unit=curve.unit)}", "",
              text("counted", responded=translator.integer(sum(curve.responded)), whole=translator.integer(sum(curve.wholes)), plots=translator.integer(curve.plotCount)), "",
              f"| {translator.text('report.dose.parameter')} | {translator.text('report.dose.estimate')} | {translator.text('report.means.column.standardError')} "
              f"| {translator.text('report.contrasts.column.interval', level=level)} |", "|---|---:|---:|---:|",
              *(f"| {name} | {number(value)} | {number(one.standardError)} | {translator.text('report.contrasts.between', lower=number(one.low), upper=number(one.high))} |"
                for name, value, one in rows), "",
              "- " + text("fit", statistic=translator.number(curve.deviance, decimals=2), freedom=translator.integer(curve.degreesOfFreedom),
                           probability=_probabilityStatement(curve.deviancePValue, translator)), "",
              text("fits") if curve.heterogeneity is None else text("heterogeneous", factor=translator.number(curve.heterogeneity, decimals=2)), "",
              *_chartLines(_quantalChartOf(curve, translator))]
  return lines + [line for name, reason in result.leftOut.items() for line in (text("leftOut", product=name, reason=reason), "")]


def _quantalChartOf(curve: QuantalCurve, translator: Translator) -> CurveChart:
  low, high = math.log(curve.doses[0]), math.log(curve.doses[-1])
  along = [math.exp(low + (high - low) * step / 80) for step in range(81)]
  half = next(one for one in curve.lethalDoses if one.effectPercent == 50)
  return CurveChart(
    title=translator.text("report.quantal.title", product=curve.product), axisTitle=translator.text("report.quantal.axis"),
    doseTitle=f"{curve.product} ({curve.unit})", caption=translator.text("report.quantal.caption"), decimals=3,
    means=[CurvePoint(dose=dose, value=responded / whole) for dose, responded, whole in zip(curve.doses, curve.responded, curve.wholes)],
    curve=[CurvePoint(dose=dose, value=shareOn(curve, dose)) for dose in along],
    half=CurvePoint(dose=half.dose, value=0.5) if half.withinRates else None, halfLabel=f"LD50 {translator.significant(half.dose, 3)}")


def _curveChartOf(assessmentCode: str, package: TrialPackage, curve: DoseCurve, translator: Translator) -> CurveChart:
  rating, given = package.ratingFor(assessmentCode), [dose for dose in curve.doses if dose > 0.0]
  low, high = math.log(given[0]), math.log(given[-1])
  along = [0.0] * (curve.doses[0] == 0.0) + [math.exp(low + (high - low) * step / 80) for step in range(81)]
  half = next(one for one in curve.effectiveDoses if one.effectPercent == 50)
  return CurveChart(
    title=translator.text("report.dose.title", name=rating.name, product=curve.product), axisTitle=f"{rating.name}{f' ({rating.unit})' if rating.unit else ''}",
    doseTitle=f"{curve.product} ({curve.unit})", caption=translator.text("report.dose.caption"), decimals=3, means=[CurvePoint(dose=dose, value=mean) for dose, mean in zip(curve.doses, curve.means)],
    curve=[CurvePoint(dose=dose, value=valueOn(curve, dose)) for dose in along], half=CurvePoint(dose=half.dose, value=valueOn(curve, half.dose)) if half.withinRates else None,
    halfLabel=f"ED50 {translator.significant(half.dose, 3)}")


def boxChartOf(assessmentCode: str, package: TrialPackage, found: ValueSummary, translator: Translator) -> BoxChart:
  """The box plots of an assessment's treatments, on the scale it was recorded on."""
  rating = package.ratingFor(assessmentCode)
  held = {plot.plotNumber: plot for plot in found.plots if not plot.excluded and plot.value is not None}
  name = f"{rating.name}{f' ({rating.unit})' if rating.unit else ''}"
  return BoxChart(
    title=translator.text("report.spread.title", name=rating.name, code=assessmentCode), axisTitle=name, caption=translator.text("report.spread.caption"), decimals=spreadDecimals(found),
    boxes=[ChartBox(
      label=one.treatmentCode, lowerWhisker=one.lowerWhisker, lowerQuartile=one.lowerQuartile, median=one.median, upperQuartile=one.upperQuartile, upperWhisker=one.upperWhisker,
      points=[BoxPoint(label=translator.text("web.trial.plotLabel", plot=str(number)), value=plot.value, outside=number in one.outside)
              for number, plot in held.items() if plot.treatmentCode == one.treatmentCode]) for one in found.treatments])


def spreadDecimals(found: ValueSummary) -> int:
  """As many decimals as the values have, three at most."""
  return min(3, max((_authoredDecimals(plot.value) for plot in found.plots if isinstance(plot.value, float)), default=0))


def _spreadLines(assessmentCode: str, package: TrialPackage, layout, observations, deviations, translator: Translator) -> list[str]:
  """Each treatment's quartiles, with its box plot where charts are drawn."""
  try:
    found = summarizeValues(assessmentCode, package, layout, observations, deviations)
  except AnalysisError as error:
    return [f"### {translator.text('report.spread.heading')}", "", translator.text("report.assessment.notAnalyzed", reason=_reasonSaid(error, translator)), ""]
  if not found.treatments:
    return []
  names, decimals = {treatment.treatmentCode: treatment.name for treatment in package.treatments}, spreadDecimals(found)
  number = lambda value, more=0: translator.number(value, decimals=decimals + more)
  return [f"### {translator.text('report.spread.heading')}", "",
          f"| {translator.text('report.means.column.treatment')} | {translator.text('report.means.column.plots')} | {' | '.join(translator.text(f'report.spread.{key}') for key in ('lowest', 'lowerQuartile', 'median', 'upperQuartile', 'highest'))} |",
          "|---|" + "---:|" * 6, *(
            f"| {cellText(names[one.treatmentCode])} | {translator.integer(one.plotCount)} | {number(one.lowest)} | {number(one.lowerQuartile, 1)} | {number(one.median, 1)} | {number(one.upperQuartile, 1)} | {number(one.highest)} |"
            for one in found.treatments), "", *_chartLines(boxChartOf(assessmentCode, package, found, translator))]


def _dayLines(assessment, package: TrialPackage, layout: TrialLayout, observations, exclusions: _Exclusions, translator: Translator) -> list[str]:
  """The days each treatment's plots were marked on: the earliest, the middle one and the latest."""
  treatmentOf = {plot.plotNumber: plot.treatmentCode for plot in layout.plots}
  days: dict[str, list[str]] = {}
  for one in withoutExcluded(assessment.assessmentCode, observations, exclusions.byPlot):
    if one.assessmentCode == assessment.assessmentCode and one.value is not None and one.plotNumber in treatmentOf:
      days.setdefault(treatmentOf[one.plotNumber], []).append(str(one.value))
  if not days:
    return [translator.text("report.days.noValues"), ""]
  names = {treatment.treatmentCode: treatment.name for treatment in package.treatments}
  header = [translator.text("report.means.column.treatment"), translator.text("report.means.column.plots"),
            *(translator.text(f"report.days.column.{column}") for column in ("earliest", "median", "latest"))]
  lines = [f"### {translator.text('report.days.heading')}", "", f"| {' | '.join(map(cellText, header))} |", "|---|---:|---:|---:|---:|"]
  for code in package.analysedTreatmentCodes(assessment.assessmentCode):
    held = sorted(days.get(code, []))
    if not held:
      continue
    lines.append(f"| {cellText(names[code])} | {translator.integer(len(held))} | {held[0]} | {held[(len(held) - 1) // 2]} | {held[-1]} |")
  return [*lines, ""]


def _writtenLines(assessment, package: TrialPackage, layout: TrialLayout, observations, exclusions: _Exclusions, translator: Translator) -> list[str]:
  """What was written at each plot: a sample's label, a bag's number, whatever the assessment asks for in words."""
  treatmentOf = {plot.plotNumber: plot.treatmentCode for plot in layout.plots}
  names = {treatment.treatmentCode: treatment.name for treatment in package.treatments}
  written = [(one.plotNumber, str(one.value)) for one in withoutExcluded(assessment.assessmentCode, observations, exclusions.byPlot)
             if one.assessmentCode == assessment.assessmentCode and one.value is not None and one.plotNumber in treatmentOf]
  if not written:
    return [translator.text("report.text.noValues"), ""]
  header = [translator.text("web.entry.column.plot"), translator.text("report.means.column.treatment"), translator.text("report.text.column.written")]
  return [f"### {translator.text('report.text.heading')}", "", f"| {' | '.join(map(cellText, header))} |", "|---:|---|---|",
          *(f"| {translator.integer(plotNumber)} | {cellText(names[treatmentOf[plotNumber]])} | {cellText(value)} |"
            for plotNumber, value in sorted(written)), ""]


def _valueCountLines(assessment, package: TrialPackage, layout: TrialLayout, observations, exclusions: _Exclusions, translator: Translator) -> list[str]:
  """How many plots of each treatment had each value of a rating in words."""
  allowed = package.ratingFor(assessment.assessmentCode).allowedValues
  treatmentOf = {plot.plotNumber: plot.treatmentCode for plot in layout.plots}
  counted = Counter((treatmentOf[one.plotNumber], one.value) for one in withoutExcluded(assessment.assessmentCode, observations, exclusions.byPlot)
                    if one.assessmentCode == assessment.assessmentCode and one.value is not None and one.plotNumber in treatmentOf)
  if not counted:
    return [translator.text("report.ranks.noValues"), ""]
  names = {treatment.treatmentCode: treatment.name for treatment in package.treatments}
  return [f"### {translator.text('report.ranks.counts')}", "", f"| {translator.text('report.means.column.treatment')} | {' | '.join(map(cellText, allowed))} |", "|---|" + "---:|" * len(allowed), *(
    f"| {cellText(names[code])} | {' | '.join(translator.integer(counted[code, value]) for value in allowed)} |" for code in package.analysedTreatmentCodes(assessment.assessmentCode)), ""]


def _rankLines(assessmentCode: str, package: TrialPackage, layout, observations, deviations, significanceLevel, missingPlots, translator: Translator) -> list[str]:
  """Friedman's or Kruskal and Wallis's test, and the treatments by their mean ranks."""
  try:
    result = analyzeRanks(assessmentCode, package, layout, observations, missingPlots, deviations, significanceLevel)
  except AnalysisError as error:
    return [f"### {translator.text('report.ranks.heading')}", "", translator.text("report.assessment.notAnalyzed", reason=_reasonSaid(error, translator)), ""]
  names = {treatment.treatmentCode: treatment.name for treatment in package.treatments}
  number = lambda value, decimals=3: translator.number(value, decimals=decimals)
  lettered = result.treatments[0].group is not None
  lines = [f"### {translator.text(f'report.ranks.heading.{result.method}')}", "", translator.text(f"report.ranks.note.{result.method}"), ""]
  if result.leftOutPlots:
    lines += [translator.text("report.ranks.leftOut" if result.blockCount is None else "report.ranks.leftOutBlocks", plots=", ".join(map(str, result.leftOutPlots)), **(
      {} if result.blockCount is None else {"blocks": ", ".join(map(translator.integer, result.leftOutBlocks))})), ""]
  if result.method == "friedman":
    probability = _probabilityStatement(result.pValue, translator)
    lines.append(_field(translator, "report.ranks.f", translator.text("report.ranks.alike", probability=probability) if result.fStatistic is None else translator.text(
      "report.ranks.fValue", statistic=number(result.fStatistic, 2), numerator=translator.integer(result.degreesOfFreedom), denominator=translator.integer(result.errorDegreesOfFreedom),
      probability=probability)))
  lines += [_field(translator, "report.ranks.chiSquare", translator.text("report.ranks.chiSquareValue", statistic=number(result.chiSquare, 2), freedom=translator.integer(result.degreesOfFreedom),
                                                                         probability=_probabilityStatement(result.chiSquarePValue, translator))), ""]
  header = [translator.text(key) for key in ("report.means.column.treatment", "report.means.column.plots", "report.ranks.median", "report.ranks.meanRank")] + (
    [translator.text("report.means.column.group")] if lettered else [])
  lines += [f"| {' | '.join(header)} |", "|---|---:|---:|---:|" + (":--:|" if lettered else ""), *(
    f"| {cellText(names[one.treatmentCode])} | {translator.integer(one.plotCount)} | {cellText(one.median) if isinstance(one.median, str) else number(one.median)} | {number(one.meanRank, 2)} |"
    + (f" {one.group} |" if lettered else "") for one in result.treatments), ""]
  alpha = _alphaText(significanceLevel, translator)
  if result.leastDifference is not None:
    lines += [_field(translator, "report.ranks.leastDifference", number(result.leastDifference, 2), alpha=alpha), ""]
  return lines


def _correlationLines(package: TrialPackage, layout, observations, deviations, significanceLevel, translator: Translator) -> list[str]:
  """Every two numeric assessments, with their correlation over plots, over treatment means, and beside treatments and blocks."""
  found = analyzeCorrelations(package, layout, observations, deviations)
  if not found.pairs and not found.leftOut:
    return []
  names = {assessment.assessmentCode: f"{package.ratingFor(assessment.assessmentCode).name} ({assessment.assessmentCode})" for assessment in package.assessments}

  def shown(one) -> str:
    coefficient = translator.text("report.value.absent") if one.coefficient is None else translator.number(one.coefficient, decimals=3)
    return f"| {coefficient} | {_probabilityCell(one.pValue, translator)} "

  text = lambda key, **values: translator.text(f"report.correlations.{key}", **values)
  lines, probability = [f"## {text('heading')}", ""], translator.text("report.anova.column.probability")
  if found.pairs:
    lines += [text("note"), "", f"| {text('first')} | {text('second')} | {translator.text('report.means.column.plots')} | {text('overPlots')} | {probability} | {text('overMeans')} | {probability} | {text('residual')} | {probability} |",
              "|---|---|" + "---:|" * 7, *(f"| {cellText(names[one.firstCode])} | {cellText(names[one.secondCode])} | {translator.integer(one.plotCount)} {shown(one.overPlots)}{shown(one.overMeans)}{shown(one.residual)}|"
                                           for one in found.pairs), ""]
    tests = sum(part.pValue is not None for one in found.pairs for part in (one.overPlots, one.overMeans, one.residual))
    if tests >= 20:
      lines += [text("many", count=translator.integer(tests), expected=translator.integer(max(1, round(tests * significanceLevel))), alpha=_alphaText(significanceLevel, translator)), ""]
  lines += [line for code, reason in found.leftOut.items() for line in (text("leftOut", name=names[code], reason=reason), "")]
  return lines


def _separableLines(assessmentCode, package: TrialPackage, layout, observations, deviations, significanceLevel, missingPlots, unit: str,
                    translator: Translator) -> list[str]:
  """The error of the field itself: the two correlations, what they are worth, and the treatment means under them."""
  lines = [f"### {translator.text('report.separable.heading')}", ""]
  try:
    result = analyzeSeparableAR1(assessmentCode, package, layout, observations, missingPlots, deviations, significanceLevel)
  except AnalysisError as error:
    return lines + [translator.text("report.assessment.notAnalyzed", reason=_reasonSaid(error, translator)), ""]
  number = lambda value, decimals=4: translator.number(value, decimals=decimals)
  lines += [translator.text("report.separable.note"), ""]
  lines += [_field(translator, "report.separable.rowCorrelation", number(result.rowCorrelation, 3)),
            _field(translator, "report.separable.columnCorrelation", number(result.columnCorrelation, 3)),
            _field(translator, "report.separable.variance", number(result.errorVariance)),
            _field(translator, "report.separable.likelihood", number(result.logLikelihood, 3)), ""]
  told = translator.text(
    "report.separable.correlated" if result.likelihoodRatioPValue <= significanceLevel else "report.separable.notCorrelated",
    ratio=number(result.likelihoodRatio, 2), probability=_probabilityCell(result.likelihoodRatioPValue, translator))
  freedom = result.treatmentDenominatorDegreesOfFreedom
  lines += [told, "", translator.text(
    "report.separable.treatmentTest", numerator=translator.integer(result.treatmentNumeratorDegreesOfFreedom),
    denominator=translator.integer(round(freedom)) if float(freedom).is_integer() else number(freedom, 1), statistic=number(result.treatmentFStatistic, 2),
    probability=_probabilityCell(result.treatmentPValue, translator)) + " " + (
      translator.text("report.separable.kenwardRoger", scale=number(result.scale, 3),
                       residual=translator.integer(result.plotCount - result.modelColumns))
      if result.degreesOfFreedom is DegreesOfFreedom.kenwardRoger else
      translator.text("report.separable.satterthwaite", residual=translator.integer(result.plotCount - result.modelColumns))
      if result.degreesOfFreedom is DegreesOfFreedom.satterthwaite else translator.text("report.separable.residualFreedom")), "", translator.text(
    "report.separable.difference", held=number(result.averageStandardErrorOfDifference, 3),
    plain=number(result.averageStandardErrorOfDifferenceIndependent, 3), least=number(result.leastSignificantDifference, 3),
    alpha=_alphaText(significanceLevel, translator)), ""]
  names = {treatment.treatmentCode: treatment.name for treatment in package.treatments}
  header = [translator.text("report.means.column.treatment"), translator.text("report.means.column.adjustedMean", unit=unit),
            translator.text("report.means.column.plots"), translator.text("report.means.column.standardError")]
  lines += _table(header, [[one.treatmentCode if names[one.treatmentCode] == one.treatmentCode else f"{one.treatmentCode} {names[one.treatmentCode]}",
                            number(one.mean, 3), translator.integer(one.observationCount), number(one.standardError, 3)]
                           for one in sorted(result.means, key=lambda one: -one.mean)], translator)
  return lines + [""]


def _spatialLines(assessmentCode, package: TrialPackage, layout, observations, deviations, method: SpatialMethod, significanceLevel, meanComparison,
                  missingPlots, unit: str, translator: Translator) -> list[str]:
  """The analysis with the field as a covariate: the covariates fitted, the table that follows and the adjusted means."""
  lines = [f"### {translator.text('report.spatial.heading')}", ""]
  try:
    result = analyzeSpatially(assessmentCode, package, layout, observations, method, missingPlots, deviations)
  except AnalysisError as error:
    return lines + [translator.text("report.assessment.notAnalyzed", reason=_reasonSaid(error, translator)), ""]
  number = lambda value, decimals=4: translator.number(value, decimals=decimals)
  lines += [translator.text(f"report.spatial.{method.value}"), ""]
  lines += [f"| {' | '.join(translator.text(f'report.{key}') for key in ('spatial.column.covariate', 'spatial.column.coefficient', 'contrasts.column.standardError', 'checks.column.t', 'anova.column.probability'))} |",
            "|---|---:|---:|---:|---:|"]
  lines += [f"| {cellText(translator.text(f'report.spatial.term.{term.name}'))} | {number(term.coefficient)} | {number(term.standardError)} "
            f"| {number(term.tStatistic, 2)} | {_probabilityCell(term.pValue, translator)} |" for term in result.terms]
  lines.append("")
  lines += _anovaTable(result.analysis.table, {row.source: translator.text(f"report.anova.source.{row.source}") for row in result.analysis.table}, translator)
  lines.append("")
  without, with_ = number(result.errorMeanSquareUnadjusted), number(result.analysis.errorMeanSquare)
  gained = result.relativeEfficiency > 1.0
  lines += [translator.text("report.spatial.efficiency" if gained else "report.spatial.noGain", **{"without": without, "with": with_}
                            | ({"efficiency": translator.number(result.relativeEfficiency, decimals=2)} if gained else {})), ""]
  lines += _treatmentMeansLines(result.analysis, package, significanceLevel, meanComparison, unit, 3, translator,
                                meanLabel=translator.text("report.means.column.adjustedMean", unit=unit), heading="####")
  return lines


def _randomBlocksLines(assessmentCode, package: TrialPackage, layout, observations, deviations, significanceLevel, meanComparison, missingPlots, translator: Translator) -> list[str]:
  """The mixed model: how much blocks and whole plots vary, the tests, and the means with letters."""
  lines = [f"### {translator.text('report.randomBlocks.heading')}", ""]
  try:
    result = analyzeRandomBlocks(assessmentCode, package, layout, observations, missingPlots, deviations, significanceLevel, meanComparison)
  except AnalysisError as error:
    return lines + [translator.text("report.assessment.notAnalyzed", reason=_reasonSaid(error, translator)), ""]
  factors = {factor.factorCode: factor for factor in package.factors}
  names = {treatment.treatmentCode: treatment.name for treatment in package.treatments}
  number = lambda value, decimals=3: translator.number(value, decimals=decimals)
  freedom = lambda value: translator.integer(round(value)) if abs(value - round(value)) < 1.0e-6 else translator.number(value, decimals=1)
  named = lambda codes: _interactionName([factors[code].name for code in codes], translator) if codes else translator.text("report.anova.source.treatment")
  lines += [translator.text("report.randomBlocks.note"), ""]
  if result.relativeEfficiency is not None:
    lines += [translator.text("report.randomBlocks.incomplete", efficiency=translator.number(100.0 * result.relativeEfficiency, decimals=0)), ""]
  if result.transform is not Transform.none:
    lines += [translator.text("report.randomBlocks.onScale", scale=_scaleName(result.transform, result.transformOffset, translator)), ""]
  if result.leftOutPlots:
    lines += [translator.text("report.randomBlocks.leftOut", plots=", ".join(map(str, result.leftOutPlots))), ""]
  design = package.design
  sourceNames = {"block": "report.anova.source.block", "incompleteBlock": "report.anova.source.incompleteBlock", "row": "report.anova.source.row", "column": "report.anova.source.column",
                 "rowInReplicate": "report.anova.source.rowInReplicate", "columnInReplicate": "report.anova.source.columnInReplicate",
                 "error": "report.anova.source.error"}
  strips = {"mainPlot": design.mainPlotFactor, "subPlot": design.subPlotFactor}
  lines += _filledTable([translator.text("report.anova.column.source"), translator.text("report.randomBlocks.variance")], [
    [translator.text("report.randomBlocks.plotsOf", factor=factors[strips[one.source]].name) if one.source in strips else translator.text(sourceNames[one.source]), number(one.variance, 4)]
    for one in result.components], translator)
  lines.append("")
  lines += [f"| {' | '.join(translator.text(f'report.{key}') for key in ('anova.column.source', 'randomBlocks.numerator', 'randomBlocks.denominator', 'anova.column.fStatistic', 'anova.column.probability'))} |",
            "|---|---:|---:|---:|---:|"]
  lines += [f"| {cellText(named(one.factors))} | {translator.integer(one.numeratorDegreesOfFreedom)} | {freedom(one.denominatorDegreesOfFreedom)} | {number(one.fStatistic, 2)} "
            f"| {_probabilityCell(one.pValue, translator)} |" for one in result.tests]
  lines.append("")
  for held in result.means:
    lettered = all(one.group is not None for one in held.means)
    header = [translator.text(f"report.{key}") for key in ("means.column.treatment", "randomBlocks.mean", "contrasts.column.standardError", "anova.column.degreesOfFreedom")]
    if held.factors:
      header[0] = named(held.factors)
    lines += [f"| {' | '.join(map(cellText, header))} |" + (f" {translator.text('report.means.column.group')} |" if lettered else ""), "|---|---:|---:|---:|" + (":--:|" if lettered else "")]
    for one in held.means:
      if held.factors:
        label = ", ".join(next(level.name for level in factors[factor].levels if level.levelCode == code) for factor, code in zip(held.factors, one.codes))
      else:
        label = names[one.codes[0]]
      lines.append(f"| {cellText(label)} | {number(one.mean)} | {number(one.standardError)} | {freedom(one.degreesOfFreedom)} |" + (f" {one.group} |" if lettered else ""))
    lines.append("")
  if any(one.group is None for held in result.means for one in held.means):
    lettered = result.meanComparison not in ownTreatmentsOnly
    lines += [translator.text("report.means.tooManyGroups" if lettered else "report.randomBlocks.noLetters"), ""]
  return lines


def _overTimeSection(
  package: TrialPackage, layout: TrialLayout, observations, deviations, significanceLevel, meanComparison, missingPlots, blocks: BlockEffects, translator: Translator,
) -> list[str]:
  """Each rating taken more than once: over time, and the area under its curve."""
  lines = []
  for ratingCode, taken in seriesOf(package, observations).items():
    rating = package.ratingFor(taken[0].assessmentCode)
    lines += [f"## {translator.text('report.overTime.heading', rating=rating.name)}", ""]
    try:
      lines += _overTimeLines(analyzeOverTime(ratingCode, package, layout, observations, missingPlots, deviations), rating, package, taken, translator)
    except AnalysisError as error:
      lines += [translator.text("report.assessment.notAnalyzed", reason=_reasonSaid(error, translator)), ""]
    try:
      derived, areas = areaUnderCurve(ratingCode, package, layout, observations, deviations)
    except AnalysisError as error:
      lines += [translator.text("report.overTime.noArea", reason=str(error)), ""]
      continue
    [own] = derived.ratings
    derived = derived.model_copy(update={"ratings": [own.model_copy(update={"name": translator.text("report.overTime.areaName", rating=rating.name)})]})
    section, _ = _assessmentSection(
      derived.assessmentFor(areaCode(ratingCode)), derived, layout, areas, (), _Exclusions({}), significanceLevel, meanComparison, missingPlots, blocks, RankTests.ordinal, False, DoseResponse.none, CountModel.none, QuantalLink.none, SpatialMethod.none, translator)
    lines += section
  return lines


def _overTimeLines(result, rating, package: TrialPackage, taken, translator: Translator) -> list[str]:
  """The means of the treatments at each rating, as a table and as lines, and the analysis of variance over time."""
  places = [assessment.timing or (translator.date(assessment.date) if assessment.date else assessment.assessmentCode) for assessment in taken]
  names = {treatment.treatmentCode: treatment.name for treatment in package.treatments}
  unit = f" ({rating.unit})" if rating.unit else ""
  shown = lambda value: value if result.transform is Transform.none else backTransformMean(result.transform, value, result.transformOffset)
  means = [[shown(value) for value in one.means] for one in result.treatments]
  lines = [f"### {translator.text('report.overTime.means', unit=unit)}", "", f"| {translator.text('report.means.column.treatment')} | {' | '.join(map(cellText, places))} |",
           "|---|" + "---:|" * len(places)]
  lines += [f"| {cellText(names[one.treatmentCode])} | {' | '.join(translator.number(value, decimals=3) for value in row)} |" for one, row in zip(result.treatments, means)]
  lines.append("")
  if len(means) <= mostSeries:
    lines += _chartLines(LineChart(
      title=translator.text("report.overTime.heading", rating=rating.name), axisTitle=f"{rating.name}{unit}", caption=translator.text("report.overTime.caption"), decimals=3,
      places=places, series=[ChartSeries(label=one.treatmentCode, means=row) for one, row in zip(result.treatments, means)]))
  lines += [f"### {translator.text('report.overTime.anova')}", ""]
  if result.transform is not Transform.none:
    lines += [translator.text("report.overTime.onScale", scale=_scaleName(result.transform, result.transformOffset, translator)), ""]
  if result.leftOutPlots:
    lines += [translator.text("report.overTime.leftOut", plots=", ".join(map(str, result.leftOutPlots))), ""]
  header = [translator.text(f"report.anova.column.{column}") for column in ("source", "degreesOfFreedom", "sumOfSquares", "meanSquare", "fStatistic", "probability")]
  lines += [f"| {' | '.join(header)} | {translator.text('report.overTime.adjusted')} |", "|---|---:|---:|---:|---:|---:|---:|"]
  blocks = "row" if package.design.designType is DesignType.latinSquare else "block"
  strata = {}
  if result.mainPlotFactor is not None:
    factors = {factor.factorCode: factor.name for factor in package.factors}
    strata = _strataNames(factors[result.mainPlotFactor], factors[result.subPlotFactor], package.design.designType is DesignType.stripPlot, translator)
    strata |= {f"{name}ByTime": translator.text("report.overTime.source.byTime", source=label) for name, label in strata.items()}
  for row in result.table:
    named = {"block": translator.text(f"report.anova.source.{blocks}")} if row.source.startswith("block") else {}
    source = strata[row.source] if row.source in strata else translator.text(f"report.overTime.source.{row.source}", **named)
    lines.append(f"| {source} | {translator.integer(row.degreesOfFreedom)} | {translator.number(row.sumOfSquares, decimals=4)} | {translator.number(row.meanSquare, decimals=4)} "
                 f"| {translator.number(row.fStatistic, decimals=2)} | {_probabilityCell(row.pValue, translator)} | {_probabilityCell(row.adjustedPValue, translator)} |")
  if strata:
    epsilons = "; ".join(f"{strata[name]} {translator.number(value, decimals=3)}" for name, value in result.epsilons.items())
    return lines + ["", translator.text("report.overTime.noteStrata", epsilons=epsilons), ""] + (
      [translator.text("report.overTime.timeUntested"), ""] if package.design.designType is DesignType.stripPlot else [])
  return lines + ["", translator.text("report.overTime.note", epsilon=translator.number(result.epsilons["timeError"], decimals=3)), ""]


def _missingCellText(cell, designType: DesignType, translator: Translator) -> str:
  """One missing plot by number, treatment and, in blocks, block."""
  if designType is DesignType.crd:
    text = translator.text("report.missing.cellNoBlock", plot=str(cell.plotNumber), treatment=cell.treatmentCode)
  else:
    text = translator.text(
      "report.missing.cellInRow" if designType is DesignType.latinSquare else "report.missing.cell", plot=str(cell.plotNumber), treatment=cell.treatmentCode,
      block=translator.integer(cell.block),
    )
  if not cell.excludedBy:
    return text
  return translator.text(
    "report.missing.cellExcluded", cell=text, deviations=_deviationNumbers(cell.excludedBy, translator),
  )


def _lookedAtLines(assessmentCode: str, observations: Sequence[Observation], translator: Translator) -> list[str]:
  """The plots somebody looked at and found nothing to record: missing in the analysis, but not unvisited."""
  plots = sorted({one.plotNumber for one in observations if one.assessmentCode == assessmentCode and one.notAvailable})
  if not plots:
    return []
  return [translator.text("report.missing.lookedAt", plots=", ".join(translator.integer(number) for number in plots)), ""]


def _missingPlotLines(result: AnovaResult, translator: Translator) -> list[str]:
  """Which plots had no value and what the analysis did about them."""
  if not result.missingCells:
    return []
  plots = ", ".join(_missingCellText(cell, result.designType, translator) for cell in result.missingCells)
  if result.missingPlotPolicy is MissingPlotPolicy.leastSquares:
    return [translator.text("report.missing.leastSquares", plots=plots), ""]
  estimateHeader = (
    translator.text("report.missing.column.estimate") if result.transform is Transform.none
    else translator.text(
      "report.missing.column.estimateOnScale", scale=_scaleName(result.transform, result.transformOffset, translator),
    )
  )
  lines = [
    translator.text("report.missing.estimate", plots=plots),
    "",
    f"| {translator.text('report.missing.column.plot')} | {translator.text('report.means.column.treatment')} "
    f"| {translator.text('report.anova.source.block')} | {estimateHeader} |",
    "|---|---|---:|---:|",
    *(
      f"| {cell.plotNumber} | {cell.treatmentCode} | {translator.integer(cell.block)} "
      f"| {translator.number(cell.estimate, decimals=4)} |"
      for cell in result.missingCells
    ),
    "",
  ]
  if len(result.missingCells) == 1:
    lines += [translator.text("report.missing.closedForm"), ""]
  else:
    lines += [
      translator.text(
        "report.missing.iterated", cycles=translator.integer(result.estimation.cycles),
        tolerance=f"{result.estimation.tolerance:g}",
      ),
      "",
    ]
  return lines


def _sumsOfSquaresLines(result: AnovaResult, translator: Translator) -> list[str]:
  """Which sums of squares the table holds, when they are not those of a complete table."""
  if result.sumsOfSquares is SumsOfSquares.balanced:
    return []
  if result.sumsOfSquares is SumsOfSquares.completedTable:
    return [
      translator.text(
        "report.anova.completedTable", count=translator.integer(len(result.missingCells)),
        bias=translator.number(result.estimation.treatmentBias, decimals=4),
      ),
      "",
    ]
  key = {DesignType.crd: "report.anova.typeIIINoBlocks", DesignType.latinSquare: "report.anova.typeIIISquare", DesignType.alphaLattice: "report.anova.typeIIIIncomplete",
         DesignType.augmentedBlocks: "report.anova.typeIIIAugmented", DesignType.rowColumn: "report.anova.typeIIIRowColumn"}.get(
    result.designType, "report.anova.typeIIIBlocks")
  return [translator.text(key), ""]


def _checksSubsections(
  assessment, package, layout, observations, deviations, significanceLevel, meanComparison, missingPlots,
  translator: Translator,
) -> list[str]:
  """The untreated checks beside the plots: their level, and the comparisons the arrangement calls for."""
  code = assessment.assessmentCode
  arrangement = package.design.checkArrangement
  lines = [f"### {translator.text('report.checks.heading')}", ""]
  try:
    pairs = checkPairs(code, package, layout, observations, missingPlots, deviations)
  except AnalysisError as error:
    return lines + [translator.text("report.assessment.notAnalyzed", reason=_reasonSaid(error, translator)), ""]
  lines += [
    translator.text(f"report.checks.arrangement.{arrangement.value}"),
    "",
    _field(translator, "report.checks.checkMean", translator.number(
      sum(pair.check for pair in pairs) / len(pairs), decimals=3)),
    _field(translator, "report.checks.treatedMean", translator.number(
      sum(pair.treated for pair in pairs) / len(pairs), decimals=3)),
    "",
  ]
  if arrangement is CheckArrangement.adjacent:
    try:
      halves = analyzeHalves(code, package, layout, observations, deviations)
      sourceNames = {
        "block": translator.text("report.anova.source.block"),
        "mainPlot": translator.text("report.anova.source.treatment"),
        "mainPlotError": translator.text("report.splitPlot.source.mainPlotError"),
        "subPlot": translator.text("report.checks.source.half"),
        "interaction": translator.text("report.checks.source.treatmentByHalf"),
        "subPlotError": translator.text("report.splitPlot.source.subPlotError"),
        "total": translator.text("report.anova.source.total"),
      }
      lines += [f"#### {translator.text('report.checks.heading.halves')}", ""]
      lines += _anovaTable(halves.table, sourceNames, translator) + [""]
    except AnalysisError as error:
      lines += [translator.text("report.assessment.notAnalyzed", reason=_reasonSaid(error, translator)), ""]
  if arrangement is CheckArrangement.paired:
    try:
      comparisons = compareWithChecks(code, package, layout, observations, missingPlots, deviations)
      header = " | ".join(
        translator.text(f"report.checks.column.{column}")
        for column in ("treatment", "treated", "check", "difference", "t", "degreesOfFreedom", "probability")
      )
      lines += [f"#### {translator.text('report.checks.heading.paired')}", "", f"| {header} |",
                "|---|---:|---:|---:|---:|---:|---:|"]
      for comparison in comparisons:
        lines.append(
          f"| {comparison.treatmentCode} | {translator.number(comparison.treatedMean, decimals=3)} "
          f"| {translator.number(comparison.checkMean, decimals=3)} "
          f"| {translator.number(comparison.meanDifference, decimals=3)} "
          f"| {translator.number(comparison.tStatistic, decimals=2)} "
          f"| {translator.integer(comparison.degreesOfFreedom)} | {_probabilityCell(comparison.pValue, translator)} |"
        )
      lines.append("")
    except AnalysisError as error:
      lines += [translator.text("report.assessment.notAnalyzed", reason=_reasonSaid(error, translator)), ""]
  if assessment.efficacy is not None:
    lines += _efficacySubsection(
      assessment, package, layout, observations, deviations, significanceLevel, meanComparison, missingPlots,
      translator,
    )
  return lines


def _efficacySubsection(
  assessment, package, layout, observations, deviations, significanceLevel, meanComparison, missingPlots,
  translator: Translator, heading: str = "####",
) -> list[str]:
  method = translator.text(f"report.checks.efficacyMethod.{assessment.efficacy.method.value}")
  ofUntreated = assessment.efficacy.method is EfficacyMethod.percentOfUntreated
  lines = [f"{heading} {method if ofUntreated else translator.text('report.checks.heading.efficacy', method=method)}", ""]
  if package.design.checkArrangement is CheckArrangement.none:
    whole = package.design.designType in (DesignType.crd, DesignType.latinSquare)
    lines += [translator.text("report.checks.againstTreatmentOverall" if whole else "report.checks.againstTreatmentInBlock", treatment=next(
      treatment.treatmentCode for treatment in package.treatments if treatment.role is TreatmentRole.untreatedControl)), ""]
  try:
    result = analyzeEfficacy(assessment.assessmentCode, package, layout, observations, missingPlots, deviations)
  except AnalysisError as error:
    return lines + [translator.text("report.assessment.notAnalyzed", reason=_reasonSaid(error, translator)), ""]
  sourceNames = {
    row.source: translator.text(f"report.anova.source.{row.source}") for row in result.table
  }
  lines += _anovaTable(result.table, sourceNames, translator) + [""]
  lines += _treatmentMeansLines(
    result, package, significanceLevel, meanComparison, "", 1, translator,
    meanLabel=translator.text("report.checks.column.percentOfUntreated" if ofUntreated else "report.checks.column.efficacy"), heading=f"{heading}#",
  )
  return lines


def _strataNames(mainName: str, subName: str, strips: bool, translator: Translator) -> dict[str, str]:
  """What the lines of a split or strip plot's analysis are called."""
  return {
    "block": translator.text("report.anova.source.block"),
    "mainPlot": mainName,
    "mainPlotError": translator.text("report.stripPlot.source.alongError" if strips else "report.splitPlot.source.mainPlotError"),
    "subPlot": subName,
    "interaction": translator.text("report.splitPlot.source.interaction", main=mainName, sub=subName),
    "subPlotError": translator.text("report.stripPlot.source.acrossError" if strips else "report.splitPlot.source.subPlotError"),
    "interactionError": translator.text("report.stripPlot.source.interactionError"),
    "total": translator.text("report.anova.source.total"),
  }


def _splitPlotSubsections(
  assessmentCode, rating, package, layout, observations, deviations, significanceLevel, meanComparison, missingPlots,
  translator: Translator,
) -> tuple[list[str], SplitPlotResult | None]:
  """The split-plot ANOVA, each factor's separated means, and the cell means, with the result they are of."""
  try:
    result = analyzeSplitPlot(assessmentCode, package, layout, observations, deviations, missingPlots)
  except AnalysisError as error:
    return [translator.text("report.assessment.notAnalyzed", reason=_reasonSaid(error, translator)), ""], None
  factors = {factor.factorCode: factor for factor in package.factors}
  mainName, subName = factors[result.mainPlotFactor].name, factors[result.subPlotFactor].name
  unit = f" ({rating.unit})" if rating.unit else ""
  alpha = _alphaText(significanceLevel, translator)
  strips = result.designType is DesignType.stripPlot
  sourceNames = _strataNames(mainName, subName, strips, translator)
  lines = [f"### {translator.text('report.heading.anova')}", ""]
  if result.transform is not Transform.none:
    lines += [translator.text("report.anova.transformedScale", scale=_scaleName(result.transform, result.transformOffset, translator)), ""]
  lines += _missingPlotLines(result, translator)
  if result.missingCells:
    lines += [translator.text("report.splitPlot.typeIII"), ""]
  lines += _anovaTable(result.table, sourceNames, translator)
  lines += [
    "",
    *_grandMeanLines(result, unit, translator, adjusted=bool(result.missingCells)),
    _field(translator, "report.splitPlot.cvAlong" if strips else "report.splitPlot.cvMain",
           _variationText(result.mainPlotCoefficientOfVariation, translator)),
    _field(translator, "report.splitPlot.cvAcross" if strips else "report.splitPlot.cvSub",
           _variationText(result.subPlotCoefficientOfVariation, translator)),
    *([_field(translator, "report.splitPlot.cvInteraction", _variationText(result.interactionCoefficientOfVariation, translator))] if strips else []),
    "",
  ]
  for code, source in ((result.mainPlotFactor, "mainPlot"), (result.subPlotFactor, "subPlot")):
    lines += _factorMeans(
      result, factors[code], separateFactorMeans(result, code, significanceLevel, meanComparison),
      next(row for row in result.table if row.source == source).pValue, unit, alpha, translator)
  levelsOf = {treatment.treatmentCode: treatment.factorLevels for treatment in package.treatments}
  means = {
    (levelsOf[mean.treatmentCode][result.mainPlotFactor], levelsOf[mean.treatmentCode][result.subPlotFactor]): mean.mean
    for mean in result.treatmentMeans
  }
  lines += _combinationMeans(
    result, factors[result.mainPlotFactor], factors[result.subPlotFactor], means,
    splitPlotInteractionComparisons(result, means, significanceLevel, meanComparison), alpha, translator)
  lines += _contrastLines(result, package, significanceLevel, unit, translator)
  lines += _assumptionsSubsection(
    assessmentCode, package, layout, observations, deviations, significanceLevel, translator, missingPlots,
  )
  return lines, result


def _factorMeans(
  result, factor: Factor, separation: FactorSeparation, pValue: float | None, unit: str, alpha: str, translator: Translator,
) -> list[str]:
  """One factor's level means with their letters, and their chart."""
  significance = translator.text(
    "report.means.significant" if separation.factorSignificant else "report.means.notSignificant"
  )
  names = {level.levelCode: level.name for level in factor.levels}
  meanHeader = translator.text(
    "report.means.column.mean" if result.transform is Transform.none else "report.means.column.meanOriginalScale", unit=unit)
  hsd = separation.methodKey != methodKeyFor(MeanComparison.protectedLSD) and separation.methodKey != methodKeyFor(MeanComparison.lsd)
  comparison = MeanComparison.tukeyHSD if hsd else MeanComparison.lsd
  critical = separation.criticalDifference
  difference = _field(translator, _differenceKey(comparison), translator.text("report.twoFactor.differsByPair") if critical is None
                      else translator.number(critical, decimals=3), alpha=alpha)
  lettered = separation.groups[0].group is not None
  return [
    f"### {translator.text('report.splitPlot.heading.factorMeans', factor=factor.name)}",
    "",
    translator.text(
      "report.splitPlot.separation", method=translator.text(separation.methodKey), alpha=alpha,
      significance=significance, probability=_probabilityStatement(pValue, translator),
    ),
    "",
    f"| {translator.text('report.splitPlot.column.level')} | {meanHeader} |" + (f" {translator.text('report.means.column.group')} |" if lettered else ""),
    "|---|---:|" + (":--:|" if lettered else ""),
    *(
      f"| {cellText(names[group.levelCode])} "
      f"| {translator.number(backTransformMean(result.transform, group.mean, result.transformOffset), decimals=3)} |" + (f" {group.group} |" if lettered else "")
      for group in separation.groups
    ),
    "",
    *([] if lettered else [translator.text("report.means.tooManyGroups"), ""]),
    difference,
    "",
    *_chartLines(_meansChart(
      translator.text("report.chart.factorMeans", factor=factor.name), meanHeader,
      [(names[group.levelCode], group.mean, group.standardError, group.group) for group in separation.groups],
      result.transform, result.transformOffset, 3, translator.text("report.chart.letters"), translator,
    )),
  ]


def _combinationMeans(
  result, first: Factor, second: Factor, means: dict[tuple[str, str], float], comparisons: InteractionComparisons,
  alpha: str, translator: Translator,
) -> list[str]:
  """The means of two factors' combinations, with letters along each row, and the differences they must exceed."""
  words = {"first": first.name, "second": second.name}
  lines = [
    f"### {translator.text('report.splitPlot.heading.cellMeans', main=first.name, sub=second.name)}",
    "",
    f"| {first.factorCode} | " + " | ".join(cellText(level.name) for level in second.levels) + " |",
    "|---|" + "---:|" * len(second.levels),
  ]
  for row in first.levels:
    letters = comparisons.letters.get(row.levelCode, {})
    cells = (
      translator.number(backTransformMean(result.transform, means[(row.levelCode, level.levelCode)], result.transformOffset), decimals=3)
      + (f" {letters[level.levelCode]}" if letters.get(level.levelCode) else "")
      for level in second.levels
    )
    lines.append(f"| {cellText(row.name)} | " + " | ".join(cells) + " |")
  name = translator.text(
    "report.difference.hsd" if comparisons.methodKey == methodKeyFor(MeanComparison.tukeyHSD) else "report.difference.lsd")
  lines += [
    "",
    translator.text("report.twoFactor.lettersNote", method=translator.text(comparisons.methodKey), **words)
    if comparisons.letters else translator.text("report.twoFactor.noLettersNote", **words),
    "",
  ]
  for key, critical in (("secondWithinFirst", comparisons.secondWithinFirst), ("firstWithinSecond", comparisons.firstWithinSecond)):
    lines.append(_field(
      translator, f"report.twoFactor.{key}",
      translator.text("report.twoFactor.differsByPair") if critical is None else translator.number(critical.difference, decimals=3),
      name=name, alpha=alpha, **words))
  lines.append("")
  chart = interactionChart(
    translator.text("report.chart.interaction", first=first.name, second=second.name),
    translator.text("report.means.column.mean" if result.transform is Transform.none else "report.means.column.meanOriginalScale", unit=""),
    [level.name for level in first.levels], [level.name for level in second.levels],
    [[backTransformMean(result.transform, means[(row.levelCode, column.levelCode)], result.transformOffset) for column in second.levels]
     for row in first.levels],
    None if result.transform is not Transform.none else (
      comparisons.firstWithinSecond and comparisons.firstWithinSecond.difference, comparisons.secondWithinFirst and comparisons.secondWithinFirst.difference),
    name, alpha, translator)
  return lines + ([] if chart is None else _chartLines(chart))


def interactionChart(
  title: str, axisTitle: str, rows: list[str], columns: list[str], means: list[list[float]],
  differences: tuple[float | None, float | None] | None, differenceName: str, alpha: str, translator: Translator,
) -> LineChart | None:
  """A two-way table as lines: along its longer side, a line for each entry of the shorter; None where that is too many lines.

  `differences` are the least significant differences between two rows in one column and between two columns in one row.
  """
  overColumns = len(columns) >= len(rows)
  names, places = (rows, columns) if overColumns else (columns, rows)
  if len(names) > mostSeries:
    return None
  lines = means if overColumns else [list(column) for column in zip(*means)]
  difference = None if differences is None else differences[0 if overColumns else 1]
  caption = translator.text("report.chart.interactionCaption") + (
    "" if difference is None else " " + translator.text("report.chart.interactionDifference", name=differenceName, alpha=alpha))
  return LineChart(title=title, axisTitle=axisTitle, caption=caption, decimals=3, places=places, difference=difference, differenceLabel=differenceName,
                   series=[ChartSeries(label=name, means=line) for name, line in zip(names, lines)])


def _interactionName(names: list[str], translator: Translator) -> str:
  joined = names[0]
  for name in names[1:]:
    joined = translator.text("report.splitPlot.source.interaction", main=joined, sub=name)
  return joined


def _factorialSubsections(
  assessmentCode, rating, package, layout, observations, deviations, significanceLevel, meanComparison, missingPlots,
  translator: Translator,
) -> list[str]:
  """The treatment line of a factorial split into its factors and their interactions, and the means of each."""
  heading = [f"### {translator.text('report.factorial.heading')}", ""]
  try:
    result = analyzeFactorial(assessmentCode, package, layout, observations, missingPlots, deviations)
  except AnalysisError as error:
    return heading + [translator.text("report.assessment.notAnalyzed", reason=_reasonSaid(error, translator)), ""]
  factors = {factor.factorCode: factor for factor in package.factors}
  unit = f" ({rating.unit})" if rating.unit else ""
  alpha = _alphaText(significanceLevel, translator)
  lines = heading
  if result.missingCells:
    lines += [translator.text("report.factorial.typeIII"), ""]
  sourceNames = {source: translator.text(f"report.anova.source.{source}") for source in ("block", "error", "total")}
  lines += _anovaTable(
    result.table, sourceNames, translator,
    lambda row: _interactionName([factors[code].name for code in row.factors], translator) if row.factors else None) + [""]
  for code in result.factors:
    lines += _factorMeans(
      result, factors[code], separateFactorialMeans(result, code, significanceLevel, meanComparison),
      result.rowOf(code).pValue, unit, alpha, translator)
  shown = 0
  for first, second in combinations(result.factors, 2):
    comparisons = factorialInteractionComparisons(result, first, second, significanceLevel, meanComparison)
    if len(result.factors) > 2 and not comparisons.interactionSignificant:
      continue
    shown += 1
    means = {tuple(mean.levelCodes): mean.mean for mean in result.meansOf(first, second).means}
    lines += _combinationMeans(result, factors[first], factors[second], means, comparisons, alpha, translator)
  if not shown:
    lines += [translator.text("report.factorial.noPairs"), ""]
  for row in result.table:
    if len(row.factors) > 2 and row.pValue is not None and row.pValue <= significanceLevel:
      name = _interactionName([factors[code].name for code in row.factors], translator)
      lines += [translator.text("report.factorial.higherOrder", interaction=name), ""]
  return lines


def _anovaTable(
  table, sourceNames: dict[str, str], translator: Translator, nameOf: Callable[[object], str | None] = lambda row: None,
) -> list[str]:
  header = " | ".join(
    translator.text(f"report.anova.column.{column}")
    for column in ("source", "degreesOfFreedom", "sumOfSquares", "meanSquare", "fStatistic", "probability")
  )
  lines = [f"| {header} |", "|---|---:|---:|---:|---:|---:|"]
  for row in table:
    lines.append(
      f"| {cellText(nameOf(row) or sourceNames[row.source])} "
      f"| {translator.integer(row.degreesOfFreedom)} "
      f"| {translator.number(row.sumOfSquares, decimals=4)} "
      f"| {translator.number(row.meanSquare, decimals=4)} "
      f"| {translator.number(row.fStatistic, decimals=2)} "
      f"| {_probabilityCell(row.pValue, translator)} |"
    )
  return lines


def _assumptionsSubsection(
  assessmentCode, package, layout, observations, deviations, significanceLevel, translator: Translator, missingPlots: MissingPlotPolicy,
) -> list[str]:
  assumptions = assessAssumptions(
    assessmentCode, package, layout, observations, significanceLevel, missingPlots, deviations, _equalVariance.get(),
  )
  lines = [
    f"### {translator.text('report.heading.assumptions')}",
    "",
    translator.text("report.assumptions.note", alpha=_alphaText(significanceLevel, translator)),
    "",
    *(
      _diagnosticLine(outcome, translator)
      for outcome in (
        assumptions.equalVariance, assumptions.nonAdditivity, assumptions.mainPlotNormality, assumptions.normality,
      )
      if outcome is not None
    ),
    "",
    translator.text(assumptions.residualsNoteKey),
    "",
    translator.text(assumptions.varianceNoteKey),
    "",
  ]
  if assumptions.recommendationKey:
    if assumptions.recommendationTransform is not None:
      detail = translator.text(
        assumptions.recommendationKey,
        kind=assumptions.recommendationKind.value,
        transform=assumptions.recommendationTransform.value,
      )
    else:
      detail = translator.text(assumptions.recommendationKey)
    lines.append(translator.text("report.assumptions.recommendation", recommendation=detail))
    lines.append("")
  return lines


def _diagnosticLine(outcome, translator: Translator) -> str:
  """Render one assumption check in the reader's locale."""
  if not outcome.computed:
    return _field(
      translator, outcome.nameKey,
      translator.text(outcome.notComputedKey, **outcome.notComputedDetail),
    )
  if outcome.statisticName == "F":
    statistic = (
      f"F({translator.integer(outcome.numeratorDegreesOfFreedom)}, "
      f"{translator.integer(outcome.denominatorDegreesOfFreedom)}) "
      f"= {translator.number(outcome.statistic, decimals=2)}"
    )
  elif outcome.numeratorDegreesOfFreedom is not None:
    statistic = (
      f"{outcome.statisticName}({translator.integer(outcome.numeratorDegreesOfFreedom)}) "
      f"= {translator.number(outcome.statistic, decimals=4)}"
    )
  else:
    statistic = f"{outcome.statisticName} = {translator.number(outcome.statistic, decimals=4)}"
  reading = translator.text(
    "diagnostic.reading",
    verdict=translator.text(outcome.readingKey),
    probability=_probabilityStatement(outcome.pValue, translator),
  )
  line = translator.text(
    "diagnostic.line", name=translator.text(outcome.nameKey), statistic=statistic, reading=reading
  )
  return f"- {line}"


def _missingPlotRecord(result: AnovaResult, translator: Translator) -> str:
  """One assessment's missing plots and how each was handled, for the reproducibility block."""
  cells = [_missingCellText(cell, result.designType, translator) for cell in result.missingCells]
  if result.missingPlotPolicy is MissingPlotPolicy.leastSquares:
    return translator.text(
      "report.reproducibility.missingLeastSquares", assessment=result.assessmentCode, plots=", ".join(cells),
    )
  estimated = ", ".join(
    translator.text("report.missing.cellEstimated", cell=text, estimate=translator.number(cell.estimate, decimals=4))
    for text, cell in zip(cells, result.missingCells)
  )
  return translator.text(
    "report.reproducibility.missingEstimate", assessment=result.assessmentCode,
    cycles=translator.integer(result.estimation.cycles), tolerance=f"{result.estimation.tolerance:g}",
    bias=translator.number(result.estimation.treatmentBias, decimals=4), plots=estimated,
  )


def _excludedValuesRecord(excludedValues: dict[str, _Exclusions], translator: Translator) -> str:
  """Which plots' values the deviations in force kept out of each assessment's analysis."""
  records = []
  for assessmentCode, exclusions in excludedValues.items():
    if exclusions.undetermined is not None:
      records.append(translator.text("report.reproducibility.excludedUndetermined", assessment=assessmentCode))
    elif exclusions.byPlot:
      records.append(translator.text(
        "report.reproducibility.excludedInAssessment", assessment=assessmentCode, plots=", ".join(
          translator.text(
            "report.reproducibility.excludedPlot", plot=str(plotNumber),
            deviations=_deviationNumbers(exclusions.byPlot[plotNumber], translator),
          )
          for plotNumber in sorted(exclusions.byPlot)
        ),
      ))
  return "; ".join(records) or translator.text("report.reproducibility.noneExcluded")


def _reproducibilitySection(
  package, layout, observations, deviations, significanceLevel, meanComparison, translator: Translator, settingsUsed,
  missingPlots: MissingPlotPolicy, withMissingPlots: list[AnovaResult], excludedValues: dict[str, _Exclusions],
  deposits: Sequence[DepositRecord] = (),
) -> list[str]:
  test = translator.text(methodKeyFor(meanComparison))
  if package.factors and meanComparison in ownTreatmentsOnly:
    factorTest = translator.text(methodKeyFor(MeanComparison.protectedLSD))
    test = factorTest if package.design.designType.hasStrata else translator.text(
      "report.reproducibility.factorTest", test=test, factorTest=factorTest)
  methodKey = {
    DesignType.splitPlot: "report.reproducibility.splitPlotMethodValue",
    DesignType.crd: "report.reproducibility.crdMethodValue",
    DesignType.latinSquare: "report.reproducibility.latinSquareMethodValue",
    DesignType.stripPlot: "report.reproducibility.stripPlotMethodValue",
    DesignType.alphaLattice: "report.reproducibility.alphaLatticeMethodValue",
    DesignType.augmentedBlocks: "report.reproducibility.augmentedMethodValue",
    DesignType.rowColumn: "report.reproducibility.rowColumnMethodValue",
    DesignType.partiallyReplicated: "report.reproducibility.partiallyReplicatedMethodValue",
  }.get(package.design.designType, "report.reproducibility.methodValue")
  method = translator.text(
    methodKey,
    test=test,
    alpha=_alphaText(significanceLevel, translator),
  )
  design = package.design
  lines = [
    f"## {translator.text('report.heading.reproducibility')}",
    "",
    _field(translator, "report.reproducibility.method", method),
    _field(
      translator, "report.reproducibility.randomizationMethod", design.randomizationMethod.value
    ),
  ]
  if design.randomizationSeed is not None:
    lines.append(
      _field(
        translator, "report.reproducibility.seed", translator.integer(design.randomizationSeed)
      )
    )
  transformed = [
    f"{rating.ratingCode} = {rating.transform.value}" + (f"(x + {rating.transformOffset:g})" if rating.transformOffset else "")
    for rating in package.ratings
    if rating.transform is not Transform.none
  ]
  if transformed:
    lines.append(_field(translator, "report.reproducibility.transforms", ", ".join(transformed)))
  lines.append(_field(translator, "report.reproducibility.missingPlots", "; ".join(
    [translator.text("report.reproducibility.missingPolicy", policy=missingPlots.value)]
    + [_missingPlotRecord(result, translator) for result in withMissingPlots]
  )))
  lines.append(_field(
    translator, "report.reproducibility.excludedValues", _excludedValuesRecord(excludedValues, translator),
  ))
  if settingsUsed:
    lines.append(_field(translator, "report.reproducibility.settings", "; ".join(
      f"{setting.key} = {jsonValue(setting.key, setting.value)} "
      f"({_settingSource(setting.source, translator)})"
      for setting in settingsUsed
    )))
  lines.append(
    _field(
      translator, "report.reproducibility.inputHash", inputHash(package, layout, observations, deviations)
    )
  )
  for one in deposits:
    lines.append(_field(translator, "report.reproducibility.doi", f"{one.doi} ({one.recordURL})"))
  lines.append(
    "- "
    + translator.text(
      "report.reproducibility.versions",
      openfurrow=softwareVersion,
      numpy=numpy.__version__,
      python=platform.python_version(),
    )
  )
  lines.append("")
  return lines


def _treatmentMeansLines(
  result, package, significanceLevel, meanComparison, unit: str, decimals: int, translator: Translator,
  meanLabel: str | None = None, heading: str = "###", intervals: bool = False,
) -> list[str]:
  """The treatment means after an ANOVA: lettered groups, or each against the check by Dunnett."""
  alpha = _alphaText(significanceLevel, translator)
  treatmentRow = next(row for row in result.table if row.source == "treatment")
  adjusted = result.meansAreAdjusted
  transformed = result.transform is not Transform.none
  meanHeaderKey = {
    (False, False): "report.means.column.mean",
    (False, True): "report.means.column.meanOriginalScale",
    (True, False): "report.means.column.adjustedMean",
    (True, True): "report.means.column.adjustedMeanOriginalScale",
  }[(adjusted, transformed)]
  meanHeader = meanLabel if meanLabel is not None else translator.text(meanHeaderKey, unit=unit)
  errorHeader = translator.text(
    "report.means.column.standardErrorAnalysed" if transformed else "report.means.column.standardError"
  )
  plotsOf = {mean.treatmentCode: mean.observationCount for mean in result.treatmentMeans}
  lines = [f"{heading} {translator.text('report.heading.treatmentMeans')}", ""]

  def shown(mean: float) -> str:
    return translator.number(backTransformMean(result.transform, mean, result.transformOffset), decimals=decimals)

  def figure(value: float) -> str:
    return translator.number(value, decimals=decimals)

  names = {treatment.treatmentCode: treatment.name for treatment in package.treatments}
  named = any(name != code for code, name in names.items())

  indexOf = {mean.treatmentCode: index for index, mean in enumerate(result.treatmentMeans)}
  spread = tCriticalValue(significanceLevel / 2, result.errorDegreesOfFreedom) if intervals else 0.0

  def interval(treatmentCode: str, mean: float) -> str:
    """The mean's confidence interval at the trial's level, back-transformed with the mean where it was transformed."""
    reach = spread * meanStandardError(result, indexOf[treatmentCode])
    return f"| {shown(mean - reach)} | {shown(mean + reach)} "

  def meanCells(treatmentCode: str, mean: float, standardError: float) -> str:
    treatment = f"{treatmentCode} | {cellText(names[treatmentCode])}" if named else treatmentCode
    held = f"| {treatment} | {shown(mean)} "
    if adjusted:
      held += f"| {translator.integer(plotsOf[treatmentCode])} | {figure(standardError)} "
    return held + (interval(treatmentCode, mean) if intervals else "")

  nameHeader = f"| {translator.text('report.ratings.column.name')} " if named else ""
  meanHeaders = f"| {translator.text('report.means.column.treatment')} {nameHeader}| {meanHeader} " + (
    f"| {translator.text('report.means.column.plots')} | {errorHeader} " if adjusted else ""
  ) + (f"| {translator.text('report.means.column.lower', level=_levelText(significanceLevel, translator))} "
       f"| {translator.text('report.means.column.upper')} " if intervals else "")
  meanAlignment = "|---|" + ("---|" if named else "") + "---:|" + ("---:|---:|" if adjusted else "") + ("---:|---:|" if intervals else "")

  def differenceByItem(differences: list[float]) -> str:
    return translator.text("report.value.range", low=figure(min(differences)), high=figure(max(differences)))

  if meanComparison is MeanComparison.dunnett:
    try:
      comparison = compareWithControl(result, package, significanceLevel, _dunnettCheck.get())
    except AnalysisError as error:
      return lines + [translator.text("report.assessment.notAnalyzed", reason=_reasonSaid(error, translator)), ""]
    significance = translator.text(
      "report.means.significant" if treatmentRow.pValue is not None and treatmentRow.pValue <= significanceLevel
      else "report.means.notSignificant"
    )
    differenceKey = (
      "report.dunnett.column.differenceAnalysed" if transformed else "report.dunnett.column.difference"
    )
    byTreatment = comparison.criticalDifference is None
    absent = translator.text("report.value.absent")
    lines += [
      translator.text(
        "report.dunnett.separation", check=comparison.checkCode, alpha=alpha, significance=significance,
        probability=_probabilityStatement(treatmentRow.pValue, translator),
      ),
      "",
      meanHeaders
      + f"| {translator.text(differenceKey, check=comparison.checkCode)} "
      + (
        f"| {translator.text('report.dunnett.column.standardError')} "
        f"| {translator.text('report.pairs.column.criticalDifference')} " if byTreatment else ""
      )
      + f"| {translator.text('report.dunnett.column.different', check=comparison.checkCode)} |",
      meanAlignment + "---:|" + ("---:|---:|" if byTreatment else "") + ":--:|",
      meanCells(comparison.checkCode, comparison.checkMean, comparison.checkStandardError)
      + f"| {absent} " + (f"| {absent} | {absent} " if byTreatment else "") + f"| {absent} |",
      *(
        meanCells(row.treatmentCode, row.mean, row.meanStandardError)
        + f"| {figure(row.difference)} "
        + (
          f"| {figure(row.differenceStandardError)} "
          f"| {translator.number(row.criticalDifference, decimals=decimals + 1)} " if byTreatment else ""
        )
        + f"| {translator.text('report.value.yes' if row.significant else 'report.value.no')} |"
        for row in comparison.comparisons
      ),
      "",
    ]
    if byTreatment:
      differences = [row.criticalDifference for row in comparison.comparisons]
      lines.append(_field(
        translator, "report.means.dunnettDifferenceByTreatment",
        translator.text(
          "report.value.range", low=translator.number(min(differences), decimals=decimals + 1),
          high=translator.number(max(differences), decimals=decimals + 1),
        ),
        alpha=alpha,
      ))
    else:
      lines.append(_field(translator, "report.means.dunnettDifference",
                          translator.number(comparison.criticalDifference, decimals=decimals + 1), alpha=alpha))
    lines.append("")
    means = [(comparison.checkCode, comparison.checkMean, comparison.checkStandardError, None)] + [
      (row.treatmentCode, row.mean, row.meanStandardError, None) for row in comparison.comparisons
    ]
    return lines + _chartLines(_meansChart(
      translator.text("report.chart.treatmentMeans", mean=meanHeader), meanHeader, means,
      result.transform, result.transformOffset, decimals,
      translator.text("report.chart.againstCheck", check=comparison.checkCode), translator,
    ))

  try:
    separation = separateMeans(result, significanceLevel=significanceLevel, meanComparison=meanComparison)
  except AnalysisError as error:
    return lines + [translator.text("report.assessment.notAnalyzed", reason=_reasonSaid(error, translator)), ""]
  significance = translator.text(
    "report.means.significant" if separation.treatmentSignificant else "report.means.notSignificant"
  )
  byPair = separation.criticalDifference is None
  lettered = separation.groups[0].group is not None
  lines += [
    translator.text(
      "report.means.separation", method=translator.text(separation.methodKey), alpha=alpha,
      significance=significance, probability=_probabilityStatement(treatmentRow.pValue, translator),
    ),
    "",
    meanHeaders + (f"| {translator.text('report.means.column.group')} |" if lettered else "|"),
    meanAlignment + (":--:|" if lettered else ""),
    *(
      meanCells(group.treatmentCode, group.mean, group.standardError) + (f"| {group.group} |" if lettered else "|")
      for group in separation.groups
    ),
    "",
    *([] if lettered else [translator.text("report.means.tooManyGroups"), ""]),
  ]
  if transformed:
    lines += [
      translator.text("report.means.backTransformNote", scale=_scaleName(result.transform, result.transformOffset, translator)),
      "",
    ]
  if separation.criticalRanges is not None:
    lines += [
      f"| {translator.text('report.ranges.spanned')} | {' | '.join(translator.integer(index) for index in range(2, len(separation.groups) + 1))} |",
      "|---|" + "---:|" * len(separation.criticalRanges),
      f"| {translator.text('report.ranges.critical', alpha=alpha)} | {' | '.join(figure(value) for value in separation.criticalRanges)} |", "",
      translator.text("report.ranges.note"),
    ]
  elif byPair:
    lines.append(_field(
      translator, _differenceKey(meanComparison, byPair=True),
      differenceByItem([pair.criticalDifference for pair in separation.comparisons]), alpha=alpha,
    ))
  else:
    lines.append(_field(translator, _differenceKey(meanComparison, byPair=False),
                        figure(separation.criticalDifference), alpha=alpha))
  if meanComparison is MeanComparison.protectedLSD and not separation.treatmentSignificant:
    lines.append(f"- {translator.text('report.means.notSeparated')}")
  lines.append("")
  if byPair and separation.criticalRanges is None:
    differenceHeader = translator.text(
      "report.pairs.column.differenceAnalysed" if transformed else "report.pairs.column.difference"
    )
    lines += [
      f"{heading}# {translator.text('report.heading.pairs')}",
      "",
      translator.text("report.pairs.note" if result.missingCells else "report.pairs.noteAdjusted"),
      "",
    ]
    if meanComparison is MeanComparison.tukeyHSD and result.designType is not DesignType.crd:
      lines += [translator.text("report.pairs.tukeyKramerInBlocks"), ""]
    if meanComparison in multipleRange:
      lines += [translator.text("report.ranges.note") + " " + translator.text("report.ranges.kramer"), ""]
    if len(separation.comparisons) > mostPairsListed and meanComparison not in multipleRange:
      lines += _pairsByDifference(separation, meanComparison, figure, errorHeader, translator)
    else:
      lines += [
        f"| {translator.text('report.pairs.column.pair')} | {differenceHeader} | {errorHeader} "
        f"| {translator.text('report.pairs.column.criticalDifference')} | {translator.text('report.pairs.column.different')} |",
        "|---|---:|---:|---:|:--:|",
        *(
          f"| {pair.firstTreatmentCode} - {pair.secondTreatmentCode} | {figure(pair.difference)} "
          f"| {figure(pair.standardError)} | {figure(pair.criticalDifference)} "
          f"| {translator.text('report.value.yes' if pair.significant else 'report.value.no')} |"
          for pair in separation.comparisons
        ),
        "",
      ]
  return lines + _chartLines(_meansChart(
    translator.text("report.chart.treatmentMeans", mean=meanHeader), meanHeader,
    [(group.treatmentCode, group.mean, group.standardError, group.group) for group in separation.groups],
    result.transform, result.transformOffset, decimals, translator.text("report.chart.letters"), translator,
  ))


def _pairsByDifference(separation, meanComparison: MeanComparison, figure, errorHeader: str, translator: Translator) -> list[str]:
  """The critical differences of many pairs: each figure once, with the pairs it holds for."""
  held: dict[tuple[str, str], list] = {}
  for pair in separation.comparisons:
    held.setdefault((figure(pair.criticalDifference), figure(pair.standardError)), []).append(pair)
  usual = max(held, key=lambda key: len(held[key]))
  everyone = {group.treatmentCode for group in separation.groups}

  def said(pairs: list) -> str:
    left, told = [(pair.firstTreatmentCode, pair.secondTreatmentCode) for pair in pairs], []
    for code in sorted(everyone):
      if sum(1 for pair in left if code in pair) == len(everyone) - 1:
        told.append(translator.text("report.pairs.withEveryOther", treatment=code))
        left = [pair for pair in left if code not in pair]
    return ", ".join([*told, *(f"{first} - {second}" for first, second in left)])

  rows = [[figures[0], figures[1], translator.text("report.pairs.allOthers") if figures == usual and len(held) > 1 else said(pairs)]
          for figures, pairs in sorted(held.items(), key=lambda item: (item[0] != usual, item[0]))]
  separated = separation.treatmentSignificant or meanComparison is not MeanComparison.protectedLSD
  return [
    *([translator.text("report.pairs.different"), ""] if separated else []),
    f"| {translator.text('report.pairs.column.criticalDifference')} | {errorHeader} | {translator.text('report.pairs.column.pair')} |", "|---:|---:|---|",
    *(f"| {' | '.join(row)} |" for row in rows), "",
  ]


def _subsampleLines(assessment, package, observations, translator: Translator) -> list[str]:
  """How the plot values come from the subsamples, and the plots short of some."""
  subsamples = assessment.subsamples
  if subsamples is None:
    return []
  lines = [translator.text(f"report.subsamples.{subsamples.rule.value}", count=translator.integer(subsamples.count)), ""]
  short = missingSubsamples(assessment.assessmentCode, package, observations)
  if short and subsamples.rule is SubsampleRule.mean:
    plots = ", ".join(
      translator.text("report.subsamples.plotShort", plot=str(plot), missing=translator.integer(missing))
      for plot, missing in short.items()
    )
    lines += [translator.text("report.subsamples.short", plots=plots), ""]
  return lines


def _settingSource(source: str, translator: Translator) -> str:
  kind, _, name = source.partition(":")
  if kind == "place":
    return translator.text("report.settings.source.place", name=name)
  return translator.text(f"report.settings.source.{kind}")


def _excludedCheckLines(assessment, package, layout, observations, exclusions: _Exclusions, translator: Translator) -> list[str]:
  """A note that the untreated check is left out of the analysis, with its mean as recorded."""
  if assessment.untreatedCheck is UntreatedCheck.included:
    return []
  check = next(t.treatmentCode for t in package.treatments if t.role is TreatmentRole.untreatedControl)
  plots = {plot.plotNumber for plot in layout.plots if plot.treatmentCode == check}
  derived = plotValues(assessment.assessmentCode, package, observations, exclusions.byPlot)
  values = [derived[plot] for plot in plots if derived.get(plot) is not None]
  mean = (
    translator.number(sum(values) / len(values), decimals=3) if len(values) == len(plots)
    else translator.text("report.value.absent")
  )
  return [translator.text("report.check.excluded", check=check, mean=mean), ""]


def _levelText(significanceLevel: float, translator: Translator) -> str:
  """The confidence a level leaves, as a percentage: 0.05 is 95."""
  return translator.number(100 * (1 - significanceLevel), decimals=_authoredDecimals(round(100 * (1 - significanceLevel), 6)))


def _reasonSaid(error, translator: Translator) -> str:
  """Why an assessment was not analysed, in the report's own language where the refusal carries a phrase."""
  phrase = getattr(error, "phrase", None)
  return str(error) if phrase is None else phrase.said(translator)


def _alphaText(significanceLevel: float, translator: Translator) -> str:
  """A significance level with the decimals it was given, two at least."""
  return translator.number(significanceLevel, decimals=max(2, _authoredDecimals(significanceLevel)))


def _grandMeanLines(result, unit: str, translator: Translator, adjusted: bool = False) -> list[str]:
  """The grand mean on the scale it was computed on, and after a transform on the original scale too."""
  mean = translator.number(result.grandMean, decimals=3)
  if result.transform is Transform.none:
    return [_field(translator, "report.anova.adjustedGrandMean" if adjusted else "report.anova.grandMean", f"{mean}{unit}")]
  back = translator.number(backTransformMean(result.transform, result.grandMean, result.transformOffset), decimals=3)
  return [
    _field(translator, "report.anova.grandMeanOnScale", mean, scale=_scaleName(result.transform, result.transformOffset, translator)),
    _field(translator, "report.anova.grandMeanBack", f"{back}{unit}"),
  ]


def _variationText(coefficient: float | None, translator: Translator) -> str:
  if coefficient is None:
    return translator.text("report.anova.noCoefficientOfVariation")
  return translator.text("report.value.percent", value=translator.number(coefficient, decimals=2))


def _differenceKey(meanComparison: MeanComparison, byPair: bool = False) -> str:
  """The label of the critical difference: the one LSD or HSD, or the range of those that differ by pair."""
  name = {MeanComparison.tukeyHSD: "honestlySignificantDifference", MeanComparison.duncan: "criticalRange", MeanComparison.studentNewmanKeuls: "criticalRange", MeanComparison.wallerDuncan: "leastRiskDifference"}.get(
    meanComparison, "leastSignificantDifference")
  return f"report.means.{name}ByPair" if byPair else f"report.means.{name}"


def _scaleName(transform, offset: float, translator: Translator) -> str:
  key = _scaleKeys.get(transform)
  if key is None:
    raise AnalysisError(f"no report scale name for transform '{transform.value}'")
  if offset == 0.0:
    return translator.text(key)
  return translator.text(
    "report.scale.withOffset", scale=translator.text(key),
    offset=translator.number(offset, decimals=_authoredDecimals(offset)),
  )


def _authoredDecimals(value: float) -> int:
  """The decimals of a number someone entered, so that it is shown as written."""
  return max(0, -Decimal(repr(float(value))).normalize().as_tuple().exponent)


def _belowProbabilityThreshold(value: float) -> bool:
  """True when a p-value would round to zero at the precision reports print."""
  return value < _probabilityThreshold


def _probabilityCell(value, translator: Translator) -> str:
  """A p-value as an ANOVA table cell."""
  if value is None:
    return translator.text("report.value.absent")
  if _belowProbabilityThreshold(value):
    return translator.text(
      "report.value.lessThan",
      value=translator.number(_probabilityThreshold, decimals=_probabilityDecimals),
    )
  return translator.number(value, decimals=_probabilityDecimals)


def _probabilityStatement(value, translator: Translator) -> str:
  """A p-value as prose: the operator and the number, for a sentence reading `P {...}`."""
  if value is None:
    return translator.text("report.value.absent")
  if _belowProbabilityThreshold(value):
    return translator.text(
      "report.value.lessThan",
      value=translator.number(_probabilityThreshold, decimals=_probabilityDecimals),
    )
  return translator.text(
    "report.value.equalTo",
    value=translator.number(value, decimals=_probabilityDecimals),
  )
