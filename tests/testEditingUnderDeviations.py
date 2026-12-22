# SPDX-License-Identifier: Apache-2.0
"""Edits of a stored trial and its recorded deviations hold each other."""

import datetime

import pytest

from openfurrow import EditRefused, TrialPackage, Workspace
from openfurrow.schema.deviation import AnalysisConsequence, DeviationExtent, DeviationFacts, DeviationKind, Withdrawal
from openfurrow.store.repository import storedDocument
from openfurrow.schema.document import canonicalBytes, contentHash
from openfurrow.store.database import TrialRow
from sqlalchemy.orm import Session
from storeHelpers import standardStudy

trialCode = "ESV-2025-01"


@pytest.fixture
def workspace(newStore, validPackageDict):
  workspace = Workspace.create(newStore("heldEdits"))
  workspace.addPackage(TrialPackage.model_validate(validPackageDict), standardStudy(workspace))
  return workspace


def hailOn(workspace: Workspace, **facts):
  plot = workspace.layoutFor(trialCode).plots[0].plotNumber
  return DeviationFacts(**{
    "kind": DeviationKind.plotLostOrDamaged, "noticedOn": datetime.date(2026, 6, 9), "noticedBy": "Field lead",
    "description": "Hail flattened the plot", "extent": DeviationExtent.plots, "plotNumbers": [plot],
    "consequence": AnalysisConsequence.none} | facts)


def changed(workspace: Workspace, change) -> TrialPackage:
  data = workspace.loadPackage(trialCode).model_dump(mode="json")
  change(data)
  return TrialPackage.model_validate(data)


def testALayoutIsNotDrawnAnewUnderADeviationThatNamesItsPlots(workspace):
  workspace.setSetting("server", "editing.design", "always")
  workspace.recordDeviation(trialCode, hailOn(workspace))
  package = changed(workspace, lambda data: data["design"].update(randomizationSeed=data["design"]["randomizationSeed"] + 1))
  with pytest.raises(EditRefused, match="deviations 1 name plots or blocks"):
    workspace.editPackage(trialCode, package, frozenset({"layoutRedrawn"}))


def testAnAssessmentADeviationNamesIsNotTakenOut(workspace):
  code = workspace.loadPackage(trialCode).assessments[0].assessmentCode
  workspace.setSetting("server", "editing.assessments", "always")
  workspace.recordDeviation(trialCode, hailOn(
    workspace, consequence=AnalysisConsequence.valuesExcluded, excludedAssessmentCodes=[code]))

  def without(data):
    data["assessments"] = [entry for entry in data["assessments"] if entry["assessmentCode"] != code]

  with pytest.raises(EditRefused, match=f"no longer fits.*{code}"):
    workspace.editPackage(trialCode, changed(workspace, without))


def testAnEditKeepsTheDeviationsInTheContentHash(workspace):
  workspace.recordDeviation(trialCode, hailOn(workspace))
  outcome = workspace.editPackage(trialCode, changed(workspace, lambda data: data["trial"].update(title="Renamed")))
  assert outcome.hashAfter == workspace.contentHashFor(trialCode) != outcome.hashBefore


def testADeviationWeighsWithItsTrial(workspace):
  def held() -> tuple[int, int]:
    with Session(workspace._engine) as session:
      return session.get(TrialRow, trialCode).documentBytes, len(canonicalBytes(storedDocument(session, trialCode)))

  before = held()
  workspace.recordDeviation(trialCode, hailOn(workspace))
  after = held()
  assert before[0] == before[1] < after[0] == after[1]


def testAClosedTrialTakesNoDeviation(workspace):
  workspace.recordDeviation(trialCode, hailOn(workspace))
  workspace.closeTrial(trialCode, datetime.date(2026, 10, 31))
  withdrawal = Withdrawal(withdrawnOn=datetime.date(2026, 11, 1), withdrawnBy="Trial lead", reason="The wrong plot")
  for attempt in (lambda: workspace.recordDeviation(trialCode, hailOn(workspace)),
                  lambda: workspace.changeDeviation(trialCode, 1, hailOn(workspace, description="Flooded")),
                  lambda: workspace.withdrawDeviation(trialCode, 1, withdrawal)):
    with pytest.raises(EditRefused, match="until the trial is closed"):
      attempt()
  workspace.reopenTrial(trialCode)
  assert workspace.withdrawDeviation(trialCode, 1, withdrawal).withdrawal == withdrawal
