# SPDX-License-Identifier: Apache-2.0
"""One rating taken several times: against car 3.1's Anova of repeated measures in R 4.6, and the area under the curve worked out by hand."""

import datetime
import math

import pytest

from analysisDocuments import documentOf
from openfurrow.analysis import AnalysisError, OverTimeResult, analyzeOverTime, analyzeRcbd, analyzeSplitPlot, areaCode, areaUnderCurve, separateMeans, seriesOf
from openfurrow.analysis.missingPlots import MissingPlotPolicy
from openfurrow.reports.report import buildReport
from openfurrow.schema import Observation, TrialLayout
from openfurrow.service import createApp
from openfurrow.workspace import Workspace
from storeHelpers import standardStudy

leastSquares = MissingPlotPolicy.leastSquares
treatments = [{"treatmentCode": f"T{index}", "name": f"Treatment {index}"} for index in range(1, 6)]


def value(block, treatment, time):
  b, t, k = block, treatment, time
  return round(10 + 3 * t + 2 * b + (k - 1) * (4 - 0.6 * t) + 1.5 * math.sin(7 * b * t + 3 * k) + 0.8 * k * math.cos(5 * b + 11 * t), 2)


def trial(design=None, days=(0, 7, 14, 28), dated=True, gone=(), **rating):
  """Five treatments in four blocks, rated four times; `gone` are the plots, as (block, treatment), whose second rating is missing."""
  first = datetime.date(2026, 5, 4)
  document = documentOf(
    design or {"designType": "rcbd", "replications": 4}, treatments=treatments, without=range(10 ** 6),
    ratings=[{"ratingCode": "SEV", "name": "Severity", "dataType": "numeric", "unit": "%"} | rating, {"ratingCode": "STAND", "name": "Stand", "dataType": "numeric"}],
    assessments=[{"assessmentCode": "STAND", "ratingCode": "STAND"}] + [
      {"assessmentCode": f"SEV{index}", "ratingCode": "SEV", "timing": f"{day} DAT"} | ({"date": (first + datetime.timedelta(days=day)).isoformat()} if dated else {})
      for index, day in reversed(list(enumerate(days, start=1)))])
  number = {}
  for plot in document.layout:
    number.setdefault(plot.treatmentCode, []).append(plot.plotNumber)
  where = {plot.plotNumber: (plot.block if document.package.design.designType.value != "crd" else number[plot.treatmentCode].index(plot.plotNumber) + 1, int(plot.treatmentCode[1:]))
           for plot in document.layout}
  observations = [Observation(plotNumber=plot, assessmentCode=f"SEV{time}", value=value(*where[plot], time))
                  for plot in where for time in range(1, len(days) + 1) if not (time == 2 and where[plot] in gone)]
  return document.package, TrialLayout.forPackage(document.package, document.layout, []), observations


def lines(result):
  return {row.source: row for row in result.table}


def agrees(result, epsilon, reference):
  assert result.epsilons == {"timeError": pytest.approx(epsilon, abs=1e-10)}
  found = lines(result)
  for source, (squares, freedom, p, adjusted) in reference.items():
    row = found[source]
    assert (row.sumOfSquares, row.degreesOfFreedom) == (pytest.approx(squares, rel=1e-9), freedom), source
    assert row.pValue == (None if p is None else pytest.approx(p, rel=1e-7)) and row.adjustedPValue == (None if adjusted is None else pytest.approx(adjusted, rel=1e-7)), source


def testInBlocksItIsCarsTable():
  result = analyzeOverTime("SEV", *trial())
  assert result.assessmentCodes == ["SEV1", "SEV2", "SEV3", "SEV4"]
  agrees(result, 0.503124806539, {
    "block": (516.27705375, 3, None, None), "treatment": (653.3583625, 4, 3.50625926417e-04, None), "plotError": (161.3450775, 12, None, None),
    "time": (544.18495375, 3, 3.91882480921e-14, 4.15598354311e-08), "blockByTime": (6.60573125, 9, None, None),
    "treatmentByTime": (111.7149275, 12, 4.1994513047e-03, 2.8443051595e-02), "timeError": (107.9715125, 36, None, None)})
  assert result.treatments[1].means == pytest.approx([sum(value(block, 2, time) for block in range(1, 5)) / 4 for time in range(1, 5)])


def testWithoutBlocksToo():
  agrees(analyzeOverTime("SEV", *trial({"designType": "crd", "replications": 4})), 0.507953240758, {
    "treatment": (653.3583625, 4, 2.96153566456e-02, None), "plotError": (677.62213125, 15, None, None), "time": (544.18495375, 3, 4.02197399699e-17, 9.95918233879e-10),
    "treatmentByTime": (111.7149275, 12, 7.36603899883e-04, 1.05622923572e-02), "timeError": (114.57724375, 45, None, None)})


def testAPlotWithoutEveryRatingIsLeftOutWhereTheSettingAllowsIt():
  held = trial(gone=[(1, 2), (3, 3), (3, 4)])
  with pytest.raises(AnalysisError, match="counts over time only with every rating.*treatment T2, block 1.*treatment T3, block 3"):
    analyzeOverTime("SEV", *held)
  result = analyzeOverTime("SEV", *held, leastSquares)
  assert result.plotCount == 17 and len(result.leftOutPlots) == 3
  agrees(result, 0.45667570189, {
    "block": (465.8504913561, 3, None, None), "treatment": (651.4536696895, 4, 1.15656701938e-03, None), "plotError": (121.4003357272, 9, None, None),
    "time": (445.5349703189, 3, 6.43695132024e-11, 5.20905384415e-06), "blockByTime": (7.4942285967, 9, None, None),
    "treatmentByTime": (114.0077435967, 12, 7.86569969802e-03, 4.86665908248e-02), "timeError": (84.1509859866, 27, None, None)})


def testInALatinSquareRowsAndColumnsAreTakenOutBetweenAndWithinPlots():
  """Two ratings leave one difference: over time is then the square's analysis of the differences, and between plots that of the means."""
  from openfurrow.analysis import analyzeTreatments
  package, layout, observations = trial({"designType": "latinSquare", "replications": 5}, days=(0, 7))
  found = lines(analyzeOverTime("SEV", package, layout, observations))
  at = {(one.plotNumber, one.assessmentCode): one.value for one in observations}
  derived = lambda combine: [Observation(plotNumber=plot.plotNumber, assessmentCode="STAND", value=combine(at[plot.plotNumber, "SEV1"], at[plot.plotNumber, "SEV2"])) for plot in layout.plots]
  between, within = (({row.source: row for row in analyzeTreatments("STAND", package, layout, derived(combine)).table}) for combine in (lambda a, b: a + b, lambda a, b: b - a))
  for source, own in (("block", "row"), ("column", "column"), ("treatment", "treatment"), ("plotError", "error")):
    assert found[source].sumOfSquares == pytest.approx(between[own].sumOfSquares / 2, rel=1e-9)
  for source, own in (("blockByTime", "row"), ("columnByTime", "column"), ("treatmentByTime", "treatment"), ("timeError", "error")):
    assert found[source].sumOfSquares == pytest.approx(within[own].sumOfSquares / 2, rel=1e-9)
  assert found["treatmentByTime"].adjustedPValue == pytest.approx(within["treatment"].pValue) and found["treatment"].pValue == pytest.approx(between["treatment"].pValue)


def testTheAreaUnderTheCurveIsAnalysedLikeAnyRating():
  package, layout, observations = trial(gone=[(1, 2)])
  derived, areas = areaUnderCurve("SEV", package, layout, observations)
  assert derived.ratings[0].unit == "% x d" and len(areas) == 19
  plot = next(plot for plot in layout.plots if (plot.block, plot.treatmentCode) == (2, "T5"))
  first, second, third, fourth = (value(2, 5, time) for time in range(1, 5))
  assert next(one.value for one in areas if one.plotNumber == plot.plotNumber) == pytest.approx(7 * (first + second) / 2 + 7 * (second + third) / 2 + 14 * (third + fourth) / 2)
  result = analyzeRcbd(areaCode("SEV"), derived, layout, areas, leastSquares)
  assert result.errorDegreesOfFreedom == 11 and separateMeans(result).groups[0].treatmentCode == "T5"
  with pytest.raises(AnalysisError, match="needs the day of every rating; assessment\\(s\\) SEV4"):
    areaUnderCurve("SEV", *trial(dated=False))
  with pytest.raises(AnalysisError, match="twice on one day"):
    areaUnderCurve("SEV", *trial(days=(0, 7, 7, 28)))


def testOnlyRatingsTakenTwiceSoFarAreASeries():
  package, _, observations = trial(dated=False)
  assert [one.assessmentCode for one in seriesOf(package, observations)["SEV"]] == ["SEV4", "SEV3", "SEV2", "SEV1"], "without days, the order of the record holds"
  assert list(seriesOf(package, observations)) == ["SEV"] and seriesOf(package, [one for one in observations if one.assessmentCode == "SEV1"]) == {}
  with pytest.raises(AnalysisError, match="'STAND' has not been taken twice"):
    analyzeOverTime("STAND", *trial())


def strataTrial(designType, without=()):
  """Two main-plot and three subplot levels in five blocks, rated four times."""
  document = documentOf({"designType": designType, "replications": 5, "mainPlotFactor": "N", "subPlotFactor": "V"}, factors={"N": ["N0", "N1"], "V": ["V1", "V2", "V3"]}, without=range(10 ** 6),
                        ratings=[{"ratingCode": "SEV", "name": "Severity", "dataType": "numeric"}],
                        assessments=[{"assessmentCode": f"SEV{time}", "ratingCode": "SEV", "date": f"2026-05-0{time}"} for time in (1, 2, 3, 4)])
  place = {treatment.treatmentCode: index for index, treatment in enumerate(document.package.treatments, start=1)}
  observations = [Observation(plotNumber=plot.plotNumber, assessmentCode=f"SEV{time}", value=value(plot.block, place[plot.treatmentCode], time))
                  for plot in document.layout for time in (1, 2, 3, 4) if (plot.block, plot.treatmentCode, time) not in without]
  return document.package, TrialLayout.forPackage(document.package, document.layout, []), observations


# From R 4.6: aov with Error(mp + plot + mp:time), and Greenhouse and Geisser's epsilon by car 3.1 on the plots' values and on the main plots' means.
splitPlotTable = {
  "mainPlot": (1193.095203, 1, 355.68848, 4.655e-05, None), "mainPlotError": (13.417305, 4, None, None, None), "subPlot": (353.829712, 2, 12.83318, 0.0004728, None),
  "interaction": (0.066732, 2, 0.00242, 0.9975830, None), "subPlotError": (220.571757, 16, None, None, None), "time": (583.999350, 3, 148.17534, 9.5631e-10, 3.10150249668e-05),
  "blockByTime": (5.906058, 12, None, None, None), "mainPlotByTime": (139.551670, 3, 35.40777, 3.0644e-06, 1.16708417492e-03), "mainPlotErrorByTime": (15.765088, 12, None, None, None),
  "subPlotByTime": (53.970755, 6, 2.54278, 0.0321931, 8.39681927785e-02), "interactionByTime": (1.405575, 6, 0.06622, 0.9987510, 9.73544032166e-01), "subPlotErrorByTime": (169.800603, 48, None, None, None)}
stripPlotTable = {
  "subPlotByTime": (53.970755, 6, 4.6079, 0.0030186, 1.33323875798e-02), "subPlotErrorByTime": (46.850587, 24, None, None, None), "interactionByTime": (1.405575, 6, 0.04573, 0.99952, 9.75626976634e-01),
  "interactionErrorByTime": (122.950017, 24, None, None, None), "mainPlotByTime": (139.551670, 3, 35.40777, 3.0644e-06, 1.16708417492e-03), "time": (583.999350, 3, None, None, None)}


@pytest.mark.parametrize("designType, epsilons, reference", [
  ("splitPlot", {"mainPlotErrorByTime": 0.445154640861, "subPlotErrorByTime": 0.474865875779}, splitPlotTable),
  ("stripPlot", {"mainPlotErrorByTime": 0.445154640861, "subPlotErrorByTime": 0.630233826674, "interactionErrorByTime": 0.417011911847}, stripPlotTable)])
def testASplitAndAStripPlotTestEachLineOnItsOwnError(designType, epsilons, reference):
  result = analyzeOverTime("SEV", *strataTrial(designType))
  assert result.epsilons == pytest.approx(epsilons, abs=1e-10)
  found = lines(result)
  for source, (squares, freedom, statistic, p, adjusted) in reference.items():
    row = found[source]
    assert (row.sumOfSquares, row.degreesOfFreedom) == (pytest.approx(squares, abs=2e-6), freedom), source
    assert (row.fStatistic, row.pValue) == ((None, None) if p is None else (pytest.approx(statistic, abs=2e-5 if statistic > 1 else 6e-6), pytest.approx(p, rel=2e-4))), source
    assert row.adjustedPValue == (None if adjusted is None else pytest.approx(adjusted, rel=1e-9)), source


def testTheStrataOfOneDayAreThoseOfTheRatingsTogether():
  """The lines between plots are the split plot's own analysis of the sum over the ratings, divided by the root of their number."""
  package, layout, observations = strataTrial("splitPlot")
  sums = {}
  for one in observations:
    sums[one.plotNumber] = sums.get(one.plotNumber, 0.0) + one.value / 2
  together = analyzeSplitPlot("SEV1", package, layout, [Observation(plotNumber=number, assessmentCode="SEV1", value=total) for number, total in sums.items()])
  found = lines(analyzeOverTime("SEV", package, layout, observations))
  for row in together.table:
    if row.source != "total":
      assert (found[row.source].sumOfSquares, found[row.source].pValue) == (pytest.approx(row.sumOfSquares), pytest.approx(row.pValue)), row.source


def testAStrataTrialNeedsEveryRatingAndTheReportNamesItsLines():
  package, layout, observations = strataTrial("stripPlot", without={(2, "N0V1", 3)})
  gone = next(plot.plotNumber for plot in layout.plots if (plot.block, plot.treatmentCode) == (2, "N0V1"))
  with pytest.raises(AnalysisError, match=rf"needs every plot with every rating; plots \[{gone}\] lack some"):
    analyzeOverTime("SEV", package, layout, observations, leastSquares)
  report = buildReport(*strataTrial("splitPlot"))
  part = report[report.index("## Over time: Severity"):]
  assert "| Factor N x time | 3 | 139.5517 |" in part and "| Main-plot error (a) x time | 12 | 15.7651 |" in part and "epsilon: Main-plot error (a) x time 0.445; Subplot error (b) x time 0.475" in part
  assert "Severity, area under the curve" in part and "Time itself has no test here" not in part
  strips = buildReport(*strataTrial("stripPlot"), locale="es")
  assert "El tiempo en sí no tiene prueba aquí" in strips and "report." not in strips


def testTheReportTheKeptAnalysisAndTheAPIHaveIt(newStore):
  package, layout, observations = trial(transform="sqrt")
  report = buildReport(package, layout, observations)
  part = report[report.index("## Over time: Severity"):]
  assert "| Treatment | 0 DAT | 7 DAT | 14 DAT | 28 DAT | P" not in part and "| Treatment | 0 DAT | 7 DAT | 14 DAT | 28 DAT |" in part
  result = analyzeOverTime("SEV", package, layout, observations)
  assert f"| Treatment 1 | {result.treatments[0].means[0] ** 2:.3f} |" in part and "Analyzed on the square-root scale" in part
  row = lines(result)["treatmentByTime"]
  assert f"| Treatment x time | 12 | {row.sumOfSquares:.4f} | {row.meanSquare:.4f} | {row.fStatistic:.2f} | {row.pValue:.4f} | {row.adjustedPValue:.4f} |" in part
  assert "## Assessment: Severity, area under the curve (SEV:area)" in part and f"epsilon = {result.epsilons['timeError']:.3f}" in part
  assert "Over time" not in buildReport(package, layout, observations, sections=("results", "deviations", "reproducibility"))

  path = newStore("overTime")
  workspace = Workspace.create(path)
  workspace.addPackage(package, standardStudy(workspace))
  for time in range(1, 5):
    workspace.recordValues("KIT-1", f"SEV{time}", [one for one in observations if one.assessmentCode == f"SEV{time}"])
  client = createApp(path).test_client()
  served = client.get("/api/v1/trials/KIT-1/over-time/SEV").get_json()
  assert OverTimeResult.model_validate(served).table[2].source == "plotError" and served["epsilons"] == pytest.approx(result.epsilons)
  assert workspace.reproduceAnalysis("KIT-1", workspace.keepAnalysis("KIT-1", "").number).matches
  assert client.get("/trials/KIT-1/report").get_data(as_text=True).count("<svg") >= 3
