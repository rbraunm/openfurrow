# SPDX-License-Identifier: Apache-2.0
"""The report of one assessment over several trials."""

from __future__ import annotations

from openfurrow.analysis import AnalysisError, CombinedResult, MeanComparison, separateMeans
from openfurrow.analysis.stability import StabilityAnalysis, StabilityResult, analyzeStability
from openfurrow.analysis.acrossTrials import TrialInputs
from openfurrow.analysis.missingPlots import SumsOfSquares
from openfurrow.analysis.transforms import backTransformMean
from openfurrow.i18n import Translator, sourceLocale, translatorFor
from openfurrow.reports import report as single
from openfurrow.reports.biplots import Biplot, BiplotPoint
from openfurrow.reports.report import ReportWithCharts, interactionChart
from openfurrow.schema.assessment import Transform
from openfurrow.schema.document import TrialDocument, contentHash
from openfurrow.version import softwareVersion


def buildCombinedReport(
  result: CombinedResult, trials: list[TrialInputs], significanceLevel: float, meanComparison: MeanComparison, locale: str = sourceLocale,
  marker: str | None = None, stability: StabilityAnalysis = StabilityAnalysis.none,
) -> ReportWithCharts:
  """The trials one by one, whether their errors may be pooled, the combined analysis of variance and the means over all of them."""
  if marker is None:
    return ReportWithCharts(_text(result, trials, significanceLevel, meanComparison, translatorFor(locale), stability), "", [])
  charts: list = []
  token = single._chartSink.set((marker, charts))
  try:
    text = _text(result, trials, significanceLevel, meanComparison, translatorFor(locale), stability)
  finally:
    single._chartSink.reset(token)
  return ReportWithCharts(text, marker, charts)


def _text(result: CombinedResult, trials: list[TrialInputs], significanceLevel: float, meanComparison: MeanComparison, translator: Translator,
          stability: StabilityAnalysis = StabilityAnalysis.none) -> str:
  anova, package = result.anova, trials[0].package
  rating = package.ratingFor(result.assessmentCode)
  unit = f" ({rating.unit})" if rating.unit else ""
  alpha = single._alphaText(significanceLevel, translator)
  lines = [f"# {translator.text('report.across.heading', assessment=result.assessmentCode, rating=rating.name)}", ""]
  if not translator.isAuthoritative:
    lines += [f"_{translator.text('report.draftNotice')}_", ""]
  lines += _trialTable(result, trials, unit, translator)
  if result.leftOut:
    lines += [translator.text("report.across.leftOut", treatments=", ".join(result.leftOut)), ""]
  homogeneity = result.homogeneity
  lines += [
    f"## {translator.text('report.across.homogeneity')}", "",
    translator.text(
      "report.across.bartlettDiffer" if homogeneity.pValue < significanceLevel else "report.across.bartlettAlike",
      statistic=translator.number(homogeneity.statistic, decimals=2), df=translator.integer(homogeneity.degreesOfFreedom),
      probability=single._probabilityStatement(homogeneity.pValue, translator)), "",
    f"## {translator.text('report.across.analysis')}", "",
    translator.text(f"report.across.environments.{result.environments.value}"), ""]
  if anova.transform is not Transform.none:
    lines += [translator.text("report.anova.transformedScale", scale=single._scaleName(anova.transform, anova.transformOffset, translator)), ""]
  if anova.sumsOfSquares is SumsOfSquares.typeIII:
    lines += [translator.text("report.across.typeIII"), ""]
  names = {source: translator.text(f"report.across.source.{source}") for source in ("environment", "blockInEnvironment", "treatmentByEnvironment", "error")}
  names |= {source: translator.text(f"report.anova.source.{source}") for source in ("treatment", "total")}
  lines += single._anovaTable(anova.table, names, translator) + [
    "", single._field(translator, "report.anova.coefficientOfVariation", single._variationText(anova.coefficientOfVariation, translator)), ""]
  if meanComparison is MeanComparison.dunnett:
    lines += [translator.text("report.across.noDunnett"), ""]
  comparison = MeanComparison.protectedLSD if meanComparison is MeanComparison.dunnett else meanComparison
  lines += single._treatmentMeansLines(anova, package, significanceLevel, comparison, unit, 3, translator)
  interaction = next(row for row in anova.table if row.source == "treatmentByEnvironment")
  if interaction.pValue is not None and interaction.pValue <= significanceLevel:
    lines += [translator.text("report.across.interacts", alpha=alpha), ""]
  lines += _means(result, trials, translator)
  if stability is StabilityAnalysis.stability:
    lines += _stabilityLines(result, significanceLevel, translator)
  lines += [
    f"## {translator.text('report.heading.reproducibility')}", "",
    single._field(translator, "report.reproducibility.method", translator.text(
      "report.across.method", test=translator.text(separateMeans(anova, significanceLevel, comparison).methodKey), alpha=alpha)),
    *[single._field(translator, "report.across.inputHash", contentHash(TrialDocument(
      package=trial.package, layout=trial.layout.plots, checkPlots=trial.layout.checkPlots, observations=trial.observations,
      deviations=list(trial.deviations))), trial=trial.package.trial.trialCode) for trial in trials],
    f"- OpenFurrow {softwareVersion}"]
  return "\n".join(lines).rstrip() + "\n"


def _trialTable(result: CombinedResult, trials: list[TrialInputs], unit: str, translator: Translator) -> list[str]:
  header = [translator.text(key) for key in (
    "report.field.trialCode", "report.field.site", "report.field.season", "report.design.design", "report.across.column.replications",
    "report.across.column.mean", "report.anova.coefficientOfVariation", "report.across.column.errorMeanSquare", "report.across.column.probability")]
  rows = []
  for one, trial in zip(result.trials, trials):
    facts = trial.package.trial
    rows.append([one.trialCode, facts.site, facts.season if facts.year is None or str(facts.year) in facts.season else f"{facts.season} ({facts.year})",
                 translator.text(f"report.design.{one.designType.value}"), translator.integer(one.replications),
                 translator.number(one.grandMean, decimals=3), single._variationText(one.coefficientOfVariation, translator),
                 translator.number(one.errorMeanSquare, decimals=4), single._probabilityCell(one.treatmentPValue, translator)])
  return [f"## {translator.text('report.across.trials')}", "", *single._table(header, rows, translator), ""]


def _means(result: CombinedResult, trials: list[TrialInputs], translator: Translator) -> list[str]:
  """Each treatment's mean at each trial, the overall mean beside them, and the same as lines."""
  anova = result.anova

  def shown(mean: float) -> float:
    return backTransformMean(anova.transform, mean, anova.transformOffset)

  codes = [mean.treatmentCode for mean in anova.treatmentMeans]
  names = {treatment.treatmentCode: treatment.name for treatment in trials[0].package.treatments}
  overall = {mean.treatmentCode: mean.mean for mean in anova.treatmentMeans}
  header = [translator.text("report.means.column.treatment"), *(one.trialCode for one in result.trials), translator.text("report.across.column.overall")]
  rows = [[code if names[code] == code else f"{code} {names[code]}", *(translator.number(shown(one.means[code]), decimals=3) for one in result.trials),
           translator.number(shown(overall[code]), decimals=3)] for code in codes]
  rows.append([translator.text("report.across.column.difference"), *(
    None if one.leastSignificantDifference is None or anova.transform is not Transform.none else translator.number(one.leastSignificantDifference, decimals=3)
    for one in result.trials), None])
  chart = interactionChart(
    translator.text("report.across.chart"), translator.text("report.means.column.mean", unit=""), codes, [one.trialCode for one in result.trials],
    [[shown(one.means[code]) for one in result.trials] for code in codes], None, "", "", translator)
  return [f"## {translator.text('report.across.means')}", "", *single._table(header, rows, translator), "",
          *([] if chart is None else single._chartLines(chart))]


def _biplotOf(held: StabilityResult, translator: Translator) -> Biplot:
  """The treatments and the environments on the first two components, each named as the tables name it."""
  axis = lambda number: translator.text("report.stability.biplotAxis", number=translator.integer(number),
                                        share=translator.number(held.components[number - 1].sharePercent, decimals=1))
  return Biplot(
    title=translator.text("report.stability.biplot"), caption=translator.text("report.stability.biplot"), xTitle=axis(1), yTitle=axis(2), decimals=3,
    treatments=[BiplotPoint(label=code, x=scores[0], y=scores[1]) for code, scores in held.treatmentScores.items()],
    environments=[BiplotPoint(label=code, x=scores[0], y=scores[1]) for code, scores in held.environmentScores.items()])


def _stabilityLines(result: CombinedResult, significanceLevel: float, translator: Translator) -> list[str]:
  """Each treatment's regression on the environment, the interaction's partition and its components, and which environments agree."""
  text = lambda key, **values: translator.text(f"report.stability.{key}", **values)
  lines = [f"## {text('heading')}", ""]
  error = next(row for row in result.anova.table if row.source == "error")
  interaction = next(row for row in result.anova.table if row.source == "treatmentByEnvironment")
  try:
    held = analyzeStability(
      result.assessmentCode, [mean.treatmentCode for mean in result.anova.treatmentMeans], [one.trialCode for one in result.trials],
      [one.means for one in result.trials], [one.replications for one in result.trials], error.meanSquare, error.degreesOfFreedom,
      interaction.sumOfSquares, significanceLevel)
  except AnalysisError as error:
    return lines + [text("notTold", reason=str(error)), ""]
  number = translator.significant
  header = [translator.text("report.means.column.treatment"), translator.text("report.across.column.mean"), text("column.slope"),
            translator.text("report.means.column.standardError"), translator.text("report.anova.column.probability"), text("column.deviations"),
            translator.text("report.anova.column.probability"), text("column.behaviour")]
  rows = [[one.treatmentCode, number(one.mean), translator.number(one.slope, decimals=3), translator.number(one.slopeStandardError, decimals=3),
           single._probabilityCell(one.slopePValue, translator), number(one.deviationMeanSquare),
           single._probabilityCell(one.deviationPValue, translator), text("predictable" if one.settled else "notPredictable")]
          for one in held.lines]
  lines += [text("note"), "", *single._table(header, rows, translator), "", f"### {text('partition')}", ""]
  partitionHeader = [translator.text("report.anova.column.source"), translator.text("report.anova.column.degreesOfFreedom"),
                     translator.text("report.anova.column.sumOfSquares"), translator.text("report.anova.column.meanSquare"),
                     translator.text("report.anova.column.fStatistic"), translator.text("report.anova.column.probability")]
  lines += single._table(partitionHeader, [
    [text(f"source.{one.source}"), translator.integer(one.degreesOfFreedom), number(one.sumOfSquares), number(one.meanSquare),
     None if one.fStatistic is None else translator.number(one.fStatistic, decimals=2), single._probabilityCell(one.pValue, translator)]
    for one in held.partition], translator)
  lines += ["", f"### {text('components')}", "", text("componentsNote"), "", *single._table(
    [text("column.component"), translator.text("report.anova.column.degreesOfFreedom"), translator.text("report.anova.column.sumOfSquares"),
     translator.text("report.anova.column.meanSquare"), translator.text("report.anova.column.fStatistic"), translator.text("report.anova.column.probability"),
     text("column.share"), text("column.cumulative")],
    [[f"PC{one.number}", translator.integer(one.degreesOfFreedom), number(one.sumOfSquares), number(one.meanSquare),
      translator.number(one.fStatistic, decimals=2), single._probabilityCell(one.pValue, translator),
      translator.number(one.sharePercent, decimals=1), translator.number(one.cumulativePercent, decimals=1)] for one in held.components], translator)]
  if held.lines[0].stabilityVariance is not None:
    lines += ["", f"### {text('shukla')}", "", text("shuklaNote"), "", *single._table(
      [translator.text("report.means.column.treatment"), translator.text("report.across.column.mean"), text("column.stabilityVariance"),
       translator.text("report.anova.column.fStatistic"), translator.text("report.anova.column.probability"), text("column.yieldRank"),
       text("column.stabilityRank"), text("column.rankSum")],
      [[one.treatmentCode, number(one.mean), number(one.stabilityVariance), translator.number(one.stabilityFStatistic, decimals=2),
        single._probabilityCell(one.stabilityPValue, translator), translator.integer(one.yieldRank), translator.integer(one.stabilityRank),
        translator.integer(one.rankSum)] for one in held.lines], translator)]
  if len(held.components) >= 2:
    lines += ["", f"### {text('scores')}", "", *single._table(
      [text("column.what"), "PC1", "PC2"],
      [[code, translator.number(scores[0], decimals=3), translator.number(scores[1], decimals=3)]
       for code, scores in (*held.treatmentScores.items(), *held.environmentScores.items())], translator)]
    lines += ["", f"### {text('biplot')}", "", text("biplotNote"), "", *single._chartLines(_biplotOf(held, translator))]
  lines += ["", f"### {text('agreement')}", "", text("agreementNote"), "", *single._table(
    ["", *held.environments],
    [[name, *(translator.number(value, decimals=3) for value in row)] for name, row in zip(held.environments, held.environmentCorrelations)], translator), ""]
  return lines
