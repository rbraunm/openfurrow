# SPDX-License-Identifier: Apache-2.0
"""The quality assurance unit: its master schedule, its inspections, and the statement they put in the report."""

import copy
import csv
import datetime
import io

import pytest

from openfurrow import TrialPackage, Workspace
from openfurrow.i18n import translatorFor
from openfurrow.identity import Permission, RoleAssignment
from openfurrow.operations.inspections import StudyStatus
from openfurrow.schema.inspection import Inspection, InspectionKind
from openfurrow.service import createApp
from openfurrow.store import StoreError
from openfurrow.workspace import NotPermitted

from storeHelpers import standardPath, standardStudy

english = translatorFor("en-US")
password = "correct horse battery"
origin = {"Origin": "http://localhost"}
code = "ESV-2025-01"
start = datetime.datetime(2026, 6, 1, 9, 0, tzinfo=datetime.UTC)


@pytest.fixture
def location(newStore):
  return newStore("quality")


def dated(validPackageDict):
  package = copy.deepcopy(validPackageDict)
  package["applications"][0]["date"] = "2026-03-02"
  package["applications"][1]["date"] = "2026-05-06"
  package["assessments"][0]["date"] = "2026-05-11"
  return package


@pytest.fixture
def store(location, validPackageDict):
  workspace = Workspace.create(location, clock=lambda: start)
  standardStudy(workspace)
  workspace.addPackage(TrialPackage.model_validate(dated(validPackageDict)), standardPath)
  return workspace


def anInspection(**changes) -> Inspection:
  facts = {"trialCode": code, "kind": InspectionKind.studyPhase, "phase": "The first application", "inspectedOn": "2026-03-02",
           "inspectedBy": "Quality assurance unit", "reportedToManagementOn": "2026-03-04", "reportedToDirectorOn": "2026-03-03"}
  return Inspection.model_validate(facts | changes)


def testAnInspectionSaysWhatItLookedAtAndWhenItWasReported(store):
  with pytest.raises(ValueError, match="names the phase it looked at"):
    anInspection(phase=None)
  with pytest.raises(ValueError, match="written down in the findings"):
    anInspection(unauthorizedDeparture=True)
  with pytest.raises(ValueError, match="reported to management after it was made, not on 2026-03-01"):
    anInspection(reportedToManagementOn="2026-03-01")
  with pytest.raises(ValueError, match="reported to the study director after it was made"):
    anInspection(reportedToDirectorOn="2026-03-01")
  assert anInspection(kind=InspectionKind.facility, phase=None).phase is None
  assert anInspection().reported and not anInspection(reportedToManagementOn=None).reported


def testAnInspectionIsKeptAsItWasRecorded(store):
  written = store.recordInspection(anInspection())
  assert written.inspectionID > 0 and written.phase == "The first application"
  assert store.inspections(code) == [written]
  later = store.recordInspection(anInspection(kind=InspectionKind.dataAudit, phase=None, inspectedOn="2026-05-20",
                                             findings="Two plot sheets were not signed", unauthorizedDeparture=False,
                                             reportedToManagementOn="2026-05-21", reportedToDirectorOn="2026-05-21"))
  assert [one.inspectionID for one in store.inspections(code)] == [later.inspectionID, written.inspectionID]
  [event] = [one for one in store.auditEvents(limit=200) if one.action == "quality.inspection" and one.detail["inspection"] == written.inspectionID]
  assert event.scope == f"trial:{code}" and event.detail["phase"] == "The first application"


def testWhoeverEntersTheValuesDoesNotInspectTheStudy(store, location):
  for userName, roleCode in (("quin", "qualityAssurance"), ("dana", "dataCollector"), ("ada", "administrator")):
    store.createAccount(userName, userName.title(), None, password)
    store.assignRole(RoleAssignment(roleCode=roleCode, scope="server" if roleCode == "administrator" else f"place:{standardPath}", userName=userName))
  store.setSetting("server", "identity.signInMode", "accounts")

  def acting(userName):
    _, token = store.signIn(userName, password, "web")
    return store.actingAs(store.actorForSession(token, "web"))

  quin, dana = acting("quin"), acting("dana")
  assert Permission.enterValues not in quin.permissionsAt(f"trial:{code}")
  assert Permission.inspectQuality not in dana.permissionsAt(f"trial:{code}")
  with pytest.raises(NotPermitted, match="dana may not inspectQuality"):
    dana.recordInspection(anInspection())
  written = quin.recordInspection(anInspection())
  assert written.inspectedBy == "Quality assurance unit"

  store.assignRole(RoleAssignment(roleCode="dataCollector", scope=f"place:{standardPath}", userName="quin"))
  both = acting("quin")
  with pytest.raises(StoreError, match="the quality assurance unit is separate from whoever runs the study"):
    both.recordInspection(anInspection(inspectedOn="2026-04-01", phase="The second application",
                                       reportedToManagementOn="2026-04-02", reportedToDirectorOn="2026-04-02"))


def testTheMasterScheduleIsIndexedByTestSubstance(store, validPackageDict):
  other = dated(validPackageDict)
  other["trial"]["trialCode"] = "AAA-1"
  other["trial"]["crop"] = "Barley"
  other["treatments"][1]["lines"][0]["product"] = "Aphicide Z"
  store.addPackage(TrialPackage.model_validate(other), standardPath)
  store.recordInspection(anInspection())
  schedule = store.masterSchedule()
  assert [entry.trialCode for entry in schedule] == ["AAA-1", code]
  [entry] = [one for one in schedule if one.trialCode == code]
  assert entry.substances == ["Fungicide A"] and entry.testSystem == "Wheat"
  assert entry.nature == "Compare grain yield across fungicide programs" and entry.sponsor == "Research Station"
  assert entry.startedOn == datetime.date(2026, 3, 2) and entry.status is StudyStatus.running
  assert (entry.inspections, entry.lastInspectedOn, entry.unreported) == (1, datetime.date(2026, 3, 2), 0)
  assert entry.studyDirector is None

  store.createAccount("dee", "Dee", None, password)
  store.assignRole(RoleAssignment(roleCode="trialManager", scope=f"place:{standardPath}", userName="dee"))
  store.handOver(code, "dee")
  store.closeTrial(code, datetime.date(2026, 5, 30))
  [entry] = [one for one in store.masterSchedule() if one.trialCode == code]
  assert entry.studyDirector == "dee" and entry.status is StudyStatus.closed
  store.archiveTrial(code, "Cabinet 3, shelf B")
  assert [one.status for one in store.masterSchedule() if one.trialCode == code] == [StudyStatus.archived]


def testAStudyWhoseWorkHasNotStartedIsPlanned(store, validPackageDict):
  later = copy.deepcopy(validPackageDict)
  later["trial"]["trialCode"] = "LATER-1"
  later["applications"][0]["date"] = "2026-09-01"
  store.addPackage(TrialPackage.model_validate(later), standardPath)
  [entry] = [one for one in store.masterSchedule() if one.trialCode == "LATER-1"]
  assert entry.status is StudyStatus.planned and entry.startedOn == datetime.date(2026, 9, 1)


def testUnreportedInspectionsAreCountedInTheSchedule(store):
  store.recordInspection(anInspection(reportedToDirectorOn=None))
  [entry] = [one for one in store.masterSchedule() if one.trialCode == code]
  assert entry.unreported == 1


def testTheReportCarriesTheQualityAssuranceStatement(store):
  assert f"## {english.text('report.heading.qualityAssurance')}" not in store.buildReport(code)
  store.recordInspection(anInspection())
  store.recordInspection(anInspection(kind=InspectionKind.finalReport, phase=None, inspectedOn="2026-05-25",
                                      findings="The report says what the raw data says", reportedToManagementOn="2026-05-26",
                                      reportedToDirectorOn=None))
  report = store.buildReport(code)
  assert f"## {english.text('report.heading.qualityAssurance')}" in report and english.text("report.quality.statement") in report
  assert english.text("web.record.choice.InspectionKind.studyPhase") in report and "The first application" in report
  assert english.text("report.quality.notReported", count=english.integer(1)) in report
  assert english.text("report.quality.departures", count=english.integer(1)) not in report
  store.recordInspection(anInspection(inspectedOn="2026-05-27", phase="The last assessment", findings="A plot was rated twice",
                                      unauthorizedDeparture=True, reportedToManagementOn="2026-05-28", reportedToDirectorOn="2026-05-28"))
  assert english.text("report.quality.departures", count=english.integer(1)) in store.buildReport(code)


def pageOf(response):
  return response.get_data(as_text=True)


def testTheSchedulePageAndItsFileShowEveryStudy(store, location):
  store.recordInspection(anInspection(reportedToDirectorOn=None))
  client = createApp(location).test_client()
  page = pageOf(client.get("/master-schedule"))
  assert english.text("web.schedule.intro") in page and "Fungicide A" in page and code in page
  assert english.text("web.schedule.status.running") in page
  assert english.text("web.schedule.unreported", count=english.integer(1)) in page
  answer = client.get("/master-schedule.csv")
  assert answer.headers["Content-Disposition"] == "attachment; filename=masterSchedule.csv"
  rows = list(csv.reader(io.StringIO(answer.get_data(as_text=True).lstrip("﻿"))))
  assert rows[0][0] == english.text("web.schedule.column.substances") and rows[1][0] == "Fungicide A" and rows[1][1] == code
  assert rows[1][6] == english.text("web.schedule.status.running") and len(rows) == 2


def testTheInspectionsPageShowsAndTakesThem(store, location):
  client = createApp(location).test_client()
  page = pageOf(client.get(f"/trials/{code}/inspections"))
  assert english.text("web.inspections.nothing") in page and english.text("web.inspections.add") in page
  answer = client.post(f"/trials/{code}/inspections", data={
    "kind": "studyPhase", "phase": "The first application", "inspectedOn": "2026-03-02", "inspectedBy": "Quality assurance unit",
    "reportedToManagementOn": "2026-03-04", "reportedToDirectorOn": "2026-03-03"}, headers=origin)
  assert answer.status_code == 302
  [written] = store.inspections(code)
  assert written.phase == "The first application"
  page = pageOf(client.get(f"/trials/{code}/inspections"))
  assert "The first application" in page and english.text("web.inspections.nothing") not in page
  problem = client.post(f"/trials/{code}/inspections", data={
    "kind": "studyPhase", "inspectedOn": "2026-03-02", "inspectedBy": "Quality assurance unit"}, headers=origin)
  assert problem.status_code == 400 and "names the phase it looked at" in pageOf(problem)
  assert len(store.inspections(code)) == 1


def testTheInspectionsPageTakesItsPermission(store, location):
  for userName, roleCode in (("quin", "qualityAssurance"), ("dana", "dataCollector"), ("ada", "administrator")):
    store.createAccount(userName, userName.title(), None, password)
    store.assignRole(RoleAssignment(roleCode=roleCode, scope="server" if roleCode == "administrator" else f"place:{standardPath}", userName=userName))
  store.setSetting("server", "identity.signInMode", "accounts")

  def signedIn(userName):
    client = createApp(location).test_client()
    assert client.post("/signin", data={"userName": userName, "password": password}, headers=origin).status_code == 302
    return client

  quin, dana = signedIn("quin"), signedIn("dana")
  address = f"/trials/{code}/inspections"
  assert english.text("web.inspections.add") not in pageOf(dana.get(address))
  refused = dana.post(address, data={"kind": "facility", "inspectedOn": "2026-03-02", "inspectedBy": "Someone"}, headers=origin)
  assert refused.status_code == 403 and '<span class="code">inspectQuality</span>' in pageOf(refused)
  assert english.text("web.inspections.add") in pageOf(quin.get(address))
  assert quin.post(address, data={"kind": "facility", "inspectedOn": "2026-03-02", "inspectedBy": "Quality assurance unit"},
                   headers=origin).status_code == 302
  assert [one.kind for one in store.inspections(code)] == [InspectionKind.facility]


def testTheAPIAnswersTheScheduleAndTakesAnInspection(store, location):
  client = createApp(location).test_client()
  answer = client.post(f"/api/v1/trials/{code}/inspections", json={
    "kind": "dataAudit", "inspectedOn": "2026-05-20", "inspectedBy": "Quality assurance unit",
    "findings": "The sheets agree with the store", "reportedToManagementOn": "2026-05-21", "reportedToDirectorOn": "2026-05-21"})
  assert answer.status_code == 201 and answer.get_json()["inspectionID"] > 0
  [one] = client.get(f"/api/v1/trials/{code}/inspections").get_json()
  assert one["kind"] == "dataAudit" and one["trialCode"] == code
  [entry] = client.get("/api/v1/master-schedule").get_json()
  assert entry["trialCode"] == code and entry["inspections"] == 1 and entry["status"] == "running"
