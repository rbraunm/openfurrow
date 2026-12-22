# SPDX-License-Identifier: Apache-2.0
"""A published dataset stands on its own: every column explained, every file summed, no name of a person who is not its author."""

import csv
import datetime
import hashlib
import io
import json
import re
import subprocess
import zipfile
from pathlib import Path

import pytest
from pydantic import ValidationError

from openfurrow.cli.main import main
from openfurrow.identity import Actor
from openfurrow.interop.dataset import Creator, DatasetFacts, Licence
from openfurrow.schema import TrialDocument, TrialPackage, contentHash
from openfurrow.schema.deviation import DeviationFacts
from openfurrow.schema.observation import Observation
from openfurrow.service import createApp
from openfurrow.validation.withR import findRscript as findR
from openfurrow.workspace import Workspace
from storeHelpers import standardStudy

secret = "Zebedee Quux"
facts = DatasetFacts(title="Fungicides on wheat", description="Septoria at two nitrogen levels.", creators=[Creator.fromLine("Doe, Jane; 0000-0002-1825-0097; State University")],
                     keywords=["wheat"], funding="Grant 42", publishedOn=datetime.date(2026, 3, 1))


@pytest.fixture
def store(newStore):
  workspace = Workspace.create(newStore("dataset"), Actor.operator(secret))
  data = json.loads((Path(__file__).parent / "fixtures" / "factorialEfficacyTrial.json").read_text(encoding="utf-8"))
  data["trial"]["investigator"] = secret
  for assessment in data["assessments"]:
    assessment["assessedBy"] = secret
  package = TrialPackage.model_validate(data)
  workspace.addPackage(package, standardStudy(workspace))
  layout = workspace.layoutFor("PAGES-1")
  for assessment in package.assessments:
    if package.ratingFor(assessment.assessmentCode).dataType.value == "numeric":
      count = assessment.subsamples.count if assessment.subsamples else None
      workspace.recordValues("PAGES-1", assessment.assessmentCode, [
        Observation(plotNumber=plot.plotNumber, assessmentCode=assessment.assessmentCode, subsample=number, value=float((plot.plotNumber * 7 + (number or 0) * 3) % 23 + 1))
        for plot in (*layout.plots, *layout.checkPlots) for number in ([None] if count is None else range(1, count + 1))])
  workspace.recordDeviation("PAGES-1", DeviationFacts(kind="other", noticedOn="2025-05-20", noticedBy=secret, description="Hail", extent="blocks", blocks=[1], consequence="none"))
  yield workspace
  workspace.close()


def filesOf(data):
  with zipfile.ZipFile(io.BytesIO(data)) as archive:
    return {name: archive.read(name) for name in archive.namelist()}


def rowsOf(content):
  return list(csv.reader(io.StringIO(content.decode("utf-8-sig"))))


def testEveryColumnIsExplainedAndEveryFileSummed(store):
  files = filesOf(store.dataset("PAGES-1", facts))
  assert store.dataset("PAGES-1", facts) == store.dataset("PAGES-1", facts)
  told = {(row[0], row[1]): row for row in rowsOf(files["data/dataDictionary.csv"])[1:]}
  held = {(name.removeprefix("data/"), column) for name in files if name.startswith("data/") and "Dictionary" not in name for column in rowsOf(files[name])[0]}
  assert set(told) == held and all(row[2] for row in told.values())
  assert {name for name, _ in held} == {"plots.csv", "values.csv", "treatments.csv", "deviations.csv", "weather.csv"} and told["weather.csv", "rainfall"][3] == "mm"
  sums = dict(reversed(line.split("  ")) for line in files["SHA256SUMS"].decode().splitlines())
  assert sums == {name: hashlib.sha256(content).hexdigest() for name, content in files.items() if name != "SHA256SUMS"}
  named = set(re.findall(r"^\| ((?:data|analysis)/[\w.]+|[\w.-]+\.\w+|SHA256SUMS)", files["README.md"].decode(), re.M))
  assert named - {"analysis/analysis.R"} <= set(files) and {"data/plots.csv", "trial.json", "report.docx"} <= set(files)


def testOnlyItsAuthorsAreNamedAndTheTrialInItReadsBack(store):
  archive = store.dataset("PAGES-1", facts)
  files = filesOf(archive)
  spoken = {name: content for name, content in files.items() if not name.endswith(".docx")} | {f"docx {name}": content for name, content in filesOf(files["report.docx"]).items()}
  assert [name for name, content in spoken.items() if secret.encode() in content] == [] and secret in store.buildReport("PAGES-1")
  document = TrialDocument.model_validate_json(files["trial.json"])
  readme = files["README.md"].decode()
  assert f"`{contentHash(document)}`" in readme and f"`{store.contentHashFor('PAGES-1')}`" in readme and contentHash(document) != store.contentHashFor("PAGES-1")
  assert len(document.observations) == len(store.loadObservations("PAGES-1")) and "Doe, Jane (2026): Fungicides on wheat [Data set]." in readme


def testTheCrateDescribesTheDatasetForMachines(store):
  files = filesOf(store.dataset("PAGES-1", facts.model_copy(update={"licence": Licence.publicDomain})))
  graph = {one["@id"]: one for one in json.loads(files["ro-crate-metadata.json"])["@graph"]}
  root = graph["./"]
  assert root["license"]["@id"] == "https://creativecommons.org/publicdomain/zero/1.0/" and root["datePublished"] == "2026-03-01"
  assert graph[root["author"][0]["@id"]] == {"@id": "https://orcid.org/0000-0002-1825-0097", "@type": "Person", "name": "Doe, Jane", "affiliation": "State University"}
  assert {one["@id"] for one in root["hasPart"]} == set(files) - {"ro-crate-metadata.json", "SHA256SUMS"} and all(one["@id"] in graph for one in root["hasPart"])
  assert root["variableMeasured"][0]["measurementTechnique"] == "flag leaf. Visual estimate"


@pytest.mark.skipif(findR() is None, reason="needs R")
def testItsRScriptRunsWhereItLies(store, tmp_path):
  with zipfile.ZipFile(io.BytesIO(store.dataset("PAGES-1", facts))) as archive:
    archive.extractall(tmp_path)
  done = subprocess.run([findR(), "analysis.R"], cwd=tmp_path / "analysis", capture_output=True, text=True)
  assert done.returncode == 0, done.stderr[-2000:]
  assert (tmp_path / "analysis" / "r-results.csv").exists()


@pytest.mark.parametrize("line, name, orcid, affiliation", [
  ("Doe, Jane", "Doe, Jane", None, None), ("Doe, Jane; https://orcid.org/0000-0002-1694-233X", "Doe, Jane", "0000-0002-1694-233X", None),
  ("Doe, Jane; Plant Sciences; Tucson", "Doe, Jane", None, "Plant Sciences; Tucson")])
def testACreatorIsReadFromALine(line, name, orcid, affiliation):
  assert Creator.fromLine(line) == Creator(name=name, orcid=orcid, affiliation=affiliation)


def testAWrongORCIDIsRefused():
  with pytest.raises(ValidationError, match="is not an ORCID iD"):
    Creator.fromLine("Doe, Jane; 0000-0002-1825-0098")


def testThePageAndTheCommandLineMakeIt(store, newStore, tmp_path, capsys):
  client = createApp(newStore("dataset")).test_client()
  assert client.get("/trials/PAGES-1/dataset").status_code == 200 and 'href="/trials/PAGES-1/dataset"' in client.get("/trials/PAGES-1").get_data(as_text=True)
  given = {"title": "T", "description": "D", "creators": "Doe, Jane", "licence": "CC-BY-4.0", "keywords": "a, b", "funding": ""}
  made = client.post("/trials/PAGES-1/dataset", data=given, headers={"Origin": "http://localhost"})
  assert made.status_code == 200 and "README.md" in filesOf(made.get_data()) and "PAGES-1-dataset.zip" in made.headers["Content-Disposition"]
  refused = client.post("/trials/PAGES-1/dataset", data=given | {"creators": " "}, headers={"Origin": "http://localhost"})
  assert refused.status_code == 400 and "Not complete or not right: creators." in refused.get_data(as_text=True)
  assert main(["export", newStore("dataset"), "PAGES-1", "--dataset", str(tmp_path / "set.zip")]) == 2
  assert main(["export", newStore("dataset"), "PAGES-1", "--dataset", str(tmp_path / "set.zip"), "--creator", "Doe, Jane"]) == 0
  assert "data/plots.csv" in filesOf((tmp_path / "set.zip").read_bytes())
