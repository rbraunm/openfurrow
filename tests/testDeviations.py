# SPDX-License-Identifier: Apache-2.0
"""Deviations: what happened to a plot, and what that does to the analysis."""

import copy
import csv
import json

import pytest
from pydantic import ValidationError

from openfurrow import (
  Deviation,
  DeviationError,
  DeviationFacts,
  TrialDocument,
  TrialPackage,
  Withdrawal,
  Workspace,
  contentHash,
  schemaVersion,
)
from openfurrow.analysis import (
  AnalysisError,
  MeanComparison,
  MissingPlotPolicy,
  analyzeCrd,
  analyzeEfficacy,
  analyzeFactorialRcbd,
  analyzeRcbd,
  analyzeSplitPlot,
  assessAssumptions,
  checkPairs,
  compareWithControl,
  separateMeans,
)
from openfurrow.design import generateLayout
from openfurrow.exchange import ExchangeError
from openfurrow.i18n import availableLocales, loadCatalog, translatorFor
from openfurrow.identity import RoleAssignment
from openfurrow.reports import buildReport, inputHash
from openfurrow.schema import AnalysisConsequence, DeviationExtent, DeviationKind
from openfurrow.schema.deviation import analysedAsApplied, excludedPlots, factsFrom, plotsConcerned, withdrawalFrom
from openfurrow.store import NotFoundError, sessionScope
from openfurrow.store.retention import storedDocument
from openfurrow.workspace import NotPermitted
from storeHelpers import standardPath, standardStudy

from testMissingPlots import (
  assertBlockAnalysisMatchesStatsmodels,
  blockTrial,
  crdTrial,
  frameOf,
  handled,
  matrix,
  plotOf,
  registryDatasets,
  stirret,
  stirretCells,
  stirretTreatments,
)

hail = "Hail on 8 June flattened the crop"


def stated(**facts) -> dict:
  return {
    "kind": "plotLostOrDamaged", "noticedOn": "2026-06-09", "noticedBy": "Field lead", "description": hail,
    "extent": "plots", "plotNumbers": [101], "consequence": "valuesExcluded", "excludedAssessmentCodes": ["Y"],
  } | facts


def excluding(layout, cells, number=1, **facts) -> Deviation:
  plots = sorted(plotOf(layout, treatment, block) for treatment, block in cells)
  return Deviation.model_validate(stated(plotNumbers=plots, **facts) | {"number": number})


def withoutDeviations(result) -> dict:
  dumped = result.model_dump()
  for cell in dumped["missingCells"]:
    del cell["excludedBy"]
  return dumped


@pytest.mark.parametrize("facts, refusal", [
  ({"extent": "plots", "plotNumbers": []}, "a deviation whose extent is plots names its plotNumbers"),
  ({"extent": "blocks", "plotNumbers": [], "blocks": []}, "a deviation whose extent is blocks names its blocks"),
  ({"extent": "blocks", "blocks": [1]}, "a deviation whose extent is blocks names no plotNumbers"),
  ({"extent": "trial"}, "a deviation whose extent is trial names no plotNumbers"),
  ({"extent": "trial", "plotNumbers": [], "blocks": [2]}, "a deviation whose extent is trial names no blocks"),
  ({"plotNumbers": [101, 101]}, r"plotNumbers \[101, 101\] are numbers from 1, each given once"),
  ({"plotNumbers": [0]}, r"plotNumbers \[0\] are numbers from 1, each given once"),
])
def testTheExtentIsStatedAndNeverReadOffAnEmptyList(facts, refusal):
  with pytest.raises(ValidationError, match=refusal):
    DeviationFacts.model_validate(stated(**facts))


@pytest.mark.parametrize("facts, refusal", [
  ({"consequence": "none"}, "a deviation without consequence for the analysis excludes nothing"),
  ({"excludedAssessmentCodes": []}, "says for which assessments, in exactly one way"),
  ({"excludedFrom": "2026-06-10"}, "says for which assessments, in exactly one way"),
  ({"excludedAssessmentCodes": ["Y", "Y"]}, "names an assessment twice"),
  ({"consequence": "ignored"}, "Input should be 'none' or 'valuesExcluded'"),
])
def testAConsequenceIsNoneOrAnExclusionStatedInOneWay(facts, refusal):
  with pytest.raises(ValidationError, match=refusal):
    DeviationFacts.model_validate(stated(**facts))


def testAnalysingAPlotUnderTheTreatmentItReceivedIsRefusedByName():
  assert analysedAsApplied == "analysedAsApplied"
  with pytest.raises(DeviationError) as refused:
    factsFrom(stated(kind="treatmentMisapplied", appliedTreatmentCode="B", consequence="analysedAsApplied"))
  message = str(refused.value)
  assert message.startswith("consequence: the consequence 'analysedAsApplied' is not supported")
  assert "never under the treatment it received" in message
  assert "choose 'valuesExcluded' or 'none'" in message


def testWhatWasAppliedBelongsToAMisapplicationAndAnAssessmentDeviationNamesItsAssessment():
  with pytest.raises(ValidationError, match="this deviation is plotLostOrDamaged"):
    DeviationFacts.model_validate(stated(appliedTreatmentCode="B"))
  with pytest.raises(ValidationError, match="an assessment not taken as planned names its assessmentCode"):
    DeviationFacts.model_validate(stated(kind="assessmentNotAsPlanned"))
  late = DeviationFacts.model_validate(stated(
    kind="assessmentNotAsPlanned", assessmentCode="Y", extent="trial", plotNumbers=[], consequence="none",
    excludedAssessmentCodes=[],
  ))
  assert late.assessmentCode == "Y" and late.extent is DeviationExtent.trial


def testADeviationIsNotWithdrawnBeforeItWasNoticed():
  withdrawal = {"withdrawnOn": "2026-06-08", "withdrawnBy": "Lead", "reason": "Wrong plot"}
  with pytest.raises(ValidationError, match="was noticed on 2026-06-09 and cannot have been withdrawn before, on 2026-06-08"):
    Deviation.model_validate(stated() | {"number": 1, "withdrawal": withdrawal})
  sameDay = Deviation.model_validate(stated() | {"number": 1, "withdrawal": withdrawal | {"withdrawnOn": "2026-06-09"}})
  assert not sameDay.inForce and sameDay.withdrawal.reason == "Wrong plot"


def testWhatASurfaceWasGivenIsRefusedInOneLineNamingTheField():
  with pytest.raises(DeviationError) as refused:
    factsFrom(stated(noticedOn="9 June", noticedBy=""))
  assert str(refused.value) == (
    "noticedOn: a date is written YYYY-MM-DD, got '9 June'; noticedBy: String should have at least 1 character"
  )
  with pytest.raises(DeviationError, match="^reason: Field required$"):
    withdrawalFrom({"withdrawnOn": "2026-06-10", "withdrawnBy": "Lead"})


def document(deviations, **options) -> dict:
  package, layout, observations = stirret(**options)
  return {
    "package": package.model_dump(mode="json"),
    "layout": [plot.model_dump(mode="json") for plot in layout.plots],
    "observations": [observation.model_dump(mode="json") for observation in observations],
    "deviations": deviations,
  }


def testDeviationsAreNumberedInOrderSoThatARemovedOneShows():
  plots = [plot["plotNumber"] for plot in document([])["layout"]]
  three = [stated(plotNumbers=[plots[index]]) | {"number": index + 1} for index in range(3)]
  kept = TrialDocument.model_validate(document(list(reversed(three))))
  assert [deviation.number for deviation in kept.deviations] == [3, 2, 1]
  assert [row["number"] for row in kept.canonicalDict()["deviations"]] == [1, 2, 3]
  for numbers in ([1, 3], [2, 3], [1, 1, 2]):
    renumbered = [copy.deepcopy(three[index]) | {"number": number} for index, number in enumerate(numbers)]
    with pytest.raises(ValidationError, match="none is ever removed"):
      TrialDocument.model_validate(document(renumbered))


@pytest.mark.parametrize("facts, refusal", [
  ({"plotNumbers": [101, 9999]}, r"deviation 1: plots \[9999\] are not in the trial's layout"),
  ({"extent": "blocks", "blocks": [15, 16], "plotNumbers": []},
   r"deviation 1: blocks \[16\] are not blocks of the trial, which has 1 to 15"),
  ({"applicationCode": "A9"}, "deviation 1: application 'A9' is not declared in the trial"),
  ({"assessmentCode": "SEV"}, r"deviation 1: assessment\(s\) \['SEV'\] are not declared in the trial"),
  ({"excludedAssessmentCodes": ["Y", "Z"]}, r"deviation 1: assessment\(s\) \['Z'\] are not declared in the trial"),
  ({"kind": "treatmentMisapplied", "appliedTreatmentCode": "Double"},
   "deviation 1: treatment 'Double' is not one of the trial's; what else was applied belongs in the description"),
])
def testADeviationNamesOnlyWhatTheTrialHas(facts, refusal):
  with pytest.raises(ValidationError, match=refusal):
    TrialDocument.model_validate(document([stated(**facts) | {"number": 1}]))


def testReceivingThePlannedTreatmentIsNoMisapplication():
  package, layout, _ = stirret()
  early = plotOf(layout, "Early", 3)
  misapplied = stated(kind="treatmentMisapplied", plotNumbers=[early, plotOf(layout, "Late", 3)], appliedTreatmentCode="Early")
  with pytest.raises(ValidationError, match=rf"plots \[{early}\] are planned for treatment 'Early', so receiving it is no misapplication"):
    TrialDocument.model_validate(document([misapplied | {"number": 1}]))
  kept = TrialDocument.model_validate(document([misapplied | {"plotNumbers": [plotOf(layout, "Late", 3)], "number": 1}]))
  assert kept.deviations[0].appliedTreatmentCode == "Early"
  assert next(plot.treatmentCode for plot in kept.layout if plot.plotNumber == plotOf(layout, "Late", 3)) == "Late"


def testACompletelyRandomizedDesignHasNoBlocksToName():
  package, layout, observations, _, _, _ = crdTrial((4, 4, 4))
  byBlock = Deviation.model_validate(stated(extent="blocks", blocks=[1], plotNumbers=[]) | {"number": 1})
  with pytest.raises(ValidationError, match="deviation 1: a completely randomized design has no blocks; name the plots"):
    TrialDocument(package=package, layout=layout.plots, observations=observations, deviations=[byBlock])


def datedTrial():
  package = TrialPackage.model_validate({
    "schemaVersion": schemaVersion,
    "trial": {"trialCode": "DEV-1", "title": "Deviations", "crop": "Wheat", "season": "2026", "site": "Field 1",
              "objective": "What happened to a plot"},
    "treatments": [{"treatmentCode": code, "name": code} for code in "ABCD"],
    "applications": [{"applicationCode": "A1", "timing": "BBCH 31", "date": "2026-05-01"}],
    "design": {"designType": "rcbd", "replications": 4, "randomizationMethod": "sha256FisherYates1",
               "randomizationSeed": 5, "checkArrangement": "paired"},
    "ratings": [{"ratingCode": "Y", "name": "Severity", "dataType": "numeric", "unit": "%"}],
    "assessments": [
      {"assessmentCode": "JUNE", "ratingCode": "Y", "date": "2026-06-01"},
      {"assessmentCode": "JULY", "ratingCode": "Y", "date": "2026-07-01"},
      {"assessmentCode": "LATER", "ratingCode": "Y"},
    ],
  })
  return package, generateLayout(package)


def numbersExcluded(assessmentCode, package, layout, deviations) -> dict[int, list[int]]:
  return {
    plot: [deviation.number for deviation in found]
    for plot, found in excludedPlots(assessmentCode, package, layout, deviations).items()
  }


def testNamedAssessmentsExcludeOnlyThose():
  package, layout = datedTrial()
  first, second = layout.plots[0].plotNumber, layout.plots[1].plotNumber
  deviations = [
    Deviation.model_validate(stated(plotNumbers=[first, second], excludedAssessmentCodes=["JULY", "LATER"]) | {"number": 1}),
    Deviation.model_validate(stated(plotNumbers=[second], excludedAssessmentCodes=["JULY"]) | {"number": 2}),
  ]
  assert numbersExcluded("JUNE", package, layout, deviations) == {}
  assert numbersExcluded("JULY", package, layout, deviations) == {first: [1], second: [1, 2]}
  assert numbersExcluded("LATER", package, layout, deviations) == {first: [1], second: [1]}


@pytest.mark.parametrize("day, june, july", [
  ("2026-05-31", True, True), ("2026-06-01", True, True), ("2026-06-02", False, True), ("2026-07-01", False, True),
  ("2026-07-02", False, False),
])
def testAnExclusionFromADayHoldsForAssessmentsDatedThatDayOrLater(day, june, july):
  package, layout = datedTrial()
  plot = layout.plots[0].plotNumber
  lost = [Deviation.model_validate(
    stated(plotNumbers=[plot], noticedOn="2026-05-20", excludedFrom=day, excludedAssessmentCodes=[]) | {"number": 1})]
  assert numbersExcluded("JUNE", package, layout, lost) == ({plot: [1]} if june else {})
  assert numbersExcluded("JULY", package, layout, lost) == ({plot: [1]} if july else {})


def testAnAssessmentWithoutADateIsRefusedUnderADatedExclusionAndNeverGuessed():
  package, layout = datedTrial()
  lost = [Deviation.model_validate(
    stated(plotNumbers=[layout.plots[0].plotNumber], excludedFrom="2026-06-10", excludedAssessmentCodes=[]) | {"number": 1})]
  with pytest.raises(DeviationError) as refused:
    excludedPlots("LATER", package, layout, lost)
  assert str(refused.value) == (
    "assessment 'LATER' has no date, and deviation 1 excludes values from every assessment from 2026-06-10 on; "
    "whether it falls before or after cannot be told. Record the assessment's date, or change the deviation to "
    "name the assessments it excludes"
  )
  with pytest.raises(DeviationError, match="assessment 'NOPE' is not defined in the trial package"):
    excludedPlots("NOPE", package, layout, lost)


def testABlockTakesItsPlotsAndTheirChecksAndTheWholeTrialTakesEveryPlot():
  package, layout = datedTrial()
  inBlock = sorted(
    [plot.plotNumber for plot in layout.plots if plot.block == 2]
    + [check.plotNumber for check in layout.checkPlots if check.block == 2]
  )
  flooded = Deviation.model_validate(
    stated(extent="blocks", blocks=[2], plotNumbers=[], excludedAssessmentCodes=["JULY"]) | {"number": 1})
  assert len(inBlock) == 8 and plotsConcerned(flooded, layout) == inBlock
  assert sorted(numbersExcluded("JULY", package, layout, [flooded])) == inBlock
  everywhere = Deviation.model_validate(
    stated(extent="trial", plotNumbers=[], excludedAssessmentCodes=["JULY"]) | {"number": 1})
  assert len(numbersExcluded("JULY", package, layout, [everywhere])) == 32


def testAWithdrawnDeviationAndOneWithoutConsequenceExcludeNothing():
  package, layout = datedTrial()
  plot = layout.plots[0].plotNumber
  withdrawn = Deviation.model_validate(stated(plotNumbers=[plot], excludedAssessmentCodes=["JULY"]) | {
    "number": 1, "withdrawal": {"withdrawnOn": "2026-06-20", "withdrawnBy": "Lead", "reason": "The plot recovered"}})
  noted = Deviation.model_validate(
    stated(plotNumbers=[plot], consequence="none", excludedAssessmentCodes=[]) | {"number": 2})
  assert numbersExcluded("JULY", package, layout, [withdrawn, noted]) == {}


@pytest.mark.parametrize("policy", handled)
@pytest.mark.parametrize("pattern", ["M1", "M2", "M3"])
def testExcludedValuesGiveExactlyTheAnalysisOfTheSameTableWithThosePlotsMissing(pattern, policy):
  cells = matrix[pattern]
  package, layout, complete = stirret()
  _, _, short = stirret(cells)
  assert len(complete) == 60 and len(short) == 60 - len(cells)
  excluded = analyzeRcbd("Y", package, layout, complete, policy, [excluding(layout, cells)])
  missing = analyzeRcbd("Y", package, layout, short, policy)
  assert withoutDeviations(excluded) == withoutDeviations(missing)
  assert sorted((cell.treatmentCode, cell.block) for cell in excluded.missingCells) == sorted(cells)
  for cell in excluded.missingCells:
    assert [(by.number, by.kind, by.description) for by in cell.excludedBy] == [(1, DeviationKind.plotLostOrDamaged, hail)]
  assert all(cell.excludedBy == [] for cell in missing.missingCells)
  assertBlockAnalysisMatchesStatsmodels(
    excluded, frameOf(stirretTreatments, stirretCells(), cells, None), stirretTreatments, 15, cells, stirretCells())


@pytest.mark.parametrize("policy", handled)
@pytest.mark.parametrize("dataset", sorted(registryDatasets()))
def testExclusionEqualsMissingOnEveryRegistryDataset(dataset, policy):
  treatments, blockCount, cells, rating, transform = registryDatasets()[dataset]
  gone = {(treatments[0], 1), (treatments[1], 3), (treatments[-1], 2)}
  package, layout, complete = blockTrial(treatments, blockCount, cells, rating=rating)
  _, _, short = blockTrial(treatments, blockCount, cells, gone, rating=rating)
  excluded = analyzeRcbd("Y", package, layout, complete, policy, [excluding(layout, gone)])
  assert withoutDeviations(excluded) == withoutDeviations(analyzeRcbd("Y", package, layout, short, policy))
  onScale = cells if transform is None else {cell: transform(value) for cell, value in cells.items()}
  assertBlockAnalysisMatchesStatsmodels(
    excluded, frameOf(treatments, cells, gone, transform), treatments, blockCount, gone, onScale)


@pytest.mark.parametrize("pattern", ["M1", "M2"])
def testRefuseStillRefusesAndNamesTheDeviation(pattern):
  cells = matrix[pattern]
  package, layout, complete = stirret()
  with pytest.raises(AnalysisError) as refused:
    analyzeRcbd("Y", package, layout, complete, MissingPlotPolicy.refuse, [excluding(layout, cells)])
  message = str(refused.value)
  assert "RCBD ANOVA requires a complete table while the setting analysis.missingPlots is 'refuse'" in message
  for treatment, block in cells:
    assert f"plot {plotOf(layout, treatment, block)} (treatment {treatment}, block {block}; excluded by deviation 1)" in message
  assert message.endswith(f". Deviation 1 (plotLostOrDamaged): {hail}")
  assert message.count("Deviation 1 (") == 1
  assert analyzeRcbd("Y", package, layout, complete, MissingPlotPolicy.refuse).missingCells == []


def testARefusalTellsExcludedPlotsFromPlotsThatSimplyHaveNoValue():
  package, layout, short = stirret({("Late", 7)})
  first = excluding(layout, {("None", 2)})
  second = excluding(layout, {("None", 2), ("Early", 9)}, number=2, description="Sprayer overlap", kind="treatmentMisapplied")
  with pytest.raises(AnalysisError) as refused:
    analyzeRcbd("Y", package, layout, short, MissingPlotPolicy.refuse, [first, second])
  message = str(refused.value)
  assert f"plot {plotOf(layout, 'Late', 7)} (treatment Late, block 7)" in message
  assert f"plot {plotOf(layout, 'None', 2)} (treatment None, block 2; excluded by deviation 1, 2)" in message
  assert f"plot {plotOf(layout, 'Early', 9)} (treatment Early, block 9; excluded by deviation 2)" in message
  assert message.endswith(f". Deviation 1 (plotLostOrDamaged): {hail}. Deviation 2 (treatmentMisapplied): Sprayer overlap")


def testAPlotWithoutAValueThatADeviationExplainsIsAnalysedAsItWasAndNamed():
  cells = {("Late", 7)}
  package, layout, short = stirret(cells)
  plain = analyzeRcbd("Y", package, layout, short, MissingPlotPolicy.leastSquares)
  explained = analyzeRcbd("Y", package, layout, short, MissingPlotPolicy.leastSquares, [excluding(layout, cells)])
  assert withoutDeviations(explained) == withoutDeviations(plain)
  assert [by.number for by in explained.missingCells[0].excludedBy] == [1] and plain.missingCells[0].excludedBy == []


def testAWithdrawnDeviationRestoresTheCompleteAnalysisExactly():
  package, layout, complete = stirret()
  original = analyzeRcbd("Y", package, layout, complete, MissingPlotPolicy.leastSquares)
  inForce = excluding(layout, matrix["M2"])
  withdrawn = Deviation.model_validate(inForce.model_dump(mode="json") | {
    "withdrawal": {"withdrawnOn": "2026-06-20", "withdrawnBy": "Lead", "reason": "The plots recovered"}})
  assert analyzeRcbd("Y", package, layout, complete, MissingPlotPolicy.leastSquares, [inForce]) != original
  assert analyzeRcbd("Y", package, layout, complete, MissingPlotPolicy.leastSquares, [withdrawn]) == original
  assert original.missingCells == [] and original.treatmentMeans[0].observationCount == 15


def testADeviationWithoutConsequenceLeavesTheAnalysisAloneEvenForAMisappliedTreatment():
  package, layout, complete = stirret()
  noted = Deviation.model_validate(stated(
    kind="treatmentMisapplied", plotNumbers=[plotOf(layout, "Late", 3)], appliedTreatmentCode="Early",
    consequence="none", excludedAssessmentCodes=[],
  ) | {"number": 1})
  original = analyzeRcbd("Y", package, layout, complete)
  assert analyzeRcbd("Y", package, layout, complete, deviations=[noted]) == original
  assert [mean.observationCount for mean in original.treatmentMeans] == [15, 15, 15, 15]


def testSeparationDunnettAndTheAssumptionChecksFollowTheExclusion():
  cells = {("Late", 7), ("Both", 2)}
  roles = {"None": "untreatedControl"}
  package, layout, complete = stirret(roles=roles)
  _, _, short = stirret(cells, roles=roles)
  lost = [excluding(layout, cells)]
  policy = MissingPlotPolicy.leastSquares
  excluded = analyzeRcbd("Y", package, layout, complete, policy, lost)
  missing = analyzeRcbd("Y", package, layout, short, policy)
  for comparison in (MeanComparison.lsd, MeanComparison.tukeyHSD):
    assert separateMeans(excluded, meanComparison=comparison) == separateMeans(missing, meanComparison=comparison)
  assert compareWithControl(excluded, package, 0.05) == compareWithControl(missing, package, 0.05)
  assert (assessAssumptions("Y", package, layout, complete, 0.05, policy, lost)
          == assessAssumptions("Y", package, layout, short, 0.05, policy))
  assert assessAssumptions("Y", package, layout, complete, 0.05, policy) != assessAssumptions("Y", package, layout, short, 0.05, policy)


@pytest.mark.parametrize("policy", handled)
def testExcludingEveryPlotOfATreatmentIsRefusedAsNotEstimable(policy):
  package, layout, complete = stirret()
  lost = excluding(layout, {("Late", block) for block in range(1, 16)})
  with pytest.raises(AnalysisError) as refused:
    analyzeRcbd("Y", package, layout, complete, policy, [lost])
  assert str(refused.value) == (
    f"assessment 'Y' is not estimable with its missing plots: treatment 'Late' has no value in any block (plots "
    f"{sorted(lost.plotNumbers)}), so its mean cannot be estimated. Deviation 1 (plotLostOrDamaged): {hail}"
  )


def testACompletelyRandomizedDesignTreatsExcludedPlotsAsUnequalReplication():
  package, layout, complete, _, treatments, _ = crdTrial((4, 4, 4, 4))
  gone = [sorted(plot.plotNumber for plot in layout.plots if plot.treatmentCode == code)[-1] for code in ("T2", "T4")]
  short = [observation for observation in complete if observation.plotNumber not in gone]
  lost = [Deviation.model_validate(stated(plotNumbers=gone) | {"number": 1})]
  excluded = analyzeCrd("Y", package, layout, complete, MissingPlotPolicy.leastSquares, lost)
  missing = analyzeCrd("Y", package, layout, short, MissingPlotPolicy.leastSquares)
  assert withoutDeviations(excluded) == withoutDeviations(missing)
  assert [(cell.plotNumber, [by.number for by in cell.excludedBy]) for cell in excluded.missingCells] == [
    (gone[0], [1]), (gone[1], [1])]
  assert {mean.treatmentCode: mean.observationCount for mean in excluded.treatmentMeans} == {"T1": 4, "T2": 3, "T3": 4, "T4": 3}
  for policy, why in (
    (MissingPlotPolicy.refuse, "the ANOVA requires every plot while the setting analysis.missingPlots is 'refuse'"),
    (MissingPlotPolicy.estimate, "Yates' estimates complete a table of blocks and treatments"),
  ):
    with pytest.raises(AnalysisError) as refused:
      analyzeCrd("Y", package, layout, complete, policy, lost)
    assert why in str(refused.value)
    assert f"plot {gone[0]} (treatment T2; excluded by deviation 1)" in str(refused.value)
    assert str(refused.value).endswith(f". Deviation 1 (plotLostOrDamaged): {hail}")


@pytest.mark.parametrize("policy", list(MissingPlotPolicy))
def testTheDesignsMissingPlotsDoNotCoverRefuseAnExcludedPlotByName(policy):
  from testFactorial import gomezInputs as factorialInputs
  from testSplitPlot import gomezInputs as splitPlotInputs
  from testSubsamples import trial as subsampleTrial

  package, layout, observations = factorialInputs()
  lost = [Deviation.model_validate(stated(plotNumbers=[observations[0].plotNumber]) | {"number": 1})]
  with pytest.raises(AnalysisError) as refused:
    analyzeRcbd("Y", package, layout, observations, policy, lost)
  assert "a two-factor RCBD requires a complete table under every policy" in str(refused.value)
  assert "; excluded by deviation 1)" in str(refused.value) and str(refused.value).endswith(hail)
  with pytest.raises(AnalysisError, match=r"this analysis requires a complete table under every policy.*excluded by deviation 1\)"):
    analyzeFactorialRcbd("Y", package, layout, observations, lost)

  package, layout, observations = splitPlotInputs()
  lost = [Deviation.model_validate(stated(plotNumbers=[observations[0].plotNumber]) | {"number": 1})]
  with pytest.raises(AnalysisError, match=r"this analysis requires a complete table under every policy.*excluded by deviation 1\)"):
    analyzeSplitPlot("Y", package, layout, observations, lost)
  assert analyzeSplitPlot("Y", package, layout, observations).grandMean > 0

  package, layout, observations = subsampleTrial()
  lost = [Deviation.model_validate(
    stated(plotNumbers=[layout.plots[0].plotNumber], excludedAssessmentCodes=["SEV"]) | {"number": 1})]
  with pytest.raises(AnalysisError) as refused:
    analyzeRcbd("SEV", package, layout, observations, policy, lost)
  assert "an assessment that takes subsamples requires a complete table under every policy" in str(refused.value)
  assert f"Missing: plot {layout.plots[0].plotNumber} (treatment" in str(refused.value)
  assert "excluded by deviation 1)" in str(refused.value)


@pytest.mark.parametrize("policy", list(MissingPlotPolicy))
def testChecksBesideThePlotsRefuseAnExcludedPlotAndAnExcludedCheckOnlyStopsTheCheckComparisons(policy):
  from testChecks import trial
  package, layout, observations = trial("paired", {"method": "abbott"})
  treated, check = layout.plots[0].plotNumber, layout.checkPlots[0].plotNumber
  lostPlot = [Deviation.model_validate(stated(plotNumbers=[treated], excludedAssessmentCodes=["D7"]) | {"number": 1})]
  with pytest.raises(AnalysisError) as refused:
    analyzeRcbd("D7", package, layout, observations, policy, lostPlot)
  assert "a trial with untreated checks beside its plots requires a complete table under every policy" in str(refused.value)
  assert "excluded by deviation 1)" in str(refused.value)
  lostCheck = [Deviation.model_validate(stated(plotNumbers=[check], excludedAssessmentCodes=["D7"]) | {"number": 1})]
  assert analyzeRcbd("D7", package, layout, observations, policy, lostCheck) == analyzeRcbd("D7", package, layout, observations, policy)
  for comparison in (checkPairs, analyzeEfficacy):
    with pytest.raises(AnalysisError) as refused:
      comparison("D7", package, layout, observations, deviations=lostCheck)
    assert f"Missing: [{check}]; of these a deviation excludes [{check}]. Deviation 1 (plotLostOrDamaged): {hail}" in str(refused.value)


def testAnUndatedAssessmentUnderADatedExclusionIsNotAnalysed():
  package, layout, complete = stirret()
  dated = excluding(layout, {("Late", 7)}, excludedFrom="2026-06-10", excludedAssessmentCodes=[])
  with pytest.raises(AnalysisError, match="assessment 'Y' has no date, and deviation 1 excludes values from every assessment"):
    analyzeRcbd("Y", package, layout, complete, MissingPlotPolicy.leastSquares, [dated])
  package, layout, complete = stirret(assessment={"date": "2026-06-10"})
  result = analyzeRcbd("Y", package, layout, complete, MissingPlotPolicy.leastSquares, [dated])
  assert [(cell.treatmentCode, cell.block) for cell in result.missingCells] == [("Late", 7)]


rates = ["R25", "R50", "R75", "R100", "R125", "R150"]


def seedRate(missing=(), **options):
  return blockTrial(rates, 4, registryDatasets()["gomezSeedRate"][2], missing, **options)


def testAReportWithoutDeviationsSaysSo():
  text = buildReport(*seedRate())
  assert "## Deviations\n\nNo deviation from the plan is recorded.\n\n## Assessment: Response (Y)\n" in text
  assert "- Values excluded by deviations: none\n" in text


def testTheReportListsEveryDeviationAndShowsExcludedValuesAsRecorded():
  package, layout, complete = seedRate()
  _, _, short = seedRate({("R100", 2)})
  plot, other = plotOf(layout, "R100", 2), plotOf(layout, "R25", 1)
  recorded = registryDatasets()["gomezSeedRate"][2][("R100", 2)]
  deviations = [
    excluding(layout, {("R100", 2)}),
    Deviation.model_validate(stated(
      kind="treatmentMisapplied", noticedOn="2026-05-02", noticedBy="Sprayer", description="Drift from | the next plot",
      plotNumbers=[other], appliedTreatmentCode="R50", consequence="none", excludedAssessmentCodes=[],
    ) | {"number": 2}),
    Deviation.model_validate(stated(extent="blocks", blocks=[3], plotNumbers=[]) | {
      "number": 3, "withdrawal": {"withdrawnOn": "2026-06-12", "withdrawnBy": "Lead", "reason": "Block 3 was not hit"}}),
  ]
  text = buildReport(package, layout, complete, missingPlots=MissingPlotPolicy.leastSquares, deviations=deviations)
  assert (
    "## Deviations\n\n"
    "A deviation never changes a recorded value. Where one excludes values from analysis, they stay in the trial's "
    "record and their plots are analyzed as missing, under the missing-plot policy.\n\n"
    "| No. | Kind | Noticed | Concerns | What happened | Consequence for the analysis | Status |\n"
    "|---|---|---|---|---|---|---|\n"
    f"| 1 | Plot lost or damaged | 06/09/2026, Field lead | plots {plot} | {hail} | Values excluded from Y | In force |\n"
    f"| 2 | Treatment misapplied | 05/02/2026, Sprayer | plots {other}; received treatment R50 "
    "| Drift from \\| the next plot | None: every value is analyzed as recorded | In force |\n"
    "| 3 | Plot lost or damaged | 06/09/2026, Field lead | blocks 3 | Hail on 8 June flattened the crop "
    "| Values excluded from Y | Withdrawn 06/12/2026 by Lead: Block 3 was not hit |\n"
  ) in text
  assert (
    "A deviation leaves these values out of this analysis. They stay in the trial's record as recorded, and their "
    "plots are analyzed as missing.\n\n"
    "| Plot | Treatment | Block | Recorded value | Deviation |\n|---|---|---|---|---|\n"
    f"| {plot} | R100 | 2 | {recorded:g} | 1 (Plot lost or damaged) |\n"
  ) in text
  assert f"Missing plots: plot {plot} (treatment R100, block 2), excluded by deviation 1. They are left out," in text
  assert f"left out: plot {plot} (treatment R100, block 2), excluded by deviation 1\n" in text
  assert f"- Values excluded by deviations: Y: plot {plot} (deviation 1)\n" in text
  missing = buildReport(package, layout, short, missingPlots=MissingPlotPolicy.leastSquares)
  for line in ("| Treatment | 5 | 1139954.2111 | 227990.8422 | 2.07 | 0.1301 |", "| R100 | 4956.217 | 3 | 196.260 | a |",
               "- Coefficient of variation (on the adjusted grand mean): 6.66%"):
    assert line in text and line in missing
  hashed = inputHash(package, layout, complete, deviations)
  assert f"- Input hash (SHA-256): {hashed}\n" in text
  assert hashed == contentHash(TrialDocument(package=package, layout=layout.plots, observations=complete, deviations=deviations))
  assert hashed != inputHash(package, layout, complete)


def testUnderRefuseTheReportSaysWhyAndNamesTheDeviation():
  package, layout, complete = seedRate()
  plot = plotOf(layout, "R100", 2)
  text = buildReport(package, layout, complete, deviations=[excluding(layout, {("R100", 2)})])
  assert (
    "Not analyzed: assessment 'Y' has missing values; RCBD ANOVA requires a complete table while the setting "
    f"analysis.missingPlots is 'refuse'. Missing: plot {plot} (treatment R100, block 2; excluded by deviation 1). "
    f"Deviation 1 (plotLostOrDamaged): {hail}"
  ) in text
  assert f"- Values excluded by deviations: Y: plot {plot} (deviation 1)\n" in text
  assert "### Analysis of variance" not in text


def testTheReportDoesNotGuessForAnAssessmentWithoutADate():
  package, layout, complete = seedRate()
  dated = excluding(layout, {("R100", 2)}, excludedFrom="2026-06-10", excludedAssessmentCodes=[])
  text = buildReport(package, layout, complete, missingPlots=MissingPlotPolicy.leastSquares, deviations=[dated])
  assert "Not analyzed: assessment 'Y' has no date, and deviation 1 excludes values from every assessment from 2026-06-10 on" in text
  assert ("- Values excluded by deviations: Y: not determined, because the assessment has no date and a deviation "
          "excludes values from a day on\n") in text
  assert "Values excluded from every assessment from 06/10/2026 on" in text and "### Analysis of variance" not in text


@pytest.mark.parametrize("locale", availableLocales())
def testTheDeviationSectionsAreWrittenInEveryLocale(locale):
  package, layout, complete = seedRate()
  plot = plotOf(layout, "R100", 2)
  deviations = [
    excluding(layout, {("R100", 2)}),
    Deviation.model_validate(stated(extent="trial", plotNumbers=[], consequence="none", excludedAssessmentCodes=[]) | {
      "number": 2, "withdrawal": {"withdrawnOn": "2026-06-12", "withdrawnBy": "Lead", "reason": "No hail here"}}),
  ]
  translator = translatorFor(locale)
  text = buildReport(package, layout, complete, missingPlots=MissingPlotPolicy.leastSquares, deviations=deviations, locale=locale)
  kind = translator.text("report.deviations.kind.plotLostOrDamaged")
  noticed = translator.text("report.deviations.noticed", date=translator.date(deviations[0].noticedOn), by="Field lead")
  assert (
    f"## {translator.text('report.heading.deviations')}\n\n{translator.text('report.deviations.note')}\n\n"
    + "| " + " | ".join(
      translator.text(f"report.deviations.column.{column}")
      for column in ("number", "kind", "noticed", "concerns", "description", "consequence", "status")
    ) + " |\n|---|---|---|---|---|---|---|\n"
    f"| 1 | {kind} | {noticed} | {translator.text('report.deviations.extent.plots', plots=str(plot))} | {hail} "
    f"| {translator.text('report.deviations.consequence.excludedAssessments', assessments='Y')} "
    f"| {translator.text('report.deviations.status.inForce')} |\n"
    f"| 2 | {kind} | {noticed} | {translator.text('report.deviations.extent.trial')} | {hail} "
    f"| {translator.text('report.deviations.consequence.none')} | "
    + translator.text("report.deviations.status.withdrawn", date=translator.date(deviations[1].withdrawal.withdrawnOn),
                      by="Lead", reason="No hail here") + " |\n"
  ) in text
  excludedPlot = translator.text("report.reproducibility.excludedPlot", plot=str(plot), deviations="1")
  assert f"- {translator.text('report.reproducibility.excludedValues')}: Y: {excludedPlot}\n" in text
  assert f"| {translator.text('report.excluded.column.recorded')} | {translator.text('report.excluded.column.deviation')} |" in text
  assert f"| 1 ({kind}) |\n" in text
  none = buildReport(package, layout, complete, locale=locale)
  assert f"## {translator.text('report.heading.deviations')}\n\n{translator.text('report.deviations.none')}\n" in none
  assert f"- {translator.text('report.reproducibility.excludedValues')}: {translator.text('report.reproducibility.noneExcluded')}\n" in none


def testEveryKindExtentAndConsequenceHasItsWordsInEveryLocale():
  source = loadCatalog("en-US")
  named = (
    [f"report.deviations.kind.{kind.value}" for kind in DeviationKind]
    + [f"report.deviations.extent.{extent.value}" for extent in DeviationExtent]
    + [f"web.deviations.extent.{extent.value}" for extent in DeviationExtent]
    + [f"web.deviations.consequence.{consequence.value}" for consequence in AnalysisConsequence]
  )
  assert len(named) == 13
  for locale in availableLocales():
    catalog = loadCatalog(locale)
    for key in named:
      assert catalog.text(key).strip()
    if locale not in ("en-US", "en-GB"):
      same = [key for key in named if catalog.text(key) == source.text(key)]
      assert same == []
  assert translatorFor("ar").direction == "rtl"
  assert loadCatalog("en-GB").text("report.deviations.consequence.none") == "None: every value is analysed as recorded"


trialCode = "MISSING-1"


@pytest.fixture
def trial(newStore):
  workspace = Workspace.create(newStore("deviations"))
  package, layout, observations = seedRate()
  workspace.addDocument(
    TrialDocument(package=package, layout=layout.plots, observations=observations), standardStudy(workspace))
  return workspace, layout


def lostPlot(layout, cells=frozenset({("R100", 2)}), **facts) -> DeviationFacts:
  return factsFrom(stated(plotNumbers=sorted(plotOf(layout, treatment, block) for treatment, block in cells), **facts))


def testRecordingADeviationKeepsEveryValueAndEntersTheContentHash(trial):
  workspace, layout = trial
  before = workspace.contentHashFor(trialCode)
  values = workspace.loadObservations(trialCode)
  recorded = workspace.recordDeviation(trialCode, lostPlot(layout))
  assert recorded.number == 1 and recorded.inForce
  assert workspace.deviations(trialCode) == [recorded]
  assert workspace.loadObservations(trialCode) == values and len(values) == 24
  kept = next(o for o in workspace.loadObservations(trialCode) if o.plotNumber == plotOf(layout, "R100", 2))
  assert kept.value == registryDatasets()["gomezSeedRate"][2][("R100", 2)]
  afterRecording = workspace.contentHashFor(trialCode)
  assert afterRecording != before
  second = workspace.recordDeviation(trialCode, lostPlot(layout, {("R25", 1)}, consequence="none", excludedAssessmentCodes=[]))
  assert second.number == 2 and workspace.contentHashFor(trialCode) not in (before, afterRecording)
  assert workspace.verifyRoundTrip(trialCode).matches
  assert workspace.plotDeviations(trialCode) == {plotOf(layout, "R25", 1): [second], plotOf(layout, "R100", 2): [recorded]}
  assert workspace.excludedPlots(trialCode, "Y") == {plotOf(layout, "R100", 2): [recorded]}


def testTheAnalysisInAStoreTreatsExcludedPlotsAsMissingUnderTheTrialsPolicy(trial, newStore):
  workspace, layout = trial
  plot = plotOf(layout, "R100", 2)
  original = workspace.analyze(trialCode, "Y")
  workspace.recordDeviation(trialCode, lostPlot(layout))
  with pytest.raises(AnalysisError) as refused:
    workspace.analyze(trialCode, "Y")
  assert "analysis.missingPlots is 'refuse'" in str(refused.value)
  assert f"plot {plot} (treatment R100, block 2; excluded by deviation 1). Deviation 1 (plotLostOrDamaged): {hail}" in str(refused.value)
  twin = Workspace.create(newStore("twin"))
  package, twinLayout, short = seedRate({("R100", 2)})
  twin.addDocument(TrialDocument(package=package, layout=twinLayout.plots, observations=short), standardStudy(twin))
  for policy in handled:
    for store in (workspace, twin):
      store.setSetting(f"trial:{trialCode}", "analysis.missingPlots", policy)
    excluded, missing = workspace.analyze(trialCode, "Y"), twin.analyze(trialCode, "Y")
    assert withoutDeviations(excluded) == withoutDeviations(missing) and excluded != original
    assert [(by.number, by.description) for by in excluded.missingCells[0].excludedBy] == [(1, hail)]
    assert workspace.separateMeans(trialCode, "Y") == twin.separateMeans(trialCode, "Y")
    assert workspace.assessAssumptions(trialCode, "Y") == twin.assessAssumptions(trialCode, "Y")
  report = workspace.buildReport(trialCode)
  assert f"| {plot} | R100 | 2 | 4831 | 1 (Plot lost or damaged) |" in report
  assert f"- Input hash (SHA-256): {workspace.contentHashFor(trialCode)}\n" in report
  assert f"- Input hash (SHA-256): {twin.contentHashFor(trialCode)}\n" not in report


def testAWithdrawalRestoresTheOriginalAnalysisExactlyAndStaysInTheRecord(trial):
  workspace, layout = trial
  original = workspace.analyze(trialCode, "Y")
  originalReport = workspace.buildReport(trialCode)
  before = workspace.contentHashFor(trialCode)
  workspace.setSetting(f"trial:{trialCode}", "analysis.missingPlots", MissingPlotPolicy.leastSquares)
  leastSquares = workspace.analyze(trialCode, "Y")
  assert leastSquares.model_dump(exclude={"missingPlotPolicy"}) == original.model_dump(exclude={"missingPlotPolicy"})
  workspace.recordDeviation(trialCode, lostPlot(layout))
  excludedHash = workspace.contentHashFor(trialCode)
  assert workspace.analyze(trialCode, "Y") != leastSquares
  withdrawn = workspace.withdrawDeviation(trialCode, 1, withdrawalFrom(
    {"withdrawnOn": "2026-06-20", "withdrawnBy": "Trial lead", "reason": "The wrong plot was named"}))
  assert workspace.analyze(trialCode, "Y") == leastSquares
  assert workspace.excludedPlots(trialCode, "Y") == {} and workspace.plotDeviations(trialCode) == {}
  assert workspace.deviations(trialCode) == [withdrawn] and not withdrawn.inForce
  assert withdrawn.withdrawal == Withdrawal(withdrawnOn="2026-06-20", withdrawnBy="Trial lead", reason="The wrong plot was named")
  assert workspace.contentHashFor(trialCode) not in (before, excludedHash)
  workspace.clearSetting(f"trial:{trialCode}", "analysis.missingPlots")
  assert workspace.analyze(trialCode, "Y") == original
  restored = workspace.buildReport(trialCode)
  assert "| Withdrawn 06/20/2026 by Trial lead: The wrong plot was named |" in restored
  assert "- Values excluded by deviations: none\n" in restored

  def analysis(report):
    return report.split("## Assessment: ")[1].split("## Reproducibility")[0]

  assert analysis(restored) == analysis(originalReport) and "| Treatment | 5 |" in analysis(restored)


def maximalDeviations(layout) -> list[dict]:
  first, second = layout.plots[0].plotNumber, layout.plots[1].plotNumber
  applied = next(code for code in rates if code not in (layout.plots[0].treatmentCode, layout.plots[1].treatmentCode))
  return [
    {"kind": "treatmentMisapplied", "noticedOn": "2026-05-02", "noticedBy": "Sprayer operator",
     "description": "Boom overlap put the neighbouring treatment on two plots", "extent": "plots",
     "plotNumbers": [second, first], "applicationCode": "GS31", "appliedTreatmentCode": applied,
     "consequence": "valuesExcluded", "excludedAssessmentCodes": ["Y2", "Y"]},
    {"kind": "assessmentNotAsPlanned", "noticedOn": "2026-07-03", "noticedBy": "Assessor", "description": "Rated two days late",
     "extent": "blocks", "blocks": [4, 2], "assessmentCode": "Y2", "consequence": "valuesExcluded",
     "excludedFrom": "2026-07-01"},
    {"kind": "other", "noticedOn": "2026-04-01", "noticedBy": "Lead", "description": "Deer in the trial",
     "extent": "trial", "consequence": "none"},
  ]


def maximalDocument() -> TrialDocument:
  package, layout, observations = seedRate()
  data = package.model_dump(mode="json")
  data["applications"] = [{"applicationCode": "GS31", "timing": "BBCH 31"}]
  data["assessments"] = [{"assessmentCode": "Y", "ratingCode": "Y", "date": "2026-06-20"},
                         {"assessmentCode": "Y2", "ratingCode": "Y", "date": "2026-07-03"}]
  deviations = [facts | {"number": index + 1} for index, facts in enumerate(maximalDeviations(layout))]
  deviations[2]["withdrawal"] = {"withdrawnOn": "2026-04-03", "withdrawnBy": "Station head", "reason": "Outside the fence"}
  return TrialDocument.model_validate({
    "package": data, "layout": [plot.model_dump(mode="json") for plot in layout.plots],
    "observations": [observation.model_dump(mode="json") for observation in observations], "deviations": deviations,
  })


def testTheMaximalDeviationsSetEveryFact():
  populated: dict[str, bool] = {}
  for deviation in maximalDocument().deviations:
    for model in (deviation, deviation.withdrawal):
      if model is None:
        continue
      for name, field in type(model).model_fields.items():
        value = getattr(model, name)
        isSet = value is not None and value != [] and value != field.default
        populated[f"{type(model).__name__}.{name}"] = populated.get(f"{type(model).__name__}.{name}", False) or isSet
  assert len(populated) == 18 and sorted(name for name, isSet in populated.items() if not isSet) == []


def testEveryFactOfADeviationSurvivesTheStoreTheExchangeAndTheBundle(newStore, tmp_path):
  source = Workspace.create(newStore("source"))
  original = maximalDocument()
  source.addDocument(original, standardStudy(source))
  assert source.deviations(trialCode) == original.deviations
  assert source.deviations(trialCode)[0].plotNumbers == original.deviations[0].plotNumbers
  assert source.deviations(trialCode)[0].excludedAssessmentCodes == ["Y2", "Y"]
  assert source.deviations(trialCode)[1].blocks == [4, 2]
  assert source.contentHashFor(trialCode) == contentHash(original)
  assert source.verifyRoundTrip(trialCode).matches

  jsonPath = tmp_path / "trial.json"
  source.exportDocument(trialCode, str(jsonPath))
  exported = json.loads(jsonPath.read_text(encoding="utf-8"))["deviations"]
  assert [row["number"] for row in exported] == [1, 2, 3]
  assert exported[1]["excludedFrom"] == "2026-07-01" and exported[1]["noticedOn"] == "2026-07-03"
  assert exported[2]["withdrawal"] == {"withdrawnOn": "2026-04-03", "withdrawnBy": "Station head", "reason": "Outside the fence"}
  assert exported[0]["consequence"] == "valuesExcluded" and exported[2]["excludedFrom"] is None

  fromJson = Workspace.create(newStore("fromJson"))
  fromJson.importDocument(str(jsonPath), standardStudy(fromJson))
  fromBundle = Workspace.create(newStore("fromBundle"))
  fromBundle.addBundle(source.bundleFor(trialCode), standardStudy(fromBundle))
  for received in (fromJson, fromBundle):
    assert received.deviations(trialCode) == original.deviations
    assert received.contentHashFor(trialCode) == source.contentHashFor(trialCode)
    assert received.excludedPlots(trialCode, "Y") == source.excludedPlots(trialCode, "Y")
  assert sorted(source.excludedPlots(trialCode, "Y")) == sorted(original.deviations[0].plotNumbers)
  [added] = [event for event in fromJson.auditEvents() if event.action == "trial.add"]
  assert added.detail == {"place": standardPath, "values": 24, "deviations": 3}
  with sessionScope(source._engine) as session:
    assert contentHash(storedDocument(session, trialCode)) == source.contentHashFor(trialCode)


@pytest.mark.parametrize("deviation, fact, value", [
  (0, "kind", "other"), (0, "noticedOn", "2026-05-03"), (0, "noticedBy", "Someone else"), (0, "description", "Another story"),
  (0, "plotNumbers", None), (0, "applicationCode", None), (0, "appliedTreatmentCode", None),
  (0, "excludedAssessmentCodes", ["Y"]), (1, "blocks", [4]), (1, "assessmentCode", "Y"), (1, "excludedFrom", "2026-07-02"),
  (2, "extent", "blocks"), (2, "consequence", "valuesExcluded"), (2, "withdrawal.withdrawnOn", "2026-04-04"),
  (2, "withdrawal.withdrawnBy", "Lead"), (2, "withdrawal.reason", "Another reason"), (2, "withdrawal", None),
])
def testEveryFactOfADeviationEntersTheContentHash(deviation, fact, value):
  original = maximalDocument()
  data = original.model_dump(mode="json")
  changed = data["deviations"][deviation]
  if fact == "plotNumbers":
    changed["plotNumbers"] = changed["plotNumbers"][:1]
  elif fact == "appliedTreatmentCode":
    changed["appliedTreatmentCode"] = None
  elif fact == "extent":
    changed |= {"extent": "blocks", "blocks": [1]}
  elif fact == "consequence":
    changed |= {"consequence": "valuesExcluded", "excludedAssessmentCodes": ["Y"]}
  elif fact == "kind":
    changed |= {"kind": "other", "appliedTreatmentCode": None}
  elif fact.startswith("withdrawal."):
    changed["withdrawal"][fact.split(".")[1]] = value
  else:
    changed[fact] = value
  assert contentHash(TrialDocument.model_validate(data)) != contentHash(original)


def testTheOrderDeviationsAreListedInDoesNotChangeTheHash():
  original = maximalDocument()
  data = original.model_dump(mode="json")
  data["deviations"].reverse()
  assert contentHash(TrialDocument.model_validate(data)) == contentHash(original)
  assert len(contentHash(original)) == 64


def testAChangeIsKeptInTheAuditLogAndAWithdrawnDeviationIsNoLongerChanged(trial):
  workspace, layout = trial
  workspace.recordDeviation(trialCode, lostPlot(layout))
  plot, other = plotOf(layout, "R100", 2), plotOf(layout, "R50", 3)
  hashed = workspace.contentHashFor(trialCode)
  with pytest.raises(DeviationError, match=f"deviation 1 of trial '{trialCode}' already says exactly that"):
    workspace.changeDeviation(trialCode, 1, lostPlot(layout))
  changed = workspace.changeDeviation(trialCode, 1, lostPlot(layout, {("R50", 3)}, description="Hail, on the next plot"))
  assert changed.number == 1 and workspace.deviations(trialCode) == [changed] and changed.plotNumbers == [other]
  assert workspace.contentHashFor(trialCode) != hashed
  workspace.withdrawDeviation(trialCode, 1, withdrawalFrom(
    {"withdrawnOn": "2026-06-21", "withdrawnBy": "Lead", "reason": "No hail damage after all"}))
  for refusedAgain in (
    lambda: workspace.changeDeviation(trialCode, 1, lostPlot(layout)),
    lambda: workspace.withdrawDeviation(trialCode, 1, withdrawalFrom(
      {"withdrawnOn": "2026-06-22", "withdrawnBy": "Lead", "reason": "Again"})),
  ):
    with pytest.raises(DeviationError, match="deviation 1 of trial 'MISSING-1' was withdrawn on 2026-06-21 and is no longer changed"):
      refusedAgain()
  for unknown in (lambda: workspace.changeDeviation(trialCode, 2, lostPlot(layout)),
                  lambda: workspace.withdrawDeviation(trialCode, 7, withdrawalFrom(
                    {"withdrawnOn": "2026-06-22", "withdrawnBy": "Lead", "reason": "None such"}))):
    with pytest.raises(NotFoundError, match=r"trial 'MISSING-1' has no deviation [27]"):
      unknown()
  events = [(event.action, event.scope, event.detail) for event in reversed(workspace.auditEvents())
            if event.action.startswith("deviation.")]
  assert [action for action, _, _ in events] == ["deviation.record", "deviation.change", "deviation.withdraw"]
  assert {scope for _, scope, _ in events} == {f"trial:{trialCode}"}
  assert events[0][2]["deviation"] == {
    "number": 1, "kind": "plotLostOrDamaged", "noticedOn": "2026-06-09", "noticedBy": "Field lead", "description": hail,
    "extent": "plots", "blocks": [], "plotNumbers": [plot], "applicationCode": None, "assessmentCode": None,
    "appliedTreatmentCode": None, "consequence": "valuesExcluded", "excludedFrom": None,
    "excludedAssessmentCodes": ["Y"], "withdrawal": None,
  }
  assert events[1][2] == {
    "number": 1, "before": {"description": hail, "plotNumbers": [plot]},
    "after": {"description": "Hail, on the next plot", "plotNumbers": [other]},
  }
  assert events[2][2] == {
    "number": 1, "consequence": "valuesExcluded",
    "withdrawal": {"withdrawnOn": "2026-06-21", "withdrawnBy": "Lead", "reason": "No hail damage after all"},
  }


def testADeviationThatDoesNotFitTheTrialIsRefusedAndNothingIsSaved(trial):
  workspace, layout = trial
  before = workspace.contentHashFor(trialCode)
  for facts, refusal in (
    (stated(plotNumbers=[9999]), r"deviation 1: plots \[9999\] are not in the trial's layout"),
    (stated(excludedAssessmentCodes=["SEV"]), r"deviation 1: assessment\(s\) \['SEV'\] are not declared in the trial"),
    (stated(extent="blocks", blocks=[5], plotNumbers=[]), r"deviation 1: blocks \[5\] are not blocks of the trial"),
  ):
    with pytest.raises(DeviationError, match=refusal):
      workspace.recordDeviation(trialCode, factsFrom(facts))
  workspace.recordDeviation(trialCode, lostPlot(layout))
  with pytest.raises(DeviationError, match="was noticed on 2026-06-09 and cannot have been withdrawn before, on 2026-06-01"):
    workspace.withdrawDeviation(trialCode, 1, withdrawalFrom({"withdrawnOn": "2026-06-01", "withdrawnBy": "Lead", "reason": "Too early"}))
  with pytest.raises(DeviationError, match=r"deviation 1: plots \[9999\] are not in the trial's layout"):
    workspace.changeDeviation(trialCode, 1, factsFrom(stated(plotNumbers=[9999])))
  assert len(workspace.deviations(trialCode)) == 1 and workspace.deviations(trialCode)[0].inForce
  assert workspace.contentHashFor(trialCode) != before
  assert [event.action for event in workspace.auditEvents() if event.action.startswith("deviation.")] == ["deviation.record"]
  with pytest.raises(NotFoundError, match="trial 'NOPE' not found"):
    workspace.deviations("NOPE")


def testRecordingChangingAndWithdrawingTakeThePermissionToEditTheRecord(trial):
  workspace, layout = trial
  password = "correct horse battery"
  for userName, role in (("vera", "viewer"), ("cole", "dataCollector"), ("anna", "analyst"), ("mara", "trialManager")):
    workspace.createAccount(userName, userName.title(), None, password)
    workspace.assignRole(RoleAssignment(roleCode=role, scope=f"trial:{trialCode}", userName=userName))
  workspace.createAccount("nell", "Nell", None, password)

  def acting(userName):
    _, token = workspace.signIn(userName, password, "web")
    return workspace.actingAs(workspace.actorForSession(token, "web"))

  workspace.recordDeviation(trialCode, lostPlot(layout))
  withdrawal = withdrawalFrom({"withdrawnOn": "2026-06-21", "withdrawnBy": "Lead", "reason": "Recorded twice"})
  for userName in ("vera", "cole", "anna"):
    person = acting(userName)
    assert [deviation.number for deviation in person.deviations(trialCode)] == [1]
    for attempt in (
      lambda: person.recordDeviation(trialCode, lostPlot(layout, {("R25", 1)})),
      lambda: person.changeDeviation(trialCode, 1, lostPlot(layout, {("R25", 1)})),
      lambda: person.withdrawDeviation(trialCode, 1, withdrawal),
    ):
      with pytest.raises(NotPermitted, match=f"{userName} may not editRecord at trial:{trialCode}"):
        attempt()
  with pytest.raises(NotFoundError, match=f"trial '{trialCode}' not found"):
    acting("nell").deviations(trialCode)
  mara = acting("mara")
  second = mara.recordDeviation(trialCode, lostPlot(layout, {("R25", 1)}))
  mara.changeDeviation(trialCode, 2, lostPlot(layout, {("R25", 2)}))
  mara.withdrawDeviation(trialCode, 2, withdrawal)
  assert second.number == 2 and [deviation.inForce for deviation in workspace.deviations(trialCode)] == [True, False]
  assert [(event.actorName, event.surface, event.action) for event in reversed(workspace.auditEvents())
          if event.action.startswith("deviation.")] == [
    (None, "library", "deviation.record"), ("mara", "web", "deviation.record"), ("mara", "web", "deviation.change"),
    ("mara", "web", "deviation.withdraw")]


def testDeletingATrialRemovesItsDeviationsAndTheTrialCanBeAddedAgain(trial):
  workspace, layout = trial
  workspace.recordDeviation(trialCode, lostPlot(layout))
  workspace.deleteTrial(trialCode)
  package, again, observations = seedRate()
  workspace.addDocument(TrialDocument(package=package, layout=again.plots, observations=observations), standardPath)
  assert workspace.deviations(trialCode) == []


def testTheObservationsFileSaysWhichValuesADeviationExcludesAndKeepsThemAll(trial, tmp_path):
  workspace, layout = trial
  plot, other = plotOf(layout, "R100", 2), plotOf(layout, "R25", 1)
  workspace.recordDeviation(trialCode, lostPlot(layout))
  workspace.recordDeviation(trialCode, lostPlot(layout, {("R100", 2), ("R25", 1)}, description="Flooded"))
  workspace.recordDeviation(trialCode, lostPlot(layout, {("R50", 1)}, consequence="none", excludedAssessmentCodes=[]))
  path = tmp_path / "observations.csv"
  workspace.exportObservationsCsv(trialCode, str(path))
  with path.open(newline="", encoding="utf-8") as handle:
    rows = list(csv.DictReader(handle))
  assert len(rows) == 24 and all(row["value"] != "" for row in rows)
  assert {int(row["plotNumber"]): row["excludedBy"] for row in rows if row["excludedBy"]} == {plot: "1 2", other: "2"}
  assert float(next(row for row in rows if int(row["plotNumber"]) == plot)["value"]) == 4831.0


def testTheObservationsFileIsRefusedWhereAnExclusionCannotBeTold(trial, tmp_path):
  workspace, layout = trial
  workspace.recordDeviation(trialCode, lostPlot(layout, excludedFrom="2026-06-10", excludedAssessmentCodes=[]))
  with pytest.raises(ExchangeError, match="the observations cannot be written with what excludes them: assessment 'Y' has no date"):
    workspace.exportObservationsCsv(trialCode, str(tmp_path / "observations.csv"))
  with pytest.raises(DeviationError, match="assessment 'Y' has no date, and deviation 1 excludes values"):
    workspace.excludedPlots(trialCode, "Y")
  workspace.exportDocument(trialCode, str(tmp_path / "trial.json"))
  assert json.loads((tmp_path / "trial.json").read_text(encoding="utf-8"))["deviations"][0]["excludedFrom"] == "2026-06-10"


def testTheFieldBookFileNamesTheDeviationsInForceOnEachPlot(trial, tmp_path):
  workspace, layout = trial
  plot = plotOf(layout, "R100", 2)
  workspace.recordDeviation(trialCode, lostPlot(layout))
  workspace.recordDeviation(trialCode, factsFrom(stated(
    extent="blocks", blocks=[2], plotNumbers=[], consequence="none", excludedAssessmentCodes=[])))
  workspace.recordDeviation(trialCode, lostPlot(layout, {("R25", 1)}))
  workspace.withdrawDeviation(trialCode, 3, withdrawalFrom({"withdrawnOn": "2026-06-21", "withdrawnBy": "Lead", "reason": "Not lost"}))
  workspace.exportFieldBook(trialCode, str(tmp_path / "field.csv"), str(tmp_path / "traits.trt"))
  with (tmp_path / "field.csv").open(newline="", encoding="utf-8") as handle:
    rows = list(csv.DictReader(handle))
  assert len(rows) == 24
  marked = {int(row["plotNumber"]): row["deviations"] for row in rows if row["deviations"]}
  assert marked == {number: ("1 2" if number == plot else "2") for number in (p.plotNumber for p in layout.plots if p.block == 2)}
