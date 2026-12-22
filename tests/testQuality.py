# SPDX-License-Identifier: Apache-2.0
"""Looking over the values: what is missing and why, what is unusual, who rated; and the sheet for paper."""

import csv
import re
from pathlib import Path

import numpy
import pandas
import pytest
from statsmodels.formula.api import ols

import openfurrow.validation
from analysisDocuments import codes, documentOf, kinds
from openfurrow.analysis.unusual import unusualValues
from openfurrow.identity import Actor
from openfurrow.schema import Observation, TrialLayout
from openfurrow.schema.deviation import DeviationFacts
from openfurrow.schema.valueRecord import Circumstance
from openfurrow.service import createApp
from openfurrow.workspace import StoreError, Workspace
from storeHelpers import standardStudy


def testTheResidualsAreThoseOfRsOutlierTest():
  """car::outlierTest on Gomez and Gomez's insecticide trial with the second plot of the second treatment typed ten times too large."""
  with (Path(openfurrow.validation.__file__).parent / "data" / "gomezInsecticide.csv").open(encoding="utf-8") as handle:
    rows = list(csv.DictReader(handle))
  names = list(dict.fromkeys(row["treatment"] for row in rows))
  document = documentOf({"designType": "crd", "replications": 4}, treatments=[{"treatmentCode": name, "name": name} for name in names], without=range(10 ** 6))
  layout = TrialLayout.forPackage(document.package, document.layout, [])
  left = {name: [float(row["yield"]) for row in rows if row["treatment"] == name] for name in names}
  left["DolMix2"][1] = 25910.0
  observations = [Observation(plotNumber=plot.plotNumber, assessmentCode="YIELD", value=left[plot.treatmentCode].pop(0)) for plot in layout.plots]
  [found] = unusualValues("YIELD", document.package, layout, observations)
  assert (found.treatmentCode, found.value) == ("DolMix2", 25910.0)
  assert found.studentizedResidual == pytest.approx(63.861809211, rel=1e-9) and found.probability == pytest.approx(3.7875e-23, rel=1e-3)
  assert found.expected == pytest.approx((3366 + 2211 + 2544) / 3)


@pytest.mark.parametrize("kind, formula", [
  ("blocks", "y ~ C(t) + C(b)"), ("split plot", "y ~ C(t) + C(b):C(m)"), ("Latin square", "y ~ C(t) + C(b) + C(p)"), ("blocks with missing plots", "y ~ C(t) + C(b)")])
def testEachDesignsResidualsAreStatsmodels(kind, formula):
  document = kinds[kind]()
  code = document.package.assessments[0].assessmentCode
  layout = TrialLayout.forPackage(document.package, document.layout, document.checkPlots)
  held = {one.plotNumber: one for one in document.observations if one.assessmentCode == code}
  plots = [plot for plot in layout.plots if plot.plotNumber in held]
  odd = plots[3].plotNumber
  observations = [one.model_copy(update={"value": one.value * 4 + 50}) if one.plotNumber == odd else one for one in held.values()]
  value = {one.plotNumber: one.value for one in observations}
  data = {"y": [value[plot.plotNumber] for plot in plots], "t": [plot.treatmentCode for plot in plots], "b": [plot.block for plot in plots],
          "m": [plot.mainPlot or 0 for plot in plots], "p": [plot.positionInBlock for plot in plots]}
  studentized = ols(formula, pandas.DataFrame(data)).fit().get_influence().resid_studentized_external
  found = {one.plotNumber: one.studentizedResidual for one in unusualValues(code, document.package, layout, observations, probability=1.0)}
  expected = {plot.plotNumber: residual for plot, residual in zip(plots, studentized)}
  assert odd in found and all(found[number] == pytest.approx(expected[number], rel=1e-7) for number in found)
  # With two subplots in a main plot, neither can be told from the other: both are as far off.
  furthest = max(abs(one) for one in numpy.nan_to_num(list(expected.values())))
  assert abs(found[odd]) == pytest.approx(furthest, rel=1e-7) and abs(next(iter(found.values()))) == pytest.approx(furthest, rel=1e-7)


def testTooFewValuesAccuseNone():
  document = documentOf({"designType": "rcbd", "replications": 2}, treatments=codes[:2])
  layout = TrialLayout.forPackage(document.package, document.layout, [])
  assert unusualValues("YIELD", document.package, layout, document.observations) == []
  assert unusualValues("YIELD", document.package, layout, []) == []


@pytest.fixture
def store(newStore):
  workspace = Workspace.create(newStore("quality"), Actor.operator("test"))
  ratings = [{"ratingCode": "SEV", "name": "Severity", "dataType": "numeric", "unit": "%", "minValue": 0, "maxValue": 100},
             {"ratingCode": "WILT", "name": "Wilt", "dataType": "numeric", "minValue": 0, "maxValue": 2, "scoreMeanings": ["none", "some", "dead"]}]
  assessments = [{"assessmentCode": "SEV", "ratingCode": "SEV"}, {"assessmentCode": "WILT", "ratingCode": "WILT", "subsamples": {"count": 3, "rule": "mean"}}]
  document = documentOf({"designType": "rcbd", "replications": 3, "fieldMap": {"plotsAcross": 4}}, treatments=codes, without=range(99), ratings=ratings, assessments=assessments)
  workspace.addDocument(document, standardStudy(workspace))
  yield workspace
  workspace.close()


def testWhatIsMissingWhyAndWhoRated(store, newStore):
  plots = [plot.plotNumber for plot in store.layoutFor("KIT-1").plots]
  given = [Observation(plotNumber=number, assessmentCode="SEV", value=95.0 if number == 202 else 10.0 + number % 7) for number in plots if number not in (103, 304)]
  by = {(one.plotNumber, None): Circumstance(observedAt="2026-06-01T10:00:00+00:00", observedBy="Ben") for one in given[:4]}
  store.recordValues("KIT-1", "SEV", given, circumstances=by)
  store.recordValues("KIT-1", "WILT", [Observation(plotNumber=101, assessmentCode="WILT", subsample=number, value=1.0) for number in (1, 2)])
  store.recordDeviation("KIT-1", DeviationFacts(kind="plotLostOrDamaged", noticedOn="2026-05-01", noticedBy="Ben", description="Deer", extent="plots", plotNumbers=[304],
                                                consequence="none"))
  severity, wilt = store.quality("KIT-1")
  assert (severity.plots, severity.complete, [(one.plotNumber, one.lacking, one.deviations) for one in severity.missing]) == (12, 10, [(103, 1, []), (304, 1, [1])])
  assert [one.plotNumber for one in severity.unusual] == [202] and (severity.raters, severity.unnamed) == ({"Ben": 4}, 6) and severity.firstAt == "2026-06-01T10:00:00+00:00"
  assert (wilt.complete, wilt.missing[0].plotNumber, wilt.missing[0].lacking, len(wilt.missing)) == (0, 101, 1, 12)
  page = createApp(newStore("quality")).test_client().get("/trials/KIT-1/quality").get_data(as_text=True)
  assert "10 of 12 plots" in page and ">Deviation 1</a>" in page and "<bdi>Ben</bdi> (4)" in page and "assessment=SEV&amp;plot=103" in page


def testTheSheetHasThePlotsInWalkingOrderAndNoTreatment(store, newStore):
  client = createApp(newStore("quality")).test_client()
  page = client.get("/trials/KIT-1/field-sheet?assessment=SEV&assessment=WILT").get_data(as_text=True)
  assert re.findall(r'<th scope="row" class="code">(\d+)</th>', page) == ["101", "102", "103", "104", "201", "202", "203", "204", "301", "302", "303", "304"]
  assert "0 = none; 1 = some; 2 = dead" in page and "3 in each plot" in page and "UTC" not in page
  assert client.get("/trials/KIT-1/field-sheet?assessment=NOPE").status_code == 404


def testASignOffHoldsForTheValuesItWasGivenForAndGoesAlongInABundle(store, newStore):
  store.recordValues("KIT-1", "SEV", [Observation(plotNumber=101, assessmentCode="SEV", value=5.0), Observation(plotNumber=102, assessmentCode="SEV", value=6.0)])
  with pytest.raises(StoreError, match="has no values to sign off"):
    store.signOff("KIT-1", "WILT")
  client, origin = createApp(newStore("quality")).test_client(), {"Origin": "http://localhost"}
  assert client.post("/trials/KIT-1/quality", data={"assessment": "SEV", "note": " Checked  against photos "}, headers=origin).status_code == 302
  signed = store.quality("KIT-1")[0]
  assert signed.signedOff.note == "Checked against photos" and not signed.changedSince
  page = client.get("/trials/KIT-1/quality").get_data(as_text=True)
  assert "Signed off by" in page and "Values have changed since" not in page and page.count('type="submit">Sign off<') == 0
  another = Workspace.create(newStore("another"), Actor.operator("test"))
  another.addBundle(store.bundleFor("KIT-1"), standardStudy(another))
  assert another.quality("KIT-1")[0].signedOff == signed.signedOff and not another.quality("KIT-1")[0].changedSince
  another.close()
  store.recordValues("KIT-1", "SEV", [Observation(plotNumber=102, assessmentCode="SEV", value=7.0)])
  assert store.quality("KIT-1")[0].changedSince and "Values have changed since" in client.get("/trials/KIT-1/quality").get_data(as_text=True)
  store.recordValues("KIT-1", "SEV", [Observation(plotNumber=102, assessmentCode="SEV", value=6.0)])
  assert not store.quality("KIT-1")[0].changedSince
  assert client.post("/api/v1/trials/KIT-1/sign-offs/SEV?note=Again").get_json()["signedOff"]["note"] == "Again"
