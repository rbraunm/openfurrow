# SPDX-License-Identifier: Apache-2.0
"""A department's template: which sections a report has, in which order, under which letterhead."""

import re

import pytest

from analysisDocuments import codes, documentOf
from openfurrow.identity import Actor
from openfurrow.settings import SettingError
from openfurrow.workspace import Workspace
from storeHelpers import standardPath, standardStudy


@pytest.fixture
def store(newStore):
  workspace = Workspace.create(newStore("template"), Actor.operator("test"))
  workspace.addDocument(documentOf({"designType": "rcbd", "replications": 3}, treatments=codes), standardStudy(workspace))
  yield workspace
  workspace.close()


def headings(report):
  return re.findall(r"^## (.+)$", report, re.M)


def testASponsorsTemplateHoldsForThePlaceAndATrialMayHaveItsOwn(store):
  whole = store.buildReport("KIT-1")
  assert headings(whole) == ["Design", "Treatments", "Ratings", "Assessments", "Deviations", "Notes from the field", "Assessment: Grain yield (YIELD)", "Reproducibility"] and "- Trial code: KIT-1" in whole
  store.setSetting(f"place:{standardPath}", "report.sections", "results,design , deviations, reproducibility")
  store.setSetting(f"place:{standardPath}", "report.letterhead", "State University |  Plant Sciences")
  short = store.buildReport("KIT-1")
  assert headings(short) == ["Assessment: Grain yield (YIELD)", "Design", "Deviations", "Reproducibility"] and "Trial code" not in short
  assert short.splitlines()[:3] == [whole.splitlines()[0], "", r"**State University \| Plant Sciences**"]
  assert store.wordReport("KIT-1").startswith(b"PK")
  store.setSetting("trial:KIT-1", "report.sections", "details, deviations, results, reproducibility")
  assert headings(store.buildReport("KIT-1")) == ["Deviations", "Assessment: Grain yield (YIELD)", "Reproducibility"] and "- Trial code: KIT-1" in store.buildReport("KIT-1")


def testTheNumbersAndTheirProvenanceDoNotDependOnTheTemplate(store):
  before = store.keepAnalysis("KIT-1")
  whole = store.buildReport("KIT-1")
  store.setSetting("server", "report.sections", "results, deviations, reproducibility")
  after = store.keepAnalysis("KIT-1")
  assert before.runHash == after.runHash and before.number != after.number
  for part in ("## Reproducibility", "## Assessment: Grain yield (YIELD)"):
    assert store.buildReport("KIT-1").split(part)[1].split("\n## ")[0].strip() == whole.split(part)[1].split("\n## ")[0].strip()


@pytest.mark.parametrize("key, value, refusal", [
  ("report.sections", "results, reproducibility", "missing: deviations"), ("report.sections", "results, weather, deviations, summary, reproducibility", "no section summary"),
  ("report.sections", "results, results, deviations, reproducibility", "named twice"), ("report.letterhead", " ", "one line of 1 to 200 characters")])
def testATemplateWithoutWhatEveryReportHasIsRefused(store, key, value, refusal):
  with pytest.raises(SettingError, match=refusal):
    store.setSetting("server", key, value)
