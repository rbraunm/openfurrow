# SPDX-License-Identifier: Apache-2.0
"""Reading many trials at once: the same packages as one at a time, in a few queries instead of fifteen each."""

import copy
import datetime

import pytest
from sqlalchemy import event

from openfurrow import Observation, TrialPackage, Workspace
from openfurrow.i18n import translatorFor
from openfurrow.service import createApp
from openfurrow.store.database import ObservationRow, StoreError, TrialNotFoundError, changeRows, insertRows, openEngine
from openfurrow.store.repository import loadPackage, loadPackages, readAgain, sessionScope
from openfurrow.store.trialList import plotCounts, valuesRecorded

from storeHelpers import standardPath, standardStudy

trials = 12
english = translatorFor("en-US")


@pytest.fixture
def store(newStore, validPackageDict):
  location = newStore("bulk")
  workspace = Workspace.create(location)
  standardStudy(workspace)
  for index in range(trials):
    package = copy.deepcopy(validPackageDict)
    code = f"T-{index:02d}"
    package["trial"]["trialCode"] = code
    package["applications"][0]["date"] = "2026-03-02"
    workspace.addPackage(TrialPackage.model_validate(package), standardPath)
    plots = sorted(plot.plotNumber for plot in workspace.layoutFor(code).plots)
    workspace.recordValues(code, "YIELD", [Observation(plotNumber=plot, assessmentCode="YIELD", value=1000.0 + plot) for plot in plots[:index]])
  yield workspace, location
  workspace.close()


def counted(engine, work):
  """How many statements the store ran while `work` was done."""
  statements = []
  listener = lambda connection, cursor, statement, parameters, context, executemany: statements.append(statement)
  event.listen(engine, "before_cursor_execute", listener)
  try:
    return work(), len(statements)
  finally:
    event.remove(engine, "before_cursor_execute", listener)


def testManyPackagesAreTheSameReadTogetherAsApart(store):
  workspace, location = store
  codes = [f"T-{index:02d}" for index in range(trials)]
  engine = openEngine(location)
  try:
    readAgain()
    with sessionScope(engine) as session:
      (apart, oneByOne) = counted(engine, lambda: {code: loadPackage(session, code) for code in codes})
    readAgain()
    with sessionScope(engine) as session:
      (together, inBulk) = counted(engine, lambda: loadPackages(session, codes))
    assert together == apart and list(together) == codes
    assert inBulk < oneByOne / 5, f"{inBulk} statements in bulk against {oneByOne} one at a time"
    readAgain()
    with sessionScope(engine) as session:
      loadPackages(session, codes)
      (again, warm) = counted(engine, lambda: loadPackages(session, codes))
    assert again == apart and warm <= trials, "what is already in memory is not read again"
    with sessionScope(engine) as session:
      assert loadPackages(session, []) == {}
      with pytest.raises(TrialNotFoundError, match="trial 'NOPE' not found"):
        loadPackages(session, ["T-00", "NOPE"])
  finally:
    engine.dispose()


def testThePlotsAndTheValuesOfManyTrialsAreCountedAtOnce(store):
  workspace, location = store
  codes = [f"T-{index:02d}" for index in range(trials)]
  engine = openEngine(location)
  try:
    with sessionScope(engine) as session:
      plots = plotCounts(session, codes)
      recorded = valuesRecorded(session, codes)
  finally:
    engine.dispose()
  assert set(plots) == set(codes) and all(count == 12 for count in plots.values())
  assert recorded[("T-05", "YIELD")] == 5 and ("T-00", "YIELD") not in recorded
  assert {code for code, _ in recorded} == {code for index, code in enumerate(codes) if index}
  assert all(assessmentCode == "YIELD" for _, assessmentCode in recorded)


def testTheCalendarShowsTheWorkOfEveryOpenTrial(store):
  workspace, location = store
  due = workspace.workDue()
  assert {one.trialCode for one in due} == {f"T-{index:02d}" for index in range(trials)}
  ofOne = [one for one in due if one.trialCode == "T-05"]
  assert {one.code for one in ofOne} == {"YIELD", "SEV", "GS39"}, "the second application has no day, so it is due too"
  [yields] = [one for one in ofOne if one.code == "YIELD"]
  assert (yields.plots, yields.done) == (12, 5)
  workspace.closeTrial("T-05", yields.dueOn or __import__("datetime").date(2026, 6, 1))
  assert "T-05" not in {one.trialCode for one in workspace.workDue()}
  page = createApp(location).test_client().get("/calendar").get_data(as_text=True)
  assert "T-04" in page and "T-05" not in page


def testTheValuesOfAWholeAssessmentAreWrittenWithoutARowAtATime(store):
  workspace, location = store
  plots = sorted(plot.plotNumber for plot in workspace.layoutFor("T-00").plots)
  values = [Observation(plotNumber=plot, assessmentCode="SEV", value="low") for plot in plots]
  engine = openEngine(location)
  try:
    (changed, statements) = counted(engine, lambda: workspace.recordValues("T-00", "SEV", values))
  finally:
    engine.dispose()
  assert changed == len(plots)
  assert statements < len(plots), f"{statements} statements for {len(plots)} values"
  assert {one.value for one in [one for one in workspace.loadObservations("T-00") if one.assessmentCode == "SEV"]} == {"low"}

  engine = openEngine(location)
  try:
    (changed, again) = counted(engine, lambda: workspace.recordValues(
      "T-00", "SEV", [Observation(plotNumber=plot, assessmentCode="SEV", value="high") for plot in plots], reason="Read again"))
  finally:
    engine.dispose()
  assert changed == len(plots) and again < len(plots)
  assert {one.value for one in [one for one in workspace.loadObservations("T-00") if one.assessmentCode == "SEV"]} == {"high"}
  revisions = [one for one in workspace.valueHistory("T-00") if one.assessmentCode == "SEV"]
  assert len(revisions) == 2 * len(plots) and max(one.revision for one in revisions) == 2


def testABigTrialsMapIsOnAPageOfItsOwn(newStore):
  """A map of 2,000 plots is hundreds of kilobytes: the trial's page links to it instead of carrying it."""
  location = newStore("map")
  workspace = Workspace.create(location)
  standardStudy(workspace)
  package = {
    "schemaVersion": __import__("openfurrow").schemaVersion,
    "trial": {"trialCode": "MAP-BIG", "title": "A big trial", "crop": "Wheat", "season": "2026", "site": "North", "objective": "Compare many"},
    "treatments": [{"treatmentCode": f"T{index:02d}", "name": f"Treatment {index}"} for index in range(50)],
    "design": {"designType": "rcbd", "replications": 6, "randomizationMethod": "sha256FisherYates1", "randomizationSeed": 7},
    "ratings": [{"ratingCode": "Y", "name": "Yield", "dataType": "numeric"}],
    "assessments": [{"assessmentCode": "Y", "ratingCode": "Y"}],
  }
  workspace.addPackage(TrialPackage.model_validate(package), standardPath)
  client = createApp(location).test_client()
  page = client.get("/trials/MAP-BIG").get_data(as_text=True)
  assert page.count('class="plot-number code"') == 0 and "/trials/MAP-BIG/map" in page
  assert english.text("web.trial.mapOfItsOwn", count=english.integer(300)) in page
  map = client.get("/trials/MAP-BIG/map")
  assert map.status_code == 200 and map.get_data(as_text=True).count('class="plot-number code"') == 300
  workspace.close()


def testRowsOfTwoShapesAreRefusedRatherThanWrittenWrong(store):
  """Rows written together are compiled from the first; one that names other columns would be written wrong."""
  workspace, location = store
  engine = openEngine(location)
  try:
    with sessionScope(engine) as session:
      with pytest.raises(StoreError, match="written to 'observation' together name"):
        insertRows(session, ObservationRow, [
          {"trialCode": "T-00", "plotNumber": 901, "assessmentCode": "YIELD", "subsample": 0, "numericValue": 1.0, "textValue": None, "outOfRangeConfirmed": False},
          {"trialCode": "T-00", "plotNumber": 902, "assessmentCode": "YIELD", "subsample": 0, "numericValue": 2.0}])
      with pytest.raises(StoreError, match="written to 'observation' together name"):
        changeRows(session, ObservationRow, ("trialCode", "plotNumber", "assessmentCode", "subsample"), [
          {"trialCode": "T-00", "plotNumber": 901, "assessmentCode": "YIELD", "subsample": 0, "numericValue": 1.0},
          {"trialCode": "T-00", "plotNumber": 902, "assessmentCode": "YIELD", "subsample": 0, "textValue": "low"}])
  finally:
    engine.dispose()


def testTheTrialsListSaysWhereEachTrialStandsAndWhatItWaitsFor(store):
  workspace, location = store
  client = createApp(location).test_client()
  page = client.get("/").get_data(as_text=True)
  assert english.text("web.trials.column.state") in page and english.text("web.trials.column.due") in page
  # Each trial of this store has two assessments, one of them with a value on some plots.
  assert english.text("web.trials.dueCount", count=english.integer(3)) in page, "an application without a day counts too"

  workspace.closeTrial("T-03", datetime.date(2026, 6, 30))
  page = client.get("/").get_data(as_text=True)
  assert english.text("web.trials.closedOn", date=english.date(datetime.date(2026, 6, 30))) in page
  assert page.count(english.text("web.trial.open")) >= trials - 1

  onlyOpen = client.get("/?state=open").get_data(as_text=True)
  assert "T-03" not in onlyOpen and "T-04" in onlyOpen
  onlyClosed = client.get("/?state=closed").get_data(as_text=True)
  assert "T-03" in onlyClosed and "T-04" not in onlyClosed
  assert english.text("web.trials.dueNone") not in onlyClosed, "a closed trial is waiting for nothing"
