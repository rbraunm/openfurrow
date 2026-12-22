# SPDX-License-Identifier: Apache-2.0
"""Tests for the public API surface (A2)."""

import csv

import pytest

import openfurrow
from openfurrow import (
  AnovaResult,
  Assumptions,
  ImportResult,
  MeanSeparation,
  Observation,
  RoundTripCheck,
  StoreError,
  TrialDocument,
  TrialLayout,
  TrialPackage,
  Workspace,
  contentHash,
  defaultConfig,
  schemaVersion,
)
from storeHelpers import standardStudy

_packageDict = {
  "schemaVersion": schemaVersion,
  "trial": {"trialCode": "PUB-1", "title": "Public API trial", "crop": "Barley",
            "season": "2025", "site": "Field A", "objective": "Compare treatments"},
  "treatments": [{"treatmentCode": code, "name": code} for code in ["A", "B", "C", "D"]],
  "design": {"designType": "rcbd", "replications": 3, "randomizationMethod": "sha256FisherYates1", "randomizationSeed": 7},
  "ratings": [
    {"ratingCode": "YIELD", "name": "Yield", "dataType": "numeric", "unit": "kg/ha", "minValue": 0}
  ],
  "assessments": [
    {"assessmentCode": "YIELD", "ratingCode": "YIELD"}
  ],
}
_values = {
  ("A", 1): 106, ("A", 2): 99, ("A", 3): 95, ("B", 1): 103, ("B", 2): 100, ("B", 3): 94,
  ("C", 1): 86, ("C", 2): 79, ("C", 3): 75, ("D", 1): 83, ("D", 2): 80, ("D", 3): 74,
}


def testFullLoopThroughPublicSurfaceOnly(tmp_path, newStore):
  workspace = Workspace.create(newStore("trials"))
  package = TrialPackage.model_validate(_packageDict)
  workspace.addPackage(package, standardStudy(workspace))
  assert workspace.listTrials() == [("PUB-1", "Public API trial")]

  layout = workspace.layoutFor("PUB-1")
  assert isinstance(layout, TrialLayout)
  assert len(layout.plots) == len(package.treatments) * package.design.replications

  csvPath = tmp_path / "obs.csv"
  with csvPath.open("w", newline="", encoding="utf-8") as handle:
    writer = csv.writer(handle)
    writer.writerow(["plotNumber", "assessmentCode", "value"])
    for plot in sorted(layout.plots, key=lambda plot: plot.plotNumber):
      writer.writerow([plot.plotNumber, "YIELD", _values[(plot.treatmentCode, plot.block)]])

  result = workspace.importObservations("PUB-1", str(csvPath), defaultConfig().importProfile)
  assert isinstance(result, ImportResult)
  assert len(result.observations) == len(package.treatments) * package.design.replications
  assert all(isinstance(observation, Observation) for observation in workspace.loadObservations("PUB-1"))

  anova = workspace.analyze("PUB-1", "YIELD")
  assert isinstance(anova, AnovaResult)
  separation = workspace.separateMeans("PUB-1", "YIELD")
  assert isinstance(separation, MeanSeparation)
  assert separation.treatmentSignificant is True
  assert isinstance(workspace.assessAssumptions("PUB-1", "YIELD"), Assumptions)

  report = workspace.buildReport("PUB-1")
  assert "PUB-1" in report

  jsonPath = str(tmp_path / "trial.json")
  workspace.exportDocument("PUB-1", jsonPath)
  check = workspace.verifyRoundTrip("PUB-1")
  assert isinstance(check, RoundTripCheck)
  assert check.matches is True

  document = TrialDocument(
    package=workspace.loadPackage("PUB-1"),
    layout=workspace.layoutFor("PUB-1").plots,
    observations=workspace.loadObservations("PUB-1"),
  )
  assert contentHash(document) == workspace.contentHashFor("PUB-1")

  # Field Book interop is on the facade too.
  workspace.exportFieldBook("PUB-1", str(tmp_path / "f.csv"), str(tmp_path / "t.trt"))

  workspace.deleteTrial("PUB-1")
  assert workspace.listTrials() == []


def testPublicErrorsAreCatchableFromTheRoot(tmp_path, newStore):
  with pytest.raises(StoreError):
    Workspace.open(newStore("missing"))


def testPublicSurfaceIsExported():
  expected = {
    "Workspace", "RoundTripCheck",
    "AnalysisError", "ExchangeError", "ObservationImportError", "StoreError",
    "TrialPackage", "TrialDocument", "TrialLayout", "PlotAssignment", "RandomizationMethod",
    "Observation", "contentHash",
    "AnovaResult", "MeanSeparation", "Assumptions", "ImportResult",
    "ImportProfile", "defaultConfig", "loadConfig", "schemaVersion",
  }
  missing = expected - set(openfurrow.__all__)
  assert missing == set()
  unresolved = [name for name in openfurrow.__all__ if not hasattr(openfurrow, name)]
  assert unresolved == []


def testInternalsAreNotPublic():
  internals = [
    "createDatabase", "sessionScope", "savePackage", "saveObservations",
    "generateRcbdLayout", "buildReport", "importObservations",
    "analyzeRcbd", "separateMeans", "assessAssumptions",
    "exportJson", "importJson", "writeFieldImport", "writeTraitFile",
  ]
  exposed = [name for name in internals if name in openfurrow.__all__]
  assert exposed == []
