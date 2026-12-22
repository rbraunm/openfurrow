# SPDX-License-Identifier: Apache-2.0
"""How assessments go together: against scipy, and the residual correlation against the residuals statsmodels fits."""

import io
import random
import zipfile

import pandas
import pytest
import statsmodels.formula.api as smf
from scipy import stats

from analysisDocuments import codes, documentOf, entries, lattice
from openfurrow.analysis import CorrelationTables, analyzeCorrelations
from openfurrow.analysisRuns import computeResults
from openfurrow.i18n import translatorFor
from openfurrow.identity import Actor
from openfurrow.interop.analysisFiles import analysisFiles
from openfurrow.reports import buildReport
from openfurrow.schema import TrialLayout
from openfurrow.service import createApp
from openfurrow.validation.withR import compareWithR, findRscript
from openfurrow.workspace import Workspace
from storeHelpers import standardStudy

ratings = [{"ratingCode": "SEV", "name": "Severity", "dataType": "numeric", "transform": "log10", "transformOffset": 0.5}, {"ratingCode": "YIELD", "name": "Yield", "dataType": "numeric"},
           {"ratingCode": "VIG", "name": "Vigour", "dataType": "ordinal", "allowedValues": ["poor", "good"]}]
assessments = [{"assessmentCode": code, "ratingCode": code} for code in ("SEV", "YIELD", "VIG")]
twoFactors = {"N": ["0", "60", "120"], "V": ["early", "late"]}
designs = {
  "blocks": (lambda: {"design": {"designType": "rcbd", "replications": 4}, "treatments": codes}, "C(block) + C(treatment)"),
  "completely randomized": (lambda: {"design": {"designType": "crd", "replications": 4}, "treatments": codes}, "C(treatment)"),
  "Latin square": (lambda: {"design": {"designType": "latinSquare", "replications": 4}, "treatments": codes}, "C(block) + C(position) + C(treatment)"),
  "split plot": (lambda: {"design": {"designType": "splitPlot", "replications": 3, "mainPlotFactor": "N", "subPlotFactor": "V"}, "factors": twoFactors}, "C(block):C(main) + C(treatment)"),
  "strip plot": (lambda: {"design": {"designType": "stripPlot", "replications": 3, "mainPlotFactor": "N", "subPlotFactor": "V"}, "factors": twoFactors},
                 "C(block):C(main) + C(block):C(column) + C(treatment)"),
  "alpha-lattice": (lambda: {"design": lattice, "treatments": entries}, "C(block):C(incomplete) + C(treatment)"),
}
settings = {"analysis.significanceLevel": 0.05, "analysis.meanComparison": "protectedLSD", "analysis.missingPlots": "refuse", "analysis.correlations": "numericRatings"}


def trialOf(kind, **more):
  document = documentOf(**designs[kind][0](), ratings=ratings, assessments=assessments, **more)
  chance, severity = random.Random(9), {one.plotNumber: one.value for one in document.observations if one.assessmentCode == "SEV"}
  return document.model_copy(update={"observations": [
    one if one.assessmentCode != "YIELD" else one.model_copy(update={"value": round(one.value - 0.8 * severity[one.plotNumber] + chance.gauss(0, 0.4), 3)}) for one in document.observations]})


def correlationsOf(document):
  return analyzeCorrelations(document.package, TrialLayout.forPackage(document.package, document.layout, []), document.observations, document.deviations)


@pytest.mark.parametrize("kind", designs)
@pytest.mark.parametrize("without", [(), (1, 6)])
def testEveryDesignAgreesWithScipyAndStatsmodels(kind, without):
  document = trialOf(kind, without=without)
  held = {(one.plotNumber, one.assessmentCode): one.value for one in document.observations}
  frame = pandas.DataFrame([{"block": plot.block, "position": plot.positionInBlock, "main": plot.mainPlot, "column": plot.column, "incomplete": plot.incompleteBlock, "treatment": plot.treatmentCode,
                             "severity": held[plot.plotNumber, "SEV"], "grain": held[plot.plotNumber, "YIELD"]} for plot in document.layout if (plot.plotNumber, "SEV") in held])
  frame["severity"] = (frame["severity"] + 0.5).apply("log10")
  [pair] = correlationsOf(document).pairs
  assert (pair.firstCode, pair.secondCode, pair.plotCount, pair.treatmentCount) == ("SEV", "YIELD", len(frame), frame["treatment"].nunique())
  overPlots = stats.pearsonr(frame["severity"], frame["grain"])
  means = frame.groupby("treatment")[["severity", "grain"]].mean()
  overMeans = stats.pearsonr(means["severity"], means["grain"])
  fits = [smf.ols(f"{name} ~ {designs[kind][1]}", data=frame).fit() for name in ("severity", "grain")]
  residual = stats.pearsonr(fits[0].resid, fits[1].resid).statistic
  freedom = int(fits[0].df_resid) - 1
  statistic = residual * (freedom / (1 - residual ** 2)) ** 0.5
  assert (pair.overPlots.coefficient, pair.overPlots.pValue) == pytest.approx((overPlots.statistic, overPlots.pvalue), rel=1e-9)
  assert (pair.overMeans.coefficient, pair.overMeans.pValue) == pytest.approx((overMeans.statistic, overMeans.pvalue), rel=1e-9)
  assert pair.residual.degreesOfFreedom == freedom
  assert (pair.residual.coefficient, pair.residual.pValue) == pytest.approx((residual, 2 * stats.t.sf(abs(statistic), freedom)), rel=1e-8)


@pytest.mark.parametrize("kind", designs)
def testRComputesTheSameCorrelationsFromTheFiles(kind):
  if findRscript() is None:
    pytest.skip("R is not on this machine")
  compared = [one for one in compareWithR(trialOf(kind, without=() if "plot" in kind else (2,)), settings, findRscript()) if one.source.startswith("correlation")]
  assert len(compared) == 9 and [one for one in compared if one.relativeDifference > 1e-7] == []


def testOnlyPlotsAndTreatmentsOfBothCount():
  """A plot without one of the two, and the untreated check where one assessment leaves it out."""
  document = trialOf("blocks")
  gone = next(one for one in document.observations if one.assessmentCode == "YIELD")
  fewer = document.model_copy(update={"observations": [one for one in document.observations if one is not gone]})
  assert (correlationsOf(document).pairs[0].plotCount, correlationsOf(fewer).pairs[0].plotCount) == (16, 15)
  package = document.package.model_copy(update={"assessments": [one.model_copy(update={"untreatedCheck": "excluded"}) if one.assessmentCode == "SEV" else one for one in document.package.assessments]})
  [pair] = correlationsOf(document.model_copy(update={"package": type(package).model_validate(package.model_dump(mode="json"))})).pairs
  assert (pair.plotCount, pair.treatmentCount) == (12, 3)


def testNoCoefficientWhereNothingVariesOrNothingIsLeft():
  document = trialOf("blocks")
  flat = document.model_copy(update={"observations": [one.model_copy(update={"value": 0.3}) if one.assessmentCode == "SEV" else one for one in document.observations]})
  [pair] = correlationsOf(flat).pairs
  assert [one.coefficient for one in (pair.overPlots, pair.overMeans, pair.residual)] == [None, None, None]
  byTreatment = {plot.plotNumber: float(len(plot.treatmentCode)) + plot.block for plot in document.layout}
  explained = document.model_copy(update={"observations": [one.model_copy(update={"value": byTreatment[one.plotNumber]}) if one.assessmentCode == "YIELD" else one for one in document.observations]})
  [pair] = correlationsOf(explained).pairs
  assert pair.overPlots.coefficient is not None and pair.residual.coefficient is None
  [pair] = correlationsOf(document.model_copy(update={"observations": []})).pairs
  assert (pair.plotCount, pair.overPlots.coefficient) == (0, None)


def testAnAssessmentThatCannotBeAnalysedIsNamedWithItsReason():
  document = trialOf("blocks")
  below = document.model_copy(update={"observations": [one.model_copy(update={"value": -3.0}) if one.assessmentCode == "SEV" else one for one in document.observations]})
  found = correlationsOf(below)
  assert found.pairs == [] and "log10 transform requires" in found.leftOut["SEV"]
  assert "Severity (SEV) is in no pair:" in buildReport(below.package, TrialLayout.forPackage(below.package, below.layout, []), below.observations, correlations=CorrelationTables.numericRatings)


def testTheReportHasThemWhereAsked():
  document = trialOf("blocks")
  held = (document.package, TrialLayout.forPackage(document.package, document.layout, []), document.observations)
  assert "How the assessments go together" not in buildReport(*held)
  report = buildReport(*held, correlations=CorrelationTables.numericRatings)
  [pair] = correlationsOf(document).pairs
  assert f"| Severity (SEV) | Yield (YIELD) | 16 | {translatorFor('en-US').number(pair.overPlots.coefficient, decimals=3)} |" in report
  for locale in ("en-GB", "es", "fr", "ar"):
    assert f"## {translatorFor(locale).text('report.correlations.heading')}" in buildReport(*held, locale=locale, correlations=CorrelationTables.numericRatings)
  assert computeResults(document, settings)["correlations"]["pairs"][0]["plotCount"] == 16
  assert "correlations" not in computeResults(document, settings | {"analysis.correlations": "none"})


def testThePageAndTheAPIHaveThem(newStore):
  location = newStore("correlations")
  workspace = Workspace.create(location, Actor.operator("t"))
  code = workspace.addDocument(trialOf("blocks"), standardStudy(workspace))
  client = createApp(location).test_client()
  assert client.get(f"/api/v1/trials/{code}/correlations").json["pairs"][0]["secondCode"] == "YIELD"
  assert "How the assessments go together" not in client.get(f"/trials/{code}/report").text
  workspace.setSetting("server", "analysis.correlations", "numericRatings")
  assert "How the assessments go together" in client.get(f"/trials/{code}/report").text
  workspace.close()


def testTheSASProgramAsksForTheSameMatrices():
  with zipfile.ZipFile(io.BytesIO(analysisFiles(trialOf("blocks"), settings))) as archive:
    program = archive.read(next(name for name in archive.namelist() if name.endswith(".sas"))).decode()
  assert "proc corr data=plots;" in program and "manova / printe;" in program and "model SEV_t YIELD = block treatment / nouni;" in program
