# SPDX-License-Identifier: Apache-2.0
"""Alpha-lattices: the designs made, against the theory and a published one, and the analysis of John and Williams' oats against R."""

import csv
import re

import numpy
import pytest
from pydantic import ValidationError

from analysisDocuments import entries, kinds, lattice
from openfurrow.analysis import AnalysisError, MeanComparison, analyzeAlphaLattice, analyzeRandomBlocks, compareWithControl, differenceStandardError, separateMeans
from openfurrow.analysis.anova import meanStandardError
from openfurrow.analysis.missingPlots import MissingPlotPolicy
from openfurrow.analysis.unusual import unusualValues
from openfurrow.analysisRuns import computeResults
from openfurrow.design import generateLayout
from openfurrow.design.alphaLattice import alphaArray, averageEfficiency, blocksOf, incidence
from openfurrow.identity import Actor
from openfurrow.importers.layoutCsv import readLayoutCsv
from openfurrow.reports import buildReport
from openfurrow.schema import Observation, TrialDocument, TrialLayout, TrialPackage
from openfurrow.schema.layout import PlotAssignment
from openfurrow.schema.treatment import TreatmentRole
from openfurrow.service import createApp
from openfurrow.validation import dataFolder
from openfurrow.version import schemaVersion
from openfurrow.workspace import Workspace
from storeHelpers import standardStudy


def packageOf(treatments, design, treatmentCodes=None):
  codes = treatmentCodes or [f"V{number}" for number in range(1, treatments + 1)]
  return TrialPackage.model_validate({
    "schemaVersion": schemaVersion, "trial": {"trialCode": "ALPHA", "title": "Varieties", "crop": "Oats", "season": "1", "site": "S", "objective": "Compare"},
    "treatments": [{"treatmentCode": code, "name": code} for code in codes], "design": {"designType": "alphaLattice"} | design,
    "ratings": [{"ratingCode": "Y", "name": "Yield", "dataType": "numeric", "unit": "t/ha"}], "assessments": [{"assessmentCode": "Y", "ratingCode": "Y"}]})


def generated(treatments, blocks, replications, seed=7):
  return generateLayout(packageOf(treatments, {"replications": replications, "incompleteBlocks": blocks, "randomizationMethod": "sha256AlphaLattice1", "randomizationSeed": seed}))


@pytest.fixture(scope="module")
def oats():
  """The trial of John and Williams (1995, page 146), its plots in field order."""
  with (dataFolder / "johnAlphaLattice.csv").open(encoding="utf-8", newline="") as handle:
    rows = list(csv.DictReader(handle))
  package = packageOf(24, {"replications": 3, "incompleteBlocks": 6, "randomizationMethod": "imported"}, sorted({row["variety"] for row in rows}))
  plots, count = [], {}
  for row in rows:
    replicate = int(row["replicate"])
    count[replicate] = count.get(replicate, 0) + 1
    plots.append(PlotAssignment(plotNumber=100 * replicate + count[replicate], block=replicate, positionInBlock=count[replicate], incompleteBlock=int(row["block"]), treatmentCode=row["variety"]))
  return package, TrialLayout.forPackage(package, plots, []), [Observation(plotNumber=plot.plotNumber, assessmentCode="Y", value=float(row["yield"])) for plot, row in zip(plots, rows)]


def concurrences(blocks):
  together = blocks @ blocks.T
  return together[~numpy.eye(len(together), dtype=bool)]


@pytest.mark.parametrize("treatments, blocks, replications", [(24, 6, 3), (24, 6, 2), (23, 6, 3), (30, 5, 4), (9, 3, 2), (40, 8, 6), (13, 4, 3)])
def testEveryReplicationHoldsEachTreatmentOnceInBlocksOfNearlyOneSize(treatments, blocks, replications):
  layout = generated(treatments, blocks, replications)
  found = blocksOf(layout)
  assert found.shape == (treatments, blocks * replications) and set(found.sum(axis=1)) == {replications}
  sizes = found.sum(axis=0)
  assert sizes.max() == -(-treatments // blocks) and sizes.max() - sizes.min() <= 1 and sizes.reshape(replications, blocks).sum(axis=1).tolist() == [treatments] * replications
  assert [plot.positionInBlock for plot in layout.plots] == [place for _ in range(replications) for place in range(1, treatments + 1)]
  for replication in range(1, replications + 1):
    walked = [plot.incompleteBlock for plot in layout.plots if plot.block == replication]
    assert walked == sorted(walked), "the plots of an incomplete block stand together"


@pytest.mark.parametrize("treatments, blocks, replications, pairs", [
  # Where an alpha design with no pair together more than once exists (Patterson and Williams, 1976), it is found.
  (24, 6, 2, 1), (24, 6, 3, 1), (25, 5, 3, 1), (30, 6, 3, 1), (49, 7, 4, 1), (48, 8, 3, 1), (100, 20, 2, 1)])
def testNoTwoTreatmentsMeetMoreThanTheyMust(treatments, blocks, replications, pairs):
  assert concurrences(blocksOf(generated(treatments, blocks, replications))).max() == pairs


def testTheDesignIsAsEfficientAsThePublishedOneAndAsTheSquareLattice(oats):
  _, published, _ = oats
  assert averageEfficiency(blocksOf(published)) == pytest.approx(0.7264882, abs=1e-7) == averageEfficiency(blocksOf(generated(24, 6, 3)))
  # A lattice square in three replications: E = (k + 1)(r - 1) / ((k + 1)(r - 1) + r), Yates (1936).
  assert averageEfficiency(blocksOf(generated(25, 5, 3))) == pytest.approx(6 * 2 / (6 * 2 + 3), abs=1e-12)
  assert averageEfficiency(numpy.ones((6, 4), dtype=int)) == pytest.approx(1.0) and averageEfficiency(numpy.eye(4, dtype=int)) == 0.0


@pytest.mark.parametrize("treatments, blocks, replications", [(24, 6, 3), (30, 6, 2), (50, 10, 3), (80, 10, 2), (36, 6, 3)])
def testTheEfficiencyComesNearTheBoundOfAnyResolvableDesign(treatments, blocks, replications):
  bound = (treatments - 1) * (replications - 1) / ((treatments - 1) * (replications - 1) + replications * (blocks - 1))
  assert 0.93 * bound < averageEfficiency(incidence(alphaArray(treatments, blocks, replications), blocks, treatments)) <= bound + 1e-12


def testTheLayoutFollowsFromTheSeed():
  same, other = generated(24, 6, 3), generated(24, 6, 3, seed=8)
  assert same == generated(24, 6, 3) != other
  assert alphaArray(12, 4, 2).tolist() == [[0, 0], [0, 2], [0, 1]] and alphaArray(24, 6, 3).tolist() == [[0, 0, 0], [0, 5, 4], [0, 1, 3], [0, 2, 5]]
  assert " ".join(plot.treatmentCode for plot in generated(12, 4, 2).plots) == "V7 V1 V8 V4 V10 V5 V6 V12 V2 V11 V9 V3 V12 V7 V3 V8 V9 V5 V11 V4 V2 V1 V10 V6"


def testTreatmentsAreSpreadOverSymbolsBlocksAndPlaces():
  first = [generated(12, 4, 2, seed).plots[0] for seed in range(600)]
  counts = numpy.array([sum(plot.treatmentCode == f"V{number}" for plot in first) for number in range(1, 13)])
  assert ((counts - 50) ** 2 / 50).sum() < 31.3, "chi-square with 11 degrees of freedom at 0.001"


@pytest.mark.parametrize("design, message", [
  ({"replications": 2, "randomizationMethod": "sha256AlphaLattice1", "randomizationSeed": 1}, "says how many incompleteBlocks"),
  ({"replications": 2, "incompleteBlocks": 7, "randomizationMethod": "sha256AlphaLattice1", "randomizationSeed": 1}, "12 treatments do not fill 7 incomplete blocks"),
  ({"replications": 2, "incompleteBlocks": 4, "randomizationMethod": "sha256FisherYates1", "randomizationSeed": 1}, "made by the method sha256AlphaLattice1"),
  ({"replications": 2, "incompleteBlocks": 4, "randomizationMethod": "sha256AlphaLattice1", "randomizationSeed": 1, "firstBlockInTreatmentOrder": True}, "none is kept in treatment order"),
  ({"designType": "rcbd", "replications": 2, "incompleteBlocks": 4, "randomizationMethod": "sha256FisherYates1", "randomizationSeed": 1}, "no other design does")])
def testADesignThatCannotBeIsRefused(design, message):
  with pytest.raises(ValidationError, match=message):
    packageOf(12, design)


def testALayoutWhoseBlocksDoNotHoldTogetherIsRefused():
  layout = generated(12, 4, 2)
  package = packageOf(12, {"replications": 2, "incompleteBlocks": 4, "randomizationMethod": "imported"})
  repeated = [plot if plot.block == 1 else first.model_copy(update={"plotNumber": plot.plotNumber, "block": 2}) for plot, first in zip(layout.plots, layout.plots[:12] * 2)]
  for plots, message in ((repeated, "are never compared"), ([plot.model_copy(update={"incompleteBlock": None}) for plot in layout.plots], "names its incompleteBlock"),
                         ([plot.model_copy(update={"incompleteBlock": min(plot.incompleteBlock, 3)}) for plot in layout.plots], "it needs 1..4")):
    with pytest.raises(ValidationError, match=message):
      TrialLayout.forPackage(package, plots, [])


def testALayoutFileGivesTheIncompleteBlocks():
  layout = generated(12, 4, 2)
  text = "plotNumber,block,positionInBlock,incompleteBlock,treatmentCode\n" + "".join(
    f"{plot.plotNumber},{plot.block},{plot.positionInBlock},{plot.incompleteBlock},{plot.treatmentCode}\n" for plot in layout.plots)
  assert readLayoutCsv(text.encode("utf-8")).plots == layout.plots


def testTheAnalysisWithinBlocksAgreesWithR(oats):
  """R 4.6.2: lm(yield ~ rep/block + gen), its anova against the models without gen and without rep:block, and emmeans."""
  result = analyzeAlphaLattice("Y", *oats)
  own = {row.source: row for row in result.table}
  assert {source: (row.degreesOfFreedom, pytest.approx(squares, rel=1e-10)) for (source, row), squares in zip(own.items(), (
    6.13548670083, 3.60359903189, 10.0618989077, 2.58735522728, 26.40297226))} == {source: (row.degreesOfFreedom, row.sumOfSquares) for source, row in own.items()}
  assert [own[name].degreesOfFreedom for name in ("block", "incompleteBlock", "treatment", "error")] == [2, 15, 23, 31]
  assert (own["treatment"].fStatistic, own["treatment"].pValue) == (pytest.approx(5.24153, abs=5e-6), pytest.approx(1.4588e-05, abs=5e-10))
  assert (own["incompleteBlock"].fStatistic, own["incompleteBlock"].pValue) == (pytest.approx(2.8784, abs=5e-5), pytest.approx(0.0062546, abs=5e-8))
  assert [mean.mean for mean in result.treatmentMeans[:4]] == pytest.approx([5.0759785606396, 4.4726252007810, 3.6110264109932, 4.5354115513557], rel=1e-12)
  assert meanStandardError(result, 0) == pytest.approx(0.19472737844645, rel=1e-11)
  assert [differenceStandardError(result, 0, other) for other in (1, 2, 3, 4)] == pytest.approx([0.28411052393425, 0.28135360869089, 0.28135360869089, 0.26451110363228], rel=1e-11)
  pairs = {(one.firstTreatmentCode, one.secondTreatmentCode): one for one in separateMeans(result, 0.05, MeanComparison.protectedLSD).comparisons}
  assert pairs["G01", "G02"].significant and not pairs["G01", "G04"].significant, "P is 0.0418 and 0.0639"


def testWithPlotsMissingTooItAgreesWithR(oats):
  package, layout, observations = oats
  short = [one for place, one in enumerate(observations) if place not in (4, 29, 60)]
  with pytest.raises(AnalysisError, match="analysis.missingPlots is 'refuse'"):
    analyzeAlphaLattice("Y", package, layout, short)
  result = analyzeAlphaLattice("Y", package, layout, short, MissingPlotPolicy.leastSquares)
  own = {row.source: row for row in result.table}
  assert (own["treatment"].sumOfSquares, own["error"].sumOfSquares, own["error"].degreesOfFreedom) == (pytest.approx(9.35346818787, rel=1e-10), pytest.approx(2.50089261963, rel=1e-10), 28)
  assert [mean.mean for mean in result.treatmentMeans[:2]] == pytest.approx([5.0885029172907, 4.4800654036244], rel=1e-12)
  assert [meanStandardError(result, index) for index in (0, 1)] == pytest.approx([0.20305131154685, 0.20757773590502], rel=1e-11)
  assert [cell.treatmentCode for cell in result.missingCells] == ["G21", "G15", "G12"]


def testRandomBlocksGiveThePublishedVariances(oats):
  """Residual 0.08523 and block 0.06194 (agridat, by lme4), and 0.07010875 as the mean variance of a difference (by ASReml); means, F and standard errors by lmerTest 3.1 and
  emmeans in R 4.6.2. The degrees of freedom are Satterthwaite's worked out in R from the restricted likelihood itself, with numDeriv."""
  result = analyzeRandomBlocks("Y", *oats)
  assert {one.source: one.variance for one in result.components} == {
    "block": pytest.approx(0.1139476, abs=5e-7), "incompleteBlock": pytest.approx(0.0619439, abs=5e-7), "error": pytest.approx(0.0852251, abs=5e-7)}
  [test] = result.tests
  assert (test.numeratorDegreesOfFreedom, test.fStatistic, test.denominatorDegreesOfFreedom) == (23, pytest.approx(5.44779, abs=5e-6), pytest.approx(34.71485, abs=1e-3))
  means = {one.codes[0]: one for one in result.means[0].means}
  assert [means[name].mean for name in ("G01", "G02", "G03", "G04")] == pytest.approx([5.1076995, 4.4785321, 3.4991997, 4.4900945], abs=1e-6)
  assert (means["G01"].standardError, means["G01"].degreesOfFreedom) == (pytest.approx(0.276076, abs=1e-6), pytest.approx(6.19, abs=0.005))
  completeBlocks = (3.60359903189 + 2.58735522728) / 46 * 2 / 3
  assert result.relativeEfficiency == pytest.approx(completeBlocks / 0.07010875, rel=1e-5)


def testDunnettTakesEachTreatmentsOwnStandardError(oats):
  package, layout, observations = oats
  treatments = [one.model_copy(update={"role": TreatmentRole.untreatedControl}) if one.treatmentCode == "G01" else one for one in package.treatments]
  result = analyzeAlphaLattice("Y", package, layout, observations)
  comparison = compareWithControl(result, package.model_copy(update={"treatments": treatments}), 0.05)
  assert comparison.criticalDifference is None and len(comparison.comparisons) == 23


def testTheValueRsOutlierTestFindsIsFound(oats):
  """car 3.1's outlierTest of lm(yield ~ rep/block + gen): the third plot, rstudent 4.310903, Bonferroni p 0.01162597."""
  [found] = unusualValues("Y", *oats)
  assert (found.plotNumber, found.treatmentCode) == (103, "G05")
  assert (found.studentizedResidual, found.probability) == (pytest.approx(4.310903, abs=5e-7), pytest.approx(0.01162597, abs=5e-9))


def testTheReportGivesBothAnalysesInEveryLanguage(oats):
  document = TrialDocument(package=oats[0], layout=oats[1].plots, observations=oats[2])
  text = buildReport(*oats)
  assert "- Design: Alpha-lattice (resolvable incomplete blocks)" in text and "- Incomplete blocks in each replication: 6" in text and "- Plots in an incomplete block: 4" in text
  assert "- Average efficiency factor within the incomplete blocks (complete blocks have 1): 0.726" in text
  assert re.search(r"\| Incomplete blocks within replications \| 15 \| 3\.6036 \| 0\.2402 \| 2\.88 \|", text)
  assert "Its comparisons are 128 % as efficient" in text and "| Incomplete blocks within replications | 0.0619 |" in text
  for locale in ("en-GB", "es", "fr", "ar"):
    assert "report." not in re.sub(r"`[^`]*`", "", buildReport(*oats, locale=locale))
  results = computeResults(document, {"analysis.significanceLevel": 0.05, "analysis.meanComparison": "protectedLSD", "analysis.missingPlots": "refuse", "analysis.blocks": "fixed"})
  assert results["Y"]["random blocks"]["relativeEfficiency"] == pytest.approx(1.2799, abs=1e-3)


def testTheFormSetsOneUpAndThePageShowsItsBlocks(newStore):
  location = newStore("alpha")
  workspace = Workspace.create(location, Actor.operator("t"))
  place = standardStudy(workspace)
  form = {"trialCode": "ALPHA", "title": "Varieties", "crop": "Oats", "season": "1", "site": "S", "objective": "Compare", "place": place, "create": "yes", "designType": "alphaLattice", "replications": "3",
          "treatmentsRows": "20", "assessmentsRows": "1", "assessments-0-code": "Y", "assessments-0-name": "Yield", "assessments-0-dataType": "numeric", "layoutSource": "generate", "seed": "5"}
  form |= {f"treatments-{row}-{field}": f"V{row + 1}" for row in range(20) for field in ("code", "name")}
  client = createApp(location).test_client()
  answer = client.post("/trials/form", data=form, headers={"Origin": "http://localhost"})
  assert answer.status_code == 302, answer.text[-3000:]
  design = workspace.loadPackage("ALPHA").design
  assert (design.incompleteBlocks, design.randomizationMethod.value, design.randomizationSeed) == (4, "sha256AlphaLattice1", 5)
  page = client.get("/trials/ALPHA").text
  assert page.count("Incomplete block 4") == 3 and "Main plot" not in page
  refused = client.post("/trials/form", data=form | {"trialCode": "B", "incompleteBlocks": "many"}, headers={"Origin": "http://localhost"})
  assert refused.status_code == 400 and "a whole number from 2" in refused.text
  units = client.get("/brapi/v2/observationunits?observationUnitLevelRelationshipName=sub-block&observationUnitLevelRelationshipCode=4").json["result"]["data"]
  assert len(units) == 15
  workspace.close()


def testTheKindsOtherProgramsAreTriedWithAreThese():
  document = kinds["alpha-lattice"]()
  assert document.package.design.incompleteBlocks == lattice["incompleteBlocks"] and len(document.package.treatments) == len(entries) == 11
