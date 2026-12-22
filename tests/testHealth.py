# SPDX-License-Identifier: Apache-2.0
"""What the installation says of itself: ready or not, and each part's state."""

import datetime
import json

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from sqlalchemy import text

from openfurrow.cli.main import main
from openfurrow.config import OpenFurrowConfig
from openfurrow.health import Check, Level, checkBackup, checkCertificate, checkScheduler, checkTasks, diskLevel, worst
from openfurrow.identity import Actor
from openfurrow.service import createApp
from openfurrow.store.database import openEngine
from openfurrow.tasks.model import RunState, SchedulerHeartbeat, Task, TaskRun
from openfurrow.workspace import Workspace

noon = datetime.datetime(2026, 12, 1, 12, tzinfo=datetime.UTC)


def task(name="nightly", kind="backup", enabled=True, state=RunState.succeeded):
  run = None if state is None else TaskRun(runID=1, taskName=name, requestedBy="schedule", requestedAt=noon, startedAt=noon,
                                           finishedAt=noon, state=state, summary=None, output="")
  return Task(name=name, kind=kind, parameters={}, schedule="0 2 * * *", timeZone="UTC", enabled=enabled, timeLimitSeconds=60,
              nextRunAt=noon, ownerProvider=None, ownerFeature=None, lastRun=run)


def seen(secondsAgo):
  at = noon - datetime.timedelta(seconds=secondsAgo)
  return SchedulerHeartbeat(host="basalt", processID=7, lastSeenAt=at, lastSucceededAt=at, lastFailedAt=None, lastFailure=None)


def certificate(path, ends):
  key = ec.generate_private_key(ec.SECP256R1())
  name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "trials.example.org")])
  made = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
          .serial_number(x509.random_serial_number()).not_valid_before(noon - datetime.timedelta(days=400)).not_valid_after(ends)
          .sign(key, hashes.SHA256()))
  path.write_bytes(made.public_bytes(serialization.Encoding.PEM))
  return str(path)


@pytest.mark.parametrize("schedulers, tasks, state, level", [
  ([], [], "never", Level.ok), ([], [task()], "never", Level.warning), ([], [task(enabled=False)], "never", Level.ok),
  ([seen(60)], [task()], "ok", Level.ok), ([seen(61)], [task()], "late", Level.warning), ([seen(5), seen(500)], [], "ok", Level.ok),
])
def testTheSchedulerIsWellWhileItChecksInOrNothingWaitsForIt(schedulers, tasks, state, level):
  check = checkScheduler(schedulers, tasks, noon)
  assert (check.state, check.level) == (state, level)


@pytest.mark.parametrize("tasks, state, facts", [
  ([task(), task("prune", "retentionPrune", state=None)], "ok", {"count": 2}),
  ([task(state=RunState.failed), task("prune", "retentionPrune", state=RunState.stopped)], "failing", {"names": "nightly, prune"}),
  ([task(state=RunState.failed, enabled=False)], "ok", {"count": 1}), ([task(state=RunState.running)], "ok", {"count": 1}),
])
def testTasksWhoseLastRunFailedAreNamed(tasks, state, facts):
  check = checkTasks(tasks)
  assert (check.state, check.facts) == (state, facts)


@pytest.mark.parametrize("tasks, lastMade, state, level", [
  ([], None, "noTask", Level.warning), ([task(enabled=False)], noon, "noTask", Level.warning),
  ([task(kind="retentionPrune")], noon, "noTask", Level.warning), ([task(state=None)], None, "never", Level.warning),
  ([task(state=RunState.failed)], noon, "failing", Level.warning), ([task()], noon, "ok", Level.ok),
  ([task(state=RunState.failed), task("weekly")], noon, "ok", Level.ok),
])
def testAStoreIsBackedUpWhenATaskOfThatKindSucceeds(tasks, lastMade, state, level):
  check = checkBackup(tasks, lastMade)
  assert (check.state, check.level) == (state, level)


@pytest.mark.parametrize("free, state, level", [
  (2 * 10 ** 9, "ok", Level.ok), (2 * 10 ** 9 - 1, "low", Level.warning), (200 * 10 ** 6 - 1, "low", Level.failed),
])
def testLittleFreeDiskIsAWarningAndHardlyAnyAFailure(free, state, level):
  check = diskLevel(free)
  assert (check.state, check.level) == (state, level)


@pytest.mark.parametrize("days, state, level", [
  (90, "ends", Level.ok), (21, "ends", Level.ok), (20, "ends", Level.warning), (-1, "expired", Level.failed),
])
def testACertificateIsToldBeforeItEnds(tmp_path, days, state, level):
  ends = noon + datetime.timedelta(days=days)
  check = checkCertificate(certificate(tmp_path / "site.pem", ends), noon)
  assert (check.state, check.level, check.facts["on"]) == (state, level, ends.date())
  (tmp_path / "broken.pem").write_text("no certificate")
  assert checkCertificate(str(tmp_path / "broken.pem"), noon).state == "unreadable"
  assert checkCertificate(None, noon).level is Level.ok


def testTheWorstCheckDecides():
  def at(*levels):
    return worst([Check(name="disk", state="ok", level=level) for level in levels])
  assert at(Level.ok, Level.warning, Level.failed) is Level.failed
  assert at(Level.ok, Level.warning) is Level.warning and at(Level.ok) is Level.ok


def testReadyNamesWhatFailsAndNeedsNoSignIn(newStore):
  location = newStore("ready")
  workspace = Workspace.create(location, Actor.operator("test"))
  workspace.createAccount("ada", "Ada", None, "a long enough password")
  from openfurrow.identity import RoleAssignment
  workspace.assignRole(RoleAssignment(roleCode="administrator", scope="server", userName="ada"))
  workspace.setSetting("server", "identity.signInMode", "accounts")
  client = createApp(location).test_client()
  ready = client.get("/ready")
  assert (ready.status_code, ready.get_json()) == (200, {"ready": True, "failing": []})
  assert client.get("/api/v1/health").status_code == 401
  engine = openEngine(location)
  with engine.begin() as connection:
    connection.execute(text('UPDATE "storeVersion" SET version = 1'))
  assert (client.get("/ready").status_code, client.get("/ready").get_json()) == (503, {"ready": False, "failing": ["storeVersion"]})
  with engine.begin() as connection:
    connection.execute(text('DROP TABLE "storeVersion"'))
  engine.dispose()
  assert client.get("/ready").get_json() == {"ready": False, "failing": ["store"]}
  assert client.get("/health").status_code == 200


def testTheStatusCommandPrintsEachPartAndItsExitCodeIsTheWorst(tmp_path, capsys):
  location = str(tmp_path / "store.db")
  workspace = Workspace.create(location, Actor.operator("test"))
  assert main(["status", location]) == 1
  lines = dict(line.split("\t", 1) for line in capsys.readouterr().out.splitlines())
  assert list(lines) == ["store", "scheduler", "tasks", "backup", "disk", "certificate"]
  assert lines["backup"] == "warning\tNo task backs the store up; add one of the kind 'backup'."
  assert lines["certificate"] == "ok\tOpenFurrow serves without a certificate of its own."
  workspace.close()
  (tmp_path / "config.json").write_text(json.dumps({"service": {"tls": {
    "enabled": True, "certificateFile": certificate(tmp_path / "old.pem", noon - datetime.timedelta(days=30)), "privateKeyFile": "key.pem"}}}))
  assert main(["status", location, "--config", str(tmp_path / "config.json")]) == 2
  assert "certificate\tfailed\tThe certificate ended on 11/01/2026." in capsys.readouterr().out
  (tmp_path / "notes.db").write_text("not a store")
  assert main(["status", str(tmp_path / "notes.db")]) == 2
  assert capsys.readouterr().out.startswith("store\tfailed\t")


@pytest.mark.parametrize("locale", ["en-US", "en-GB", "es", "fr", "ar"])
def testTheStatusPageSaysEachPartInTheReadersLanguage(tmp_path, locale):
  location = str(tmp_path / "store.db")
  Workspace.create(location, Actor.operator("test")).createTask("nightly", "backup", {})
  config = OpenFurrowConfig.model_validate({})
  page = createApp(location, config).test_client().get(f"/administration/status?locale={locale}")
  assert page.status_code == 200 and page.get_data(as_text=True).count('class="level level-') == 6
