# SPDX-License-Identifier: Apache-2.0
"""Quantal bioassay: the beetle mortality of Bliss (1935) as R 4.5.0's glm and MASS 7.3-65 fit it, probit and logit, and a blocked trial whose counts scatter."""

import numpy
import pytest

from openfurrow.analysis import AnalysisError
from openfurrow.i18n import translatorFor
from openfurrow.identity import Actor
from openfurrow.reports import buildReport
from openfurrow.reports.report import buildReportWithCharts
from openfurrow.interop.analysisFiles import PlotTable, rScript
from openfurrow.service import createApp
from openfurrow.validation.withR import compareWithR, findRscript
from openfurrow.workspace import Workspace
from storeHelpers import standardStudy
from openfurrow.analysis.missingPlots import MissingPlotPolicy
from openfurrow.analysis.quantal import QuantalLink, analyzeQuantal, curveFrom
from openfurrow.design import generateLayout
from openfurrow.schema import Observation, TrialDocument, TrialPackage
from openfurrow.version import schemaVersion

probit, logit = QuantalLink.probit, QuantalLink.logit
# Beetles dead after five hours in carbon disulphide, by the concentration in mg/l: Table 7.2 of Dobson (2001), An Introduction to Generalized
# Linear Models, from Bliss (1935). The table prints log10 of the concentration; the concentration itself is the rate here.
beetleDoses = [10 ** one for one in (1.691, 1.724, 1.755, 1.784, 1.811, 1.837, 1.861, 1.884)]
beetleWholes = [59, 60, 62, 56, 63, 59, 62, 60]
beetleDead = [6, 13, 18, 28, 52, 53, 61, 60]
# Invented: four rates in three blocks, 20 insects a plot, the counts scattering further than the binomial allows (deviance 43.6 on 8).
scattered = {5: [1, 2, 9], 10: [15, 3, 7], 20: [10, 19, 14], 40: [20, 15, 19]}


def beetleCurve(link, significanceLevel=0.05):
  """The published rows as one plot each, which is how R was given them: no blocks, eight counts."""
  return curveFrom("Carbon disulphide", "mg/l", [f"R{number}" for number in range(8)], numpy.array(beetleDoses), numpy.array(beetleDead, dtype=float),
                   numpy.array(beetleWholes, dtype=float), numpy.empty((8, 0)), link, significanceLevel)


def trialOf(held, designType="rcbd", product="Insecticide A", unit="mg/l", whole=20, untreated=None):
  """A trial of one product at the rates of `held`, each rate's plots carrying the count that responded out of `whole`."""
  rates = ({0.0: untreated} if untreated is not None else {}) | held
  treatments = [{"treatmentCode": f"R{number}", "name": f"Rate {dose:g}"}
                | ({"role": "untreatedControl"} if dose == 0 else
                   {"lines": [{"product": product, "rate": {"value": dose, "unit": unit}, "rateBasis": "formulatedProduct", "applicationCodes": ["A"]}]})
                for number, dose in enumerate(rates)]
  package = TrialPackage.model_validate({
    "schemaVersion": schemaVersion,
    "trial": {"trialCode": "BIO-1", "title": "Rates", "crop": "Wheat", "season": "2026", "site": "North", "objective": "Find the rate"},
    "treatments": treatments, "applications": [{"applicationCode": "A", "timing": "BBCH 12"}],
    "design": {"randomizationMethod": "sha256FisherYates1", "randomizationSeed": 3, "designType": designType,
               "replications": max(len(counts) for counts in rates.values())},
    "ratings": [{"ratingCode": "DEAD", "name": "Insects dead", "dataType": "numeric", "measurementKind": "count"}],
    "assessments": [{"assessmentCode": "DEAD", "ratingCode": "DEAD", "outOf": {"number": whole}}]})
  layout = generateLayout(package)
  byCode = {f"R{number}": counts for number, (dose, counts) in enumerate(rates.items())}
  observations = [Observation(plotNumber=plot.plotNumber, assessmentCode="DEAD", value=float(byCode[plot.treatmentCode][plot.block - 1]))
                  for plot in sorted(layout.plots, key=lambda plot: plot.plotNumber)]
  return TrialDocument(package=package, layout=layout.plots, observations=observations)


def curvesOf(document, link, significanceLevel=0.05):
  return analyzeQuantal("DEAD", document.package, generateLayout(document.package), document.observations, link,
                        MissingPlotPolicy.refuse, (), significanceLevel)


def testTheBeetlesOfBlissComeOutAsRFitsThem():
  """R 4.5.0: glm(cbind(dead, whole - dead) ~ log(dose), binomial(link)); the rates are MASS 7.3-65's dose.p."""
  curve = beetleCurve(probit)
  assert (curve.intercept.value, curve.slope.value) == pytest.approx((-34.9561296365645, 8.5734173141916), abs=1e-8)
  assert (curve.intercept.standardError, curve.slope.standardError) == pytest.approx((2.64902041650212, 0.64625923751612), abs=1e-9)
  assert (curve.deviance, curve.degreesOfFreedom) == (pytest.approx(9.9869566974532, abs=1e-9), 6)
  assert curve.pearson == pytest.approx(9.368988943278, abs=1e-9)
  assert curve.heterogeneity is None, "the counts scatter no further than the binomial allows: deviance 9.99 on 6 degrees of freedom"
  assert curve.doses == pytest.approx(beetleDoses) and curve.responded == beetleDead and curve.wholes == beetleWholes
  held = {one.effectPercent: one for one in curve.lethalDoses}
  assert [one.dose for one in curve.lethalDoses] == pytest.approx([50.794569501193, 58.98417079685, 68.494180357415], abs=1e-9)
  assert held[50].standardError == pytest.approx(58.98417079685 * 0.0087495309797494, abs=1e-9), "dose.p's standard error, carried to the rate's own scale"
  assert held[10].standardError == pytest.approx(50.794569501193 * 0.015418537425596, abs=1e-9)
  assert all(one.withinRates for one in curve.lethalDoses)

  other = beetleCurve(logit)
  assert (other.intercept.value, other.slope.value) == pytest.approx((-60.740134200006, 14.890190092208), abs=1e-9)
  assert (other.intercept.standardError, other.slope.standardError) == pytest.approx((5.1818799407927, 1.2651947374296), abs=1e-9)
  assert (other.deviance, other.pearson) == pytest.approx((11.115575497038, 9.9067148063528), abs=1e-9)
  assert [one.dose for one in other.lethalDoses] == pytest.approx([50.990679657224, 59.098453300897, 68.495403592125], abs=1e-9)


def testTheIntervalsAreFiellersOwn():
  """Fieller's theorem on R's covariance matrix, at 95 per cent (scripts/quantalOracle.R)."""
  held = {one.effectPercent: (one.low, one.high) for one in beetleCurve(probit).lethalDoses}
  assert held[10] == pytest.approx((49.068426976107, 52.184893333462), abs=1e-8)
  assert held[50] == pytest.approx((57.943869810693, 59.989198122784), abs=1e-8)
  assert held[90] == pytest.approx((66.932779998977, 70.49775824195), abs=1e-8)
  byLogit = {one.effectPercent: (one.low, one.high) for one in beetleCurve(logit).lethalDoses}
  assert byLogit[50] == pytest.approx((58.03926089816, 60.12478789903), abs=1e-8)
  assert byLogit[90] == pytest.approx((66.815072925593, 70.750200710602), abs=1e-8)
  for one in beetleCurve(probit).lethalDoses:
    assert one.low < one.dose < one.high


def testCountsThatScatterFurtherThanTheBinomialAllowsWidenTheIntervals():
  """R 4.5.0 with contr.sum: the same counts by quasibinomial, whose variances take the Pearson dispersion and whose intervals take t."""
  [curve] = curvesOf(trialOf(scattered), probit).curves
  assert (curve.deviance, curve.degreesOfFreedom) == (pytest.approx(43.628206803775, abs=1e-9), 8)
  assert curve.deviancePValue == pytest.approx(6.6877955e-07, rel=1e-6)
  assert curve.heterogeneity == pytest.approx(4.8661980935503, abs=1e-7), "the Pearson dispersion R's quasibinomial estimates"
  assert (curve.intercept.value, curve.slope.value) == pytest.approx((-2.611883944877696, 1.060155733179635), abs=1e-8)
  assert (curve.intercept.standardError, curve.slope.standardError) == pytest.approx((0.76379052703767, 0.28668085674765), abs=1e-9)
  held = {one.effectPercent: one for one in curve.lethalDoses}
  assert [one.dose for one in curve.lethalDoses] == pytest.approx([3.5072988644482, 11.747958705844, 39.350662457999], rel=1e-8)
  assert (held[50].standardError, held[90].standardError) == pytest.approx((2.2644687356204, 13.931229610416), rel=1e-7)
  assert (held[50].low, held[50].high) == pytest.approx((6.1962510494884, 19.472678512544), rel=1e-7)
  assert (held[90].low, held[90].high) == pytest.approx((22.559676763472, 279.41558122226), rel=1e-6)
  assert [one.withinRates for one in curve.lethalDoses] == [False, True, True], "the rate at which 1 in 10 die is below every rate the trial gave"
  assert held[90].high > 7 * held[90].dose, "counts that scatter leave the top of the curve barely told"


def testTheHeterogeneityIsLeftOutWhereTheCountsDoNotCallForIt():
  """The beetles' own fit, where the deviance is no larger than chance allows, is R's binomial fit to the letter."""
  assert beetleCurve(probit).heterogeneity is None
  assert beetleCurve(probit, significanceLevel=0.2).heterogeneity == pytest.approx(9.368988943278 / 6, abs=1e-9), \
    "at a level the deviance does pass, Finney's factor multiplies the variances"
  assert beetleCurve(probit, significanceLevel=0.2).slope.standardError > beetleCurve(probit).slope.standardError


def testWhatIsNoQuantalAssayIsRefused():
  document = trialOf(scattered)
  with pytest.raises(AnalysisError, match="the setting analysis.quantalCurve is 'none'"):
    curvesOf(document, QuantalLink.none)
  package = document.package.model_dump(mode="json")
  package["assessments"][0].pop("outOf")
  bare = TrialDocument(package=TrialPackage.model_validate(package), layout=document.layout, observations=document.observations)
  with pytest.raises(AnalysisError, match="is out of no whole"):
    curvesOf(bare, probit)


def testAnUntreatedCheckThatRespondedIsRefused():
  [reason] = curvesOf(trialOf(scattered, untreated=[0, 3, 0]), probit).leftOut.values()
  assert "the untreated check responded on plots" in reason and "natural response" in reason
  assert not curvesOf(trialOf(scattered, untreated=[0, 0, 0]), probit).leftOut


def testTooFewRatesLeaveNoCurve():
  with pytest.raises(AnalysisError, match="no product is given at 3 rates or more"):
    curvesOf(trialOf({5: [1, 2, 9], 10: [15, 3, 7]}), probit)
  with pytest.raises(AnalysisError, match="a quantal curve needs 3 rates above zero"):
    curveFrom("Insecticide A", "mg/l", ["R1", "R2"], numpy.array([5.0, 10.0]), numpy.array([3.0, 12.0]), numpy.array([20.0, 20.0]),
              numpy.empty((2, 0)), probit, 0.05)


def testTheSameShareAtEveryRateLeavesNoCurve():
  [reason] = curvesOf(trialOf({5: [10, 10, 10], 10: [10, 10, 10], 20: [10, 10, 10]}), probit).leftOut.values()
  assert "the same share responded at every rate" in reason


def testAShareThatFallsAsTheRateRisesIsRefused():
  [reason] = curvesOf(trialOf({5: [18, 17, 19], 10: [11, 10, 12], 20: [3, 4, 2]}), probit).leftOut.values()
  assert "falls as the rate rises" in reason


def testTheReportShowsTheCurveWhereAsked():
  document = trialOf(scattered)
  held = (document.package, generateLayout(document.package), document.observations)
  assert "### Rate at which a share responds" not in buildReport(*held)
  report = buildReport(*held, quantalCurve=probit)
  assert "### Rate at which a share responds" in report and "Counted: 134 of 240 responded over 12 plots." in report
  assert "| LD50 (mg/l) | 11.75 | 2.264 | 6.196 to 19.47 |" in report
  assert "| LD10 (mg/l), beyond the rates given | 3.507 |" in report
  assert "- Goodness of fit: chi-square = 43.63 on 8 degrees of freedom, P < 0.0001" in report
  assert "the variances are multiplied by the heterogeneity factor 4.87" in report
  byLogit = buildReport(*held, quantalCurve=logit)
  assert "| LD50 (mg/l) | 11.67 | 2.319 |" in byLogit and "on the logit scale" in byLogit and "on the probit scale" not in byLogit
  for locale in ("en-GB", "es", "fr", "ar"):
    assert f"### {translatorFor(locale).text('report.quantal.heading')}" in buildReport(*held, locale=locale, quantalCurve=probit)


def testTheChartPutsTheSharesAndTheCurveOverTheLogarithmOfTheRate():
  document = trialOf(scattered)
  built = buildReportWithCharts(document.package, generateLayout(document.package), document.observations, "chartHere", quantalCurve=probit)
  chart = next(one for one in built.charts if type(one).__name__ == "CurveChart")
  assert [round(one.value, 4) for one in chart.means] == [0.2, 0.4167, 0.7167, 0.9]
  assert len(chart.curve) == 81 and chart.curve[0].value < chart.curve[-1].value
  assert chart.halfLabel.startswith("LD50 11.7") and chart.half is not None and chart.half.value == 0.5


def testThePagesAndTheAPIHaveIt(newStore):
  location = newStore("quantal")
  workspace = Workspace.create(location, Actor.operator("t"))
  code = workspace.addDocument(trialOf(scattered), standardStudy(workspace))
  client = createApp(location).test_client()
  assert client.get(f"/api/v1/trials/{code}/quantal/DEAD").json["link"] == "probit"
  assert client.get(f"/api/v1/trials/{code}/quantal/DEAD?link=logit").json["curves"][0]["link"] == "logit"
  assert client.get(f"/api/v1/trials/{code}/quantal/DEAD?link=fourParameters").status_code == 400
  workspace.setSetting("server", "analysis.quantalCurve", "probit")
  page = client.get(f"/trials/{code}/report").text
  assert "curve-chart" in page and "LD50 11.7" in page
  workspace.close()


def testTheExportedRProgramFitsTheSameCurve():
  """The R program OpenFurrow writes for a statistician, run in R, comes out where OpenFurrow does."""
  document = trialOf(scattered)
  settings = {"analysis.significanceLevel": 0.05, "analysis.meanComparison": "protectedLSD", "analysis.missingPlots": "refuse", "analysis.quantalCurve": "probit"}
  program = rScript(PlotTable(document), settings)
  assert 'glm(cbind(DEAD, 20 - DEAD) ~ log(rate) + block, family = binomial(link = "probit")' in program
  assert 'family = quasibinomial(link = "probit")' in program, "the counts may scatter, and then Finney's factor is R's dispersion"
  assert 'options(contrasts = c("contr.sum", "contr.poly"))' in program, "the blocks add up to nothing, so the curve is the average block's"
  assert "vcov(fit)[1:2, 1:2]" in program and "MASS" not in program, "base R alone: the rate and its error are the delta method written out"
  assert "quantal" not in rScript(PlotTable(document), settings | {"analysis.quantalCurve": "none"})
  if findRscript() is None:
    pytest.skip("R is not on this machine")
  compared = [one for one in compareWithR(document, settings, findRscript()) if one.source.startswith("quantal")]
  assert [one.figure for one in compared] == [
    "degrees of freedom", "deviance", "slope", "standard error of the slope", "rate at which half respond", "its standard error"]
  # The blocks are coded in a basis of its own on each side, which spans the same space and leaves the last digit or two to the arithmetic.
  assert [one for one in compared if one.relativeDifference > 1e-7] == []
