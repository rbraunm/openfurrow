# SPDX-License-Identifier: Apache-2.0
"""A kept analysis stays as it was, is known by its hash, comes out the same again, and travels with the trial."""

import datetime
import json
from pathlib import Path

import pytest
from sqlalchemy import text

from openfurrow.analysisRuns import differencesBetween
from openfurrow.cli.main import main
from openfurrow.config import ImportProfile
from openfurrow.exchange import ExchangeError
from openfurrow.identity import Actor, RoleAssignment
from openfurrow.retention import RetentionError
from openfurrow.schema import AssessmentDataType, Observation, TrialPackage
from openfurrow.schema.deviation import factsFrom
from openfurrow.service import createApp
from openfurrow.store.database import NotFoundError, openEngine
from openfurrow.workspace import NotPermitted, Workspace
from storeHelpers import standardStudy

def packageAt(path):
  return TrialPackage.model_validate_json(Path(path).read_text(encoding="utf-8"))


oats, efficacy = (packageAt(path).trial.trialCode for path in ("examples/yatesOats/trial.json", "tests/fixtures/factorialEfficacyTrial.json"))
noon = datetime.datetime(2026, 12, 1, 12, tzinfo=datetime.UTC)


@pytest.fixture
def location(newStore):
  path = newStore("runs")
  workspace = Workspace.create(path, Actor.operator("test"), lambda: noon)
  place = standardStudy(workspace)
  workspace.addPackage(packageAt("examples/yatesOats/trial.json"), place)
  workspace.importObservationFile(oats, "observations.csv", Path("examples/yatesOats/observations.csv").read_bytes(), ImportProfile())
  workspace.addPackage(packageAt("tests/fixtures/factorialEfficacyTrial.json"), place)
  package, plots = workspace.loadPackage(efficacy), workspace.layoutFor(efficacy).plots
  for assessment in package.assessments:
    if package.ratingFor(assessment.assessmentCode).dataType is AssessmentDataType.numeric:
      parts = [None] if assessment.subsamples is None else range(1, assessment.subsamples.count + 1)
      workspace.recordValues(efficacy, assessment.assessmentCode, [
        Observation(plotNumber=plot.plotNumber, assessmentCode=assessment.assessmentCode, subsample=part,
                    value=20 + plot.plotNumber * 7 % 60 + (part or 0)) for plot in plots for part in parts])
  workspace.close()
  return path


@pytest.fixture
def store(location):
  workspace = Workspace.open(location, Actor.operator("test"), lambda: noon)
  yield workspace
  workspace.close()




def changeRuns(location, column, value):
  engine = openEngine(location)
  with engine.begin() as connection:
    held = connection.execute(text(f'SELECT "{column}" FROM "analysisRun"')).scalar_one()
    connection.execute(text(f'UPDATE "analysisRun" SET "{column}" = :value'), {"value": value(held)})
  engine.dispose()


def figures(report):
  return [line for line in report.splitlines() if "(set for " not in line]


def testAKeptAnalysisIsNumberedAndHoldsTheReportAndItsInput(store):
  report, inputHash = store.buildReport(oats), store.contentHashFor(oats)
  first = store.keepAnalysis(oats, " For the annual report ")
  second = store.keepAnalysis(oats)
  assert (first.number, first.note, first.keptAt, first.actorKind, first.actorName, first.published) == (
    1, "For the annual report", noon, "operator", None, False)
  assert first.contentHash == inputHash and second.runHash == first.runHash and second.number == 2
  assert store.keptReport(oats, 1) == report
  assert [run.number for run in store.analysisRuns(oats)] == [2, 1] and store.analysisRuns(efficacy) == []
  assert {one["key"] for one in first.settings} == {"analysis.significanceLevel", "analysis.meanComparison", "analysis.dunnettCheck", "analysis.missingPlots", "analysis.blocks", "analysis.equalVariance", "analysis.rankTests", "analysis.correlations", "analysis.doseResponse", "analysis.countModels", "analysis.quantalCurve", "analysis.stability", "analysis.spatial"}
  with pytest.raises(NotFoundError, match=f"trial '{oats}' keeps no analysis run 3"):
    store.analysisRun(oats, 3)


@pytest.mark.parametrize("trialCode", [oats, efficacy])
def testTheTrialAndItsSettingsMayChangeAndTheKeptAnalysisStillComesOutTheSame(store, trialCode):
  report = store.buildReport(trialCode)
  run = store.keepAnalysis(trialCode)
  store.setSetting("server", "analysis.significanceLevel", 0.01)
  store.setSetting("server", "analysis.missingPlots", "estimate")
  plot = min(plot.plotNumber for plot in store.layoutFor(trialCode).plots)
  store.recordDeviation(trialCode, factsFrom({
    "kind": "plotLostOrDamaged", "noticedOn": "2026-06-01", "noticedBy": "Ana", "description": "Flooded", "extent": "plots",
    "plotNumbers": [plot], "consequence": "valuesExcluded", "excludedAssessmentCodes": [
      assessment.assessmentCode for assessment in store.loadPackage(trialCode).assessments]}))
  assert store.contentHashFor(trialCode) != run.contentHash and store.buildReport(trialCode) != report
  check = store.reproduceAnalysis(trialCode, run.number)
  assert check.matches and check.differences == []
  assert store.keptReport(trialCode, 1) == report
  shown = store.keptReportWithCharts(trialCode, 1, "MARK")
  assert "\n".join(line for line in shown.markdown.split("\n") if "MARK" not in line).split() == report.split()
  later = store.keepAnalysis(trialCode)
  assert later.contentHash != run.contentHash and later.runHash != run.runHash


def testAComparisonWithChecksThatHaveNoValuesIsSaidToBeImpossible(store):
  store.setSetting("server", "analysis.missingPlots", "estimate")
  assert "no plot has both its own value and one from its check" in store.buildReport(efficacy)


def testAFigureThatComesOutOtherwiseIsNamedWithBothValues(location, store):
  store.keepAnalysis(oats)
  told = {}

  def raised(held):
    results = json.loads(held)
    [told["assessment"]] = results
    told["mean"] = results[told["assessment"]]["analysis"]["grandMean"]
    results[told["assessment"]]["analysis"]["grandMean"] += 0.001
    return json.dumps(results)

  changeRuns(location, "resultsJSON", raised)
  check = store.reproduceAnalysis(oats, 1)
  assert not check.matches
  assert check.differences == [f"{told['assessment']}/analysis/grandMean: {told['mean'] + 0.001!r} -> {told['mean']!r}"]


@pytest.mark.parametrize("one, other, differences", [
  ({"a": 1.0}, {"a": 1.0 + 1e-12}, []),
  ({"a": 1.0}, {"a": 1.0 + 1e-7}, ["a: 1.0 -> 1.0000001"]),
  ({"a": [1, 2]}, {"a": [1, 3]}, ["a[1]: 2 -> 3"]),
  ({"a": [1, 2]}, {"a": [1]}, ["a: [1, 2] -> [1]"]),
  ({"a": 1, "b": 2}, {"a": 1, "c": 2}, ["b: no longer computed", "c: only computed now"]),
  ({"a": True}, {"a": 1.5}, ["a: True -> 1.5"]),
  ({"a": "n.s."}, {"a": None}, ["a: 'n.s.' -> None"]),
])
def testDifferencesAreFiguresApartByMoreThanRounding(one, other, differences):
  assert differencesBetween(one, other) == differences


def testOneRunAtATimeIsThePublishedOne(store):
  for _ in range(2):
    store.keepAnalysis(oats)
  assert store.publishAnalysis(oats, 1, True).published
  store.publishAnalysis(oats, 2, True)
  assert [(run.number, run.published) for run in store.analysisRuns(oats)] == [(2, True), (1, False)]
  store.publishAnalysis(oats, 2, False)
  assert not any(run.published for run in store.analysisRuns(oats))
  assert [(event.action, event.detail) for event in store.auditEvents(f"trial:{oats}") if event.action == "analysis.publish"] == [
    ("analysis.publish", {"number": 2, "published": False}), ("analysis.publish", {"number": 2, "published": True}),
    ("analysis.publish", {"number": 1, "published": True})]


def testAnAnalystKeepsAndATrialManagerPublishesAndACollectorDoesNeither(store):
  actors = {}
  for userName, role in (("cal", "dataCollector"), ("ann", "analyst"), ("max", "trialManager")):
    store.createAccount(userName, userName.title(), None, "a long enough password")
    store.assignRole(RoleAssignment(roleCode=role, scope="server", userName=userName))
    actors[userName] = store.actingAs(store.actorForSession(store.signIn(userName, "a long enough password", "web")[1], "web"))
  with pytest.raises(NotPermitted, match="keepAnalyses"):
    actors["cal"].keepAnalysis(oats)
  assert actors["ann"].keepAnalysis(oats).actorName == "ann"
  with pytest.raises(NotPermitted, match="manageTrials"):
    actors["ann"].publishAnalysis(oats, 1, True)
  assert actors["max"].publishAnalysis(oats, 1, True).published
  assert actors["cal"].reproduceAnalysis(oats, 1).matches


def testABundleCarriesKeptAnalysesHoldsClosingHistoryAndTheAnalysisSettings(store, newStore):
  store.setSetting("server", "analysis.significanceLevel", 0.1)
  store.setSetting("server", "editing.values", "untilClosed")
  store.keepAnalysis(oats, "Kept for the paper")
  store.publishAnalysis(oats, 1, True)
  store.closeTrial(oats, datetime.date(2026, 11, 30))
  hold = store.holdTrial(oats, "Grant audit")
  target = Workspace.create(newStore("target"), Actor.operator("test"), lambda: noon + datetime.timedelta(days=3))
  target.addBundle(store.bundleFor(oats), standardStudy(target))
  assert target.contentHashFor(oats) == store.contentHashFor(oats)
  assert target.analysisRuns(oats) == store.analysisRuns(oats) and target.keptReport(oats, 1) == store.keptReport(oats, 1)
  assert target.reproduceAnalysis(oats, 1).matches
  assert target.closedOn(oats) == datetime.date(2026, 11, 30)
  assert [one.record() for one in target.holdsOn(oats)] == [hold.record()]
  assert target.valueHistory(oats) == store.valueHistory(oats)
  settings = {one.key: (one.value, one.source) for one in target.effectiveSettings(f"trial:{oats}")}
  assert settings["analysis.significanceLevel"] == (0.1, f"trial:{oats}")
  assert settings["analysis.meanComparison"][1] == "default" and settings["editing.values"][1] == "default"
  assert "(set for this trial)" in target.buildReport(oats)
  assert figures(target.buildReport(oats)) == figures(store.buildReport(oats))
  target.close()


def testAnAlteredKeptAnalysisInABundleIsRefused(location, store, newStore):
  store.keepAnalysis(oats)
  changeRuns(location, "contentHash", lambda held: "0" * 64)
  target = Workspace.create(newStore("target"), Actor.operator("test"))
  with pytest.raises(ExchangeError, match="the bundle's analysis run 1 is not the one its hash names"):
    target.addBundle(store.bundleFor(oats), standardStudy(target))
  target.close()


def testTheCommandLineKeepsListsReproducesAndWritesTheReport(location, tmp_path, capsys):
  def said(*words, code=0):
    assert main(["analysis", *words]) == code
    return capsys.readouterr().out

  assert said("list", location, oats) == "(no analysis is kept)\n"
  assert said("keep", location, oats, "--note", "For review").endswith("\tFor review\n")
  assert said("publish", location, oats, "1").count("\tpublished\t") == 1
  assert said("reproduce", location, oats, "1").startswith("PASS analysis 1: ")
  assert said("list", location, oats).split("\t")[0] == "1"
  target = tmp_path / "kept.md"
  said("report", location, oats, "1", str(target))
  workspace = Workspace.open(location)
  assert target.read_text(encoding="utf-8") == workspace.buildReport(oats)
  workspace.close()


def testThePagesKeepShowReproduceAndPublishARun(location):
  client = createApp(location).test_client()
  assert "/trials/yatesOats1935/analyses" in client.get(f"/trials/{oats}/report").get_data(as_text=True)
  assert "No analysis of this trial is kept." in client.get(f"/trials/{oats}/analyses").get_data(as_text=True)
  sent = client.post(f"/trials/{oats}/analyses", data={"note": "For <the> paper"})
  assert (sent.status_code, sent.location) == (302, f"/trials/{oats}/analyses/1")
  page = client.get(sent.location).get_data(as_text=True)
  assert "For &lt;the&gt; paper" in page and "<svg" in page and "This is the published analysis" not in page
  assert "computes every figure the same" in client.post(sent.location, data={"action": "reproduce"}).get_data(as_text=True)
  assert client.post(sent.location, data={"action": "publish"}).status_code == 302
  assert "This is the published analysis" in client.get(sent.location).get_data(as_text=True)
  report = client.get(f"{sent.location}/report.md")
  assert report.headers["Content-Disposition"] == 'attachment; filename="yatesOats1935-analysis-1.md"'
  assert report.get_data(as_text=True) == client.get(f"/api/v1/trials/{oats}/report").get_data(as_text=True)
  for locale in ("es", "fr", "ar", "en-GB"):
    assert client.get(f"{sent.location}?locale={locale}").status_code == 200
    assert client.get(f"/trials/{oats}/analyses?locale={locale}").status_code == 200


def testTheAPIKeepsAndReproduces(location):
  client = createApp(location).test_client()
  made = client.post(f"/api/v1/trials/{oats}/analyses?note=For%20review")
  assert made.status_code == 201 and made.get_json()["number"] == 1 and made.get_json()["note"] == "For review"
  assert client.get(f"/api/v1/trials/{oats}/analyses").get_json() == [made.get_json()]
  assert client.get(f"/api/v1/trials/{oats}/analyses/1/reproduction").get_json()["matches"] is True
  assert client.get(f"/api/v1/trials/{oats}/analyses/7").status_code == 404


def testATrialWithAPublishedAnalysisIsNotDeleted(store):
  """Somebody may be reading what was published; the publication is taken back before the trial goes."""
  kept = store.keepAnalysis(oats, "the one in the paper")
  store.deleteTrial(efficacy)
  store.publishAnalysis(oats, kept.number, True)
  with pytest.raises(RetentionError, match=f"has published analyses somebody may be reading .{kept.number}."):
    store.deleteTrial(oats)
  assert [code for code, _ in store.listTrials()] == [oats]
  store.publishAnalysis(oats, kept.number, False)
  store.deleteTrial(oats)
  assert store.listTrials() == []


def testARunKeptBeforeASettingExistedStillReproduces(location):
  """A setting added later must default to what the build before it did, or every kept run stops reproducing."""
  store = Workspace.open(location, Actor.operator("test"), lambda: noon)
  kept = store.keepAnalysis(oats, "kept by an earlier build")
  store.close()
  later = ("analysis.dunnettCheck", "analysis.equalVariance")
  held = json.loads(_settingsOf(location))
  assert {one["key"] for one in held} >= set(later), "this test watches the settings a later build added"
  changeRuns(location, "settingsJSON", lambda _: json.dumps([one for one in held if one["key"] not in later]))
  store = Workspace.open(location, Actor.operator("test"), lambda: noon)
  check = store.reproduceAnalysis(oats, kept.number)
  assert check.matches and check.differences == []
  assert {one["key"] for one in store.analysisRun(oats, kept.number).settings}.isdisjoint(later)
  store.close()


def _settingsOf(location) -> str:
  engine = openEngine(location)
  with engine.begin() as connection:
    held = connection.execute(text('SELECT "settingsJSON" FROM "analysisRun"')).scalar_one()
  engine.dispose()
  return held
