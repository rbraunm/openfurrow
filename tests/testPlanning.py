# SPDX-License-Identifier: Apache-2.0
"""How many replications: against the examples of R's power.t.test and power.anova.test, statsmodels' power classes and scipy's noncentral distributions."""

import math

import pytest
from pydantic import ValidationError
from scipy import stats
from statsmodels.stats.power import FTestAnovaPower, TTestIndPower

from analysisDocuments import codes, documentOf, kinds
from openfurrow.analysis import ReplicationQuestion, planReplications
from openfurrow.analysis.planning import _Tried, noncentralFSurvival
from openfurrow.cli.main import main
from openfurrow.i18n import availableLocales
from openfurrow.identity import Actor
from openfurrow.service import createApp
from openfurrow.workspace import Workspace
from storeHelpers import standardStudy


def asked(**facts):
  return planReplications(ReplicationQuestion(**{"treatments": 8, "coefficientOfVariation": 12, "difference": 15} | facts))


def withReplications(plan, replications):
  return _Tried(plan.question, replications).option()


@pytest.mark.parametrize("f, first, second, noncentrality", [(3.1, 3, 12, 7.5), (4.2, 1, 30, 0.0), (2.5, 11, 55, 40.0), (9.0, 1, 4, 0.02), (1.2, 20, 200, 300.0), (80.0, 2, 3, 1.0), (30.0, 5, 40, 90.0)])
def testTheNoncentralFIsScipys(f, first, second, noncentrality):
  expected = stats.ncf.sf(f, first, second, noncentrality) if noncentrality else stats.f.sf(f, first, second)
  assert noncentralFSurvival(f, first, second, noncentrality) == pytest.approx(expected, rel=1e-8)


def testTheExamplesOfRsHelpPagesComeOut():
  """power.t.test(n = 20, delta = 1, sd = 1, strict = TRUE), and power.anova.test(groups = 4, between.var = 1, within.var = 3, power = 0.8), whose n is 11.92613."""
  two = asked(design="crd", treatments=2, coefficientOfVariation=100, difference=100, power=0.86)
  assert withReplications(two, 20).power == pytest.approx(0.86895302772459, rel=1e-9)
  four = asked(design="crd", treatments=4, coefficientOfVariation=10, difference=10 * math.sqrt(2), power=0.6)
  assert withReplications(four, 11).overallPower == pytest.approx(0.75985586021859, rel=1e-9)
  assert asked(design="crd", treatments=4, coefficientOfVariation=10, difference=10 * math.sqrt(2)).overallReplications == 12
  found = withReplications(asked(design="crd", treatments=2, coefficientOfVariation=12, difference=20), 6)
  assert found.differenceFound == pytest.approx(21.5465, abs=1e-4), "power.t.test(n = 6, sd = 12, power = 0.8, strict = TRUE), which looks for its root to four digits"


@pytest.mark.parametrize("replications, difference, alpha", [(3, 12, 0.05), (5, 25, 0.1), (8, 9, 0.01)])
def testACompletelyRandomizedTrialAgreesWithStatsmodels(replications, difference, alpha):
  two = withReplications(asked(design="crd", treatments=2, difference=difference, significanceLevel=alpha), replications)
  assert two.power == pytest.approx(TTestIndPower().power(difference / 12, replications, alpha), rel=1e-7)
  six = withReplications(asked(design="crd", treatments=6, difference=difference, significanceLevel=alpha), replications)
  effect = math.sqrt((difference / 12) ** 2 / 2 / 6)
  assert six.overallPower == pytest.approx(FTestAnovaPower().power(effect, replications * 6, alpha, k_groups=6), rel=1e-7)


@pytest.mark.parametrize("treatments, replications", [(4, 4), (12, 3), (2, 6)])
def testCompleteBlocksTakeTheirDegreesOfFreedomFromTheError(treatments, replications):
  one = withReplications(asked(treatments=treatments, difference=40), replications)
  freedom, error = (treatments - 1) * (replications - 1), 12 * math.sqrt(2 / replications)
  critical = stats.t.ppf(0.975, freedom)
  assert (one.errorDegreesOfFreedom, one.plots) == (freedom, treatments * replications)
  assert one.leastSignificantDifference == pytest.approx(critical * error, rel=1e-9)
  assert one.power == pytest.approx(stats.nct.sf(critical, freedom, 40 / error) + stats.nct.cdf(-critical, freedom, 40 / error), rel=1e-7)
  back = one.differenceFound / error
  assert stats.nct.sf(critical, freedom, back) + stats.nct.cdf(-critical, freedom, back) == pytest.approx(0.8, abs=1e-6)


@pytest.mark.parametrize("facts", [{}, {"design": "crd"}, {"difference": 30, "power": 0.9}, {"treatments": 3, "difference": 8}])
def testTheAnswerIsTheFewestWithTheChanceAskedFor(facts):
  plan = asked(**facts)
  power = facts.get("power", 0.8)
  assert plan.options[-4] == withReplications(plan, plan.replications) or plan.replications < 5
  assert withReplications(plan, plan.replications).power >= power
  assert plan.replications == 2 or withReplications(plan, plan.replications - 1).power < power
  assert withReplications(plan, plan.replications).differenceFound <= facts.get("difference", 15)


def testADifferenceTooSmallToFindHasNoAnswer():
  plan = asked(coefficientOfVariation=40, difference=3)
  assert (plan.replications, plan.overallReplications, [one.replications for one in plan.options]) == (None, None, list(range(2, 13)))


@pytest.mark.parametrize("facts", [{"treatments": 1}, {"coefficientOfVariation": 0}, {"difference": -2}, {"power": 1}, {"significanceLevel": 0.5}, {"difference": float("nan")}])
def testAQuestionWithoutSenseIsRefused(facts):
  with pytest.raises(ValidationError):
    asked(**facts)


@pytest.fixture
def served(newStore):
  location = newStore("planning")
  workspace = Workspace.create(location, Actor.operator("t"))
  yield workspace, createApp(location).test_client()
  workspace.close()


def testThePageAnswersInEveryLanguage(served):
  _, client = served
  assert "chosen-row" not in client.get("/replications").text
  page = client.get("/replications?design=rcbd&treatments=8&coefficientOfVariation=12&difference=15&power=80").text
  assert '<h2 id="plan">11 replications</h2>' in page and "That is 88 plots. Two treatments that truly differ by 15% of the mean" in page and page.count("<svg") == 1
  for locale in availableLocales():
    comma = client.get("/replications", query_string={"treatments": 8, "coefficientOfVariation": "12,5" if locale in ("es", "fr") else "12.5", "difference": 15, "power": 80, "locale": locale})
    assert comma.status_code == 200 and "chosen-row" in comma.text


def testThePageNamesTheFieldThatIsWrong(served):
  _, client = served
  answer = client.get("/replications?treatments=1&coefficientOfVariation=x&difference=15&power=80")
  assert answer.status_code == 400 and answer.text.count('aria-invalid="true"') == 2 and "A whole number from 2 to 500." in answer.text
  assert client.get("/replications?treatments=4&coefficientOfVariation=9&difference=15&power=much").text.count('aria-invalid="true"') == 1


def testAnEarlierTrialFillsTheFormIn(served):
  workspace, client = served
  place = standardStudy(workspace)
  code = workspace.addDocument(documentOf({"designType": "crd", "replications": 4}, treatments=codes), place)
  variation = workspace.analyze(code, "YIELD").coefficientOfVariation
  page = client.get(f"/replications?trial={code}&assessment=YIELD").text
  assert f'name="coefficientOfVariation" value="{variation:.1f}"' in page and 'name="treatments" value="4"' in page and 'value="crd" checked' in page
  assert f"/replications?trial={code}" in client.get(f"/trials/{code}/values").text
  split = kinds["split plot"]()
  split = split.model_copy(update={"package": split.package.model_copy(update={"trial": split.package.trial.model_copy(update={"trialCode": "SPLIT"})})})
  workspace.addDocument(split, place)
  assert "a variation for each of its errors" in client.get("/replications?trial=SPLIT&assessment=YIELD").text


def testTheAPIAndTheCommandLineGiveTheSame(served, capsys):
  workspace, client = served
  answer = client.get("/api/v1/replications?treatments=8&coefficientOfVariation=12&difference=15").json
  assert (answer["replications"], answer["question"]["significanceLevel"]) == (11, 0.05)
  workspace.setSetting("server", "analysis.significanceLevel", 0.1)
  assert client.get("/api/v1/replications?treatments=8&coefficientOfVariation=12&difference=15").json["replications"] == asked(significanceLevel=0.1).replications
  refused = client.get("/api/v1/replications?treatments=8&coefficientOfVariation=0")
  assert refused.status_code == 400 and "coefficientOfVariation" in refused.json["error"] and "difference" in refused.json["error"]
  assert main(["replications", "--treatments", "8", "--variation", "12", "--difference", "15"]) == 0
  assert capsys.readouterr().out.startswith("11 replications")
  assert main(["replications", "--treatments", "8", "--variation", "12", "--difference", "0"]) == 1
