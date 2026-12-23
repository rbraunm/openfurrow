# SPDX-License-Identifier: Apache-2.0
"""Trials analysed together, against statsmodels, scipy and R."""

import csv
import random

import numpy
import pandas
import pytest
from scipy import stats
from statsmodels.formula.api import ols
from statsmodels.stats.anova import anova_lm

from analysisDocuments import codes, documentOf
from openfurrow.analysis import AnalysisError, Environments, MeanComparison, TrialInputs, analyzeAcrossTrials, separateMeans
from openfurrow.analysis.homogeneity import bartlett
from openfurrow.analysis.distributions import chiSquareSurvival
from openfurrow.analysis.missingPlots import MissingPlotPolicy
from openfurrow.cli.main import main
from openfurrow.identity import Actor
from openfurrow.reports.acrossTrials import buildCombinedReport
from openfurrow.schema import TrialDocument, TrialPackage, TrialLayout
from openfurrow.service import createApp
from openfurrow.validation import dataFolder
from openfurrow.workspace import Workspace
from storeHelpers import standardStudy


def trial(code, seed, design="rcbd", replications=4, treatments=codes, without=(), ratings=None):
  document = documentOf({"designType": design, "replications": replications}, treatments=treatments, seed=seed, without=without, ratings=ratings)
  package = document.package.model_copy(update={"trial": document.package.trial.model_copy(update={"trialCode": code})})
  return TrialInputs(package, TrialLayout.forPackage(package, document.layout, []), document.observations)


def frameOf(trials):
  rows = []
  for one in trials:
    where = {plot.plotNumber: plot for plot in one.layout.plots}
    rows += [{"e": one.package.trial.trialCode, "b": where[held.plotNumber].block, "t": where[held.plotNumber].treatmentCode, "y": held.value}
             for held in one.observations]
  return pandas.DataFrame(rows)


def rowsOf(result):
  return {row.source: row for row in result.anova.table}


@pytest.mark.parametrize("df", [1, 2, 5, 40])
def testChiSquareAgreesWithScipy(df):
  for x in (1e-6, 0.3, 1.0, 3.84, 9.0, 55.0, 200.0):
    assert chiSquareSurvival(x, df) == pytest.approx(stats.chi2.sf(x, df), rel=1e-11)
  assert chiSquareSurvival(0.0, df) == 1.0


def testBartlettAgreesWithScipy():
  chance = random.Random(4)
  samples = [[chance.gauss(0, spread) for _ in range(count)] for spread, count in ((1, 8), (2.5, 12), (1.4, 6))]
  own = bartlett([numpy.var(sample, ddof=1) for sample in samples], [len(sample) - 1 for sample in samples])
  reference = stats.bartlett(*samples)
  assert (own.statistic, own.pValue) == (pytest.approx(reference.statistic, rel=1e-12), pytest.approx(reference.pvalue, rel=1e-9))
  assert bartlett([2.0, 2.0, 2.0], [6, 9, 3]).pValue == 1.0


@pytest.mark.parametrize("environments", list(Environments))
def testBalancedTrialsAgreeWithStatsmodelsLineByLine(environments):
  trials = [trial("N", 1), trial("S", 2), trial("W", 3)]
  result = analyzeAcrossTrials("YIELD", trials, environments)
  table = anova_lm(ols("y ~ C(e) + C(e):C(b) + C(t) + C(t):C(e)", frameOf(trials)).fit(), typ=1)
  own = rowsOf(result)
  terms = {"environment": "C(e)", "blockInEnvironment": "C(e):C(b)", "treatment": "C(t)", "treatmentByEnvironment": "C(t):C(e)", "error": "Residual"}
  for source, term in terms.items():
    assert own[source].sumOfSquares == pytest.approx(table.loc[term, "sum_sq"], rel=1e-9), source
    assert own[source].degreesOfFreedom == table.loc[term, "df"], source
  ms = {source: table.loc[term, "mean_sq"] for source, term in terms.items()}
  assert own["environment"].fStatistic == pytest.approx(ms["environment"] / ms["blockInEnvironment"], rel=1e-9)
  against, df = (("treatmentByEnvironment", 6) if environments is Environments.random else ("error", 27))
  assert own["treatment"].fStatistic == pytest.approx(ms["treatment"] / ms[against], rel=1e-9)
  assert own["treatment"].pValue == pytest.approx(stats.f.sf(ms["treatment"] / ms[against], 3, df), rel=1e-6)
  assert own["treatmentByEnvironment"].fStatistic == pytest.approx(ms["treatmentByEnvironment"] / ms["error"], rel=1e-9)
  separation = separateMeans(result.anova, 0.05)
  assert separation.criticalDifference == pytest.approx(stats.t.ppf(0.975, df) * (2 * ms[against] / 12) ** 0.5, rel=1e-6)
  assert result.anova.grandMean == pytest.approx(frameOf(trials).y.mean(), rel=1e-12)


def testUnbalancedTrialsTestLeastSquaresMeansAsStatsmodelsDoes():
  trials = [trial("N", 1, without=(2, 9)), trial("S", 2, replications=3), trial("W", 3, design="crd", replications=5)]
  result = analyzeAcrossTrials("YIELD", trials, Environments.fixed, MissingPlotPolicy.leastSquares)
  frame = frameOf(trials)
  frame["cell"], frame["eb"] = frame.e + "|" + frame.t, frame.e + "|" + frame.b.astype(str)
  # A mean for each treatment at each site, with the blocks of a site as departures from it that add up to nothing.
  columns = pandas.get_dummies(frame.cell).astype(float)
  for site, own in frame.groupby("e"):
    blocks = sorted(own.eb.unique())
    for block in blocks[:-1]:
      columns[block] = (frame.eb == block).astype(float) - (frame.eb == blocks[-1]).astype(float)
  from statsmodels.api import OLS
  fit = OLS(frame.y, columns).fit()
  assert (result.pooledErrorMeanSquare, result.pooledErrorDegreesOfFreedom) == (pytest.approx(fit.mse_resid, rel=1e-9), fit.df_resid)
  names = [treatment["treatmentCode"] for treatment in codes]

  def overSites(treatment):
    return numpy.array([1 / 3 if name.endswith("|" + treatment) and name in set(frame.cell) else 0.0 for name in columns.columns])

  test = fit.f_test(numpy.array([overSites(name) - overSites(names[0]) for name in names[1:]]))
  row = rowsOf(result)["treatment"]
  assert (row.fStatistic, row.pValue) == (pytest.approx(float(test.fvalue), rel=1e-8), pytest.approx(float(test.pvalue), rel=1e-6))
  for mean in result.anova.treatmentMeans:
    assert mean.mean == pytest.approx(float(overSites(mean.treatmentCode) @ fit.params), rel=1e-9)
  covariance = numpy.array(result.anova.meanCovariance)
  contrast = overSites(names[0]) - overSites(names[1])
  assert covariance[0][0] + covariance[1][1] - 2 * covariance[0][1] == pytest.approx(float(contrast @ fit.normalized_cov_params.to_numpy() @ contrast), rel=1e-9)
  assert result.anova.sumsOfSquares.value == "typeIII"


def testGomezRiceOverTwoSeasonsAsRComputesIt():
  """The figures are R 4.6.2's anova of yield ~ season + season:rep + nitrogen + season:nitrogen on the same data."""
  with (dataFolder / "gomezWetDry.csv").open(encoding="utf-8", newline="") as handle:
    rows = list(csv.DictReader(handle))
  trials = []
  rates = [{"treatmentCode": rate, "name": rate} for rate in ("0", "60", "90", "120", "150")]
  for season in ("dry", "wet"):
    inputs = trial(season, 5, replications=3, treatments=rates)
    values = {(row["nitrogen"], int(row["rep"][1:])): float(row["yield"]) for row in rows if row["season"] == season}
    where = {plot.plotNumber: (plot.treatmentCode, plot.block) for plot in inputs.layout.plots}
    trials.append(TrialInputs(inputs.package, inputs.layout, [one.model_copy(update={"value": values[where[one.plotNumber]]}) for one in inputs.observations]))
  own = rowsOf(analyzeAcrossTrials("YIELD", trials, Environments.fixed))
  assert {source: (row.degreesOfFreedom, round(row.sumOfSquares, 5)) for source, row in own.items() if source != "total"} == {
    "environment": (1, 4.49772), "blockInEnvironment": (4, 1.26137), "treatment": (4, 18.75018), "treatmentByEnvironment": (4, 9.65721), "error": (16, 7.06412)}
  assert (round(own["treatment"].fStatistic, 4), round(own["treatmentByEnvironment"].fStatistic, 4)) == (10.6171, 5.4683)


def testFishersBarleyOverSixStationsAsRComputesIt():
  """R 4.6.2: anova of yield ~ station + station:year + variety + variety:station, and, for stations as a sample, summary(immer.aov) of the example of MASS's `immer`,
  whose yields are the means of the two years, so that its sums of squares are half of these."""
  with (dataFolder / "fisherBarley.csv").open(encoding="utf-8", newline="") as handle:
    rows = list(csv.DictReader(handle))
  varieties = [{"treatmentCode": name, "name": name} for name in ("Manchuria", "Peatland", "Svansota", "Trebi", "Velvet")]
  trials = []
  for station in sorted({row["station"] for row in rows}):
    inputs = trial(station, 5, replications=2, treatments=varieties)
    values = {(row["variety"], int(row["year"]) - 1930): float(row["yield"]) for row in rows if row["station"] == station}
    where = {plot.plotNumber: (plot.treatmentCode, plot.block) for plot in inputs.layout.plots}
    trials.append(TrialInputs(inputs.package, inputs.layout, [one.model_copy(update={"value": values[where[one.plotNumber]]}) for one in inputs.observations]))
  fixed, sampled = (analyzeAcrossTrials("YIELD", trials, environments) for environments in (Environments.fixed, Environments.random))
  own = rowsOf(fixed)
  assert {source: (row.degreesOfFreedom, round(row.sumOfSquares, 6)) for source, row in own.items() if source != "total"} == {
    "environment": (5, 21220.904), "blockInEnvironment": (6, 10692.414), "treatment": (4, 5309.972333), "treatmentByEnvironment": (20, 4433.017667), "error": (24, 3076.046)}
  assert (round(own["treatment"].fStatistic, 4), round(own["treatmentByEnvironment"].fStatistic, 5)) == (10.3574, 1.72937)
  assert own["treatmentByEnvironment"].pValue == pytest.approx(0.10018, abs=5e-6)
  row = rowsOf(sampled)["treatment"]
  assert (round(row.sumOfSquares / 2, 1), round(row.fStatistic, 4), round(row.pValue, 6)) == (2655.0, 5.9891, 0.002453)
  assert {mean.treatmentCode: round(mean.mean, 4) for mean in fixed.anova.treatmentMeans} == {
    "Manchuria": 94.3917, "Peatland": 102.5417, "Svansota": 91.1333, "Trebi": 118.2, "Velvet": 99.1833}


def testOnlyTreatmentsEveryTrialHasAreCombinedAndTheOthersNamed():
  fewer = [*codes[:3], {"treatmentCode": "NEW", "name": "New"}]
  result = analyzeAcrossTrials("YIELD", [trial("N", 1), trial("S", 2, treatments=fewer)])
  assert [mean.treatmentCode for mean in result.anova.treatmentMeans] == ["UTC", "a-1", "a_1"] and result.leftOut == ['B"2', "NEW"]
  assert set(result.trials[0].means) == {"UTC", "a-1", "a_1"}


@pytest.mark.parametrize("trials, message", [
  (lambda: [trial("N", 1)], "takes two or more different trials"),
  (lambda: [trial("N", 1), trial("N", 2)], "takes two or more different trials"),
  (lambda: [trial("N", 1), trial("S", 2, ratings=[{"ratingCode": "YIELD", "name": "Y", "dataType": "numeric", "unit": "kg/ha"}])], "trial 'S' rates 'YIELD' in kg/ha"),
  (lambda: [trial("N", 1), trial("S", 2, design="latinSquare")], "trial 'S' is a latinSquare design"),
  (lambda: [trial("N", 1), trial("S", 2, without=(1,))], "has missing values"),
  (lambda: [trial("N", 1), trial("S", 2, treatments=[{"treatmentCode": "X", "name": "x"}, {"treatmentCode": "UTC", "name": "u"}])], "fewer than two treatments in common"),
])
def testTrialsThatCannotBeCombinedAreRefusedAndNamed(trials, message):
  with pytest.raises(AnalysisError, match=message):
    analyzeAcrossTrials("YIELD", trials())


@pytest.fixture
def location(newStore):
  path = newStore("several")
  workspace = Workspace.create(path, Actor.operator("test"))
  place = standardStudy(workspace)
  for code, seed in (("N", 1), ("S", 2), ("W", 3)):
    one = trial(code, seed)
    workspace.addDocument(TrialDocument(package=one.package, layout=one.layout.plots, observations=one.observations), place)
  workspace.close()
  return path


def testThePageThePlainReportTheAPIAndTheCommandAgree(location, capsys):
  client = createApp(location).test_client()
  assert client.get("/across-trials").get_data(as_text=True).count('name="trial"') == 3
  chosen = client.get("/across-trials?trial=N&trial=S").get_data(as_text=True)
  assert "<option>YIELD</option>" in chosen and '<article class="report">' not in chosen
  query = "trial=N&trial=S&trial=W&assessment=YIELD"
  page = client.get(f"/across-trials?{query}").get_data(as_text=True)
  assert 'class="line-chart"' in page and 'class="means-chart"' in page and "Treatment by trial" in page
  report = client.get(f"/across-trials/report.md?{query}").get_data(as_text=True)
  assert main(["across-trials", location, "YIELD", "N", "S", "W"]) == 0
  assert capsys.readouterr().out == report
  told = client.get(f"/api/v1/across-trials?{query}").get_json()
  row = next(row for row in told["anova"]["table"] if row["source"] == "treatment")
  assert f"| Treatment | 3 | {row['sumOfSquares']:.4f} | {row['meanSquare']:.4f} | {row['fStatistic']:.2f} |" in report
  assert client.get(f"/api/v1/across-trials?{query}&environments=other").status_code == 400
  assert client.get("/across-trials?trial=N&assessment=YIELD").status_code == 400
  for locale in ("en-GB", "es", "fr", "ar"):
    assert client.get(f"/across-trials?{query}&environments=fixed&locale={locale}").status_code == 200


def testTheReportWarnsWhereErrorsDifferAndWhereTreatmentsInteract():
  chance = random.Random(8)
  trials = []
  for code, spread, turn in (("N", 0.2, 1), ("S", 3.0, -1)):
    one = trial(code, 4, replications=6)
    order = {treatment["treatmentCode"]: index for index, treatment in enumerate(codes)}
    where = {plot.plotNumber: plot.treatmentCode for plot in one.layout.plots}
    trials.append(TrialInputs(one.package, one.layout, [held.model_copy(update={
      "value": 20 + turn * 3 * order[where[held.plotNumber]] + chance.gauss(0, spread)}) for held in one.observations]))
  result = analyzeAcrossTrials("YIELD", trials)
  report = buildCombinedReport(result, trials, 0.05, MeanComparison.protectedLSD).markdown
  assert result.homogeneity.pValue < 0.001 and "finds that the trials' error variances differ" in report
  assert "Treatments did not behave alike in every trial" in report
  assert "Dunnett's test is not carried over" in buildCombinedReport(result, trials, 0.05, MeanComparison.dunnett).markdown


def testTheCommandTakesAProtocolInsteadOfNamingEveryTrial(location, capsys):
  """A season's trials of one protocol are analysed together without typing their codes."""
  workspace = Workspace.open(location, Actor.operator("test"))
  workspace.protocolFromTrial("N", "YIELDING", "the first of them")
  for code in ("S", "W"):
    package = workspace.loadPackage(code)
    workspace.editPackage(code, TrialPackage.model_validate(package.model_dump(mode="json") | {
      "trial": package.trial.model_dump(mode="json") | {"protocol": {"protocolCode": "YIELDING", "version": 1}}}))
  assert main(["across-trials", location, "YIELD", "--protocol", "YIELDING"]) == 0
  said = capsys.readouterr()
  # The trial a protocol was made from does not itself name the protocol, so it is not one of its trials.
  assert "Trials of 'YIELDING' with 'YIELD': S, W" in said.err
  assert main(["across-trials", location, "YIELD", "S", "W"]) == 0
  assert capsys.readouterr().out == said.out
  assert main(["across-trials", location, "YIELD", "N", "--protocol", "YIELDING"]) == 2
  assert "not both" in capsys.readouterr().err
  assert main(["across-trials", location, "NOTHERE", "--protocol", "YIELDING"]) == 1
  assert "no trial of protocol 'YIELDING' has an assessment 'NOTHERE'" in capsys.readouterr().err
  workspace.close()
