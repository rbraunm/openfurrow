# SPDX-License-Identifier: Apache-2.0
"""A trial's data ready for another statistics program: one row a plot, a dictionary of the columns, and scripts for R and SAS."""

from __future__ import annotations

import csv
import io
import json
import re
import zipfile
from dataclasses import dataclass
from itertools import combinations
from typing import Any

from openfurrow.analysis import AnalysisError, MeanComparison, checkPairs
from openfurrow.analysis.anova import exclusionsFor
from openfurrow.analysis.checks import plotEfficacies
from openfurrow.analysis.correlations import CorrelationTables
from openfurrow.analysis.doseResponse import DoseSeries, doseSeriesOf
from openfurrow.analysis.generalized import CountModel
from openfurrow.analysis.meanSeparation import multipleRange
from openfurrow.analysis.missingPlots import MissingPlotPolicy
from openfurrow.analysis.randomBlocks import BlockEffects
from openfurrow.analysis.ranks import RankTests
from openfurrow.analysis.plotValues import plotValues
from openfurrow.analysis.quantal import QuantalLink
from openfurrow.analysis.wallerDuncan import ratioFor
from openfurrow.interop.workbook import Sheet, workbookBytes
from openfurrow.schema.assessment import Assessment, AssessmentDataType, EfficacyMethod, Rating, Transform, UntreatedCheck
from openfurrow.schema.document import TrialDocument, contentHash
from openfurrow.schema.layout import TrialLayout
from openfurrow.schema.treatment import TreatmentRole
from openfurrow.schema.trialPackage import CheckArrangement, DesignType
from openfurrow.version import softwareVersion

longestName = 28
_reserved = {"if", "else", "repeat", "while", "function", "for", "in", "next", "break", "TRUE", "FALSE", "NULL", "Inf", "NaN", "NA", "y"}


@dataclass(frozen=True)
class Column:
  """One column of the plot table and what it holds."""

  name: str
  label: str
  unit: str = ""
  assessment: Assessment | None = None
  rating: Rating | None = None
  holds: str = "design"


def safeName(code: str, taken: set[str]) -> str:
  """A name both R and SAS take for a code: letters, digits and underscores, no two the same whatever their case."""
  base = re.sub(r"[^A-Za-z0-9]+", "_", code).strip("_") or "x"
  if not base[0].isalpha():
    base = "x" + base
  base = base[:longestName]
  name, count = base + ("_" if base in _reserved else ""), 1
  while name.lower() in taken:
    count += 1
    name = f"{base[:longestName - len(str(count)) - 1]}_{count}"
  taken.add(name.lower())
  return name


class PlotTable:
  """The trial's plots as rows, each value a column, with what the deviations exclude left out."""

  def __init__(self, document: TrialDocument) -> None:
    self.document = document
    package = self.package = document.package
    self.layout = TrialLayout.forPackage(package, document.layout, document.checkPlots)
    self.strata = package.design.designType.hasStrata
    self.strips = package.design.designType is DesignType.stripPlot
    self.square = package.design.designType is DesignType.latinSquare
    self.lattice = package.design.designType is DesignType.alphaLattice
    self.rowColumn = package.design.designType is DesignType.rowColumn
    taken = {"plot", "block", "position", "treatment", "mainplot", "incompleteblock", "row", "column"}
    placed = self.layout.plots[0].row is not None
    self.columns = [Column("plot", "Plot number"), Column("block", "Row of the square" if self.square else "Block (replication)"),
                    Column("position", "Column of the square" if self.square else "Position in the block")]
    if placed:
      self.columns += [Column("row", "Row in the field"), Column("column", "Place in the row")]
    if self.strata:
      self.columns.append(Column("mainplot", "Strip within the block" if self.strips else "Main plot within the block"))
    if self.lattice:
      self.columns.append(Column("incompleteblock", "Incomplete block within the replication"))
    self.columns.append(Column("treatment", "Treatment code"))
    self.factorNames = {factor.factorCode: safeName(factor.factorCode, taken) for factor in package.factors}
    self.columns += [Column(self.factorNames[factor.factorCode], f"Factor {factor.name}: level code") for factor in package.factors]
    self.valueNames: dict[str, str] = {}
    self.controlNames: dict[str, str] = {}
    levelsOf = {treatment.treatmentCode: treatment.factorLevels for treatment in package.treatments}
    self.rows: list[list[Any]] = []
    for plot in sorted(self.layout.plots, key=lambda plot: plot.plotNumber):
      self.rows.append([plot.plotNumber, plot.block, plot.positionInBlock] + ([plot.row, plot.column] if placed else [])
                       + ([plot.mainPlot] if self.strata else []) + ([plot.incompleteBlock] if self.lattice else [])
                       + [plot.treatmentCode] + [levelsOf[plot.treatmentCode][code] for code in self.factorNames])
    for assessment in package.assessments:
      self._addValues(assessment, taken)

  def _addValues(self, assessment: Assessment, taken: set[str]) -> None:
    code, package = assessment.assessmentCode, self.package
    rating = package.ratingFor(code)
    name = self.valueNames[code] = safeName(code, taken)
    excludedBy = exclusionsFor(code, package, self.layout, self.document.deviations)
    values = plotValues(code, package, self.document.observations, excludedBy)
    self._add(Column(name, _labelOf(assessment, rating), rating.unit or "", assessment, rating, "value"), values)
    if rating.dataType is not AssessmentDataType.numeric:
      return
    held = (code, package, self.layout, self.document.observations, MissingPlotPolicy.leastSquares, self.document.deviations)
    if package.design.checkArrangement is not CheckArrangement.none:
      try:
        checks = {pair.plotNumber: pair.check for pair in checkPairs(*held)}
      except AnalysisError:
        return
      self._add(Column(safeName(f"{name}_check", taken), f"{_labelOf(assessment, rating)}: the plot's untreated check", rating.unit or "",
                       assessment, rating, "check"), checks)
    if assessment.efficacy is None:
      return
    try:
      controls = {plot.plotNumber: plot.efficacy for plot in plotEfficacies(*held)}
    except AnalysisError:
      return
    method = assessment.efficacy.method
    self.controlNames[code] = safeName(f"{name}_control", taken)
    self._add(Column(self.controlNames[code], f"{_labelOf(assessment, rating)}: " + (
      "percent of the untreated" if method is EfficacyMethod.percentOfUntreated else f"percent control by {method.value}"), "%", assessment, rating, "percentControl"), controls)

  def _add(self, column: Column, values: dict[int, Any]) -> None:
    self.columns.append(column)
    for row in self.rows:
      row.append(values.get(row[0]))

  def table(self) -> list[list[Any]]:
    return [[column.name for column in self.columns], *self.rows]

  def dictionary(self) -> list[list[Any]]:
    """What each column of the plot table holds."""
    rows: list[list[Any]] = [["column", "holds", "assessmentCode", "label", "unit", "timing", "date", "cropStage", "dataType", "minimum",
                              "maximum", "scores", "allowedValues", "transform", "transformOffset", "subsamples", "workedOutAs", "outOf"]]
    for column in self.columns:
      assessment, rating = column.assessment, column.rating
      row = [column.name, column.holds, "" if assessment is None else assessment.assessmentCode, column.label, column.unit]
      if assessment is not None and rating is not None:
        subsamples = assessment.subsamples
        row += [assessment.timing, assessment.date, assessment.cropStage, rating.dataType.value, rating.minValue, rating.maxValue,
                "; ".join(f"{score} = {meaning}" for score, meaning in rating.scores.items()), "; ".join(rating.allowedValues or []), rating.transform.value, rating.transformOffset,
                f"{subsamples.rule.value} of {subsamples.count}" if subsamples is not None else "", "" if assessment.calculation is None else assessment.calculation.told(), "" if assessment.outOf is None else assessment.outOf.told()]
      rows.append(row)
    return rows


def _labelOf(assessment: Assessment, rating: Rating) -> str:
  return rating.name + (f", {assessment.timing}" if assessment.timing else "")


def csvBytes(rows: list[list[Any]]) -> bytes:
  out = io.StringIO()
  writer = csv.writer(out)
  writer.writerows([["" if value is None else value for value in row] for row in rows])
  return out.getvalue().encode("utf-8")


def treatmentRows(document: TrialDocument) -> list[list[Any]]:
  package = document.package
  rows: list[list[Any]] = [["treatment", "name", "role", *[factor.factorCode for factor in package.factors], "product", "productKind", "formulation",
                            "activeSubstances", "rate", "rateUnit", "rateBasis", "applications"]]
  for treatment in package.treatments:
    own = [treatment.treatmentCode, treatment.name, treatment.role.value if treatment.role else "",
           *[treatment.factorLevels[factor.factorCode] for factor in package.factors]]
    for line in treatment.lines or [None]:
      rows.append(own + ([] if line is None else [
        line.product, line.kind.value if line.kind else "", line.formulationType,
        "; ".join(substance.name + (f" {substance.concentration.value:g} {substance.concentration.unit}" if substance.concentration else "")
                  for substance in line.activeSubstances),
        line.rate.value, line.rate.unit, line.rateBasis.value, " ".join(line.applicationCodes)]))
  return rows


def valueRows(document: TrialDocument, table: PlotTable) -> list[list[Any]]:
  """Every recorded value, the excluded ones and each subsample among them."""
  excludedBy = {code: exclusionsFor(code, table.package, table.layout, document.deviations) for code in table.valueNames}
  rows: list[list[Any]] = [["plot", "assessmentCode", "column", "subsample", "value", "excludedByDeviations"]]
  for one in sorted(document.observations, key=lambda one: (one.plotNumber, one.assessmentCode, one.subsample or 0)):
    excluding = excludedBy[one.assessmentCode].get(one.plotNumber, [])
    rows.append([one.plotNumber, one.assessmentCode, table.valueNames[one.assessmentCode], one.subsample, one.value,
                 " ".join(str(deviation.number) for deviation in excluding)])
  return rows


def _deviationRows(document: TrialDocument) -> list[list[Any]]:
  rows: list[list[Any]] = [["number", "kind", "noticedOn", "noticedBy", "description", "extent", "blocks", "plots", "consequence", "withdrawn"]]
  rows += [[one.number, one.kind.value, one.noticedOn, one.noticedBy, one.description, one.extent.value, " ".join(map(str, one.blocks)),
            " ".join(map(str, one.plotNumbers)), one.consequence.value, "yes" if one.withdrawal else ""] for one in document.deviations]
  return rows


def _trialRows(document: TrialDocument) -> list[list[Any]]:
  package = document.package
  facts = package.trial.model_dump() | {
    "designType": package.design.designType.value, "replications": package.design.replications,
    "randomizationMethod": package.design.randomizationMethod.value, "randomizationSeed": package.design.randomizationSeed,
    "contentHash": contentHash(document), "schemaVersion": package.schemaVersion, "openFurrow": softwareVersion}
  return [["fact", "value"], *[[name, value] for name, value in facts.items() if value is not None]]


def trialWorkbook(document: TrialDocument) -> bytes:
  """The trial as an Excel workbook: its facts, treatments, plots with their values, every value recorded, and the columns explained."""
  table = PlotTable(document)
  sheets = [Sheet("Trial", _trialRows(document)), Sheet("Treatments", treatmentRows(document)), Sheet("Plots", table.table()),
            Sheet("Values", valueRows(document, table)), Sheet("Columns", table.dictionary())]
  if document.deviations:
    sheets.append(Sheet("Deviations", _deviationRows(document)))
  return workbookBytes(sheets)


def _r(text: str) -> str:
  return json.dumps(text, ensure_ascii=False)


def _sas(text: str) -> str:
  return "'" + text.replace("'", "''") + "'"


def _incomplete(table: PlotTable, column: Column) -> bool:
  return any(row[table.columns.index(column)] is None for row in table.rows)


def _comment(text: str) -> str:
  return re.sub(r"\s+", " ", text).replace("*/", "* /").replace(";", ",")


def _transformed(name: str, rating: Rating, sas: bool) -> str:
  """The expression that takes a column to the scale it is analysed on."""
  shifted = f"{name} + {rating.transformOffset:g}" if rating.transformOffset else name
  return {
    Transform.none: name, Transform.sqrt: f"sqrt({shifted})", Transform.log: f"log({shifted})", Transform.log10: f"log10({shifted})",
    Transform.arcsinSqrt: f"{'arsin' if sas else 'asin'}(sqrt({name}))", Transform.logit: f"log({name} / (1 - {name}))",
  }[rating.transform]


class _Scripts:
  """What the R and the SAS script share: the numeric columns to analyse, the terms of the model, the comparison of means."""

  def __init__(self, table: PlotTable, settings: dict[str, Any]) -> None:
    package = table.package
    self.table, self.package = table, package
    self.alpha = float(settings["analysis.significanceLevel"])
    self.comparison = MeanComparison(settings["analysis.meanComparison"])
    self.untreated = next((one.treatmentCode for one in package.treatments if one.role is TreatmentRole.untreatedControl), None)
    design = package.design
    self.factors = [table.factorNames[code] for code in (
      (design.mainPlotFactor, design.subPlotFactor) if table.strata else table.factorNames)]
    self.blocked = package.design.designType.isBlocked
    self.randomBlocks = BlockEffects(settings.get("analysis.blocks", BlockEffects.fixed)).analysed(package.design.designType)
    # The programs fit the models the report fits, so an assessment the report leaves out has its values here and no model.
    self.analysed = [(column, column.rating, table.controlNames.get(column.assessment.assessmentCode)) for column in table.columns
                     if column.holds == "value" and column.rating.dataType is AssessmentDataType.numeric
                     and column.assessment.analysed]
    counted = CountModel(settings.get("analysis.countModels", CountModel.none))
    self.counted = [] if table.strata else [(column, None if column.assessment.outOf is None else str(column.assessment.outOf.number or table.valueNames[column.assessment.outOf.assessmentCode]), (
      "binomial" if column.assessment.outOf is not None else "negativeBinomial" if counted is CountModel.negativeBinomial else "poisson"))
      for column, rating, _ in self.analysed if counted.analysed(column.assessment, rating)]
    link = QuantalLink(settings.get("analysis.quantalCurve", QuantalLink.none))
    series = {} if link is QuantalLink.none or table.strata else {one.product: one for one in doseSeriesOf(package)}
    self.quantal = [(column, str(column.assessment.outOf.number or table.valueNames[column.assessment.outOf.assessmentCode]), one, link)
                    for column, rating, _ in self.analysed if column.assessment.outOf is not None
                    for one in series.values() if set(one.doses) >= {treatment.treatmentCode for treatment in package.treatments} - {self.untreated}]
    self.correlated = list(combinations(self.analysed, 2)) if settings.get("analysis.correlations") == CorrelationTables.numericRatings else []
    ranked = RankTests(settings.get("analysis.rankTests", RankTests.ordinal))
    self.ranked = [column for column in table.columns if column.holds == "value" and ranked.analysed(column.rating.dataType)] if (
      package.design.designType in (DesignType.rcbd, DesignType.crd)) else []

  def heading(self, column: Column) -> str:
    return _comment(f"{column.name}: {column.label}" + (f" ({column.unit})" if column.unit else ""))

  def leavesOutUntreated(self, column: Column) -> bool:
    return column.assessment.untreatedCheck is UntreatedCheck.excluded and self.untreated is not None

  def about(self) -> list[str]:
    trial = self.package.trial
    return [_comment(f"{trial.trialCode}: {trial.title}"), f"Written by OpenFurrow {softwareVersion}, content hash {contentHash(self.table.document)}"]


def rScript(table: PlotTable, settings: dict[str, Any]) -> str:
  """An R script (base R) that reads plots.csv and computes the analysis of variance, means and comparisons of every numeric assessment."""
  shared = _Scripts(table, settings)
  text = [column.name for column in table.columns if column.name in ("treatment", *shared.factors)]
  lines = [f"# {line}" for line in shared.about()] + [
    "# Run it in the folder it is in: Rscript analysis.R",
    *([f"# The report separates the means by a multiple range test; in R, with the package agricolae: {'duncan' if shared.comparison is MeanComparison.duncan else 'SNK'}.test(fit, \"treatment\")"]
      if shared.comparison in multipleRange else []),
    *([f"# The report separates the means by Waller and Duncan's k-ratio test; in R, with the package agricolae: waller.test(fit, \"treatment\", K = {ratioFor(shared.alpha):g})"]
      if shared.comparison is MeanComparison.wallerDuncan else []), "",
    'options(contrasts = c("contr.sum", "contr.poly"))', f"alpha <- {shared.alpha:g}",
    'plots <- read.csv("plots.csv", na.strings = "", fileEncoding = "UTF-8", colClasses = c('
    + ", ".join(f'{name} = "character"' for name in text) + "))",
    "plots$block <- factor(plots$block)", "plots$position <- factor(plots$position)",
    *(["plots$incompleteblock <- factor(plots$incompleteblock)"] if table.lattice else []),
    *(["plots$row <- factor(plots$row)", "plots$column <- factor(plots$column)"] if table.rowColumn else []),
    f"plots$treatment <- factor(plots$treatment, levels = c({', '.join(_r(one.treatmentCode) for one in shared.package.treatments)}))",
  ]
  for factor in shared.package.factors:
    name = table.factorNames[factor.factorCode]
    lines.append(f"plots${name} <- factor(plots${name}, levels = c({', '.join(_r(level.levelCode) for level in factor.levels)}))")
  lines += ["", "results <- NULL", "record <- function(column, model, source, df, ss, f, p)",
            "  results <<- rbind(results, data.frame(column, model, source, df, sumOfSquares = ss, f, p))",
            "", "# Least-squares means: predictions for every combination of the model's terms, averaged over the others.",
            "leastSquaresMeans <- function(fit, by) {",
            "  grid <- expand.grid(fit$xlevels, stringsAsFactors = TRUE)",
            "  tapply(predict(fit, grid), grid[by], mean)", "}", "",
            "# The table of a linear model, each term adjusted for all the others (Type III), and its means.",
            "analyse <- function(column, model, d, formula, by) {",
            "  fit <- lm(formula, data = d)",
            '  adjusted <- drop1(fit, . ~ ., test = "F")[-1, ]',
            '  record(column, model, trimws(rownames(adjusted)), adjusted$Df, adjusted[["Sum of Sq"]], adjusted[["F value"]], adjusted[["Pr(>F)"]])',
            '  record(column, model, "error", df.residual(fit), deviance(fit), NA, NA)',
            "  for (term in by) {", "    means <- leastSquaresMeans(fit, term)", "    print(means)",
            "    count <- table(d[[term]][!is.na(d$y)])",
            "    if (length(unique(count)) == 1)",
            '      cat("LSD", term, qt(1 - alpha / 2, df.residual(fit)) * sqrt(2 * deviance(fit) / df.residual(fit) / count[[1]]), "\\n")',
            '    if (requireNamespace("emmeans", quietly = TRUE))', f"      print({_pairsInR(shared)})", "  }", "  invisible(fit)", "}"]
  if shared.package.contrasts and not table.strata:
    lines += ["", "# A planned contrast: the average of the treatments with positive weights less that of the others.",
              "contrasts <- NULL", "planned <- function(column, contrast, fit, weights) {",
              "  if (!all(names(weights) %in% fit$xlevels$treatment)) return(invisible())",
              "  grid <- expand.grid(fit$xlevels, stringsAsFactors = TRUE)",
              "  x <- model.matrix(delete.response(terms(fit)), grid, xlev = fit$xlevels, contrasts.arg = fit$contrasts)",
              "  rows <- sapply(names(weights), function(one) colMeans(x[grid$treatment == one, , drop = FALSE]))",
              "  along <- drop(rows %*% (weights / sum(weights[weights > 0])))", "  estimate <- sum(along * coef(fit))",
              "  error <- sqrt(drop(t(along) %*% vcov(fit) %*% along))", "  df <- df.residual(fit)", "  reach <- qt(1 - alpha / 2, df) * error",
              "  contrasts <<- rbind(contrasts, data.frame(column, contrast, estimate, standardError = error, df, t = estimate / error,",
              "                                            p = 2 * pt(-abs(estimate / error), df), lower = estimate - reach, upper = estimate + reach))", "}"]
  for column, rating, control in shared.analysed:
    lines += ["", f"# {shared.heading(column)}",
              f"d <- subset(plots, treatment != {_r(shared.untreated)})" if shared.leavesOutUntreated(column) else "d <- plots",
              "d <- droplevels(d)", f"d$y <- with(d, {_transformed(column.name, rating, False)})"]
    mixed = _mixedInR(table, shared, column) if shared.randomBlocks else []
    if table.strata and _incomplete(table, column):
      main, sub = shared.factors
      across = f" + block:{sub}" if table.strips else ""
      errors = f'list({main} = "block:{main}"' + (f', {sub} = "block:{sub}")' if table.strips else ")")
      lines += ["# Plots are missing: each term is adjusted for all the others (Type III), and a factor of whole plots is tested on their error.",
                f"fit <- lm(y ~ block + {main} + block:{main} + {sub}{across} + {main}:{sub}, data = d)", 'adjusted <- drop1(fit, . ~ ., test = "F")[-1, ]',
                "rownames(adjusted) <- trimws(rownames(adjusted))", 'meanSquares <- setNames(adjusted[["Sum of Sq"]] / adjusted$Df, rownames(adjusted))',
                f"onItsError <- {errors}", "for (term in rownames(adjusted)) {", "  f <- adjusted[term, 'F value']", "  p <- adjusted[term, 'Pr(>F)']",
                "  error <- onItsError[[term]]", "  if (!is.null(error)) {", "    f <- meanSquares[[term]] / meanSquares[[error]]",
                "    p <- pf(f, adjusted[term, 'Df'], adjusted[error, 'Df'], lower.tail = FALSE)", "  }",
                f'''  record("{column.name}", "least squares", term, adjusted[term, 'Df'], adjusted[term, 'Sum of Sq'], f, p)''', "}",
                f'record("{column.name}", "least squares", "error", df.residual(fit), deviance(fit), NA, NA)', "print(results)",
                f'for (by in list("{main}", "{sub}", c("{main}", "{sub}"))) print(leastSquaresMeans(fit, by))'] + mixed
      continue
    if table.strata:
      main, sub = shared.factors
      error = f"block + block:{main} + block:{sub}" if table.strips else f"block / {main}"
      lines += [f"fit <- aov(y ~ {main} * {sub} + Error({error}), data = d)", "print(summary(fit))",
                "for (stratum in names(summary(fit))) {", "  found <- summary(fit)[[stratum]][[1]]",
                f'  record("{column.name}", stratum, trimws(rownames(found)), found$Df, found[["Sum Sq"]], found[["F value"]], found[["Pr(>F)"]])',
                "}", f"print(with(d, tapply(y, list({main}, {sub}), mean)))"] + mixed
      continue
    block = ("block + position + " if table.square else "block / incompleteblock + " if table.lattice else "block + block:row + block:column + " if table.rowColumn
             else "block + " if shared.blocked else "")
    lines.append(f'fit <- analyse("{column.name}", "treatments", d, y ~ {block}treatment, "treatment")')
    for contrast in shared.package.contrasts:
      weights = ", ".join(f"{_r(term.treatmentCode)} = {term.coefficient!r}" for term in contrast.terms)
      lines.append(f'planned("{column.name}", {_r(contrast.contrastCode)}, fit, c({weights}))')
    if shared.factors and not shared.leavesOutUntreated(column):
      by = ", ".join(_r(name) for name in shared.factors)
      lines.append(f'analyse("{column.name}", "factorial", d, y ~ {block}{" * ".join(shared.factors)}, c({by}))')
    lines += mixed
    if control is not None:
      lines += [f"d$y <- d${control}", f'analyse("{control}", "treatments", droplevels(subset(d, !is.na(y))), y ~ {block}treatment, "treatment")']
  lines += [line for column in shared.ranked for line in _ranksInR(shared, column)]
  lines += [line for one in shared.counted for line in _countsInR(table, shared, *one)]
  lines += [line for one in shared.quantal for line in _quantalInR(table, shared, *one)]
  lines += _correlationsInR(table, shared) if shared.correlated else []
  if shared.package.contrasts:
    lines += ["", "# Planned contrasts of a split or strip plot compare over several errors; the report has them."] if table.strata else [
      "", "print(contrasts)", 'write.csv(contrasts, "r-contrasts.csv", row.names = FALSE)']
  return "\n".join(lines + ["", 'write.csv(results, "r-results.csv", row.names = FALSE)', ""])


def _ranksInR(shared: _Scripts, column: Column) -> list[str]:
  """Friedman's test over the blocks that have every plot, or Kruskal and Wallis's."""
  rating = column.rating
  value = f"d${column.name}" if rating.dataType is AssessmentDataType.numeric else f"as.integer(factor(d${column.name}, levels = c({', '.join(map(_r, rating.allowedValues))})))"
  return ["", f"# {shared.heading(column)}, by ranks", f"d <- droplevels(subset(plots, treatment != {_r(shared.untreated)}))" if shared.leavesOutUntreated(column) else "d <- plots",
          f"d$y <- {value}",
          "d <- droplevels(subset(d, !(block %in% block[is.na(y)])))" if shared.blocked else "d <- subset(d, !is.na(y))",
          "if (nrow(d) > 0) {", "  found <- " + ("friedman.test(y ~ treatment | block, data = d)" if shared.blocked else "kruskal.test(y ~ treatment, data = d)"), "  print(found)",
          "  print(tapply(d$y, d$treatment, median))", f'  record("{column.name}", "ranks", "chi-square", found$parameter, NA, found$statistic, found$p.value)', "}"]


def _countsInR(table: PlotTable, shared: _Scripts, column: Column, whole: str | None, family: str) -> list[str]:
  """The generalized linear model of a count, and the F test of its treatments."""
  place = ("block + position + " if table.square else "block:incompleteblock + " if table.lattice else "block + block:row + block:column + " if table.rowColumn
           else "block + " if shared.blocked else "")
  y = column.name if whole is None else f"cbind({column.name}, {whole} - {column.name})"
  model = {"poisson": "quasipoisson", "binomial": "quasibinomial"}.get(family)
  fit = lambda terms: f"glm({y} ~ {terms}, family = {model}, data = d, control = glm.control(1e-12, 100))"
  lines = ["", f"# {shared.heading(column)}, by a generalized linear model",
           f"d <- droplevels(subset(plots, !is.na({column.name}){f' & treatment != {_r(shared.untreated)}' if shared.leavesOutUntreated(column) else ''}))"]
  if model is None:
    return lines + [f"fit <- MASS::glm.nb({y} ~ {place}treatment, data = d, control = glm.control(1e-10, 200))", "print(summary(fit))", 'print(drop1(fit, . ~ treatment, test = "Chisq"))']
  return lines + [f"fit <- {fit(place + 'treatment')}", f"tested <- anova({fit(place.removesuffix(' + ') or '1')}, fit, test = \"F\")", "print(tested)", "print(summary(fit))",
                  f'record("{column.name}", "generalized", "treatment", tested$Df[2], tested$Deviance[2], tested$F[2], tested[["Pr(>F)"]][2])',
                  f'record("{column.name}", "generalized", "error", df.residual(fit), deviance(fit), NA, NA)']


def _quantalInR(table: PlotTable, shared: _Scripts, column: Column, whole: str, series: DoseSeries, link: QuantalLink) -> list[str]:
  """The rate at which a share of the whole responds: the binomial fitted on the log of the rate, with Finney's heterogeneity where the counts call for it."""
  place = ("block + position + " if table.square else "block:incompleteblock + " if table.lattice else "block + block:row + block:column + " if table.rowColumn
           else "block + " if shared.blocked else "")
  rates = ", ".join(f"{_r(code)} = {value!r}" for code, value in series.doses.items())
  fit = lambda family: (f'glm(cbind({column.name}, {whole} - {column.name}) ~ log(rate) + {place.removesuffix(" + ") or "1"}, '
                        f'family = {family}(link = "{link.value}"), data = d, control = glm.control(1e-14, 200))')
  return ["", f"# {shared.heading(column)}, the rate of {series.product} at which a share responds",
          "# The blocks are effects that add up to nothing here, so the curve is the average block's, not the first block's.",
          "local({",
          '  held <- options(contrasts = c("contr.sum", "contr.poly"))',
          "  on.exit(options(held))",
          f"  rate <- c({rates})",
          f"  d <- droplevels(subset(plots, !is.na({column.name})))",
          "  d$rate <- rate[as.character(d$treatment)]",
          "  d <- droplevels(subset(d, !is.na(rate) & rate > 0))",
          f"  fit <- {fit('binomial')}",
          f"  if (pchisq(deviance(fit), df.residual(fit), lower.tail = FALSE) < {shared.alpha!r}) fit <- {fit('quasibinomial')}",
          "  print(summary(fit))",
          f'  record("{column.name}", "quantal", {_r("line " + series.product)}, df.residual(fit), deviance(fit), coef(fit)[[2]], summary(fit)$coefficients[2, 2])',
          "  given <- coef(fit)",
          f'  middle <- ({"qnorm" if link is QuantalLink.probit else "qlogis"}(0.5) - given[[1]]) / given[[2]]',
          "  turn <- c(-1 / given[[2]], -middle / given[[2]])",
          "  spread <- sqrt(as.numeric(t(turn) %*% vcov(fit)[1:2, 1:2] %*% turn))",
          f'  record("{column.name}", "quantal", {_r("half " + series.product)}, NA, exp(middle), exp(middle) * spread, NA)',
          "})"]


def _correlationsInR(table: PlotTable, shared: _Scripts) -> list[str]:
  """Every two numeric assessments: over plots, over treatment means, and of the residuals of treatments and blocks."""
  main, sub = shared.factors if table.strata else ("", "")
  place = ("block + position + " if table.square else "block:incompleteblock + " if table.lattice else f"block:{main} + " + (f"block:{sub} + " if table.strips else "") if table.strata
           else "block + block:row + block:column + " if table.rowColumn else "block + " if shared.blocked else "")
  lines = ["", "# How the assessments go together: over plots, over treatment means, and beside treatments and blocks.", "correlate <- function(first, second, d) {", "  d <- droplevels(subset(d, !is.na(y) & !is.na(z)))",
           '  told <- function(source, r, df) record(paste(first, second), "correlation", source, df, NA, r, 2 * pt(-abs(r) * sqrt(df / (1 - r^2)), df))',
           '  told("plots", cor(d$y, d$z), nrow(d) - 2)', "  means <- aggregate(cbind(y, z) ~ treatment, data = d, FUN = mean)", '  told("means", cor(means$y, means$z), nrow(means) - 2)',
           f"  one <- lm(y ~ {place}treatment, data = d)", f"  other <- lm(z ~ {place}treatment, data = d)", '  told("residual", cor(resid(one), resid(other)), df.residual(one) - 1)', "}"]
  for (first, rating, _), (second, another, _) in shared.correlated:
    leaves = shared.leavesOutUntreated(first) or shared.leavesOutUntreated(second)
    lines += [f"d <- subset(plots, treatment != {_r(shared.untreated)})" if leaves else "d <- plots",
              f"d$y <- with(d, {_transformed(first.name, rating, False)})", f"d$z <- with(d, {_transformed(second.name, another, False)})", f'correlate("{first.name}", "{second.name}", d)']
  return lines


def _mixedInR(table: PlotTable, shared: _Scripts, column: Column) -> list[str]:
  """The mixed model of the data at hand in `d`, where the package lmerTest is installed."""
  if table.square:
    random = "(1 | block) + (1 | position)"
  elif table.lattice:
    random = "(1 | block) + (1 | block:incompleteblock)"
  elif table.rowColumn:
    random = "(1 | block) + (1 | block:row) + (1 | block:column)"
  elif table.strata:
    main, sub = shared.factors
    random = f"(1 | block) + (1 | block:{main})" + (f" + (1 | block:{sub})" if table.strips else "")
  else:
    random = "(1 | block)"
  fixed = "treatment" if shared.leavesOutUntreated(column) else " * ".join(shared.factors) or "treatment"
  return ["# Blocks and whole plots as random effects.", 'if (requireNamespace("lmerTest", quietly = TRUE)) {', f"  mixed <- lmerTest::lmer(y ~ {fixed} + {random}, data = d)",
          "  print(lme4::VarCorr(mixed), comp = \"Variance\")", '  print(anova(mixed, type = 3, ddf = "Satterthwaite"))', "}"]


def _pairsInR(shared: _Scripts) -> str:
  means = "emmeans::emmeans(fit, term)"
  if shared.comparison is MeanComparison.dunnett and shared.untreated is not None:
    return f'emmeans::contrast({means}, "trt.vs.ctrl", ref = if ({_r(shared.untreated)} %in% levels(d[[term]])) {_r(shared.untreated)} else 1)'
  return f'pairs({means}, adjust = "{"tukey" if shared.comparison is MeanComparison.tukeyHSD else "none"}")'


def _contrastsInSAS(shared: _Scripts, column: Column) -> list[str]:
  """The trial's planned contrasts as estimate statements: the coefficients stand in the order the class levels are read, which is the trial's own."""
  if not shared.package.contrasts:
    return []
  codes = [one.treatmentCode for one in shared.package.treatments if not (shared.leavesOutUntreated(column) and one.treatmentCode == shared.untreated)]
  lines = []
  for contrast in shared.package.contrasts:
    weights = {term.treatmentCode: term.coefficient for term in contrast.terms}
    if set(weights) - set(codes):
      lines.append(f"  /* {contrast.contrastCode}: it names a treatment this assessment leaves out. */")
      continue
    divisor = sum(value for value in weights.values() if value > 0)
    numbers = " ".join(f"{weights.get(code, 0.0):g}" for code in codes)
    lines.append(f"  estimate {_sas(contrast.name)} treatment {numbers} / divisor={divisor:g};")
  return lines


def sasProgram(table: PlotTable, settings: dict[str, Any]) -> str:
  """A SAS program that reads plots.csv and does the same with PROC GLM, and PROC MIXED for a split plot."""
  shared = _Scripts(table, settings)
  test = {MeanComparison.wallerDuncan: f"waller kratio={ratioFor(shared.alpha):g}" if shared.comparison is MeanComparison.wallerDuncan else "", MeanComparison.tukeyHSD: "tukey", MeanComparison.duncan: "duncan", MeanComparison.studentNewmanKeuls: "snk", MeanComparison.dunnett: f"dunnett({_sas(shared.untreated)})" if shared.untreated else "lsd"}.get(
    shared.comparison, "lsd")
  texts = {column.name for column in table.columns if column.holds == "design" and column.name in ("treatment", *shared.factors)}
  texts |= {column.name for column in table.columns if column.holds == "value" and column.rating.dataType is not AssessmentDataType.numeric}
  longest = {name: max(1, *(len(str(row[index] or "").encode("utf-8")) for row in table.rows))
             for index, name in enumerate(column.name for column in table.columns) if name in texts}
  lines = [f"/* {line} */" for line in shared.about()] + [
    "/* Set the folder the files are in. */", "%let folder = .;", "",
    "data plots;", '  infile "&folder/plots.csv" dsd firstobs=2 truncover lrecl=32767 termstr=crlf encoding="utf-8";',
    "  length " + " ".join(f"{name} ${size}" for name, size in longest.items()) + ";",
    "  input " + " ".join(column.name + (" $" if column.name in texts else "") for column in table.columns) + ";"]
  transformed = {}
  for column, rating, _ in shared.analysed:
    if rating.transform is not Transform.none:
      transformed[column.name] = f"{column.name}_t"
      lines.append(f"  {column.name}_t = {_transformed(column.name, rating, True)};")
  lines += ["  label"] + [f"    {column.name} = {_sas(column.label + (f' ({column.unit})' if column.unit else ''))}" for column in table.columns] + ["  ;", "run;"]
  block = ("block position " if table.square else "block incompleteblock(block) " if table.lattice else "block row(block) column(block) " if table.rowColumn
           else "block " if shared.blocked else "")
  classes = "block incompleteblock " if table.lattice else "block row column " if table.rowColumn else block
  for column, rating, control in shared.analysed:
    where = [f"  where treatment ne {_sas(shared.untreated)};"] if shared.leavesOutUntreated(column) else []
    value = transformed.get(column.name, column.name)
    lines += ["", f"title {_sas(shared.heading(column))};"]
    if table.strata:
      main, sub = shared.factors
      strip = f"block*{sub} " if table.strips else ""
      means, compared = ("lsmeans", "pdiff") if _incomplete(table, column) else ("means", "lsd lines")
      lines += ["proc glm data=plots order=data;", *where, f"  class block {main} {sub};",
                f"  model {value} = block {main} block*{main} {sub} {strip}{main}*{sub} / ss3;", f"  test h={main} e=block*{main};",
                *([f"  test h={sub} e=block*{sub};"] if table.strips else []), f"  {means} {main} / {compared} alpha={shared.alpha:g} e=block*{main};",
                f"  {means} {sub} / {compared} alpha={shared.alpha:g}{f' e=block*{sub}' if table.strips else ''};", "run; quit;",
                "proc mixed data=plots order=data;", *where, f"  class block {main} {sub};", f"  model {value} = {main}|{sub} / ddfm=satterthwaite;",
                f"  random block block*{main}{f' block*{sub}' if table.strips else ''};", f"  lsmeans {main}|{sub} / diff alpha={shared.alpha:g};", "run;"]
      continue
    for name, terms, by in [(value, "treatment", ["treatment"])] + (
      [(value, "|".join(shared.factors), shared.factors)] if shared.factors and not shared.leavesOutUntreated(column) else []) + (
      [(control, "treatment", ["treatment"])] if control else []):
      lines += ["proc glm data=plots order=data;", *where, f"  class {classes}{' '.join(by)};", f"  model {name} = {block}{terms} / ss3;",
                *[f"  means {one} / {test if one == 'treatment' or not test.startswith('dunnett') else 'lsd'}"
                  f"{'' if test.startswith('dunnett') and one == 'treatment' else ' lines'} alpha={shared.alpha:g};" for one in by],
                f"  lsmeans {' '.join(by)} / stderr;", *(_contrastsInSAS(shared, column) if by == ["treatment"] else []), "run; quit;"]
    if shared.randomBlocks:
      fixed = "treatment" if shared.leavesOutUntreated(column) or not shared.factors else "|".join(shared.factors)
      lines += ["proc mixed data=plots order=data;", *where, f"  class {classes}{fixed.replace('|', ' ')};", f"  model {value} = {fixed} / ddfm=satterthwaite;",
                f"  random {block.strip()};", f"  lsmeans {fixed} / diff alpha={shared.alpha:g};", "run;"]
  for column in shared.ranked:
    rating, where = column.rating, [f"  where treatment ne {_sas(shared.untreated)};"] if shared.leavesOutUntreated(column) else []
    given = column.name
    if rating.dataType is not AssessmentDataType.numeric:
      given = "score"
      lines += ["", "data ranked;", "  set plots;", *(f"  {'else ' if place else ''}if {column.name} = {_sas(value)} then score = {place + 1};" for place, value in enumerate(rating.allowedValues)), "run;"]
    data = "plots" if given == column.name else "ranked"
    lines += ["", f"title {_sas(shared.heading(column) + ', by ranks')};"] + (
      ["/* Friedman's test is the row Row Mean Scores Differ; it takes the blocks as they are, so leave out those with a plot missing. */", f"proc freq data={data};", *where,
       f"  tables block*treatment*{given} / cmh2 scores=rank noprint;", "run;"] if shared.blocked else
      [f"proc npar1way data={data} wilcoxon;", *where, "  class treatment;", f"  var {given};", "run;"])
  for column, whole, family in shared.counted:
    where = [f"  where treatment ne {_sas(shared.untreated)};"] if shared.leavesOutUntreated(column) else []
    given = column.name if whole is None else f"{column.name}/{whole if not whole.isdigit() else 'whole'}"
    data = "plots"
    if whole is not None and whole.isdigit():
      data = "wholes"
      lines += ["", "data wholes;", "  set plots;", f"  whole = {whole};", "run;"]
    lines += ["", f"title {_sas(shared.heading(column) + ', by a generalized linear model')};", f"proc genmod data={data} order=data;", *where, f"  class {classes}treatment;",
              f"  model {given} = {block}treatment / dist={'negbin' if family == 'negativeBinomial' else family} link={'logit' if family == 'binomial' else 'log'} type3{'' if family == 'negativeBinomial' else ' pscale'};",
              "  lsmeans treatment / ilink diff cl;", "run;"]
  if shared.correlated:
    names = " ".join(transformed.get(column.name, column.name) for column, _, _ in shared.analysed)
    lines += ["", 'title "How the assessments go together, over plots";', "proc corr data=plots;", f"  var {names};", "run;"]
    if not table.strata:
      lines += ['title "The same beside treatments and blocks, over the plots that have every assessment: Partial Correlation Coefficients from the Error SSCP Matrix";', "proc glm data=plots order=data;",
                f"  class {classes}treatment;", f"  model {names} = {block}treatment / nouni;", "  manova / printe;", "run; quit;"]
  return "\n".join(lines + ["", "title;", ""])


_contents = """{title}

plots.csv      one row a plot: where it is, its treatment, and the value each assessment analyses.
               Subsamples are combined as the trial says; a value a deviation excludes is left blank.
values.csv     every value as it was recorded, each subsample and each excluded value among them.
columns.csv    what each column of plots.csv holds: assessment, unit, timing, limits, transformation.
treatments.csv what each treatment is made of.
trial.xlsx     the same tables as an Excel workbook.
analysis.R     the analysis of variance, means and comparisons in R; it writes r-results.csv.
analysis.sas   the same for SAS. OpenFurrow's tests cannot run SAS: check its results against the report.

Written by OpenFurrow {version} from the trial with content hash {hash}.
Settings: {settings}.
"""


def analysisMembers(table: PlotTable, settings: dict[str, Any]) -> dict[str, str]:
  """The scripts, each reading plots.csv beside it."""
  return {"analysis.R": rScript(table, settings), "analysis.sas": sasProgram(table, settings)}


def analysisFiles(document: TrialDocument, settings: dict[str, Any]) -> bytes:
  """A zip archive with the trial's data and scripts for other statistics programs."""
  table = PlotTable(document)
  trial = document.package.trial
  about = _contents.format(title=f"{trial.trialCode}: {trial.title}", version=softwareVersion, hash=contentHash(document),
                           settings=", ".join(f"{key} = {value}" for key, value in settings.items()))
  members = {
    "README.txt": about.encode("utf-8"), "plots.csv": csvBytes(table.table()), "values.csv": csvBytes(valueRows(document, table)),
    "columns.csv": csvBytes(table.dictionary()), "treatments.csv": csvBytes(treatmentRows(document)),
    "trial.xlsx": trialWorkbook(document), **{name: script.encode("utf-8") for name, script in analysisMembers(table, settings).items()},
  }
  out = io.BytesIO()
  with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
    for name, content in members.items():
      info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
      info.compress_type = zipfile.ZIP_DEFLATED
      info.create_system = 3
      info.external_attr = 0o644 << 16
      archive.writestr(info, content)
  return out.getvalue()
