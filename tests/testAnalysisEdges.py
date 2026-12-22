# SPDX-License-Identifier: Apache-2.0
"""Where an analysis meets the limits of its figures: a zero mean, a transformed scale, a tiny alpha, one moment's data."""

import math

import numpy
import pytest
from sqlalchemy.orm import Session

from openfurrow import Observation, TrialPackage, Workspace, schemaVersion
from openfurrow.analysis import MeanComparison, analyzeRcbd
from openfurrow.analysis.diagnostics import shapiroWilk, shapiroWilkMaximum, shapiroWilkResiduals
from openfurrow.design import generateLayout
from openfurrow.reports import buildReport
from openfurrow.store.database import TrialRow, readSnapshot
from storeHelpers import standardStudy


def trial(values, transform="none", **design):
  package = TrialPackage.model_validate({
    "schemaVersion": schemaVersion,
    "trial": {"trialCode": "EDGE", "title": "Edges", "crop": "Wheat", "season": "2026", "site": "S", "objective": "O"},
    "treatments": [{"treatmentCode": code, "name": code} for code in ("A", "B", "C")],
    "design": {"designType": "rcbd", "replications": 3, "randomizationMethod": "sha256FisherYates1", "randomizationSeed": 4} | design,
    "ratings": [{"ratingCode": "Y", "name": "Change", "dataType": "numeric", "unit": "g", "transform": transform}],
    "assessments": [{"assessmentCode": "Y", "ratingCode": "Y"}],
  })
  layout = generateLayout(package)
  observations = [Observation(plotNumber=plot.plotNumber, assessmentCode="Y", value=values[(plot.treatmentCode, plot.block)])
                  for plot in layout.plots]
  return package, layout, observations


aroundZero = {("A", 1): -3.0, ("A", 2): -2.0, ("A", 3): -4.0, ("B", 1): 0.5, ("B", 2): -0.5, ("B", 3): 0.0,
              ("C", 1): 3.0, ("C", 2): 2.5, ("C", 3): 3.5}
counts = {key: 10.0 * (value + 5.0) for key, value in aroundZero.items()}


def testAGrandMeanOfZeroLeavesOnlyTheCVUndefined():
  package, layout, observations = trial(aroundZero)
  assert sum(o.value for o in observations) == 0.0
  result = analyzeRcbd("Y", package, layout, observations)
  assert result.coefficientOfVariation is None
  shifted = analyzeRcbd("Y", package, layout, [o.model_copy(update={"value": o.value + 100.0}) for o in observations])
  assert [row.pValue for row in result.table[:2]] == pytest.approx([row.pValue for row in shifted.table[:2]], rel=1e-9)
  assert "- Coefficient of variation: not defined, because the grand mean is zero" in buildReport(package, layout, observations)


def testATransformedGrandMeanKeepsItsScaleAndTheUnitGoesWithTheOriginal():
  package, layout, observations = trial(counts, "sqrt")
  report = buildReport(package, layout, observations)
  mean = sum(math.sqrt(value) for value in counts.values()) / 9
  assert f"- Grand mean (square-root scale): {mean:.3f}\n- Grand mean, back-transformed: {mean ** 2:.3f} (g)\n" in report
  assert "- Coefficient of variation (square-root scale): " in report


def testASmallSignificanceLevelIsPrintedAsGiven():
  report = buildReport(*trial(counts), significanceLevel=0.001)
  assert "(alpha = 0.001)" in report and "(alpha = 0.00)" not in report
  assert "(alpha = 0.05)" in buildReport(*trial(counts)) and "(alpha = 0.10)" in buildReport(*trial(counts), significanceLevel=0.1)


def testTheReportSaysWhatAnUnrandomizedBlockMeans():
  assert "Block 1 was not randomized: its plots stand in treatment order" in buildReport(*trial(counts, firstBlockInTreatmentOrder=True))
  assert "was not randomized" not in buildReport(*trial(counts))


def testShapiroWilkAtItsEdges():
  assert shapiroWilk([-1.0, 0.0, 1.0]) == pytest.approx((1.0, 1.0))
  tooMany = shapiroWilkResiduals(numpy.linspace(-1.0, 1.0, shapiroWilkMaximum + 1))
  assert not tooMany.computed and tooMany.notComputedDetail == {"count": shapiroWilkMaximum + 1, "maximum": shapiroWilkMaximum}
  scipyStats = pytest.importorskip("scipy.stats")
  sample = numpy.random.default_rng(3).normal(size=4999)
  w, p = shapiroWilk(sample.tolist())
  reference = scipyStats.shapiro(sample)
  assert w == pytest.approx(reference.statistic, abs=1e-6) and p == pytest.approx(reference.pvalue, abs=1e-3)


def testDunnettsReportNamesTheTestOfTheFactorLevels():
  from testFactorial import gomezInputs
  from testSplitPlot import gomezInputs as splitPlotInputs
  factorial = buildReport(*gomezInputs(), meanComparison=MeanComparison.dunnett)
  assert "- Method: RCBD ANOVA; Dunnett's test; factor levels by Fisher's Protected LSD (alpha = 0.05)" in factorial
  splitPlot = buildReport(*splitPlotInputs(), meanComparison=MeanComparison.dunnett)
  assert "Split-plot ANOVA; Fisher's Protected LSD on each factor's own error" in splitPlot


def testASnapshotDoesNotSeeWhatIsWrittenMeanwhile(newStore, validPackageDict):
  workspace = Workspace.create(newStore("snapshot"))
  package = TrialPackage.model_validate(validPackageDict)
  code = package.trial.trialCode
  workspace.addPackage(package, standardStudy(workspace))
  with readSnapshot(workspace._engine) as reading:
    before = reading.get(TrialRow, code).title
    if workspace._engine.dialect.name == "postgresql":
      with Session(workspace._engine) as writing:
        writing.get(TrialRow, code).title = "Written meanwhile"
        writing.commit()
      reading.expire_all()
      assert reading.get(TrialRow, code).title == before
    assert reading.connection().in_transaction()
