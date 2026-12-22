# SPDX-License-Identifier: Apache-2.0
"""Reports and audit summaries written on a schedule and kept with their runs."""

import datetime
import io
import logging
import zipfile

import pytest
from pydantic import ValidationError
from sqlalchemy.orm import Session

import testInvitations
from openfurrow.cli.main import main
from openfurrow.identity import Actor
from openfurrow.service import createApp
from openfurrow.store.database import TaskRunRow, createDatabase
from openfurrow.store.tasks import stored
from openfurrow.tasks.kinds import kindNamed
from openfurrow.tasks.model import RunContext, TaskError
from testHandOver import browserOf, origin

clock, location, store = testInvitations.clock, testInvitations.location, testInvitations.store


def ran(store, location, name, kind, **parameters):
  """A run of a task as the scheduler makes one, in this process."""
  if name not in {task.name for task in store.tasks()}:
    store.createTask(name, kind, parameters)
  engine = createDatabase(location, create=False)
  with Session(engine) as session:
    row = TaskRunRow(taskName=name, requestedBy="schedule", requestedAt=stored(store.now()), state="succeeded", output="", summary="")
    session.add(row)
    session.commit()
    runID = row.runID
  engine.dispose()
  found = kindNamed(kind)
  return found.run(RunContext(runID, name, store.actingAs(Actor.scheduler(name)), logging.getLogger("test")), found.parameters(**parameters))


def filesOf(store, name):
  return [file.fileName for run in store.taskRuns(name) for file in run.files]


def testAPlacesReportsAreKeptWhenTheySayNews(store, location):
  place = store.placeOf("KIT-1").partition("/")[0]
  assert ran(store, location, "weekly", "trialReports", place=place) == "2 of 2 reports kept"
  assert ran(store, location, "weekly", "trialReports", place=place) == "0 of 2 reports kept; 2 say what the last one said"
  held = store.loadPackage("OTHER")
  store.editPackage("OTHER", held.model_copy(update={"trial": held.trial.model_copy(update={"title": "Another title"})}))
  assert ran(store, location, "weekly", "trialReports", place=place).startswith("1 of 2 reports kept")
  assert filesOf(store, "weekly") == ["OTHER.docx", "KIT-1.docx", "OTHER.docx"]
  file, content = store.runFile(store.taskRuns("weekly")[0].files[0].fileID)
  assert file.sizeBytes == len(content) and "Another title" in zipfile.ZipFile(io.BytesIO(content)).read("word/document.xml").decode("utf-8")
  assert ran(store, location, "weekly", "trialReports", place=place, onlyChanged=False) == "2 of 2 reports kept"


def testOneTrialAsMarkdownInAnotherLanguage(store, location):
  ran(store, location, "spanish", "trialReports", trial="KIT-1", format="md", locale="es")
  file, content = store.runFile(store.taskRuns("spanish")[0].files[0].fileID)
  assert (file.fileName, file.mediaType) == ("KIT-1.md", "text/markdown") and content.decode("utf-8") == store.buildReport("KIT-1", "es")


def testTheAuditSummarySaysWhatAnAdministratorLooksFor(store, location, clock):
  client = createApp(location).test_client()
  for _ in range(3):
    client.post("/signin", data={"userName": "ada", "password": "guess"}, headers=origin)
  browserOf(location, "max")
  store.setSetting("trial:KIT-1", "analysis.significanceLevel", 0.1)
  store.handOver("KIT-1", "max", "a | b")
  clock.moment = store.now() + datetime.timedelta(minutes=5)
  assert ran(store, location, "summary", "auditSummary", days=7, format="md").endswith(f"of 7 days in audit-{clock.moment:%Y-%m-%d}.md")
  text = store.runFile(store.taskRuns("summary")[0].files[0].fileID)[1].decode("utf-8")
  assert "| ada | - | 3 |" in text and "| max | 1 |" in text and "| KIT-1 | trial.handOver | 1 |" in text
  assert "| setting.set | trial:KIT-1 | key: analysis.significanceLevel |" in text and "role.assign" in text
  assert "guess" not in text and text.startswith("# Audit summary\n")
  clock.moment += datetime.timedelta(days=30)
  ran(store, location, "summary", "auditSummary", days=7, format="md")
  later = store.runFile(store.taskRuns("summary")[0].files[0].fileID)[1].decode("utf-8")
  assert "## Refused sign-ins\n\nNothing.\n" in later and "KIT-1" not in later
  ran(store, location, "inWord", "auditSummary", days=60)
  assert zipfile.is_zipfile(io.BytesIO(store.runFile(store.taskRuns("inWord")[0].files[0].fileID)[1]))


def testTheFilesAreOnTheTasksPageAndGoWithTheTask(store, location, tmp_path, capsys):
  ran(store, location, "weekly", "trialReports", trial="KIT-1")
  number = store.taskRuns("weekly")[0].files[0].fileID
  ada = browserOf(location, "ada")
  assert f'href="/tasks/files/{number}"' in ada.get("/tasks/weekly").get_data(as_text=True)
  answer = ada.get(f"/tasks/files/{number}")
  assert answer.status_code == 200 and "KIT-1.docx" in answer.headers["Content-Disposition"] and answer.data == store.runFile(number)[1]
  assert browserOf(location, "max").get(f"/tasks/files/{number}").status_code == 403
  assert main(["task", "runs", location, "weekly"]) == 0 and f"file {number}\tKIT-1.docx" in capsys.readouterr().out
  assert main(["task", "file", location, str(number), "--output", str(tmp_path / "own.docx")]) == 0 and (tmp_path / "own.docx").read_bytes() == answer.data
  store.deleteTask("weekly")
  with pytest.raises(TaskError, match="no run wrote a file"):
    store.runFile(number)


@pytest.mark.parametrize(("kind", "given"), [("trialReports", {}), ("trialReports", {"trial": "a", "place": "b"}), ("trialReports", {"trial": "a", "locale": "xx"}),
                                             ("trialReports", {"trial": "a", "format": "pdf"}), ("auditSummary", {"days": 0})])
def testParametersThatMakeNoFileAreRefused(kind, given):
  with pytest.raises(ValidationError):
    kindNamed(kind).parameters(**given)
