# SPDX-License-Identifier: Apache-2.0
"""Dunnett's test against a check other than the untreated: the standard the products are judged against."""

import math

import numpy
import pytest

from openfurrow import ImportProfile, Workspace
from openfurrow.analysis import AnalysisError, MeanComparison, analyzeRcbd, compareWithControl
from openfurrow.analysis.dunnett import dunnettQuantile, equalLoadings
from openfurrow.analysisRuns import computeResults
from openfurrow.reports import buildReport
from openfurrow.schema.document import TrialDocument
from openfurrow.schema.treatment import TreatmentRole
from openfurrow.settings import SettingError
from storeHelpers import standardStudy
from testDunnett import checkTrial

withStandard = ("untreatedControl", "reference", None, None)


def analysed(roles=withStandard):
  package, layout, observations = checkTrial(roles)
  return package, layout, observations, analyzeRcbd("D", package, layout, observations)


def testTheStandardIsTheCheckTheSettingNames():
  package, layout, observations, result = analysed()
  comparison = compareWithControl(result, package, 0.05, TreatmentRole.reference)
  assert comparison.checkCode == "A" and comparison.checkRole is TreatmentRole.reference
  means = {code: numpy.mean([20, 22, 19, 21] if code == "UTC" else [12, 14, 13, 11] if code == "A"
                            else [18, 21, 19, 20] if code == "B" else [9, 10, 12, 11]) for code in ("UTC", "A", "B", "C")}
  assert {row.treatmentCode: round(row.difference, 10) for row in comparison.comparisons} == {
    code: round(means[code] - means["A"], 10) for code in ("UTC", "B", "C")}
  critical = dunnettQuantile(0.95, equalLoadings(3), result.errorDegreesOfFreedom) * math.sqrt(2 * result.errorMeanSquare / 4)
  assert comparison.criticalDifference == pytest.approx(critical, rel=1e-12)
  assert {row.treatmentCode: row.significant for row in comparison.comparisons} == {"UTC": True, "B": True, "C": False}


def testNamingTheRoleIsAllThatDiffersFromNamingTheUntreated():
  """The same trial with the two roles swapped, compared against the untreated, gives the same numbers."""
  _, _, _, onReference = analysed()
  swapped, layout, observations = checkTrial(("reference", "untreatedControl", None, None))
  byDefault = compareWithControl(analyzeRcbd("D", swapped, layout, observations), swapped)
  against = compareWithControl(onReference, _packageOf(), 0.05, TreatmentRole.reference)
  assert byDefault.checkCode == against.checkCode == "A"
  assert byDefault.criticalValue == against.criticalValue
  assert [row.model_dump(exclude={"treatmentCode"}) for row in byDefault.comparisons] == [
    row.model_dump(exclude={"treatmentCode"}) for row in against.comparisons]
  assert byDefault.checkRole is TreatmentRole.untreatedControl and against.checkRole is TreatmentRole.reference


def _packageOf():
  return checkTrial(withStandard)[0]


def testAgainstTheStandardIsNotTheAnswerAgainstTheUntreated():
  package, layout, observations, result = analysed()
  untreated = compareWithControl(result, package)
  standard = compareWithControl(result, package, 0.05, TreatmentRole.reference)
  assert untreated.checkCode == "UTC" and standard.checkCode == "A"
  assert {row.treatmentCode: row.significant for row in untreated.comparisons} == {"A": True, "B": False, "C": True}
  assert {row.treatmentCode: row.significant for row in standard.comparisons} == {"UTC": True, "B": True, "C": False}


def testATestTreatmentIsNotACheck():
  package, layout, observations, result = analysed()
  with pytest.raises(AnalysisError, match="a test treatment is not a check"):
    compareWithControl(result, package, 0.05, TreatmentRole.test)


@pytest.mark.parametrize("roles, found", [(("untreatedControl", None, None, None), "has 0"),
                                          (("untreatedControl", "reference", "reference", None), "has 2")])
def testTheCheckMustBeTheOneTreatmentCarryingTheRole(roles, found):
  package, layout, observations, result = analysed(roles)
  with pytest.raises(AnalysisError, match=f"whose role is reference; trial 'DUN-1' {found}"):
    compareWithControl(result, package, 0.05, TreatmentRole.reference)


def testTheReportNamesTheStandardItComparesAgainst():
  package, layout, observations = checkTrial(withStandard)
  report = buildReport(package, layout, observations, meanComparison=MeanComparison.dunnett,
                       dunnettCheck=TreatmentRole.reference)
  assert "Each treatment against A by Dunnett's two-sided test (alpha = 0.05)" in report
  assert "| Treatment | Mean (%) | Difference from A | Different from A |" in report
  assert "| A | 12.500 | - | - |" in report
  assert "| UTC | 20.500 | 8.000 | yes |" in report and "| C | 10.500 | -2.000 | no |" in report


def testAReportWithoutTheRoleSaysTheAssessmentWasNotAnalysed():
  package, layout, observations = checkTrial()
  report = buildReport(package, layout, observations, meanComparison=MeanComparison.dunnett,
                       dunnettCheck=TreatmentRole.reference)
  assert "whose role is reference; trial 'DUN-1' has 0" in report
  assert "Difference from" not in report


def _storedTrial(workspace, tmp_path, roles=withStandard):
  package, layout, observations = checkTrial(roles)
  workspace.addPackage(package, standardStudy(workspace))
  path = tmp_path / "d.csv"
  path.write_text("plotNumber,assessmentCode,value" + chr(10)
                  + "".join(f"{o.plotNumber},D,{o.value}" + chr(10) for o in observations), encoding="utf-8")
  workspace.importObservations("DUN-1", str(path), ImportProfile())


def testTheSettingChoosesTheCheckForATrial(tmp_path, newStore):
  workspace = Workspace.create(newStore("t"))
  _storedTrial(workspace, tmp_path)
  assert workspace.compareWithControl("DUN-1", "D").checkCode == "UTC"
  workspace.setSetting("trial:DUN-1", "analysis.dunnettCheck", "reference")
  assert workspace.compareWithControl("DUN-1", "D").checkCode == "A"
  workspace.setSetting("trial:DUN-1", "analysis.meanComparison", "dunnett")
  assert "Each treatment against A by Dunnett" in workspace.buildReport("DUN-1")


def testASettingSetForTheServerReachesEveryTrial(tmp_path, newStore):
  workspace = Workspace.create(newStore("t"))
  workspace.setSetting("server", "analysis.dunnettCheck", "reference")
  _storedTrial(workspace, tmp_path)
  assert workspace.compareWithControl("DUN-1", "D").checkCode == "A"
  workspace.setSetting("server", "analysis.meanComparison", "dunnett")
  kept = workspace.keepAnalysis("DUN-1")
  assert next(one for one in kept.settings if one["key"] == "analysis.dunnettCheck")["value"] == "reference"
  assert "Each treatment against A by Dunnett" in workspace.keptReport("DUN-1", kept.number)
  assert workspace.reproduceAnalysis("DUN-1", kept.number).matches


def testAKeptRunsFiguresAreThoseOfTheCheckTheSettingNames():
  package, layout, observations = checkTrial(withStandard)
  document = TrialDocument(package=package, layout=layout.plots, observations=observations)
  settings = {"analysis.significanceLevel": 0.05, "analysis.meanComparison": "dunnett",
              "analysis.missingPlots": "refuse", "analysis.blocks": "fixed"}
  assert computeResults(document, settings)["D"]["means"]["checkCode"] == "UTC"
  withReference = computeResults(document, settings | {"analysis.dunnettCheck": "reference"})["D"]["means"]
  assert withReference["checkCode"] == "A" and withReference["checkRole"] == "reference"
  assert [row["treatmentCode"] for row in withReference["comparisons"]] == ["UTC", "B", "C"]


def testATestTreatmentIsRefusedAsASetting(newStore):
  workspace = Workspace.create(newStore("t"))
  with pytest.raises(SettingError, match="not a test treatment"):
    workspace.setSetting("server", "analysis.dunnettCheck", "test")


def testTheAPIAnswersEveryTreatmentAgainstTheCheck(tmp_path, newStore):
  from openfurrow.service import createApp
  location = newStore("dunnettApi")
  workspace = Workspace.create(location)
  _storedTrial(workspace, tmp_path)
  client = createApp(location).test_client()
  answered = client.get("/api/v1/trials/DUN-1/check/D").get_json()
  assert answered["checkCode"] == "UTC" and answered["checkRole"] == "untreatedControl"
  assert {row["treatmentCode"]: row["significant"] for row in answered["comparisons"]} == {"A": True, "B": False, "C": True}
  workspace.setSetting("trial:DUN-1", "analysis.dunnettCheck", "reference")
  again = client.get("/api/v1/trials/DUN-1/check/D").get_json()
  assert again["checkCode"] == "A" and again["checkRole"] == "reference"
  workspace.setSetting("trial:DUN-1", "analysis.dunnettCheck", "otherControl")
  refused = client.get("/api/v1/trials/DUN-1/check/D")
  assert refused.status_code == 400 and "whose role is otherControl" in refused.get_json()["error"]
