# SPDX-License-Identifier: Apache-2.0
"""Dose-response curves: the ryegrass of Inderjit et al. (2002) as R's drc 4.0 and minpack.lm fit it, and a blocked trial fitted by minpack.lm with block effects."""

import math
import re
import xml.etree.ElementTree as ElementTree

import pytest

from openfurrow.analysis import AnalysisError, DoseResponse, analyzeDoseResponse, doseSeriesOf
from openfurrow.analysis.doseResponse import valueOn
from openfurrow.analysis.missingPlots import MissingPlotPolicy
from openfurrow.analysisRuns import computeResults
from openfurrow.design import generateLayout
from openfurrow.i18n import translatorFor
from openfurrow.identity import Actor
from openfurrow.reports import buildReport
from openfurrow.reports.curveCharts import curveChartSVG, standIn
from openfurrow.reports.rendering import reportInWord
from openfurrow.reports.report import buildReportWithCharts
from openfurrow.schema import Observation, TrialDocument, TrialPackage
from openfurrow.service import createApp
from openfurrow.version import schemaVersion
from openfurrow.workspace import Workspace
from storeHelpers import standardStudy

svg = "{http://www.w3.org/2000/svg}"
four, three = DoseResponse.fourParameters, DoseResponse.threeParameters
# Root length in cm by the concentration of ferulic acid in mM: the data set ryegrass of drc.
ryegrass = {0: [7.58, 8, 8.328571429, 7.25, 7.375, 7.9625], 0.94: [8.355555556, 6.914285714, 7.75], 1.88: [6.871428571, 6.45, 5.922222222], 3.75: [1.925, 2.885714286, 4.233333333],
            7.5: [1.1875, 0.857142857, 1.057142857], 15: [0.6875, 0.525, 0.825], 30: [0.25, 0.22, 0.44]}
# Invented: seven rates in four blocks, the blocks in order within each rate.
biomass = {0: [96.9, 98.8, 108.6, 100.4], 5: [98.9, 100.1, 96.2, 93.5], 10: [92.1, 96.6, 95.8, 86.5], 20: [67.5, 70.8, 75.1, 68.7], 40: [45.0, 45.1, 48.9, 41.2], 80: [28.3, 27.8, 36.4, 29.3],
           160: [16.9, 18.4, 28.6, 20.2]}


def rate(product, value, unit="g/ha", codes=("A",)):
  return {"product": product, "rate": {"value": value, "unit": unit}, "rateBasis": "activeSubstance", "applicationCodes": list(codes)}


def packageOf(treatments, design):
  return TrialPackage.model_validate({
    "schemaVersion": schemaVersion, "trial": {"trialCode": "DOSE-1", "title": "Rates", "crop": "Wheat", "season": "2026", "site": "North", "objective": "Find the rate"},
    "treatments": treatments, "applications": [{"applicationCode": "A", "timing": "BBCH 12"}, {"applicationCode": "B", "timing": "BBCH 30"}],
    "design": {"randomizationMethod": "sha256FisherYates1", "randomizationSeed": 3} | design,
    "ratings": [{"ratingCode": "BIO", "name": "Weed biomass", "dataType": "numeric", "unit": "g/m2"}], "assessments": [{"assessmentCode": "BIO", "ratingCode": "BIO"}]})


def trialOf(held, designType, product="Herbicide A", unit="g/ha"):
  treatments = [{"treatmentCode": f"R{dose}", "name": f"Rate {dose}"} | ({"role": "untreatedControl"} if dose == 0 else {"lines": [rate(product, dose, unit)]}) for dose in held]
  package = packageOf(treatments, {"designType": designType, "replications": max(map(len, held.values()))})
  layout, given = generateLayout(package), {f"R{dose}": list(values) for dose, values in held.items()}
  observations = []
  for plot in sorted(layout.plots, key=lambda plot: plot.plotNumber):
    values = given[plot.treatmentCode]
    value = values[plot.block - 1] if designType == "rcbd" else values.pop(0) if values else None
    if value is not None:
      observations.append(Observation(plotNumber=plot.plotNumber, assessmentCode="BIO", value=float(value)))
  return TrialDocument(package=package, layout=layout.plots, observations=observations)


def curvesOf(document, model, policy=MissingPlotPolicy.leastSquares):
  return analyzeDoseResponse("BIO", document.package, document.trialLayout if hasattr(document, "trialLayout") else generateLayout(document.package), document.observations, model, policy)


def testTheRyegrassOfDrcComesOut():
  """The estimates are drc's; the standard errors those of minpack.lm and car's delta method, since drc takes its from the curvature of the likelihood instead of the design."""
  [curve] = curvesOf(trialOf(ryegrass, "crd"), four).curves
  assert (curve.slope.value, curve.lowerLimit.value, curve.upperLimit.value) == pytest.approx((2.9822190712751, 0.4814131884463, 7.7929582936999), rel=1e-5)
  assert (curve.slope.standardError, curve.lowerLimit.standardError, curve.upperLimit.standardError) == pytest.approx((0.4584288181732, 0.2095060428663, 0.1897332591504), rel=1e-5)
  assert (curve.errorSumOfSquares, curve.errorDegreesOfFreedom, curve.plotCount) == (pytest.approx(5.40021462777, rel=1e-10), 20, 24)
  told = [(one.effectPercent, one.dose, one.standardError, one.low, one.high) for one in curve.effectiveDoses]
  assert told == [(10, *map(lambda value: pytest.approx(value, rel=1e-5), (1.463709218970, 0.188913249103, 1.118232647751, 1.915920342700))),
                  (50, *map(lambda value: pytest.approx(value, rel=1e-5), (3.057955179781, 0.185828902599, 2.693885354994, 3.471227854673))),
                  (90, *map(lambda value: pytest.approx(value, rel=1e-5), (6.388625391136, 0.817700789712, 4.891651273704, 8.343713013164)))]
  assert (curve.lackOfFitFStatistic, curve.lackOfFitPValue) == pytest.approx((0.24106, 0.86648), abs=1e-5), "drc's modelFit"
  assert (curve.effectFStatistic, curve.effectPValue) == pytest.approx((299.876892524, 8.67055753088e-17), rel=1e-8)


def testTheRyegrassWithALowerLimitOfZero():
  [curve] = curvesOf(trialOf(ryegrass, "crd"), three).curves
  assert curve.lowerLimit is None
  assert (curve.slope.value, curve.upperLimit.value, curve.effectiveDoses[1].dose) == pytest.approx((2.470326797299, 7.855425950946, 3.263358195413), rel=2e-6)
  assert (curve.slope.standardError, curve.upperLimit.standardError, curve.effectiveDoses[1].standardError) == pytest.approx((0.318735997348, 0.207984310019, 0.202199242559), rel=1e-5)
  assert (curve.lackOfFitFStatistic, curve.lackOfFitPValue) == pytest.approx((1.18393, 0.35317), abs=1e-5)


def testBlocksAreTakenOutOfTheCurve():
  """minpack.lm's nlsLM with three block effects beside the curve; lack of fit from its deviances and those of the analysis of variance."""
  [curve] = curvesOf(trialOf(biomass, "rcbd"), four, MissingPlotPolicy.refuse).curves
  assert (curve.slope.value, curve.lowerLimit.value, curve.upperLimit.value, math.log(curve.effectiveDoses[1].dose)) == pytest.approx((1.92739857, 19.79081106, 101.32341207, 3.28499726), rel=1e-7)
  assert (curve.slope.standardError, curve.lowerLimit.standardError, curve.upperLimit.standardError) == pytest.approx((0.15443011, 1.97211640, 1.28470432), rel=1e-6)
  assert (curve.errorSumOfSquares, curve.errorDegreesOfFreedom) == (pytest.approx(198.9299177451, rel=1e-9), 21)
  assert curve.lackOfFitFStatistic == pytest.approx((198.9299177451 - 150.7728571429) / 3 / (150.7728571429 / 18), rel=1e-8)


def testARisingCurveIsTheFallingOneTurnedOver():
  turned = {dose: [100 - value for value in values] for dose, values in biomass.items()}
  [down], [up] = curvesOf(trialOf(biomass, "rcbd"), four).curves, curvesOf(trialOf(turned, "rcbd"), four).curves
  assert up.slope.value == pytest.approx(-down.slope.value, rel=1e-6) and up.lowerLimit.value == pytest.approx(100 - down.upperLimit.value, abs=1e-5)
  assert [(one.dose, one.low, one.high) for one in up.effectiveDoses] == [pytest.approx((one.dose, one.low, one.high), rel=1e-5) for one in down.effectiveDoses]


def testTheEffectiveDosesHaveTheirShareOfTheEffectOnTheCurve():
  [curve] = curvesOf(trialOf(biomass, "rcbd"), four).curves
  top, bottom = curve.upperLimit.value, curve.lowerLimit.value
  assert [(top - valueOn(curve, one.dose)) / (top - bottom) * 100 for one in curve.effectiveDoses] == pytest.approx([10, 50, 90])
  assert (valueOn(curve, 0.0), valueOn(curve, 1e9)) == pytest.approx((top, bottom))


def testASeriesIsWhatDiffersInTheRateOfOneProductOnly():
  wetter = rate("Wetter", 0.25, "%")
  treatments = [{"treatmentCode": "U", "name": "Untreated", "role": "untreatedControl"},
                *({"treatmentCode": f"A{dose}", "name": f"A {dose}", "lines": [rate("A", dose), wetter]} for dose in (10, 20, 40)), {"treatmentCode": "A80", "name": "A 80 alone", "lines": [rate("A", 80)]},
                *({"treatmentCode": f"B{dose}", "name": f"B {dose}", "lines": [rate("B", dose)]} for dose in (1, 2, 4)), {"treatmentCode": "B8", "name": "B later", "lines": [rate("B", 8, codes=("B",))]},
                *({"treatmentCode": f"C{dose}", "name": f"C {dose}", "lines": [rate("C", dose)]} for dose in (5, 6))]
  found = doseSeriesOf(packageOf(treatments, {"designType": "rcbd", "replications": 2}))
  assert [(one.product, one.doses) for one in found] == [("A", {"U": 0.0, "A10": 10, "A20": 20, "A40": 40}), ("B", {"U": 0.0, "B1": 1, "B2": 2, "B4": 4})]


@pytest.mark.parametrize("held, model, reason", [
  ({0: [5, 6, 7], 1: [5, 6, 7], 2: [5, 6, 7], 4: [5, 6, 7]}, four, "the rates make no difference"), ({0: [9, 9.2, 9.1], 1: [9.1, 9, 9.2], 2: [1, 1.1, 0.9], 4: [1, 0.9, 1.1], 8: [1.1, 1, 0.9]}, four, "more rates where the values change|between two neighboring rates"),
  ({0: [3, 3, 3], 1: [3, 3, 3], 2: [3, 3, 3], 4: [3, 3, 3]}, three, "all plots have the same value")])
def testValuesThatDrawNoCurveAreSaidSo(held, model, reason):
  result = curvesOf(trialOf(held, "crd"), model)
  assert result.curves == [] and re.search(reason, result.leftOut["Herbicide A (g/ha)"])


def testWhatHasNoSeriesOrNoSingleErrorIsRefused():
  document = trialOf(biomass, "rcbd")
  two = packageOf([{"treatmentCode": "U", "name": "U", "role": "untreatedControl"}, {"treatmentCode": "X", "name": "X", "lines": [rate("X", 1)]}], {"designType": "rcbd", "replications": 2})
  with pytest.raises(AnalysisError, match="no product is given at 3 rates"):
    analyzeDoseResponse("BIO", two, generateLayout(two), [], four)
  fewer = document.model_copy(update={"observations": document.observations[1:]})
  assert "plots [101] have no value" in curvesOf(fewer, four, MissingPlotPolicy.refuse).leftOut["Herbicide A (g/ha)"]
  assert curvesOf(fewer, four).curves[0].plotCount == 27


def testTheReportShowsTheCurveWhereAsked():
  document = trialOf(biomass, "rcbd")
  held = (document.package, generateLayout(document.package), document.observations)
  assert "### Dose-response" not in buildReport(*held)
  text = buildReport(*held, doseResponse=four)
  assert "| ED50 (g/ha) | 26.71 | 1.247 | 24.24 to 29.43 |" in text and "- Lack of fit: F = 1.92, P = 0.1631" in text and "no further from the curve than chance" in text
  assert "| ED90 (g/ha), beyond the rates given | 230.8 |" in buildReport(*held, doseResponse=three) and "another curve would describe them better" in buildReport(*held, doseResponse=three)
  for locale in ("en-GB", "es", "fr", "ar"):
    assert f"### {translatorFor(locale).text('report.dose.heading')}" in buildReport(*held, locale=locale, doseResponse=four)
  settings = {"analysis.significanceLevel": 0.05, "analysis.meanComparison": "protectedLSD", "analysis.missingPlots": "refuse"}
  assert "dose response" not in computeResults(document, settings)["BIO"]
  assert computeResults(document, settings | {"analysis.doseResponse": "threeParameters"})["BIO"]["dose response"]["curves"][0]["lowerLimit"] is None


def testTheChartPutsTheMeansAndTheCurveOverTheLogarithmOfTheRate():
  document = trialOf(biomass, "rcbd")
  built = buildReportWithCharts(document.package, generateLayout(document.package), document.observations, "chartHere", doseResponse=four)
  chart = next(one for one in built.charts if type(one).__name__ == "CurveChart")
  drawn = ElementTree.fromstring(curveChartSVG(chart, translatorFor("en-US")))
  dots = [float(dot.get("cx")) for dot in drawn.findall(f".//{svg}circle[@class='chart-point']")]
  gaps = [after - before for before, after in zip(dots[1:], dots[2:])]
  assert len(dots) == 7 and dots[0] < dots[1] and gaps == pytest.approx([gaps[0]] * 5, abs=0.2), "each rate is twice the one before"
  assert standIn(chart) < 5 and reportInWord(built, translatorFor("en-US"))[:2] == b"PK"


def testThePagesAndTheAPIHaveIt(newStore):
  location = newStore("doses")
  workspace = Workspace.create(location, Actor.operator("t"))
  code = workspace.addDocument(trialOf(biomass, "rcbd"), standardStudy(workspace))
  client = createApp(location).test_client()
  assert client.get(f"/api/v1/trials/{code}/dose-response/BIO").json["model"] == "fourParameters"
  assert client.get(f"/api/v1/trials/{code}/dose-response/BIO?model=threeParameters").json["curves"][0]["lowerLimit"] is None
  assert client.get(f"/api/v1/trials/{code}/dose-response/BIO?model=probit").status_code == 400
  workspace.setSetting("server", "analysis.doseResponse", "fourParameters")
  page = client.get(f"/trials/{code}/report").text
  assert "curve-chart" in page and "ED50 26.7" in page
  workspace.close()
