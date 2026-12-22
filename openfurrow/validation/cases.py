# SPDX-License-Identifier: Apache-2.0
"""Published analyses: the data, the figures as printed, and what OpenFurrow computes for each."""

from __future__ import annotations

import csv
import itertools
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from openfurrow.analysis import (
  MeanComparison,
  analyzeCrd,
  analyzeFactorial,
  analyzeRcbd,
  analyzeSplitPlot,
  differenceStandardError,
  separateMeans,
)
from openfurrow.analysis.distributions import fDistributionSurvival, tCriticalValue
from openfurrow.analysis.dunnett import dunnettQuantile, equalLoadings
from openfurrow.analysis.missingPlots import MissingPlotPolicy
from openfurrow.analysis.studentizedRange import studentizedRangeQuantile
from openfurrow.design import generateLayout
from openfurrow.schema import Observation, TrialDocument, TrialLayout, TrialPackage
from openfurrow.version import schemaVersion

dataFolder = Path(__file__).parent / "data"
code = "Y"
gomez = "Gomez & Gomez (1984), Statistical Procedures for Agricultural Research"


@dataclass(frozen=True)
class Figure:
  """One printed figure. It agrees when the computed one lies within half a unit of its last digit, or within `within`,
  whose reason `because` gives."""

  name: str
  printed: str
  compute: Callable[[Any], float]
  within: float | None = None
  because: str = ""

  @property
  def decimals(self) -> int:
    return len(self.printed.partition(".")[2])

  @property
  def tolerance(self) -> float:
    return (0.5 * 10.0 ** -self.decimals if self.within is None else self.within) + 1.0e-9


@dataclass(frozen=True)
class Case:
  title: str
  source: str
  figures: list[Figure]
  analyse: Callable[[TrialDocument | None], Any]
  document: Callable[[], TrialDocument] | None = None


@dataclass(frozen=True)
class FigureOutcome:
  figure: Figure
  computed: float

  @property
  def agrees(self) -> bool:
    return abs(self.computed - float(self.figure.printed.replace(",", ""))) <= self.figure.tolerance


@dataclass(frozen=True)
class CaseOutcome:
  case: Case
  figures: list[FigureOutcome] = field(default_factory=list)

  @property
  def agrees(self) -> bool:
    return all(one.agrees for one in self.figures)


def _rows(name: str) -> list[dict[str, str]]:
  with (dataFolder / name).open(encoding="utf-8", newline="") as handle:
    return list(csv.DictReader(handle))


def _document(title: str, design: dict, treatments: list[str], values: dict[tuple[str, int], list[float]], unit: str,
              factors: dict[str, list[str]] | None = None, rating: dict | None = None) -> TrialDocument:
  """A trial of the data: `values` by treatment and block, in a CRD by treatment and block 1."""
  factors = factors or {}
  package = TrialPackage.model_validate({
    "schemaVersion": schemaVersion,
    "trial": {"trialCode": "PUBLISHED", "title": title, "crop": "-", "season": "-", "site": "-", "objective": "Reproduce a published analysis"},
    "factors": [{"factorCode": factor, "name": factor, "levels": [{"levelCode": level, "name": level} for level in levels]}
                for factor, levels in factors.items()],
    "treatments": [{"treatmentCode": "".join(levels), "name": " ".join(levels), "factorLevels": dict(zip(factors, levels))}
                   for levels in itertools.product(*factors.values())] if factors else [
                     {"treatmentCode": treatment, "name": treatment} for treatment in treatments],
    "design": {"randomizationMethod": "sha256FisherYates1", "randomizationSeed": 1} | design,
    "ratings": [{"ratingCode": code, "name": title, "dataType": "numeric"} | ({"unit": unit} if unit else {}) | (rating or {})],
    "assessments": [{"assessmentCode": code, "ratingCode": code}],
  })
  layout = generateLayout(package)
  waiting = {cell: list(held) for cell, held in values.items()}
  observations = []
  for plot in sorted(layout.plots, key=lambda plot: plot.plotNumber):
    held = waiting.get((plot.treatmentCode, plot.block))
    if held:
      observations.append(Observation(plotNumber=plot.plotNumber, assessmentCode=code, value=held.pop(0)))
  return TrialDocument(package=package, layout=layout.plots, checkPlots=layout.checkPlots, observations=observations)


def _cells(name: str, treatment: Callable[[dict], str], block: Callable[[dict], int], value: str) -> dict[tuple[str, int], list[float]]:
  cells: dict[tuple[str, int], list[float]] = {}
  for row in _rows(name):
    cells.setdefault((treatment(row), block(row)), []).append(float(row[value]))
  return cells


def _blocks(title: str, name: str, treatment: Callable[[dict], str], block: Callable[[dict], int], value: str, unit: str,
            rating: dict | None = None, without: tuple[tuple[str, int], ...] = ()) -> Callable[[], TrialDocument]:
  def make() -> TrialDocument:
    cells = _cells(name, treatment, block, value)
    treatments = list(dict.fromkeys(cell[0] for cell in cells))
    replications = max(cell[1] for cell in cells)
    kept = {cell: held for cell, held in cells.items() if cell not in without}
    return _document(title, {"designType": "rcbd", "replications": replications}, treatments, kept, unit, rating=rating)
  return make


def _field(title: str, name: str, unit: str) -> Callable[[], TrialDocument]:
  def make() -> TrialDocument:
    cells = _cells(name, lambda row: row["treatment"], lambda row: 1, "yield")
    return _document(title, {"designType": "crd", "replications": max(len(held) for held in cells.values())},
                     [treatment for treatment, _ in cells], cells, unit)
  return make


def _factorial() -> TrialDocument:
  cells = _cells("gomezFactorial.csv", lambda row: row["variety"] + row["nitrogen"], lambda row: int(row["replication"]), "yield")
  return _document("Rice yield by variety and nitrogen", {"designType": "rcbd", "replications": 4}, [], cells, "t/ha",
                   {"V": ["V1", "V2", "V3"], "N": ["N0", "N1", "N2", "N3", "N4"]})


def _splitPlot() -> TrialDocument:
  cells = _cells("gomezSplitPlot.csv", lambda row: row["nitrogen"] + row["variety"], lambda row: int(row["replication"]), "yield")
  return _document("Rice yield by nitrogen (main plots) and variety (subplots)",
                   {"designType": "splitPlot", "replications": 3, "mainPlotFactor": "N", "subPlotFactor": "V"}, [], cells, "kg/ha",
                   {"N": [f"N{index}" for index in range(6)], "V": [f"V{index}" for index in range(1, 5)]})


def _by(analyze: Callable, *more: Any) -> Callable[[TrialDocument], Any]:
  def analyse(document: TrialDocument) -> Any:
    layout = TrialLayout.forPackage(document.package, document.layout, document.checkPlots)
    return analyze(code, document.package, layout, document.observations, *more)
  return analyse


def _row(source: str, value: str) -> Callable[[Any], float]:
  def of(result) -> float:
    found = [row for row in result.table if (row.source == source if not getattr(row, "factors", None) else " x ".join(row.factors) == source)]
    return float(getattr(found[0], value))
  return of


def _ss(source: str) -> Callable[[Any], float]:
  return _row(source, "sumOfSquares")


def _ms(source: str) -> Callable[[Any], float]:
  return _row(source, "meanSquare")


def _f(source: str) -> Callable[[Any], float]:
  return _row(source, "fStatistic")


def _df(source: str) -> Callable[[Any], float]:
  return _row(source, "degreesOfFreedom")


def _mean(treatment: str) -> Callable[[Any], float]:
  return lambda result: next(mean.mean for mean in result.treatmentMeans if mean.treatmentCode == treatment)


def _lsd(level: float) -> Callable[[Any], float]:
  return lambda result: separateMeans(result, level, MeanComparison.lsd).criticalDifference


def _pairLSD(level: float, treatment: str) -> Callable[[Any], float]:
  return lambda result: next(pair.criticalDifference for pair in separateMeans(result, level, MeanComparison.lsd).comparisons
                             if treatment in (pair.firstTreatmentCode, pair.secondTreatmentCode))


def _fQuantile(level: float, numerator: int, denominator: int) -> float:
  low, high = 0.0, 1000.0
  while high - low > 1.0e-10 * high:
    middle = (low + high) / 2
    low, high = (middle, high) if fDistributionSurvival(middle, numerator, denominator) > level else (low, middle)
  return high


_roundedCorrection = "the book subtracts a correction factor it had rounded"
_differences = "the book takes it as a difference of figures it had rounded"

cases: list[Case] = [
  Case(
    "Randomized complete blocks: oat varieties", "Yates (1935), Complex Experiments; the variety table as reproduced in worked examples",
    [Figure("blocks, sum of squares", "3969", _ss("block")), Figure("varieties, sum of squares", "447", _ss("treatment")),
     Figure("error, sum of squares", "1503", _ss("error")), Figure("blocks, F", "5.28", _f("block")), Figure("varieties, F", "1.49", _f("treatment")),
     Figure("blocks, P", "0.012", _row("block", "pValue")), Figure("varieties, P", "0.272", _row("treatment", "pValue"))],
    _by(analyzeRcbd), _blocks("Oat yield", "yatesOatsVariety.csv", lambda row: row["treatment"], lambda row: int(row["block"]), "yield", "")),
  Case(
    "Randomized complete blocks: wheat varieties",
    "Clewer & Scarisbrick (2001), Practical Statistics and Experimental Design for Plant and Crop Science, Example 10.1",
    [Figure("blocks, sum of squares", "9.78", _ss("block")), Figure("varieties, sum of squares", "6.63", _ss("treatment")),
     Figure("error, sum of squares", "2.40", _ss("error")), Figure("total, sum of squares", "18.81", _ss("total")),
     Figure("varieties, mean square", "2.21", _ms("treatment")), Figure("error, mean square", "0.40", _ms("error")),
     Figure("blocks, F", "12.22", _f("block"), 0.0055, "the exact ratio is 12.225"),
     Figure("varieties, F", "5.52", _f("treatment"), 0.0055, "the exact ratio is 5.525"),
     *[Figure(f"mean of {variety}", mean, _mean(variety)) for variety, mean in (("V1", "6.50"), ("V2", "7.60"), ("V3", "6.60"), ("V4", "8.30"))]],
    _by(analyzeRcbd), _blocks("Wheat yield", "clewerWheat.csv", lambda row: row["gen"], lambda row: int(row["block"][1:]), "yield", "t/ha")),
  Case(
    "Randomized complete blocks: rice seeding rates", f"{gomez}, Tables 2.5 and 2.6",
    [Figure("rates, sum of squares", "1198331", _ss("treatment")), Figure("error, sum of squares", "1658376", _ss("error")),
     Figure("error, mean square", "110558", _ms("error")), Figure("rates, F", "2.17", _f("treatment")),
     Figure("coefficient of variation, %", "6.7", lambda result: result.coefficientOfVariation)],
    _by(analyzeRcbd), _blocks("Rice yield", "gomezSeedRate.csv", lambda row: "R" + row["rate"], lambda row: int(row["rep"][1:]), "yield", "kg/ha")),
  Case(
    "Completely randomized: rice insecticides", f"{gomez}, Tables 2.1 and 2.2",
    [Figure("treatments, degrees of freedom", "6", _df("treatment")), Figure("error, degrees of freedom", "21", _df("error")),
     Figure("treatments, sum of squares", "5587174", _ss("treatment"), 1.0, _roundedCorrection),
     Figure("total, sum of squares", "7577412", _ss("total"), 1.0, _roundedCorrection),
     Figure("error, sum of squares", "1990238", _ss("error"), 1.0, _differences),
     Figure("treatments, F", "9.83", _f("treatment")), Figure("coefficient of variation, %", "15.1", lambda result: result.coefficientOfVariation),
     Figure("grand mean", "2040", lambda result: result.grandMean)],
    _by(analyzeCrd), _field("Rice yield", "gomezInsecticide.csv", "kg/ha")),
  Case(
    "Completely randomized with unequal replication: rice herbicides", f"{gomez}, Tables 2.3 and 2.4",
    [Figure("treatments, sum of squares", "15090304", _ss("treatment")), Figure("treatments, mean square", "1509030", _ms("treatment")),
     Figure("error, sum of squares", "5119420", _ss("error"), 1.0, _differences), Figure("error, mean square", "176532", _ms("error")),
     Figure("total, sum of squares", "20209724", _ss("total")), Figure("treatments, F", "8.55", _f("treatment")),
     Figure("mean of handweeding", "2798", _mean("Handweeded")), Figure("mean of the control", "1237", _mean("Control")),
     Figure("coefficient of variation, %", "16.3", lambda result: result.coefficientOfVariation)],
    _by(analyzeCrd, MissingPlotPolicy.leastSquares), _field("Rice yield", "gomezHerbicide.csv", "kg/ha")),
  Case(
    "Two factors in blocks: rice variety by nitrogen", f"{gomez}, Table 3.3 and section 3.3",
    [Figure("replications, sum of squares", "2.599", _ss("block"), 0.001, _roundedCorrection),
     Figure("variety, sum of squares", "1.052", _ss("V"), 0.001, _roundedCorrection),
     Figure("nitrogen, sum of squares", "41.234", _ss("N"), 0.001, _roundedCorrection),
     Figure("variety by nitrogen, sum of squares", "2.292", _ss("V x N"), 0.0015, _differences),
     Figure("error, sum of squares", "6.353", _ss("error"), 0.0015, _differences), Figure("total, sum of squares", "53.530", _ss("total"), 0.001, _roundedCorrection),
     Figure("variety, F", "3.48", _f("V"), 0.0174, "the book divides mean squares cut to three decimals"),
     Figure("nitrogen, F", "68.26", _f("N"), 0.3413, "the book divides mean squares cut to three decimals"),
     Figure("variety by nitrogen, F", "1.89", _f("V x N"), 0.00945, "the book divides mean squares cut to three decimals"),
     Figure("error, degrees of freedom", "42", _df("error"))],
    _by(analyzeFactorial), _factorial),
  Case(
    "Split plot: nitrogen in main plots, rice varieties in subplots", f"{gomez}, Tables 3.7 and 3.10",
    [Figure("replications, sum of squares", "1082577", _ss("block")), Figure("nitrogen, sum of squares", "30429200", _ss("mainPlot")),
     Figure("error (a), sum of squares", "1419678", _ss("mainPlotError"), 1.0, _differences), Figure("variety, sum of squares", "89888101", _ss("subPlot")),
     Figure("nitrogen by variety, sum of squares", "69343487", _ss("interaction")), Figure("error (b), sum of squares", "12584873", _ss("subPlotError")),
     Figure("total, sum of squares", "204747916", _ss("total")), Figure("nitrogen, F", "42.87", _f("mainPlot")), Figure("variety, F", "85.71", _f("subPlot")),
     Figure("nitrogen by variety, F", "13.22", _f("interaction")),
     Figure("coefficient of variation of main plots, %", "6.9", lambda result: result.mainPlotCoefficientOfVariation),
     Figure("coefficient of variation of subplots, %", "10.8", lambda result: result.subPlotCoefficientOfVariation)],
    _by(analyzeSplitPlot), _splitPlot),
  Case(
    "A missing plot, estimated: rice seeding rates without one plot", f"{gomez}, section 7.1.2.1, Tables 7.1 to 7.3",
    [Figure("the estimate", "5265", lambda result: result.missingCells[0].estimate), Figure("error, sum of squares", "1540726", _ss("error")),
     Figure("error, mean square", "110052", _ms("error")),
     Figure("rates, adjusted sum of squares", "1139955", _ss("treatment"), 1.0, "the book works from the rounded estimate"),
     Figure("rates, F", "2.07", _f("treatment")), Figure("error, degrees of freedom", "14", _df("error")),
     Figure("standard error of a difference with the missing plot", "257", lambda result: differenceStandardError(result, 0, 3)),
     Figure("LSD at 5 % with the missing plot", "551", _pairLSD(0.05, "R100")), Figure("LSD at 1 % with the missing plot", "765", _pairLSD(0.01, "R100"))],
    _by(analyzeRcbd, MissingPlotPolicy.estimate),
    _blocks("Rice yield", "gomezSeedRate.csv", lambda row: "R" + row["rate"], lambda row: int(row["rep"][1:]), "yield", "kg/ha", without=(("R100", 2),))),
  Case(
    "Counts analysed as log(x + 1): larvae on rice", f"{gomez}, Tables 7.14 to 7.17",
    [Figure("replications, sum of squares", "0.95666", _ss("block")), Figure("treatments, sum of squares", "3.98235", _ss("treatment")),
     Figure("error, sum of squares", "2.09615", _ss("error")), Figure("total, sum of squares", "7.03516", _ss("total")),
     Figure("treatments, F", "5.70", _f("treatment")),
     *[Figure(f"mean of {treatment} on the log scale", mean, _mean(treatment), 0.00006, "the book averages values it had rounded")
       for treatment, mean in (("T1", "0.6037"), ("T5", "1.1963"), ("T7", "0.0752"), ("T9", "0.9307"))],
     Figure("LSD at 5 %", "0.4313", _lsd(0.05), 0.0005, "the book multiplies its tabulated t and rounded error")],
    _by(analyzeRcbd),
    _blocks("Larvae", "gomezLarvae.csv", lambda row: row["treatment"], lambda row: int(row["replication"]), "larvae", "",
            {"measurementKind": "count", "transform": "log10", "transformOffset": 1.0})),
  Case(
    "Randomized complete blocks: corn borer counts", "Stirrett, Beall & Timonin (1937), Scientific Agriculture 17:587-591, means as agridat prints them",
    [Figure(f"mean of {treatment}", mean, _mean(treatment))
     for treatment, mean in (("None", "61.13333"), ("Early", "62.93333"), ("Late", "40.93333"), ("Both", "47.86667"))],
    _by(analyzeRcbd), _blocks("Borers", "stirretBorers.csv", lambda row: row["trt"], lambda row: int(row["block"]), "count1", "")),
  Case(
    "Critical values", "Standard tables of t, F and the studentized range (Harter 1960); Dunnett (1964), Biometrics 20:482-491, two-sided",
    [Figure("t, 5 %, 15 degrees of freedom", "2.131", lambda _: tCriticalValue(0.025, 15)), Figure("t, 1 %, 15 degrees of freedom", "2.947", lambda _: tCriticalValue(0.005, 15)),
     Figure("F, 5 %, 3 and 6 degrees of freedom", "4.76", lambda _: _fQuantile(0.05, 3, 6)), Figure("F, 1 %, 5 and 14 degrees of freedom", "4.69", lambda _: _fQuantile(0.01, 5, 14)),
     Figure("studentized range, 5 %, 3 means, 10 degrees of freedom", "3.88", lambda _: studentizedRangeQuantile(0.95, 3, 10)),
     Figure("studentized range, 5 %, 5 means, 20 degrees of freedom", "4.23", lambda _: studentizedRangeQuantile(0.95, 5, 20)),
     Figure("studentized range, 5 %, 10 means, 30 degrees of freedom", "4.82", lambda _: studentizedRangeQuantile(0.95, 10, 30)),
     Figure("studentized range, 1 %, 3 means, 10 degrees of freedom", "5.27", lambda _: studentizedRangeQuantile(0.99, 3, 10)),
     Figure("Dunnett, 5 %, 6 treatments and a check, 24 degrees of freedom", "2.76", lambda _: dunnettQuantile(0.95, equalLoadings(6), 24))],
    lambda _: None),
]


def runCases() -> list[CaseOutcome]:
  """Compute every figure of every case."""
  outcomes = []
  for case in cases:
    result = case.analyse(None if case.document is None else case.document())
    outcomes.append(CaseOutcome(case, [FigureOutcome(figure, float(figure.compute(result))) for figure in case.figures]))
  return outcomes
