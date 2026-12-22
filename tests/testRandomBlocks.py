# SPDX-License-Identifier: Apache-2.0
"""Mixed models: variances, tests and means against lmerTest 3.1 with emmeans in R 4.6, and against the analysis of variance where that must say the same.

lmerTest finds the variances to about six digits. The denominator of a test of several degrees of freedom depends a little on which contrasts span it.
"""

import io
import zipfile

import numpy as np
import pytest

from openfurrow.analysis import AnalysisError, MeanComparison, analyzeRandomBlocks, analyzeSplitPlot, analyzeTreatments, estimateContrasts, separateMeans
from openfurrow.analysis.missingPlots import MissingPlotPolicy
from openfurrow.analysis.mixedModel import fitMixed
from openfurrow.interop.analysisFiles import analysisFiles
from openfurrow.reports.report import buildReport
from openfurrow.analysis.randomBlocks import BlockEffects, RandomBlocksResult
from openfurrow.schema import TrialLayout
from openfurrow.service import createApp
from openfurrow.validation.cases import _blocks, _factorial, _field, _latinSquare, _splitPlot, _strips
from openfurrow.workspace import Workspace
from storeHelpers import standardStudy
from testContrasts import planning, rates
from testMissingInStrata import without

leastSquares = MissingPlotPolicy.leastSquares


def heldOf(document):
  return document.package.assessments[0].assessmentCode, document.package, TrialLayout.forPackage(document.package, document.layout, []), document.observations


def shifted(document):
  """400 kg/ha times (7 x nitrogen x block mod 5) on each main plot, so that main plots differ more than subplots."""
  plot = {one.plotNumber: one for one in document.layout}
  add = lambda one: 400 * ((int(plot[one.plotNumber].treatmentCode[1]) + 1) * plot[one.plotNumber].block * 7 % 5)
  return document.model_copy(update={"observations": [one.model_copy(update={"value": one.value + add(one)}) for one in document.observations]})


@pytest.fixture(scope="module")
def seeds():
  return planning(_blocks("Rates", "gomezSeedRate.csv", lambda row: row["rate"], lambda row: int(row["rep"][1:]), "yield", "kg/ha")(), rates)


def variancesOf(result):
  return {one.source: one.variance for one in result.components}


@pytest.mark.parametrize(("name", "variances", "tests"), [
  ("split", (952.788945, 266271.464463, 349579.811928), ((5, 10.0, 4.7787529139, 0.0171940807), (3, 36.0, 85.7106517, 1.85533e-16), (15, 36.0, 13.224159322, 2.104666e-10))),
  ("split without two", (0.0, 231779.660402, 317765.021915), ((5, 11.8841048786, 5.87498186263, 0.00582034142), (3, 34.1620671, 89.6238431, 2.895353e-16), (15, 34.11749663, 14.7147457624, 1.015806e-10))),
  ("strips", (154785.459645, 360205.307039, 55346.818740, 411645.895362), ((5, 10.0, 7.6528386980, 0.003372225955), (2, 4.0, 34.068994231, 0.0030746211), (10, 20.0, 5.80061157258, 4.27072945e-4))),
  ("strips without one", (179847.910727, 373697.018456, 34675.586420, 427520.577143), ((5, 10.030575, 7.3583141585, 0.0038644987), (2, 3.47045514, 37.643685358, 0.0044380511), (10, 19.50716184, 4.98887611609, 0.0012062396)))])
def testWholePlotsAreRandomAsInLmerTest(name, variances, tests):
  document = {"split": lambda: shifted(_splitPlot()), "split without two": lambda: without(shifted(_splitPlot()), ("N0V2", 2), ("N3V2", 1)),
              "strips": _strips, "strips without one": lambda: without(_strips(), ("V1N120", 1))}[name]()
  result = analyzeRandomBlocks(*heldOf(document), leastSquares)
  assert [one.variance for one in result.components] == pytest.approx(variances, rel=2e-5, abs=1e-6)
  for test, (numerator, denominator, statistic, p) in zip(result.tests, tests):
    assert test.numeratorDegreesOfFreedom == numerator and test.denominatorDegreesOfFreedom == pytest.approx(denominator, rel=4e-3)
    assert test.fStatistic == pytest.approx(statistic, rel=1e-5) and test.pValue == pytest.approx(p, rel=2e-2)


def testInBlocksWithPlotsMissingItIsLmerTests(seeds):
  document = without(seeds, ("25", 1), ("25", 2), ("100", 4))
  result = analyzeRandomBlocks(*heldOf(document), leastSquares)
  assert variancesOf(result) == {"block": pytest.approx(91336.85176, rel=1e-6), "error": pytest.approx(132471.15722, rel=1e-6)} and len(result.leftOutPlots) == 3
  [test] = result.tests
  assert test.factors == [] and test.fStatistic == pytest.approx(1.737370265, rel=1e-7) and test.denominatorDegreesOfFreedom == pytest.approx(11.99863161, rel=1e-3)
  told = {one.codes[0]: (one.mean, one.standardError, one.degreesOfFreedom) for one in result.means[0].means}
  assert told["25"] == pytest.approx((5179.945455, 307.4296287, 13.48), rel=5e-4) and told["100"] == pytest.approx((4868.159661, 262.3083307, 10.91), rel=6e-4)
  contrasts = {one.contrastCode: (one.estimate, one.standardError, one.degreesOfFreedom, one.tStatistic, one.pValue) for one in result.contrasts}
  assert contrasts["three"] == pytest.approx((316.6554909, 250.2473435, 12.31, 1.265, 0.2292), rel=6e-4)
  assert contrasts["pair"] == pytest.approx((-476.6954551, 323.7229572, 12.23, -1.473, 0.1661), rel=6e-4)


def testWithEveryPlotItSaysWhatTheAnalysisOfVarianceSays(seeds):
  held = heldOf(seeds)
  classical, mixed = analyzeTreatments(*held), analyzeRandomBlocks(*held)
  treatment = next(row for row in classical.table if row.source == "treatment")
  [test] = mixed.tests
  assert (test.fStatistic, test.denominatorDegreesOfFreedom, test.pValue) == pytest.approx((treatment.fStatistic, 15, treatment.pValue), rel=1e-9)
  assert variancesOf(mixed)["error"] == pytest.approx(classical.errorMeanSquare, rel=1e-9)
  for one, other in zip(estimateContrasts(classical, seeds.package).contrasts, mixed.contrasts):
    assert (one.estimate, one.standardError, one.degreesOfFreedom, one.lower) == pytest.approx((other.estimate, other.standardError, other.degreesOfFreedom, other.lower), rel=1e-8)
  factorial = analyzeRandomBlocks(*heldOf(_factorial()))
  assert [one.factors for one in factorial.tests] == [["V"], ["N"], ["V", "N"]] and [one.factors for one in factorial.means] == [["V"], ["N"], ["V", "N"]]
  strata, whole = heldOf(shifted(_splitPlot())), {row.source: row for row in analyzeSplitPlot(*heldOf(shifted(_splitPlot()))).table}
  for test, source in zip(analyzeRandomBlocks(*strata).tests, ("mainPlot", "subPlot", "interaction")):
    assert (test.fStatistic, test.pValue) == pytest.approx((whole[source].fStatistic, whole[source].pValue), rel=1e-7)
  square = analyzeRandomBlocks(*heldOf(_latinSquare()))
  # The rows of this square vary less than the plots: their variance is 0, and their two spare degrees of freedom go to the error.
  assert variancesOf(square)["row"] == 0.0 and square.tests[0].denominatorDegreesOfFreedom == pytest.approx(9)
  table = {row.source: row for row in analyzeTreatments(*heldOf(_latinSquare())).table}
  assert variancesOf(square)["error"] == pytest.approx((table["row"].sumOfSquares + table["error"].sumOfSquares) / 9, rel=1e-9)


def testTheVariancesAreWhereTheLikelihoodIsHighest():
  random = np.random.default_rng(3)
  block, treatment = np.repeat(np.arange(8), 5), np.tile(np.arange(5), 8)
  keep = random.random(40) > 0.2
  block, treatment = block[keep], treatment[keep]
  fixed, blocks = np.eye(5)[treatment], np.eye(8)[block]
  fixed = np.hstack([np.ones((len(block), 1)), fixed[:, 1:]])
  y = 5 + treatment + 2 * random.normal(size=8)[block] + random.normal(size=len(block))
  fit = fitMixed(y, fixed, [blocks])

  def deviance(ofBlock, ofError):
    inverse = np.linalg.inv(ofBlock * blocks @ blocks.T + ofError * np.eye(len(y)))
    information = fixed.T @ inverse @ fixed
    residuals = y - fixed @ np.linalg.solve(information, fixed.T @ inverse @ y)
    return (len(y) - 5) * np.log(2 * np.pi) - np.linalg.slogdet(inverse)[1] + np.linalg.slogdet(information)[1] + residuals @ inverse @ residuals

  best = deviance(*fit.variances)
  assert fit.deviance == pytest.approx(best, rel=1e-12)
  assert all(deviance(fit.variances[0] * a, fit.variances[1] * b) > best for a, b in ((1.01, 1), (0.99, 1), (1, 1.01), (1, 0.99), (1.01, 0.99)))


def testLettersComeWithTheComparisonsThatHaveThem(seeds):
  held = heldOf(seeds)
  letters = lambda comparison: [one.group for one in analyzeRandomBlocks(*held, meanComparison=comparison).means[0].means]
  classical = lambda comparison: [one.group for one in separateMeans(analyzeTreatments(*held), 0.05, comparison).groups]
  assert letters(MeanComparison.lsd) == classical(MeanComparison.lsd) and len(set(letters(MeanComparison.lsd))) > 1
  assert letters(MeanComparison.tukeyHSD) == classical(MeanComparison.tukeyHSD) and set(letters(MeanComparison.protectedLSD)) == {"a"}
  assert letters(MeanComparison.duncan) == [None] * 6


def testWhatItCannotDoIsSaid(seeds):
  with pytest.raises(AnalysisError, match="allows as 'leastSquares'.*treatment 25, block 1"):
    analyzeRandomBlocks(*heldOf(without(seeds, ("25", 1))))
  with pytest.raises(AnalysisError, match="has no blocks"):
    analyzeRandomBlocks(*heldOf(_field("Herbicides", "gomezHerbicide.csv", "kg/ha")()))
  with pytest.raises(AnalysisError, match="do not let the fixed effects be estimated"):
    analyzeRandomBlocks(*heldOf(without(seeds, *(("25", block) for block in range(1, 5)))), leastSquares)


def testTheSettingAddsItToTheReportTheScriptsAndTheKeptAnalysis(newStore):
  document = without(shifted(_splitPlot()), ("N0V2", 2))
  code, package, layout, observations = heldOf(document)
  plain = buildReport(package, layout, observations, missingPlots=leastSquares)
  report = buildReport(package, layout, observations, missingPlots=leastSquares, blocks=BlockEffects.random)
  assert "With random blocks" not in plain and report.count("### With random blocks") == 1
  result = analyzeRandomBlocks(code, package, layout, observations, leastSquares)
  whole = variancesOf(result)["mainPlot"]
  assert f"| Whole plots of N | {whole:.4f} |" in report and f"| N | 5 | {result.tests[0].denominatorDegreesOfFreedom:.1f} | {result.tests[0].fStatistic:.2f} |" in report
  settings = {"analysis.meanComparison": "protectedLSD", "analysis.significanceLevel": 0.05, "analysis.missingPlots": "leastSquares"}
  script = lambda more: zipfile.ZipFile(io.BytesIO(analysisFiles(document, settings | more))).read("analysis.R").decode()
  assert "lmerTest::lmer(y ~ N * V + (1 | block) + (1 | block:N), data = d)" in script({"analysis.blocks": "random"}) and "lmer" not in script({})

  path = newStore("mixed")
  workspace = Workspace.create(path)
  workspace.addDocument(document, standardStudy(workspace))
  trialCode = package.trial.trialCode
  workspace.setSetting(f"trial:{trialCode}", "analysis.missingPlots", "leastSquares")
  workspace.setSetting(f"trial:{trialCode}", "analysis.blocks", "random")
  assert "### With random blocks" in workspace.buildReport(trialCode)
  run = workspace.keepAnalysis(trialCode, "")
  assert workspace.reproduceAnalysis(trialCode, run.number).matches
  served = createApp(path).test_client().get(f"/api/v1/trials/{trialCode}/random-blocks/{code}").get_json()
  assert RandomBlocksResult.model_validate(served).components[1].variance == pytest.approx(whole)


def testDifferencesOfManyMeansAreThoseOfEachPair():
  document = shifted(without(_splitPlot(), ("N0V2", 2)))
  values, fixed = np.array([one.value for one in document.observations]), np.array([[1.0, one.plotNumber % 3, one.plotNumber % 5] for one in document.observations])
  blocks = np.array([[float(one.plotNumber // 100 == block) for block in (1, 2, 3)] for one in document.observations])
  fit, rows = fitMixed(values, fixed, [blocks]), np.array([[1.0, 0.0, 1.0], [1.0, 2.0, 0.0], [1.0, 1.0, 4.0]])
  estimates, errors, freedoms = fit.differences(rows)
  for first, second in ((0, 1), (2, 0), (1, 2)):
    assert (estimates[first, second], errors[first, second], freedoms[first, second]) == pytest.approx(fit.estimate(rows[first] - rows[second]), rel=1e-9)
