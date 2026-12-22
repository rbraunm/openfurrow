# SPDX-License-Identifier: Apache-2.0
"""Treatments compared by ranks: Conover's own examples as agricolae 1.3 and PMCMRplus compute them, and invented trials against scipy."""

import re
from itertools import permutations

import pytest
from scipy import stats

from analysisDocuments import codes, documentOf
from openfurrow.analysis import AnalysisError, RankTests, analyzeRanks
from openfurrow.analysis.missingPlots import MissingPlotPolicy
from openfurrow.analysis.randomBlocks import BlockEffects
from openfurrow.analysisRuns import computeResults
from openfurrow.identity import Actor
from openfurrow.reports import buildReport
from openfurrow.schema import Observation, TrialLayout
from openfurrow.service import createApp
from openfurrow.workspace import Workspace
from storeHelpers import standardStudy

# Conover (1999), Practical Nonparametric Statistics: twelve homeowners judge four grasses; yields of corn by four methods. The data sets grass and corn of agricolae.
grass = {"t1": [4, 4, 3, 3, 4, 2, 1, 2, 3.5, 4, 4, 3.5], "t2": [3, 2, 1.5, 1, 2, 2, 3, 4, 1, 1, 2, 1], "t3": [2, 3, 1.5, 2, 1, 2, 2, 1, 2, 3, 3, 2], "t4": [1, 1, 4, 4, 3, 4, 4, 3, 3.5, 2, 1, 3.5]}
corn = {"1": [83, 91, 94, 89, 89, 96, 91, 92, 90], "2": [91, 90, 81, 83, 84, 83, 88, 91, 89, 84], "3": [101, 100, 91, 93, 96, 95, 94], "4": [78, 82, 81, 77, 79, 81, 80, 81]}
words = [{"ratingCode": "VIG", "name": "Vigour", "dataType": "ordinal", "allowedValues": ["poor", "fair", "good", "lush"]}]
vigour = [{"assessmentCode": "VIG", "ratingCode": "VIG"}]


def heldBy(document, observations=None, assessmentCode="YIELD"):
  return assessmentCode, document.package, TrialLayout.forPackage(document.package, document.layout, []), document.observations if observations is None else observations


def judged():
  document = documentOf({"designType": "rcbd", "replications": 12}, treatments=[{"treatmentCode": code, "name": code} for code in grass])
  return heldBy(document, [Observation(plotNumber=plot.plotNumber, assessmentCode="YIELD", value=float(grass[plot.treatmentCode][plot.block - 1])) for plot in document.layout])


def harvested():
  document, given = documentOf({"designType": "crd", "replications": 10}, treatments=[{"treatmentCode": code, "name": code} for code in corn]), {code: list(values) for code, values in corn.items()}
  return heldBy(document, [Observation(plotNumber=plot.plotNumber, assessmentCode="YIELD", value=float(given[plot.treatmentCode].pop())) for plot in document.layout if given[plot.treatmentCode]])


def testConoversGrassesAgreeWithAgricolae():
  result = analyzeRanks(*judged())
  assert (result.method, result.blockCount, result.degreesOfFreedom, result.errorDegreesOfFreedom) == ("friedman", 12, 3, 33)
  assert (result.chiSquare, result.chiSquarePValue, result.fStatistic, result.pValue) == pytest.approx((8.09734513274, 0.0440421378217, 3.19219790676, 0.0362154746433), rel=1e-10)
  assert result.leastDifference * 12 == pytest.approx(11.4816775947, rel=1e-10), "the least difference of rank sums"
  assert [(one.treatmentCode, one.meanRank * 12, one.median, one.group) for one in result.treatments] == [
    ("t1", pytest.approx(38), 3.5, "a"), ("t4", pytest.approx(34), 3.25, "ab"), ("t3", pytest.approx(24.5), 2.0, "b"), ("t2", pytest.approx(23.5), 2.0, "b")]


def testConoversCornAgreesWithAgricolae():
  with pytest.raises(AnalysisError, match="has missing values, on plots"):
    analyzeRanks(*harvested())
  result = analyzeRanks(*harvested(), MissingPlotPolicy.leastSquares)
  assert (result.method, result.blockCount, result.fStatistic, result.degreesOfFreedom, result.errorDegreesOfFreedom) == ("kruskalWallis", None, None, 3, 30)
  assert (result.chiSquare, result.pValue) == pytest.approx((25.628835867, 1.14057277703e-05), rel=1e-9)
  assert [(one.treatmentCode, one.plotCount, round(one.meanRank, 7), one.group) for one in result.treatments] == [
    ("3", 7, 29.5714286, "a"), ("1", 9, 21.8333333, "b"), ("2", 10, 15.3, "c"), ("4", 8, 4.8125, "d")]
  assert result.leastDifference is None, "each pair has its own, as the methods have different numbers of plots"


def testPairsAreToldApartWhereAgricolaeTellsThemApart():
  result = analyzeRanks(*harvested(), MissingPlotPolicy.leastSquares, significanceLevel=0.007)
  # P of 1 against 2 is 0.0071 and of 1 against 3 is 0.0040 (PMCMRplus's kwAllPairsConoverTest).
  groups = {one.treatmentCode: set(one.group) for one in result.treatments}
  assert groups["1"] & groups["2"] and not groups["1"] & groups["3"]


@pytest.mark.parametrize("seed", range(4))
def testInventedTrialsAgreeWithScipy(seed):
  blocks = documentOf({"designType": "rcbd", "replications": 5}, treatments=codes, seed=seed)
  rounded = [one.model_copy(update={"value": float(round(one.value))}) for one in blocks.observations]
  where = {plot.plotNumber: (plot.treatmentCode, plot.block) for plot in blocks.layout}
  held = {where[one.plotNumber]: one.value for one in rounded}
  names = [treatment["treatmentCode"] for treatment in codes]
  own, other = analyzeRanks(*heldBy(blocks, rounded)), stats.friedmanchisquare(*([held[name, block] for block in range(1, 6)] for name in names))
  assert (own.chiSquare, own.chiSquarePValue) == pytest.approx((other.statistic, other.pvalue), rel=1e-10)
  free = documentOf({"designType": "crd", "replications": 5}, treatments=codes, seed=seed)
  rounded, of = [one.model_copy(update={"value": float(round(one.value))}) for one in free.observations], {plot.plotNumber: plot.treatmentCode for plot in free.layout}
  own, other = analyzeRanks(*heldBy(free, rounded)), stats.kruskal(*([one.value for one in rounded if of[one.plotNumber] == name] for name in names))
  assert (own.chiSquare, own.pValue) == pytest.approx((other.statistic, other.pvalue), rel=1e-10)


def testScoresInWordsAreRankedInTheOrderOfTheirScale():
  document = documentOf({"designType": "rcbd", "replications": 4}, treatments=codes, ratings=words, assessments=vigour)
  scale = {value: place for place, value in enumerate(words[0]["allowedValues"])}
  where, held = {plot.plotNumber: (plot.treatmentCode, plot.block) for plot in document.layout}, {}
  for one in document.observations:
    held[where[one.plotNumber]] = scale[one.value]
  result = analyzeRanks(*heldBy(document, assessmentCode="VIG"))
  other = stats.friedmanchisquare(*([held[code["treatmentCode"], block] for block in range(1, 5)] for code in codes))
  assert result.chiSquare == pytest.approx(other.statistic, rel=1e-10)
  for one in result.treatments:
    assert scale[one.median] == sorted(held[one.treatmentCode, block] for block in range(1, 5))[1], "the lower of the two in the middle, a word of the scale"


def testABlockWithAPlotMissingIsLeftOutWhole():
  document = documentOf({"designType": "rcbd", "replications": 4}, treatments=codes, without=(6,))
  gone = document.layout[6]
  with pytest.raises(AnalysisError, match=rf"on plots \[{gone.plotNumber}\]"):
    analyzeRanks(*heldBy(document))
  result = analyzeRanks(*heldBy(document), MissingPlotPolicy.leastSquares)
  assert (result.blockCount, result.leftOutBlocks, result.leftOutPlots) == (3, [gone.block], [gone.plotNumber])
  assert "Friedman's test ranks whole blocks, so block(s) 2 are left out." in buildReport(*heldBy(document)[1:], missingPlots=MissingPlotPolicy.leastSquares, rankTests=RankTests.everyRating)


@pytest.mark.parametrize("make, message", [
  (lambda: heldBy(documentOf({"designType": "latinSquare", "replications": 4}, treatments=codes)), "not of a latinSquare design"),
  (lambda: heldBy(documentOf({"designType": "rcbd", "replications": 3}, treatments=codes, ratings=[words[0] | {"dataType": "categorical"}], assessments=vigour), assessmentCode="VIG"),
   "its values have no order"),
  (lambda: (lambda document: heldBy(document, [one.model_copy(update={"value": 3.0}) for one in document.observations]))(documentOf({"designType": "rcbd", "replications": 3}, treatments=codes)),
   "there is nothing to rank")])
def testWhatCannotBeRankedIsRefused(make, message):
  with pytest.raises(AnalysisError, match=message):
    analyzeRanks(*make())


@pytest.mark.parametrize("ranks", [(1, 2, 3, 4), (1, 2, 2, 4), (3, 3, 3, 4)])
def testBlocksThatAllAgreeHaveTheExactProbability(ranks):
  """Conover gives (1/k!) to the power of the blocks less one; with equal values the orders that can be told apart are counted here."""
  document = documentOf({"designType": "rcbd", "replications": 3}, treatments=codes)
  value = {code["treatmentCode"]: float(place) for code, place in zip(codes, ranks)}
  held = heldBy(document, [Observation(plotNumber=plot.plotNumber, assessmentCode="YIELD", value=value[plot.treatmentCode] + 10 * plot.block) for plot in document.layout])
  result = analyzeRanks(*held)
  assert result.fStatistic is None and result.pValue == pytest.approx(len(set(permutations(ranks))) ** -2.0)
  assert len({one.group for one in result.treatments}) == (len(set(ranks)) if result.pValue <= 0.05 else 1)
  text = buildReport(*held[1:], rankTests=RankTests.everyRating)
  assert "every block ranks the treatments alike" in text and "nan" not in text


def testTheReportComparesWordsByRanksAndNumbersWhereAsked():
  document = documentOf({"designType": "rcbd", "replications": 4}, treatments=codes, ratings=[*words, {"ratingCode": "YIELD", "name": "Yield", "dataType": "numeric"}],
                        assessments=[*vigour, {"assessmentCode": "YIELD", "ratingCode": "YIELD"}])
  held = heldBy(document)[1:]
  text = buildReport(*held)
  assert text.count("### Compared by ranks: Friedman's test") == 1 and "| Treatment | poor | fair | good | lush |" in text
  assert buildReport(*held, rankTests=RankTests.everyRating).count("### Compared by ranks: Friedman's test") == 2
  for locale in ("en-GB", "es", "fr", "ar"):
    assert "report." not in re.sub(r"`[^`]*`", "", buildReport(*held, locale=locale))
  settings = {"analysis.significanceLevel": 0.05, "analysis.meanComparison": "protectedLSD", "analysis.missingPlots": "refuse"}
  assert set(computeResults(document, settings)["VIG"]) == {"ranks"} and "ranks" not in computeResults(document, settings)["YIELD"]
  assert "ranks" in computeResults(document, settings | {"analysis.rankTests": "everyRating"})["YIELD"]


def testThePagesReportFollowsEverySettingOfTheAnalysis(newStore):
  location = newStore("ranks")
  workspace = Workspace.create(location, Actor.operator("t"))
  code = workspace.addDocument(documentOf({"designType": "rcbd", "replications": 4}, treatments=codes), standardStudy(workspace))
  client = createApp(location).test_client()
  assert "Friedman" not in client.get(f"/trials/{code}/report").text and "With random blocks" not in client.get(f"/trials/{code}/report").text
  workspace.setSetting("server", "analysis.rankTests", RankTests.everyRating.value)
  workspace.setSetting("server", "analysis.blocks", BlockEffects.random.value)
  page = client.get(f"/trials/{code}/report").text
  assert "Friedman" in page and "With random blocks" in page
  assert client.get(f"/api/v1/trials/{code}/ranks/YIELD").json["method"] == "friedman"
  workspace.close()
