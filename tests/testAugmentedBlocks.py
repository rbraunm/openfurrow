# SPDX-License-Identifier: Apache-2.0
"""Augmented designs: the layouts made and those refused, and the analysis against agricolae and R."""

import re

import numpy
import pytest
from pydantic import ValidationError

from analysisDocuments import augmented, documentOf, newLines
from openfurrow.analysis import AnalysisError, MeanComparison, analyzeAugmentedBlocks, analyzeRandomBlocks, assessAssumptions, compareWithControl, differenceStandardError, separateMeans
from openfurrow.analysis.anova import meanStandardError
from openfurrow.analysis.missingPlots import MissingPlotPolicy
from openfurrow.analysis.unusual import unusualValues
from openfurrow.design import generateLayout
from openfurrow.identity import Actor
from openfurrow.reports import buildReport
from openfurrow.schema import Observation, TrialLayout, TrialPackage
from openfurrow.schema.layout import PlotAssignment
from openfurrow.service import createApp
from openfurrow.version import schemaVersion
from openfurrow.workspace import Workspace
from storeHelpers import standardStudy

# Petersen (1994), Agricultural Field Experiments: twelve treatments, of which A to D stand in every block; the example of agricolae's DAU.test.
petersen = {1: "A83 B77 C78 D78 g70 k75 l74", 2: "A79 B81 C81 D91 e79 i78", 3: "A92 B79 C87 D81 f89 h96 j82"}


def packageOf(checks, entries, design):
  treatments = [{"treatmentCode": code, "name": code, "role": "reference"} for code in checks] + [{"treatmentCode": code, "name": code} for code in entries]
  return TrialPackage.model_validate({
    "schemaVersion": schemaVersion, "trial": {"trialCode": "AUG", "title": "New lines", "crop": "Wheat", "season": "1", "site": "S", "objective": "Compare"}, "treatments": treatments,
    "design": {"designType": "augmentedBlocks", "randomizationMethod": "sha256FisherYates1", "randomizationSeed": 3} | design,
    "ratings": [{"ratingCode": "Y", "name": "Yield", "dataType": "numeric", "unit": "bu/ac"}], "assessments": [{"assessmentCode": "Y", "ratingCode": "Y"}]})


def planted(plots):
  package = packageOf("ABCD", "efghijkl", {"replications": 3, "randomizationMethod": "imported", "randomizationSeed": None})
  return package, TrialLayout.forPackage(package, plots, [])


@pytest.fixture(scope="module")
def example():
  stands = [(block, place, one[0], float(one[1:])) for block, row in petersen.items() for place, one in enumerate(row.split(), start=1)]
  package, layout = planted([PlotAssignment(plotNumber=100 * block + place, block=block, positionInBlock=place, treatmentCode=code) for block, place, code, _ in stands])
  return package, layout, [Observation(plotNumber=100 * block + place, assessmentCode="Y", value=value) for block, place, _, value in stands]


@pytest.mark.parametrize("checks, entries, blocks", [(3, 50, 6), (2, 7, 4), (4, 8, 3), (5, 120, 7)])
def testEveryBlockHasEveryCheckAndEachEntryStandsOnce(checks, entries, blocks):
  package = packageOf([f"C{number}" for number in range(checks)], [f"N{number}" for number in range(entries)], {"replications": blocks})
  layout = generateLayout(package)
  assert layout == generateLayout(package) and len(layout.plots) == checks * blocks + entries
  held = {block: [plot.treatmentCode for plot in layout.plots if plot.block == block] for block in range(1, blocks + 1)}
  assert all(set(package.checkCodes) <= set(codes) and len(codes) == len(set(codes)) for codes in held.values())
  assert max(map(len, held.values())) - min(map(len, held.values())) <= 1
  assert [plot.positionInBlock for plot in layout.plots if plot.block == 1] == list(range(1, len(held[1]) + 1))


def testChecksAndEntriesComeToEveryPlace():
  first = [generateLayout(packageOf(["A", "B"], ["x", "y", "z", "u"], {"replications": 2, "randomizationSeed": seed})).plots[0].treatmentCode for seed in range(800)]
  counts = {code: first.count(code) for code in "ABxyzu"}
  expected = {code: 800 / 4 if code in "AB" else 800 / 8 for code in counts}
  assert sum((counts[code] - expected[code]) ** 2 / expected[code] for code in counts) < 20.5, "chi-square with 5 degrees of freedom at 0.001"


@pytest.mark.parametrize("checks, entries, design, message", [
  (["A"], ["x", "y"], {"replications": 3}, "two or more checks"), (["A", "B"], [], {"replications": 3}, "and entries, which are the others; this one has 2 of 2"),
  (["A", "B"], ["x"], {"replications": 3, "firstBlockInTreatmentOrder": True}, "none is kept in treatment order"),
  (["A", "B"], ["x"], {"replications": 3, "checkArrangement": "adjacent"}, "checks are treatments of their own")])
def testADesignThatCannotBeIsRefused(checks, entries, design, message):
  with pytest.raises(ValidationError, match=message):
    packageOf(checks, entries, design)


@pytest.mark.parametrize("change, message", [
  (lambda plots: plots[1:], r"block 1 of an augmented design has every check; \['A'\]"), (lambda plots: plots[:-1], r"stands on one plot: \['j'\] do not"),
  (lambda plots: [*plots[:-1], plots[-1].model_copy(update={"treatmentCode": "h"})], r"stands on one plot: \['h', 'j'\] do not"),
  (lambda plots: [plots[0], plots[1].model_copy(update={"positionInBlock": 1}), *plots[2:]], "two plots at the same position")])
def testALayoutThatIsNotAugmentedIsRefused(example, change, message):
  with pytest.raises(ValidationError, match=message):
    planted(change(example[1].plots))


def testPetersensExampleAgreesWithAgricolaeAndR(example):
  """agricolae 1.3's DAU.test for the table, the means and the four standard errors; R 4.6.2 (lm, emmeans) for the adjusted parts of the treatments and an entry's standard error."""
  result = analyzeAugmentedBlocks("Y", *example)
  own = {row.source: (row.degreesOfFreedom, round(row.sumOfSquares, 5)) for row in result.table}
  assert own == {"block": (2, 69.5), "treatment": (11, 285.09524), "checks": (3, 52.91667), "entries": (7, 215.16857), "checksAgainstEntries": (1, 15.04167), "error": (6, 161.83333),
                 "total": (19, 807.0)}
  rows = {row.source: row for row in result.table}
  assert (round(rows["treatment"].fStatistic, 5), round(rows["treatment"].pValue, 5), round(rows["block"].fStatistic, 5), round(rows["checks"].pValue, 5)) == (0.96091, 0.54992, 1.28836, 0.60917)
  means = {mean.treatmentCode: (round(mean.mean, 6), mean.observationCount) for mean in result.treatmentMeans}
  assert means == {"A": (84.666667, 3), "B": (79.0, 3), "C": (82.0, 3), "D": (83.333333, 3), "e": (78.25, 1), "f": (86.5, 1), "g": (73.25, 1), "h": (93.5, 1), "i": (77.25, 1),
                   "j": (79.5, 1), "k": (78.25, 1), "l": (77.25, 1)}
  place = {mean.treatmentCode: index for index, mean in enumerate(result.treatmentMeans)}
  assert [differenceStandardError(result, place[one], place[other]) for one, other in ("AB", "gk", "ge", "gA")] == pytest.approx([4.240457697, 7.344688179, 8.211611021, 6.360686546], rel=1e-9)
  assert (round(meanStandardError(result, place["A"]), 2), round(meanStandardError(result, place["e"]), 2)) == (3.0, 5.61)


def testALostEntryLeavesTheTrialAndALostCheckPlotItsBlock(example):
  """R 4.6.2: lm(yield ~ block + trt) without the second and the twelfth plot."""
  package, layout, observations = example
  short = [one for place, one in enumerate(observations) if place not in (1, 11)]
  with pytest.raises(AnalysisError, match="analysis.missingPlots is 'refuse'"):
    analyzeAugmentedBlocks("Y", package, layout, short)
  result = analyzeAugmentedBlocks("Y", package, layout, short, MissingPlotPolicy.leastSquares)
  own = {row.source: (row.degreesOfFreedom, round(row.sumOfSquares, 6)) for row in result.table}
  assert (own["block"], own["treatment"], own["error"]) == ((2, 66.625), (10, 280.339286), (5, 158.708333))
  means = {mean.treatmentCode: round(mean.mean, 1) for mean in result.treatmentMeans}
  assert "e" not in means and means == {"A": 84.7, "B": 78.2, "C": 82.0, "D": 83.3, "f": 86.3, "g": 73.7, "h": 93.3, "i": 77.0, "j": 79.3, "k": 78.7, "l": 77.7}
  assert [cell.treatmentCode for cell in result.missingCells] == ["B", "e"]


def testAssumptionsAreJudgedOnTheChecks(example):
  package, layout, observations = example
  checks = [(plot.block, plot.treatmentCode, one.value) for plot, one in zip(layout.plots, observations) if plot.treatmentCode in "ABCD"]
  table = numpy.array([[next(value for of, code, value in checks if (of, code) == (block, check)) for check in "ABCD"] for block in (1, 2, 3)])
  residuals = table - table.mean(axis=0) - table.mean(axis=1, keepdims=True) + table.mean()
  from scipy.stats import shapiro
  found = assessAssumptions("Y", *example)
  assert (found.normality.statistic, found.normality.pValue) == (pytest.approx(shapiro(residuals.ravel()).statistic, abs=1e-6), pytest.approx(shapiro(residuals.ravel()).pvalue, abs=1e-5))
  assert found.equalVariance.computed and unusualValues("Y", *example) == []


def testComparisonsAndRandomBlocks(example):
  package, layout, observations = example
  result = analyzeAugmentedBlocks("Y", *example)
  separation = separateMeans(result, 0.05, MeanComparison.tukeyHSD)
  assert len(separation.comparisons) == 66 and separation.criticalDifference is None
  control = [one.model_copy(update={"role": type(one.role).untreatedControl}) if one.treatmentCode == "A" else one for one in package.treatments]
  assert len(compareWithControl(result, package.model_copy(update={"treatments": control}), 0.05).comparisons) == 11
  mixed = analyzeRandomBlocks("Y", *example)
  assert [one.source for one in mixed.components] == ["block", "error"] and mixed.relativeEfficiency is None


def testTheReportSaysWhatADifferenceMustBe(example):
  text = buildReport(*example)
  assert "- Checks in every block: A, B, C, D" in text and "- Entries, each on one plot: 8" in text and "- Plots: 20" in text
  assert "| Checks against entries | 1 | 15.0417 |" in text
  # t(0.025; 6) = 2.4469
  for kind, error, least in (("two checks", "4.240", "10.376"), ("a check and an entry", "6.361", "15.564"), ("two entries of one block", "7.345", "17.972"),
                             ("two entries of different blocks", "8.212", "20.093")):
    assert f"| {kind} | {error} | {least} |" in text
  for locale in ("en-GB", "es", "fr", "ar"):
    assert "report." not in re.sub(r"`[^`]*`", "", buildReport(*example, locale=locale))


def testALargeTrialIsReportedWithoutLettersNobodyCouldRead():
  lines = newLines[:3] + [{"treatmentCode": f"N{number:03d}", "name": f"Line {number}"} for number in range(150)]
  document = documentOf(augmented | {"replications": 10}, treatments=lines)
  held = document.package, TrialLayout.forPackage(document.package, document.layout, []), document.observations
  assert {group.group for group in separateMeans(analyzeAugmentedBlocks("YIELD", *held), 0.05, MeanComparison.lsd).groups} == {None}
  text = buildReport(*held)
  assert "More than 52 groups of means overlap" in text and "| Group |" not in text and "(53)" not in text


def testTheFormSetsOneUpAndBrAPINamesItsChecks(newStore):
  location = newStore("augmented")
  workspace = Workspace.create(location, Actor.operator("t"))
  place = standardStudy(workspace)
  document = documentOf(augmented, treatments=newLines)
  form = {"trialCode": "AUG", "title": "New lines", "crop": "Wheat", "season": "1", "site": "S", "objective": "Compare", "place": place, "create": "yes", "designType": "augmentedBlocks",
          "replications": "4", "treatmentsRows": str(len(newLines)), "assessmentsRows": "1", "assessments-0-code": "Y", "assessments-0-name": "Yield", "assessments-0-dataType": "numeric",
          "layoutSource": "generate", "seed": "5"}
  form |= {f"treatments-{row}-{field}": one.get(key, "") for row, one in enumerate(newLines) for field, key in (("code", "treatmentCode"), ("name", "name"), ("role", "role"))}
  client = createApp(location).test_client()
  answer = client.post("/trials/form", data=form, headers={"Origin": "http://localhost"})
  assert answer.status_code == 302, answer.text[-2000:]
  assert workspace.layoutFor("AUG").plots == document.layout
  units = client.get("/brapi/v2/observationunits").json["result"]["data"]
  kinds = [one["observationUnitPosition"]["entryType"] for one in units]
  assert (len(units), kinds.count("CHECK"), kinds.count("TEST")) == (22, 12, 10)
  assert client.get("/trials/AUG").status_code == 200
  workspace.close()
