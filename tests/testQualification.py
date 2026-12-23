# SPDX-License-Identifier: Apache-2.0
"""Qualifying an installation: what is installed, whether it is whole, and whether it computes what it says."""

import datetime
import hashlib
import json
from pathlib import Path

import pytest

from openfurrow import Workspace
from openfurrow.health import Level
from openfurrow.i18n import translatorFor
from openfurrow.identity import RoleAssignment
from openfurrow.cli.main import main
from openfurrow.qualification import (
  QualificationReport,
  checkName,
  checkText,
  filesDigest,
  installedFiles,
  qualificationMarkdown,
)
from openfurrow.service import createApp
from openfurrow.store.database import storeVersion
from openfurrow.store import NotFoundError
from openfurrow.version import schemaVersion, softwareVersion
from openfurrow.workspace import NotPermitted

english = translatorFor("en-US")
password = "correct horse battery"
origin = {"Origin": "http://localhost"}
start = datetime.datetime(2026, 6, 1, 9, 0, tzinfo=datetime.UTC)


class Clock:
  def __init__(self, moment):
    self.moment = moment

  def __call__(self):
    return self.moment


@pytest.fixture
def clock():
  return Clock(start)


@pytest.fixture
def location(newStore):
  return newStore("qualification")


@pytest.fixture
def store(location, clock):
  return Workspace.create(location, clock=clock)


def checkOf(report, name):
  return next(check for check in report.checks if check.name == name)


def testTheDigestFollowsEveryInstalledFile():
  files = installedFiles()
  assert len(files) > 100 and all(len(digest) == 64 for _, digest in files)
  assert ("qualification.py", hashlib.sha256((Path(__file__).parent.parent / "openfurrow/qualification.py").read_bytes()).hexdigest()) in files
  assert filesDigest(files) == filesDigest(files) and len(filesDigest(files)) == 64
  changed = [*files[:-1], (files[-1][0], "0" * 64)]
  assert filesDigest(changed) != filesDigest(files)
  assert all("__pycache__" not in name for name, _ in files)


def testAQualificationSaysWhatIsInstalledAndWhetherItComputesWhatItSays(store):
  report = store.qualifyInstallation()
  assert (report.softwareVersion, report.schemaVersion, report.storeVersion) == (softwareVersion, schemaVersion, storeVersion)
  assert report.at == start and report.filesDigest == filesDigest(installedFiles())
  assert "numpy" in report.dependencies and report.dependencies["numpy"]
  assert checkOf(report, "files").state == "first" and checkOf(report, "files").level is Level.ok
  assert checkOf(report, "dependencies").level is Level.ok
  assert checkOf(report, "locales").state == "whole"
  assert checkOf(report, "store").state == "current" and checkOf(report, "store").facts == {"store": storeVersion}
  figures = checkOf(report, "figures")
  assert figures.state == "reproduced" and figures.facts["figures"] > 100 and figures.facts["analyses"] > 5
  assert checkOf(report, "roundTrip").state == "same" and len(checkOf(report, "roundTrip").facts["contentHash"]) == 64
  assert [check.name for check in report.checks if check.name.startswith("health.")]
  assert report.verdict in (Level.ok, Level.warning)


def testASecondQualificationHoldsTheFilesAgainstTheFirst(store, clock):
  first = store.qualifyInstallation()
  clock.moment = start + datetime.timedelta(days=30)
  second = store.qualifyInstallation()
  held = checkOf(second, "files")
  assert held.state == "unchanged" and held.level is Level.ok
  assert held.facts["digest"] == first.filesDigest and held.facts["wasAt"] == first.at
  assert [report.at for report in store.qualifications()] == [second.at, first.at]
  assert store.qualification(1).at == first.at
  with pytest.raises(NotFoundError, match="no qualification 99"):
    store.qualification(99)


def testFilesThatChangeWithinAVersionFailTheCheck(store, clock, monkeypatch):
  store.qualifyInstallation()
  clock.moment = start + datetime.timedelta(days=1)
  monkeypatch.setattr("openfurrow.qualification.installedFiles", lambda: [("openfurrow/changed.py", "1" * 64)])
  failed = store.qualifyInstallation()
  held = checkOf(failed, "files")
  assert held.state == "changedWithinAVersion" and held.level is Level.failed
  assert failed.verdict is Level.failed
  assert "although the version did not" in checkText(held, english)


def testTheRecordCheckSaysWhenThereIsNoInstallationRecord(store, monkeypatch):
  monkeypatch.setattr("openfurrow.qualification._recordedHashes", lambda: None)
  report = store.qualifyInstallation()
  assert checkOf(report, "record").state == "noRecord" and checkOf(report, "record").level is Level.warning
  assert "copy of the source" in checkText(checkOf(report, "record"), english)


def testTheRecordCheckHoldsEveryFileAgainstWhatWasInstalled(store, monkeypatch):
  files = installedFiles()
  monkeypatch.setattr("openfurrow.qualification._recordedHashes", lambda: dict(files))
  report = store.qualifyInstallation()
  assert checkOf(report, "record").state == "whole" and checkOf(report, "record").level is Level.ok
  assert checkOf(report, "record").facts["recorded"] == len(files)

  monkeypatch.setattr("openfurrow.qualification._recordedHashes", lambda: dict(files) | {files[0][0]: "0" * 64})
  differs = store.qualifyInstallation()
  assert checkOf(differs, "record").state == "differs" and checkOf(differs, "record").level is Level.failed
  assert files[0][0] in checkOf(differs, "record").facts["differ"] and differs.verdict is Level.failed


def testEveryCheckOfAQualificationIsNamedAndSaidInEveryLanguage(store):
  report = store.qualifyInstallation()
  for locale in ("en-US", "en-GB", "es", "fr", "ar"):
    translator = translatorFor(locale)
    for check in report.checks:
      assert checkName(check, translator) and checkText(check, translator)
    document = qualificationMarkdown(report, translator)
    assert document.startswith(f"# {translator.text('qualification.heading')}")
    assert translator.text(f"qualification.verdict.{report.verdict.value}") in document
    assert report.filesDigest in document and softwareVersion in document


def testTheQualificationIsAuditedAndKeptWhole(store):
  report = store.qualifyInstallation()
  [event] = [one for one in store.auditEvents(limit=100) if one.action == "qualification.run"]
  assert event.scope == "server" and event.detail["filesDigest"] == report.filesDigest and event.detail["failed"] == []
  kept = store.qualifications()[0]
  assert QualificationReport.model_validate(json.loads(kept.model_dump_json())) == report


def testQualifyingTakesManageTasks(store, location):
  for userName, roleCode in (("vic", "viewer"), ("ada", "administrator")):
    store.createAccount(userName, userName.title(), None, password)
    store.assignRole(RoleAssignment(roleCode=roleCode, scope="server", userName=userName))
  store.setSetting("server", "identity.signInMode", "accounts")
  _, token = store.signIn("vic", password, "web")
  vic = store.actingAs(store.actorForSession(token, "web"))
  with pytest.raises(NotPermitted, match="vic may not manageTasks"):
    vic.qualifyInstallation()
  with pytest.raises(NotPermitted, match="vic may not manageTasks"):
    vic.qualifications()


def pageOf(response):
  return response.get_data(as_text=True)


def testTheQualificationPageRunsOneAndShowsIt(store, location):
  client = createApp(location).test_client()
  page = pageOf(client.get("/administration/qualification"))
  assert english.text("web.qualification.none") in page and english.text("web.qualification.run") in page
  assert client.post("/administration/qualification", headers=origin).status_code == 302
  page = pageOf(client.get("/administration/qualification?done=qualified"))
  assert english.text("web.administration.done.qualified") in page
  assert english.text("qualification.check.figures") in page and store.qualifications()[0].filesDigest in page
  assert english.text("web.qualification.none") not in page
  answer = client.get("/administration/qualification/1.md")
  assert answer.status_code == 200 and answer.headers["Content-Disposition"] == "attachment; filename=qualification-1.md"
  assert answer.get_data(as_text=True).startswith(f"# {english.text('qualification.heading')}")
  assert client.get("/administration/qualification/9.md").status_code == 404


def testTheCommandQualifiesAndWritesTheDocument(store, location, tmp_path, capsys):
  output = tmp_path / "qualification.md"
  assert main(["qualify", location, "--report", str(output)]) in (0, 1)
  said = capsys.readouterr().out
  assert "figures" in said and "roundTrip" in said and softwareVersion in said
  document = output.read_text(encoding="utf-8")
  assert document.startswith(f"# {english.text('qualification.heading')}")
  assert store.qualifications()[0].filesDigest in document
  assert main(["qualify", location, "--locale", "fr"]) in (0, 1)
  assert len(store.qualifications()) == 2


def testTheAPIAnswersTheQualificationsAndRunsOne(store, location):
  client = createApp(location).test_client()
  assert client.get("/api/v1/qualifications").get_json() == []
  answer = client.post("/api/v1/qualifications")
  assert answer.status_code == 201 and answer.get_json()["softwareVersion"] == softwareVersion
  [kept] = client.get("/api/v1/qualifications").get_json()
  assert kept["filesDigest"] == answer.get_json()["filesDigest"] and kept["checks"]
