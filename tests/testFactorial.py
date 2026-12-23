# SPDX-License-Identifier: Apache-2.0
"""Two-factor treatments in randomized complete blocks."""

import csv
import math

import pytest
from pydantic import ValidationError

from openfurrow.analysis import MeanComparison
from openfurrow import ImportProfile, TrialPackage, Workspace, schemaVersion
from openfurrow.analysis import AnalysisError, analyzeFactorial, analyzeRcbd, separateFactorialMeans
from openfurrow.design import generateLayout
from openfurrow.reports import buildReport
from openfurrow.schema.observation import Observation
from openfurrow.validation import dataFolder
from storeHelpers import standardStudy

varieties = ["V1", "V2", "V3"]
nitrogen = ["N0", "N1", "N2", "N3", "N4"]


def packageDict():
  return {
    "schemaVersion": schemaVersion,
    "trial": {"trialCode": "GOMEZ-3.3", "title": "Rice variety by nitrogen", "crop": "Rice",
              "season": "1984", "site": "IRRI", "objective": "Gomez and Gomez Table 3.3"},
    "factors": [
      {"factorCode": "V", "name": "Variety", "levels": [{"levelCode": v, "name": v} for v in varieties]},
      {"factorCode": "N", "name": "Nitrogen", "levels": [{"levelCode": n, "name": n} for n in nitrogen]},
    ],
    "treatments": [{"treatmentCode": f"{v}{n}", "name": f"{v} {n}", "factorLevels": {"V": v, "N": n}}
                   for v in varieties for n in nitrogen],
    "design": {"designType": "rcbd", "replications": 4, "randomizationMethod": "sha256FisherYates1",
               "randomizationSeed": 33},
    "ratings": [{"ratingCode": "Y", "name": "Grain yield", "dataType": "numeric", "unit": "t/ha"}],
    "assessments": [{"assessmentCode": "Y", "ratingCode": "Y"}],
  }


def gomezInputs():
  package = TrialPackage.model_validate(packageDict())
  layout = generateLayout(package)
  with (dataFolder / "gomezFactorial.csv").open(encoding="utf-8") as handle:
    yields = {(row["variety"] + row["nitrogen"], int(row["replication"])): float(row["yield"])
              for row in csv.DictReader(handle)}
  observations = [Observation(plotNumber=p.plotNumber, assessmentCode="Y", value=yields[(p.treatmentCode, p.block)])
                  for p in layout.plots]
  return package, layout, observations


def namedRows(result) -> dict:
  return {" x ".join(row.factors) or row.source: row for row in result.table}


def testMatchesGomezToItsPrintedPrecision():
  package, layout, observations = gomezInputs()
  result = analyzeFactorial("Y", package, layout, observations)
  rows = namedRows(result)
  # The book subtracts its correction factor rounded to 1,474.014 (exactly 1,474.0135), so each
  # sum of squares it works out as "sum of squares of totals less C.F." is short by the same
  # amount; the interaction and the error it then takes as differences of those printed figures.
  shortfall = 1474.014 - sum(o.value for o in observations) ** 2 / 60
  treatment = {row.source: row for row in analyzeRcbd("Y", package, layout, observations).table}["treatment"]
  book = {source: rows[source].sumOfSquares - shortfall for source in ("block", "V", "N", "total")}
  book["treatment"] = treatment.sumOfSquares - shortfall
  book = {source: round(value, 3) for source, value in book.items()}
  book["V x N"] = round(book["treatment"] - book["V"] - book["N"], 3)
  book["error"] = round(book["total"] - book["block"] - book["treatment"], 3)
  assert book == {"block": 2.599, "V": 1.052, "N": 41.234, "treatment": 44.578,
                  "V x N": 2.292, "error": 6.353, "total": 53.530}
  assert {source: row.degreesOfFreedom for source, row in rows.items()} == {
    "block": 3, "V": 2, "N": 4, "V x N": 8, "error": 42, "total": 59,
  }
  # The book divides mean squares cut to three decimals (0.526 / 0.151, 10.308 / 0.151,
  # 0.286 / 0.151); the error mean square alone, 0.15126 cut to 0.151, moves an F by 0.2 %.
  for source, printedF in (("V", 3.48), ("N", 68.26), ("V x N", 1.89)):
    assert abs(rows[source].fStatistic - printedF) / printedF < 0.005, source
  assert round(rows["block"].fStatistic, 2) == 5.73


def testTreatmentLineIsTheSumOfItsParts():
  package, layout, observations = gomezInputs()
  plain = {row.source: row for row in analyzeRcbd("Y", package, layout, observations).table}
  parts = namedRows(analyzeFactorial("Y", package, layout, observations))
  assert round(plain["treatment"].sumOfSquares, 3) == 44.578
  assert plain["treatment"].sumOfSquares == pytest.approx(
    parts["V"].sumOfSquares + parts["N"].sumOfSquares + parts["V x N"].sumOfSquares, rel=1e-12)
  assert plain["error"].sumOfSquares == pytest.approx(parts["error"].sumOfSquares, rel=1e-12)


def testAgreesWithStatsmodels():
  pandas = pytest.importorskip("pandas")
  formula = pytest.importorskip("statsmodels.formula.api")
  anova = pytest.importorskip("statsmodels.stats.anova")
  package, layout, observations = gomezInputs()
  levels = {t.treatmentCode: t.factorLevels for t in package.treatments}
  where = {p.plotNumber: (p.block, p.treatmentCode) for p in layout.plots}
  frame = pandas.DataFrame([{"rep": where[o.plotNumber][0], "V": levels[where[o.plotNumber][1]]["V"],
                             "N": levels[where[o.plotNumber][1]]["N"], "y": o.value} for o in observations])
  table = anova.anova_lm(formula.ols("y ~ C(rep) + C(V) * C(N)", data=frame).fit(), typ=1)
  rows = namedRows(analyzeFactorial("Y", package, layout, observations))
  for source, term in (("block", "C(rep)"), ("V", "C(V)"), ("N", "C(N)"),
                       ("V x N", "C(V):C(N)"), ("error", "Residual")):
    assert rows[source].sumOfSquares == pytest.approx(table.loc[term, "sum_sq"], rel=1e-9), source
  for source, term in (("V", "C(V)"), ("N", "C(N)"), ("V x N", "C(V):C(N)")):
    assert rows[source].pValue == pytest.approx(table.loc[term, "PR(>F)"], rel=1e-6), source


def testEachFactorIsSeparatedOnTheOneError():
  scipyStats = pytest.importorskip("scipy.stats")
  result = analyzeFactorial("Y", *gomezInputs())
  nitrogenSeparation = separateFactorialMeans(result, "N")
  assert nitrogenSeparation.criticalDifference == pytest.approx(
    scipyStats.t.ppf(0.975, 42) * math.sqrt(2 * result.errorMeanSquare / 12), rel=1e-9)
  # Nitrogen totals in the book: 41.800 for N0 up to 69.560 for N4, over 12 plots each.
  assert nitrogenSeparation.groups[0].levelCode == "N4" and nitrogenSeparation.groups[0].mean == pytest.approx(69.560 / 12)
  assert nitrogenSeparation.groups[-1].levelCode == "N0" and nitrogenSeparation.groups[-1].mean == pytest.approx(41.800 / 12)
  variety = separateFactorialMeans(result, "V")
  assert variety.factorSignificant
  with pytest.raises(AnalysisError, match="'X' is not a factor of this trial"):
    separateFactorialMeans(result, "X")


def testReportSplitsTheTreatmentLine():
  report = buildReport(*gomezInputs())
  assert "### Factorial analysis" in report
  assert (
    "| Block | 3 | 2.5998 | 0.8666 | 5.73 | 0.0022 |\n"
    "| Variety | 2 | 1.0528 | 0.5264 | 3.48 | 0.0400 |\n"
    "| Nitrogen | 4 | 41.2347 | 10.3087 | 68.15 | < 0.0001 |\n"
    "| Variety \u00d7 Nitrogen | 8 | 2.2907 | 0.2863 | 1.89 | 0.0867 |\n"
    "| Error | 42 | 6.3528 | 0.1513 | - | - |\n"
  ) in report
  assert "### Means of Variety" in report and "### Means of Nitrogen" in report
  assert "| V | N0 | N1 | N2 | N3 | N4 |" in report
  assert "| Treatment | 14 |" in report


def testWorkspaceSeparatesAFactorOfAFactorialTrial(tmp_path, newStore):
  workspace = Workspace.create(newStore("trials"))
  package, _, observations = gomezInputs()
  workspace.addPackage(package, standardStudy(workspace))
  path = tmp_path / "y.csv"
  path.write_text("plotNumber,assessmentCode,value\n" + "".join(f"{o.plotNumber},Y,{o.value}\n" for o in observations),
                  encoding="utf-8")
  workspace.importObservations("GOMEZ-3.3", str(path), ImportProfile())
  assert workspace.separateFactorMeans("GOMEZ-3.3", "Y", "N").groups[0].levelCode == "N4"
  assert round(workspace.analyzeFactorial("GOMEZ-3.3", "Y").errorMeanSquare, 3) == 0.151


def rejected(data):
  with pytest.raises(ValidationError) as excInfo:
    TrialPackage.model_validate(data)
  return " | ".join(error["msg"] for error in excInfo.value.errors())


def testMoreThanFourFactorsAreRefused():
  data = packageDict()
  data["factors"] += [{"factorCode": code, "name": code, "levels": [{"levelCode": "a", "name": "a"}, {"levelCode": "b", "name": "b"}]}
                      for code in ("P", "S", "T")]
  assert "a factorial trial has two to 4 factors, got ['V', 'N', 'P', 'S', 'T']" in rejected(data)


def testMissingCombinationIsRefused():
  data = packageDict()
  data["treatments"] = data["treatments"][1:]
  assert "absent [('V1', 'N0')]" in rejected(data)


def testFactorLevelsWithoutFactorsAreRefused(validPackageDict):
  validPackageDict["treatments"][0]["factorLevels"] = {"N": "N0"}
  assert "a treatment states factor levels, but the trial declares no factors" in rejected(validPackageDict)


def testFactorialCombinationsUseTheOneError():
  scipyStats = pytest.importorskip("scipy.stats")
  from openfurrow.analysis import factorialInteractionComparisons
  result = analyzeFactorial("Y", *gomezInputs())
  comparisons = factorialInteractionComparisons(result, "V", "N")
  expected = scipyStats.t.ppf(0.975, 42) * math.sqrt(2 * result.errorMeanSquare / 4)
  assert comparisons.secondWithinFirst.difference == pytest.approx(expected, rel=1e-9)
  assert comparisons.firstWithinSecond.model_dump() == pytest.approx(comparisons.secondWithinFirst.model_dump(), rel=1e-14)
  assert not comparisons.interactionSignificant
  report = buildReport(*gomezInputs())
  assert "No letters: the Variety × Nitrogen interaction is not significant" in report
  assert "| V1 | 3.124 | 4.724 | 4.460 | 5.717 | 5.823 |" in report
  unprotected = buildReport(*gomezInputs(), meanComparison=MeanComparison.lsd)
  assert "Letters in a row compare the Nitrogen levels at that Variety level, by Fisher's LSD." in unprotected


def testTheAPIAnswersTheFactorialTableAndAFactorsMeans(newStore, tmp_path):
  """A program that asks the API gets what a reader of the report sees."""
  from openfurrow.service import createApp
  location = newStore("factorialApi")
  workspace = Workspace.create(location)
  package, layout, observations = gomezInputs()
  workspace.addPackage(package, standardStudy(workspace))
  path = tmp_path / "values.csv"
  path.write_text("plotNumber,assessmentCode,value" + chr(10) + "".join(
    f"{one.plotNumber},Y,{one.value}" + chr(10) for one in observations), encoding="utf-8")
  workspace.importObservations(package.trial.trialCode, str(path), ImportProfile())
  client = createApp(location).test_client()
  code = package.trial.trialCode
  table = client.get(f"/api/v1/trials/{code}/factorial/Y").get_json()
  assert [" x ".join(row["factors"]) or row["source"] for row in table["table"]] == [
    one for one in (" x ".join(row.factors) or row.source for row in analyzeFactorial("Y", package, layout, observations).table)]
  nitrogen = client.get(f"/api/v1/trials/{code}/factors/Y/N").get_json()
  assert [group["levelCode"] for group in nitrogen["groups"]][0] == "N4"
  assert nitrogen["groups"][0]["mean"] == pytest.approx(69.560 / 12)
  missing = client.get(f"/api/v1/trials/{code}/factors/Y/X")
  assert missing.status_code == 400 and "'X' is not a factor of this trial" in missing.get_json()["error"]
  workspace.close()
