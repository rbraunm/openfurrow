# SPDX-License-Identifier: Apache-2.0
"""Waller and Duncan's k-ratio test: agricolae's critical values and its sweet potato example, and the double integral the test is defined by."""

import math

import numpy
import pytest
from scipy.optimize import brentq
from scipy.special import ndtr

from analysisDocuments import codes, documentOf, kinds
from openfurrow.analysis import AnalysisError, MeanComparison, analyzeTreatments, separateMeans
from openfurrow.analysis.randomBlocks import BlockEffects
from openfurrow.analysis.wallerDuncan import ratioFor, wallerDuncanValue
from openfurrow.interop.analysisFiles import PlotTable, rScript, sasProgram
from openfurrow.reports import buildReport
from openfurrow.schema import Observation, TrialLayout

# Yield of sweet potato by virus (CIP), the data set sweetpotato of agricolae 1.3.
sweetPotato = {"cc": [28.5, 21.7, 23.0], "fc": [14.9, 10.6, 13.1], "ff": [41.8, 39.2, 28.0], "oo": [38.2, 40.4, 32.1]}
waller = MeanComparison.wallerDuncan


@pytest.mark.parametrize("ratio, treatmentDf, errorDf, f, expected", [
  (100, 2, 8, 30, 2.193), (100, 3, 8, 17.345, 2.236), (100, 5, 24, 2.5, 2.411), (50, 10, 40, 4, 1.804), (500, 4, 20, 6, 2.870), (100, 20, 60, 3, 2.219), (100, 2, 3, 5, 3.119), (100, 14, 42, 1.5, 2.967)])
def testTheCriticalValuesAreAgricolaes(ratio, treatmentDf, errorDf, f, expected):
  assert wallerDuncanValue(float(ratio), treatmentDf, errorDf, float(f)) == pytest.approx(expected, abs=5.1e-4)


@pytest.mark.parametrize("ratio, treatmentDf, errorDf, f", [(100, 1, 10, 8.0), (100, 3, 8, 17.345), (100, 1, 4, 0.0), (500, 1, 30, 12.0)])
def testTheCriticalValueSolvesTheIntegralItIsDefinedBy(ratio, treatmentDf, errorDf, f):
  """The gain and the loss summed over a grid of both unknown variances. For two treatments agricolae's own integration is off in the second decimal, so this decides."""
  root = numpy.linspace(0, math.sqrt(80 / treatmentDf), 1201)
  y, logVariance = root ** 2, numpy.linspace(-6, 80 / (errorDf + treatmentDf) + 6, 1601)
  share, spread, freedom = -numpy.expm1(-y), errorDf + treatmentDf * f * numpy.exp(-y), errorDf + treatmentDf
  weight = numpy.exp((numpy.log(numpy.maximum(2 * root, 1e-300)) - treatmentDf / 2 * y)[:, None] - freedom / 2 * logVariance - spread[:, None] * numpy.exp(-logVariance) / 2 + freedom / 2)
  size = numpy.sqrt(share)[:, None] * numpy.exp(logVariance / 2) * weight

  def gainOverLoss(value):
    z = numpy.sqrt(share)[:, None] * value * numpy.exp(-logVariance / 2)
    density = numpy.exp(-z * z / 2) / math.sqrt(2 * math.pi)
    return (size * (density + z * ndtr(z))).sum() / (size * (density - z * ndtr(-z))).sum()

  assert wallerDuncanValue(float(ratio), treatmentDf, errorDf, f) == pytest.approx(brentq(lambda value: gainOverLoss(value) - ratio, 1, 8, xtol=1e-9), abs=1e-6)


def testTheSweetPotatoesOfAgricolae():
  document = documentOf({"designType": "crd", "replications": 3}, treatments=[{"treatmentCode": code, "name": code} for code in sweetPotato])
  given = {code: list(values) for code, values in sweetPotato.items()}
  observations = [Observation(plotNumber=plot.plotNumber, assessmentCode="YIELD", value=given[plot.treatmentCode].pop(0)) for plot in document.layout]
  result = separateMeans(analyzeTreatments("YIELD", document.package, TrialLayout.forPackage(document.package, document.layout, []), observations), 0.05, waller)
  assert result.criticalDifference == pytest.approx(8.657906, abs=2e-3)
  assert [(one.treatmentCode, one.group) for one in result.groups] == [("oo", "a"), ("ff", "a"), ("cc", "b"), ("fc", "c")]


def testItAsksForLessWhereTheTreatmentsDifferMore():
  values = [wallerDuncanValue(100.0, 6, 30, f) for f in (0.5, 1.0, 2.0, 4.0, 10.0, 100.0)]
  assert values == sorted(values, reverse=True) and values[-1] < 1.9 < 2.9 < values[0]


def testAnAlphaWithoutARatioIsRefusedAndTheReportSaysWhy():
  assert [ratioFor(alpha) for alpha in (0.1, 0.05, 0.01)] == [50, 100, 500]
  with pytest.raises(AnalysisError, match="only alpha 0.1, 0.05, 0.01"):
    ratioFor(0.02)
  document = kinds["blocks"]()
  held = (document.package, TrialLayout.forPackage(document.package, document.layout, []), document.observations)
  assert "only alpha 0.1, 0.05, 0.01 have a k" in buildReport(*held, significanceLevel=0.02, meanComparison=waller)
  text = buildReport(*held, meanComparison=waller, blocks=BlockEffects.random)
  assert "Waller and Duncan's k-ratio test (alpha = 0.05)" in text and "- Waller and Duncan's least difference (for alpha = 0.05): " in text


def testFactorsKeepTheProtectedLSDAndTheScriptsNameTheTest():
  factorial = kinds["two factors"]()
  assert "protected LSD" in buildReport(factorial.package, TrialLayout.forPackage(factorial.package, factorial.layout, []), factorial.observations, meanComparison=waller).replace("Protected", "protected")
  settings = {"analysis.significanceLevel": 0.01, "analysis.meanComparison": "wallerDuncan", "analysis.missingPlots": "refuse"}
  table = PlotTable(documentOf({"designType": "rcbd", "replications": 4}, treatments=codes))
  assert "waller kratio=500" in sasProgram(table, settings) and 'waller.test(fit, "treatment", K = 500)' in rScript(table, settings)
