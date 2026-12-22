# SPDX-License-Identifier: Apache-2.0
"""Counts by generalized linear models: Beall's webworms and Crowder's germinating seeds as R 4.6, MASS and emmeans fit them, and invented trials against statsmodels."""

import csv
import math
import random
from pathlib import Path

import numpy
import pandas
import pytest
import statsmodels.api as sm
import statsmodels.formula.api as smf
from pydantic import ValidationError

import openfurrow.validation
from analysisDocuments import codes, documentOf
from openfurrow.analysis import AnalysisError, CountModel, analyzeGeneralized, separateMeans
from openfurrow.analysis.missingPlots import MissingPlotPolicy
from openfurrow.analysisRuns import computeResults
from openfurrow.identity import Actor
from openfurrow.interop.analysisFiles import PlotTable, rScript, sasProgram
from openfurrow.reports import buildReport
from openfurrow.schema import Observation, TrialDocument, TrialLayout
from openfurrow.service import createApp
from openfurrow.validation.withR import compareWithR, findRscript
from openfurrow.workspace import Workspace
from storeHelpers import standardStudy

quasi, negativeBinomial = CountModel.quasiLikelihood, CountModel.negativeBinomial
leastSquares = MissingPlotPolicy.leastSquares
counted = [{"ratingCode": "C", "name": "Webworms", "dataType": "numeric", "measurementKind": "count"}]
# Seeds of two Orobanche genotypes that germinated out of those on each plate, by the root extract (Crowder 1978), the data set crowder.seeds of agridat.
seeds = {"O73.bean": [(8, 16), (10, 30), (8, 28), (23, 45), (0, 4)], "O75.bean": [(10, 39), (23, 62), (23, 81), (26, 51), (17, 39)], "O73.cucumber": [(3, 12), (22, 41), (15, 30), (32, 51), (3, 7)],
         "O75.cucumber": [(5, 6), (53, 74), (55, 72), (32, 51), (46, 79), (10, 13)]}
settings = {"analysis.significanceLevel": 0.05, "analysis.meanComparison": "protectedLSD", "analysis.missingPlots": "refuse", "analysis.countModels": "quasiLikelihood"}


def analysed(document, code, model=quasi, policy=leastSquares):
  return analyzeGeneralized(code, document.package, TrialLayout.forPackage(document.package, document.layout, []), document.observations, model, policy, document.deviations)


def lines(result):
  return {row.source: row for row in result.onLink.table}


def meansOf(result):
  covariance = numpy.array(result.onLink.meanCovariance) * result.onLink.errorMeanSquare
  return {mean.treatmentCode: (mean.mean, math.sqrt(covariance[index, index])) for index, mean in enumerate(result.onLink.treatmentMeans)}


def webworms():
  """The 25 units of every plot added up."""
  totals = {}
  with (Path(openfurrow.validation.__file__).parent / "data" / "beallWebworms.csv").open(encoding="utf-8", newline="") as handle:
    for row in csv.DictReader(handle):
      totals[int(row["block"]), row["treatment"]] = totals.get((int(row["block"]), row["treatment"]), 0) + int(row["count"])
  document = documentOf({"designType": "rcbd", "replications": 13}, treatments=[{"treatmentCode": f"T{index}", "name": f"Treatment {index}"} for index in range(1, 5)], ratings=counted,
                        assessments=[{"assessmentCode": "C", "ratingCode": "C"}], without=range(10 ** 6))
  return document.model_copy(update={"observations": [Observation(plotNumber=plot.plotNumber, assessmentCode="C", value=totals[plot.block, plot.treatmentCode]) for plot in document.layout]})


def germination():
  numeric = {"dataType": "numeric"}
  document = documentOf({"designType": "crd", "replications": 6}, treatments=[{"treatmentCode": code, "name": code} for code in seeds],
                        ratings=[{"ratingCode": "GERM", "name": "Germinated"} | numeric, {"ratingCode": "SEEDS", "name": "Seeds"} | numeric],
                        assessments=[{"assessmentCode": "GERM", "ratingCode": "GERM", "outOf": {"assessmentCode": "SEEDS"}}, {"assessmentCode": "SEEDS", "ratingCode": "SEEDS"}], without=range(10 ** 6))
  left, observations = {code: list(pairs) for code, pairs in seeds.items()}, []
  for plot in document.layout:
    if left[plot.treatmentCode]:
      observations += [Observation(plotNumber=plot.plotNumber, assessmentCode=code, value=value) for code, value in zip(("GERM", "SEEDS"), left[plot.treatmentCode].pop(0))]
  return document.model_copy(update={"observations": observations})


def testTheWebwormsWithADispersionAreRsQuasipoisson():
  result = analysed(webworms(), "C")
  table = lines(result)
  assert (result.family.value, result.shape, table["error"].degreesOfFreedom) == ("poisson", None, 36)
  assert (table["error"].sumOfSquares, result.dispersion) == pytest.approx((71.52155397613, 1.90962736091), rel=1e-9)
  assert (table["treatment"].sumOfSquares, table["treatment"].fStatistic, table["treatment"].pValue) == pytest.approx((235.45298097, 41.09929, 1.024e-11), rel=1e-4)
  assert meansOf(result) == {"T1": pytest.approx((3.492665923680, 0.06675774497323), rel=1e-8), "T2": pytest.approx((2.472234932553, 0.10910399890295), rel=1e-8),
                             "T3": pytest.approx((2.996386010917, 0.08457880878060), rel=1e-8), "T4": pytest.approx((2.270208304680, 0.12045980141010), rel=1e-8)}
  pair = next(one for one in separateMeans(result.onLink).comparisons if (one.firstTreatmentCode, one.secondTreatmentCode) == ("T2", "T4"))
  assert (pair.difference, pair.standardError) == pytest.approx((0.2020266278733, 0.1609192956914), rel=1e-7)


def testTheWebwormsByTheNegativeBinomialAreGlmNb():
  result = analysed(webworms(), "C", negativeBinomial)
  table = lines(result)
  assert (result.family.value, result.shape) == ("negativeBinomial", pytest.approx(95.28408320292, rel=1e-6))
  assert (table["error"].sumOfSquares, table["treatment"].sumOfSquares, table["block"].sumOfSquares) == pytest.approx((61.37487071697, 188.68772994343, 96.23488642336), rel=1e-7)
  assert meansOf(result)["T4"] == pytest.approx((2.271684475052, 0.09212543583331), rel=1e-7)


def testTheSeedsAreRsQuasibinomial():
  result = analysed(germination(), "GERM")
  table = lines(result)
  assert (result.family.value, table["treatment"].degreesOfFreedom, table["error"].degreesOfFreedom, len(result.leftOutPlots)) == ("binomial", 3, 17, 3)
  assert (table["error"].sumOfSquares, result.dispersion, table["treatment"].sumOfSquares) == pytest.approx((33.277785690522, 1.861832058838, 65.441671365), rel=1e-9)
  assert (table["treatment"].fStatistic, table["treatment"].pValue) == pytest.approx((11.71636, 0.0002103), rel=2e-4)
  assert meansOf(result) == {"O73.bean": pytest.approx((-0.4122447950935, 0.2513095010178), rel=1e-8), "O75.bean": pytest.approx((-0.5581717443632, 0.1719547017481), rel=1e-8),
                             "O73.cucumber": pytest.approx((0.1278333715099, 0.2302911290090), rel=1e-8), "O75.cucumber": pytest.approx((0.7600101257891, 0.1704980061029), rel=1e-8)}
  assert [group.treatmentCode for group in separateMeans(result.onLink).groups] == ["O75.cucumber", "O73.cucumber", "O73.bean", "O75.bean"]


@pytest.mark.parametrize("design, formula, without", [
  ({"designType": "rcbd", "replications": 5}, "C(block) + C(treatment)", ()), ({"designType": "rcbd", "replications": 5}, "C(block) + C(treatment)", (3, 11)),
  ({"designType": "latinSquare", "replications": 4}, "C(block) + C(position) + C(treatment)", ()), ({"designType": "crd", "replications": 6}, "C(treatment)", (0,))])
@pytest.mark.parametrize("whole", [None, 30])
def testInventedTrialsAgreeWithStatsmodels(design, formula, without, whole):
  assessment = {"assessmentCode": "C", "ratingCode": "C"} | ({} if whole is None else {"outOf": {"number": whole}})
  document, chance = documentOf(design, treatments=codes, ratings=counted, assessments=[assessment], without=range(10 ** 6)), random.Random(4)
  expected = {"UTC": 18, "a-1": 6, "a_1": 11, "B\"2": 3}
  document = document.model_copy(update={"observations": [
    Observation(plotNumber=plot.plotNumber, assessmentCode="C", value=min(30, max(1, round(expected[plot.treatmentCode] * chance.uniform(0.6, 1.5)))))
    for position, plot in enumerate(document.layout) if position not in without]})
  held = {one.plotNumber: one.value for one in document.observations}
  frame = pandas.DataFrame([{"y": held[plot.plotNumber], "block": plot.block, "position": plot.positionInBlock, "treatment": plot.treatmentCode} for plot in document.layout if plot.plotNumber in held])
  family = sm.families.Poisson() if whole is None else sm.families.Binomial()
  given = "y" if whole is None else "I(y / 30)"
  weights = None if whole is None else numpy.full(len(frame), whole)
  fit = smf.glm(f"{given} ~ {formula}", frame, family=family, freq_weights=None if weights is None else weights).fit(tol=1e-13, maxiter=200)
  rest = formula.removesuffix("C(treatment)").removesuffix(" + ") or "1"
  reduced = smf.glm(f"{given} ~ {rest}", frame, family=family, freq_weights=None if weights is None else weights).fit(tol=1e-13, maxiter=200)
  result = analysed(document, "C")
  freedom = lines(result)["error"].degreesOfFreedom
  assert result.dispersion == pytest.approx(fit.pearson_chi2 / freedom, rel=1e-8) and lines(result)["error"].sumOfSquares == pytest.approx(fit.deviance, rel=1e-8)
  assert lines(result)["treatment"].fStatistic == pytest.approx((reduced.deviance - fit.deviance) / 3 / (fit.pearson_chi2 / freedom), rel=1e-7)
  first, second = (result.onLink.treatmentMeans[index].mean for index in (0, 1))
  assert second - first == pytest.approx(fit.params["C(treatment)[T.a-1]"] - fit.params.get("C(treatment)[T.UTC]", 0.0), rel=1e-6)


@pytest.mark.parametrize("model, whole", [(quasi, None), (quasi, 40), (negativeBinomial, None)])
def testATreatmentThatCountsNothingIsNamed(model, whole):
  document = documentOf({"designType": "rcbd", "replications": 4}, treatments=codes, ratings=counted,
                        assessments=[{"assessmentCode": "C", "ratingCode": "C"} | ({} if whole is None else {"outOf": {"number": whole}})], without=range(10 ** 6))
  document = document.model_copy(update={"observations": [Observation(plotNumber=plot.plotNumber, assessmentCode="C", value=0 if plot.treatmentCode == "a-1" else 5 + plot.block) for plot in document.layout]})
  with pytest.raises(AnalysisError, match="treatment 'a-1' counts nothing on any plot"):
    analysed(document, "C", model)


def testCountsThatVaryNoMoreThanChanceHaveNoNegativeBinomial():
  document = documentOf({"designType": "rcbd", "replications": 4}, treatments=codes, ratings=counted, assessments=[{"assessmentCode": "C", "ratingCode": "C"}], without=range(10 ** 6))
  place = {code["treatmentCode"]: index for index, code in enumerate(codes)}
  even = document.model_copy(update={"observations": [Observation(plotNumber=plot.plotNumber, assessmentCode="C", value=20 + 5 * place[plot.treatmentCode] + plot.block % 2) for plot in document.layout]})
  with pytest.raises(AnalysisError, match="vary no more than Poisson's"):
    analysed(even, "C", negativeBinomial)
  assert analysed(even, "C").dispersion < 0.1


def testWhatIsNoCountIsRefusedWhereItEntersOrIsAnalysed():
  document = germination()
  number = document.layout[0].plotNumber
  with pytest.raises(AnalysisError, match="has 2.5 on plot"):
    analysed(document.model_copy(update={"observations": [Observation(plotNumber=number, assessmentCode="GERM", value=2.5), Observation(plotNumber=number, assessmentCode="SEEDS", value=9)]}), "GERM")
  with pytest.raises(AnalysisError, match="has 12 out of 9 on plot"):
    analysed(document.model_copy(update={"observations": [Observation(plotNumber=number, assessmentCode="GERM", value=12), Observation(plotNumber=number, assessmentCode="SEEDS", value=9)]}), "GERM")
  fixed = documentOf({"designType": "crd", "replications": 2}, treatments=codes, ratings=counted, assessments=[{"assessmentCode": "C", "ratingCode": "C", "outOf": {"number": 20}}], without=range(10 ** 6))
  for value in (21, 3.5, -1):
    with pytest.raises(ValidationError, match="is no count out of 20"):
      TrialDocument.model_validate(fixed.model_dump(mode="json") | {"observations": [{"plotNumber": 101, "assessmentCode": "C", "value": value}]})
  for whole, reason in (({"number": 5, "assessmentCode": "C"}, "one of the two"), ({}, "one of the two"), ({"assessmentCode": "NOPE"}, "is not a numeric assessment"), ({"assessmentCode": "C"}, "is another assessment")):
    with pytest.raises(ValidationError, match=reason):
      documentOf({"designType": "crd", "replications": 2}, treatments=codes, ratings=counted, assessments=[{"assessmentCode": "C", "ratingCode": "C", "outOf": whole}])


def testTheReportAnalysesCountsWhereAskedAndOnlyCounts():
  document = webworms()
  held = (document.package, TrialLayout.forPackage(document.package, document.layout, []), document.observations)
  assert "generalized linear model" not in buildReport(*held)
  text = buildReport(*held, countModels=quasi)
  part = text[text.index("### By a generalized linear model: Poisson with a dispersion"):]
  assert "| Treatment | 3 | 235.453 | 41.10 | < 0.0001 |" in part and "- Dispersion (1 is chance alone): 1.910" in part and f"| {math.exp(3.492665923680):.3f} |" in part
  assert "- Theta: 95.284" in buildReport(*held, countModels=negativeBinomial)
  plates = germination()
  plate = (plates.package, TrialLayout.forPackage(plates.package, plates.layout, []), plates.observations)
  text = buildReport(*plate, countModels=quasi, missingPlots=leastSquares)
  assert "GERM is a count out of `[SEEDS]` on every plot." in text and text.count("### By a generalized linear model") == 1 and "Share (0 to 1)" in text
  for locale in ("en-GB", "es", "fr", "ar"):
    assert "report.counts" not in buildReport(*plate, countModels=quasi, missingPlots=leastSquares, locale=locale)
  assert computeResults(document, settings)["C"]["count model"]["family"] == "poisson" and "count model" not in computeResults(document, settings | {"analysis.countModels": "none"})["C"]


@pytest.mark.parametrize("make", [webworms, germination])
def testRAndSASGetTheSameModel(make):
  document = make()
  program = sasProgram(PlotTable(document), settings)
  assert ("model C = block treatment / dist=poisson link=log type3 pscale;" if make is webworms else "model GERM/SEEDS = treatment / dist=binomial link=logit type3 pscale;") in program
  assert "MASS::glm.nb(C ~ block + treatment" in rScript(PlotTable(webworms()), settings | {"analysis.countModels": "negativeBinomial"})
  if findRscript() is None:
    pytest.skip("R is not on this machine")
  compared = [one for one in compareWithR(document, settings, findRscript()) if one.source.startswith("generalized")]
  assert len(compared) == 6 and [one for one in compared if one.relativeDifference > 1e-6] == []


def testTheAPIHasIt(newStore):
  location = newStore("counts")
  workspace = Workspace.create(location, Actor.operator("t"))
  code = workspace.addDocument(webworms(), standardStudy(workspace))
  client = createApp(location).test_client()
  assert client.get(f"/api/v1/trials/{code}/count-model/C").json["family"] == "poisson"
  workspace.setSetting("server", "analysis.countModels", "negativeBinomial")
  assert client.get(f"/api/v1/trials/{code}/count-model/C").json["shape"] == pytest.approx(95.284083, rel=1e-6) and "negative binomial" in client.get(f"/trials/{code}/report").text
  workspace.close()
