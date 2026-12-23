# SPDX-License-Identifier: Apache-2.0
"""Bartlett's test of equal variance across treatments, the line ARM prints, against scipy.stats.bartlett."""

import numpy
import pytest

from openfurrow import ImportProfile, Workspace, schemaVersion
from openfurrow.analysis import EqualVarianceTest, assessAssumptions
from openfurrow.analysis.diagnostics import bartlettGroups
from openfurrow.analysis.homogeneity import bartlett
from openfurrow.design import generateLayout
from openfurrow.reports import buildReport
from openfurrow.schema import TrialPackage
from openfurrow.schema.observation import Observation
from storeHelpers import standardStudy

readings = {"UTC": [20, 22, 19, 21], "A": [12, 14, 13, 11], "B": [18, 21, 25, 12], "C": [9, 10, 12, 11]}


def varianceTrial(designType="rcbd", values=None):
  values = values or readings
  package = TrialPackage.model_validate({
    "schemaVersion": schemaVersion,
    "trial": {"trialCode": "VAR-1", "title": "Equal variance", "crop": "Wheat", "season": "2026",
              "site": "Field 1", "objective": "Compare the spread of each treatment"},
    "treatments": [{"treatmentCode": code, "name": code} for code in values],
    "design": {"designType": designType, "replications": 4, "randomizationMethod": "sha256FisherYates1",
               "randomizationSeed": 3},
    "ratings": [{"ratingCode": "D", "name": "Disease", "dataType": "numeric", "unit": "%"}],
    "assessments": [{"assessmentCode": "D", "ratingCode": "D"}],
  })
  layout = generateLayout(package)
  order = {code: iter(numbers) for code, numbers in values.items()}
  observations = [Observation(plotNumber=plot.plotNumber, assessmentCode="D",
                              value=float(next(order[plot.treatmentCode]))) for plot in layout.plots]
  return package, layout, observations


def outcomeOf(designType="rcbd", test=EqualVarianceTest.bartlett, values=None):
  package, layout, observations = varianceTrial(designType, values)
  return assessAssumptions("D", package, layout, observations, 0.05, equalVarianceTest=test).equalVariance


@pytest.mark.parametrize("designType", ["rcbd", "crd"])
def testBartlettsFiguresAreScipysOnTheSameTreatmentGroups(designType):
  stats = pytest.importorskip("scipy.stats")
  outcome = outcomeOf(designType)
  reference = stats.bartlett(*[numpy.array(numbers, dtype=float) for numbers in readings.values()])
  assert outcome.computed and outcome.statisticName == "chi-square"
  assert outcome.statistic == pytest.approx(reference.statistic, rel=1e-12)
  assert outcome.pValue == pytest.approx(reference.pvalue, rel=1e-10)
  assert outcome.numeratorDegreesOfFreedom == 3 and outcome.denominatorDegreesOfFreedom is None


def testBartlettsFiguresAreThoseOfTheVariancesItIsGiven():
  """The grouping is what the diagnostic adds: the figures are those of the plain test on the same variances."""
  groups = [numpy.array(numbers, dtype=float) for numbers in readings.values()]
  own = bartlett([float(numpy.var(group, ddof=1)) for group in groups], [group.size - 1 for group in groups])
  outcome = bartlettGroups(groups)
  assert outcome.statistic == own.statistic and outcome.pValue == own.pValue
  assert outcome.numeratorDegreesOfFreedom == own.degreesOfFreedom


def testLevenesTestIsWhatARunAsksForUnlessItSaysOtherwise():
  assert outcomeOf(test=EqualVarianceTest.levene).nameKey == "diagnostic.blockedVariance.name"
  assert outcomeOf("crd", EqualVarianceTest.levene).nameKey == "diagnostic.equalVariance.name"
  assert outcomeOf().nameKey == outcomeOf("crd").nameKey == "diagnostic.bartlett.name"


def testAFlaggedTrialIsFlaggedByBothTests():
  spread = {"UTC": [20, 20, 20, 21], "A": [12, 40, 70, 3], "B": [18, 19, 18, 19], "C": [9, 10, 9, 10]}
  assert outcomeOf(values=spread).readingKey == "diagnostic.equalVariance.flagged"
  assert outcomeOf("crd", EqualVarianceTest.levene, spread).readingKey == "diagnostic.equalVariance.flagged"


def testATreatmentWhosePlotsAllReadTheSameHasNoVarianceToCompare():
  flat = {"UTC": [20, 20, 20, 20], "A": [12, 14, 13, 11], "B": [18, 21, 25, 12], "C": [9, 10, 12, 11]}
  outcome = outcomeOf(values=flat)
  assert not outcome.computed and outcome.notComputedKey == "diagnostic.notComputed.aTreatmentDoesNotVary"


def testTheReportPrintsBartlettsLineWithItsDegreesOfFreedom():
  stats = pytest.importorskip("scipy.stats")
  reference = stats.bartlett(*[numpy.array(numbers, dtype=float) for numbers in readings.values()])
  report = buildReport(*varianceTrial(), equalVariance=EqualVarianceTest.bartlett)
  assert f"- Equal variance across treatments (Bartlett): chi-square(3) = {reference.statistic:.4f}." in report
  assert f"Unequal error variance across treatments (P = {reference.pvalue:.4f})." in report
  assert "by Bartlett's chi-square, the test ARM prints" in report
  assert "(Levene, corrected for blocks)" not in report and "(Brown-Forsythe)" not in report
  assert "O'Neill and Mathews" not in report


def testTheNoteUnderTheCheckFollowsTheTestThatWasRun():
  byLevene = buildReport(*varianceTrial())
  assert "O'Neill and Mathews (2002)" in byLevene and "Bartlett" not in byLevene


def testTheSettingChoosesTheTestForATrial(tmp_path, newStore):
  workspace = Workspace.create(newStore("t"))
  package, layout, observations = varianceTrial()
  workspace.addPackage(package, standardStudy(workspace))
  path = tmp_path / "d.csv"
  path.write_text("plotNumber,assessmentCode,value" + chr(10)
                  + "".join(f"{one.plotNumber},D,{one.value}" + chr(10) for one in observations), encoding="utf-8")
  workspace.importObservations("VAR-1", str(path), ImportProfile())
  assert workspace.assessAssumptions("VAR-1", "D").equalVariance.nameKey == "diagnostic.blockedVariance.name"
  workspace.setSetting("trial:VAR-1", "analysis.equalVariance", "bartlett")
  assert workspace.assessAssumptions("VAR-1", "D").equalVariance.statisticName == "chi-square"
  assert "Equal variance across treatments (Bartlett): chi-square(3) =" in workspace.buildReport("VAR-1")
  kept = workspace.keepAnalysis("VAR-1")
  assert next(one for one in kept.settings if one["key"] == "analysis.equalVariance")["value"] == "bartlett"
  assert workspace.reproduceAnalysis("VAR-1", kept.number).matches
