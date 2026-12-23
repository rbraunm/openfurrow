# SPDX-License-Identifier: Apache-2.0
"""The same analyses in R: the exported script is run, and each row of its tables is held against OpenFurrow's."""

from __future__ import annotations

import csv
import io
import os
import shutil
import subprocess
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from openfurrow.analysis import AnalysisError, CorrelationTables, CountModel, QuantalLink, RankTests, analyzeCorrelations, analyzeFactorial, analyzeGeneralized, analyzeQuantal, analyzeRanks, analyzeSplitPlot, analyzeTreatments
from openfurrow.analysis.missingPlots import MissingPlotPolicy
from openfurrow.interop.analysisFiles import PlotTable, analysisFiles
from openfurrow.schema import TrialDocument, TrialLayout
from openfurrow.schema.assessment import AssessmentDataType
from openfurrow.schema.trialPackage import DesignType

runSeconds = 600


@dataclass(frozen=True)
class RComparison:
  """One figure as OpenFurrow and as R compute it."""

  assessmentCode: str
  source: str
  figure: str
  openFurrow: float
  r: float

  @property
  def relativeDifference(self) -> float:
    scale = max(abs(self.openFurrow), abs(self.r))
    return 0.0 if scale == 0.0 else abs(self.openFurrow - self.r) / scale


def findRscript() -> str | None:
  """R's Rscript, where OPENFURROW_RSCRIPT, the PATH or a Windows install has it; None without R."""
  installed = sorted(Path(os.environ.get("ProgramFiles", "/none"), "R").glob("R-*/bin/Rscript.exe"))
  return os.environ.get("OPENFURROW_RSCRIPT") or shutil.which("Rscript") or (str(installed[-1]) if installed else None)


def _run(document: TrialDocument, settings: dict[str, Any], rscript: str) -> dict[tuple[str, str, str], dict[str, str]]:
  with tempfile.TemporaryDirectory() as folder:
    with zipfile.ZipFile(io.BytesIO(analysisFiles(document, settings))) as archive:
      archive.extractall(folder)
    done = subprocess.run([rscript, "analysis.R"], cwd=folder, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=runSeconds)
    if done.returncode != 0:
      raise AnalysisError(f"R could not run the script: {done.stderr.strip()}")
    with open(Path(folder) / "r-results.csv", encoding="utf-8", newline="") as handle:
      return {(row["column"], row["model"], row["source"]): row for row in csv.DictReader(handle)}


def compareWithR(document: TrialDocument, settings: dict[str, Any], rscript: str) -> list[RComparison]:
  """Every treatment, factor and error row of every numeric assessment, computed by both."""
  told = _run(document, settings, rscript)
  package = document.package
  layout = TrialLayout.forPackage(package, document.layout, document.checkPlots)
  table = PlotTable(document)
  held = (package, layout, document.observations)
  # R leaves a plot without a value out of the fit, so the comparison is with the same analysis.
  policy = (MissingPlotPolicy.leastSquares, document.deviations)
  found: list[RComparison] = []

  def compare(code: str, key: tuple[str, str], row) -> None:
    other = told[(table.valueNames[code], *key)]
    figures = [("degrees of freedom", row.degreesOfFreedom, other["df"]), ("sum of squares", row.sumOfSquares, other["sumOfSquares"])]
    if row.fStatistic is not None:
      figures += [("F", row.fStatistic, other["f"]), ("P", row.pValue, other["p"])]
    found.extend(RComparison(code, " ".join(key), name, float(own), float(theirs)) for name, own, theirs in figures)

  ranked = RankTests(settings.get("analysis.rankTests", RankTests.ordinal))
  for assessment in package.assessments:
    code = assessment.assessmentCode
    if ranked.analysed(package.ratingFor(code).dataType) and package.design.designType in (DesignType.rcbd, DesignType.crd):
      own, other = analyzeRanks(code, *held, *policy), told[(table.valueNames[code], "ranks", "chi-square")]
      found.extend(RComparison(code, "ranks", figure, float(one), float(other[column])) for figure, one, column in (
        ("degrees of freedom", own.degreesOfFreedom, "df"), ("chi-square", own.chiSquare, "f"), ("P", own.chiSquarePValue, "p")))
    if package.ratingFor(code).dataType is not AssessmentDataType.numeric:
      continue
    counted = CountModel(settings.get("analysis.countModels", CountModel.none))
    if counted.analysed(assessment, package.ratingFor(code)) and not package.design.designType.hasStrata and (assessment.outOf is not None or counted is CountModel.quasiLikelihood):
      counts = {row.source: row for row in analyzeGeneralized(code, *held, counted, *policy).onLink.table}
      compare(code, ("generalized", "treatment"), counts["treatment"])
      compare(code, ("generalized", "error"), counts["error"])
    link = QuantalLink(settings.get("analysis.quantalCurve", QuantalLink.none))
    if link is not QuantalLink.none and assessment.outOf is not None and not package.design.designType.hasStrata:
      for curve in analyzeQuantal(code, *held, link, *policy, float(settings["analysis.significanceLevel"])).curves:
        line = told[(table.valueNames[code], "quantal", f"line {curve.product}")]
        half = told[(table.valueNames[code], "quantal", f"half {curve.product}")]
        lethal = next(one for one in curve.lethalDoses if one.effectPercent == 50)
        found.extend(RComparison(code, f"quantal {curve.product}", figure, float(one), float(other)) for figure, one, other in (
          ("degrees of freedom", curve.degreesOfFreedom, line["df"]), ("deviance", curve.deviance, line["sumOfSquares"]),
          ("slope", curve.slope.value, line["f"]), ("standard error of the slope", curve.slope.standardError, line["p"]),
          ("rate at which half respond", lethal.dose, half["sumOfSquares"]), ("its standard error", lethal.standardError, half["f"])))
    if package.design.designType.hasStrata:
      result = analyzeSplitPlot(code, *held, document.deviations)
      rows, main, sub = {row.source: row for row in result.table}, result.mainPlotFactor, result.subPlotFactor
      main, sub = table.factorNames[main], table.factorNames[sub]
      strips = package.design.designType is DesignType.stripPlot
      second = f"Error: block:{sub}" if strips else "Error: Within"
      for key, source in ((("Error: block", "Residuals"), "block"), ((f"Error: block:{main}", main), "mainPlot"),
                          ((f"Error: block:{main}", "Residuals"), "mainPlotError"), ((second, sub), "subPlot"),
                          ((second, "Residuals"), "subPlotError"), (("Error: Within", f"{main}:{sub}"), "interaction"),
                          (("Error: Within", "Residuals"), "interactionError" if strips else "subPlotError")):
        compare(code, key, rows[source])
      continue
    rows = {row.source: row for row in analyzeTreatments(code, *held, *policy).table}
    compare(code, ("treatments", "treatment"), rows["treatment"])
    compare(code, ("treatments", "error"), rows["error"])
    if package.factors:
      for row in analyzeFactorial(code, *held, *policy).table:
        if row.factors:
          compare(code, ("factorial", ":".join(table.factorNames[factor] for factor in row.factors)), row)
  if settings.get("analysis.correlations") == CorrelationTables.numericRatings:
    for pair in analyzeCorrelations(*held, document.deviations).pairs:
      for source, own in (("plots", pair.overPlots), ("means", pair.overMeans), ("residual", pair.residual)):
        if own.coefficient is None:
          continue
        other = told[(f"{table.valueNames[pair.firstCode]} {table.valueNames[pair.secondCode]}", "correlation", source)]
        found.extend(RComparison(f"{pair.firstCode} {pair.secondCode}", f"correlation {source}", figure, float(one), float(other[column])) for figure, one, column in (
          ("degrees of freedom", own.degreesOfFreedom, "df"), ("correlation", own.coefficient, "f"), ("P", own.pValue, "p")))
  return found
