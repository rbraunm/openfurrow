# SPDX-License-Identifier: Apache-2.0
"""The published analyses an installation can compute for itself, and the document that says what was validated."""

from dataclasses import replace
from pathlib import Path

import pytest

from openfurrow.cli.main import main
from openfurrow.validation import cases, findRscript, runCases
from openfurrow.validation.cases import CaseOutcome, FigureOutcome
from openfurrow.validation.report import validationReport


@pytest.fixture(scope="module")
def outcomes():
  return runCases()


@pytest.mark.parametrize("index", range(len(cases)), ids=[case.title for case in cases])
def testEveryPrintedFigureIsReproduced(outcomes, index):
  assert [(one.figure.name, one.figure.printed, one.computed) for one in outcomes[index].figures if not one.agrees] == []


def testAFigureAgreesToTheLastDigitPrinted():
  figure = cases[0].figures[3]
  assert figure.printed == "5.28"
  assert [FigureOutcome(figure, computed).agrees for computed in (5.2751, 5.2849, 5.2749, 5.2851)] == [True, True, False, False]
  within = replace(figure, within=0.02, because="rounded")
  assert FigureOutcome(within, 5.299).agrees and not FigureOutcome(within, 5.301).agrees


def testEveryAllowanceIsExplained():
  allowed = [figure for case in cases for figure in case.figures if figure.within is not None]
  assert allowed and all(figure.because and figure.within <= max(1.0, 0.0051 * float(figure.printed)) for figure in allowed)


def testTheRepositorysDocumentIsWhatTheCodeComputes(outcomes):
  assert Path("VALIDATION.md").read_text(encoding="utf-8") == validationReport(outcomes)


def testAFigureThatDisagreesIsShown(outcomes):
  wrong = CaseOutcome(outcomes[0].case, [FigureOutcome(outcomes[0].figures[0].figure, 4000.0), *outcomes[0].figures[1:]])
  text = validationReport([wrong])
  assert "| blocks, sum of squares | 3969 | 4000.00 | **NO** |" in text and "6 of 7 published figures reproduced" in text


def testTheCommandComparesWithRWhereThereIsR(tmp_path, capsys):
  if findRscript() is None:
    pytest.skip("R is not on this machine")
  report = tmp_path / "validation.md"
  assert main(["validate", "--with-r", "--report", str(report)]) == 0
  said = capsys.readouterr().out
  withData = sum(case.document is not None for case in cases)
  assert "FAIL" not in said and said.count(" in R\t") == withData
  assert "## The same analyses in R" in report.read_text(encoding="utf-8") and "R version" in report.read_text(encoding="utf-8")
