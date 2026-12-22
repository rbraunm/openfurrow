# SPDX-License-Identifier: Apache-2.0
"""Whether this installation computes what published tables print: `openfurrow validate`."""

from openfurrow.validation.cases import Case, CaseOutcome, FigureOutcome, cases, dataFolder, runCases
from openfurrow.validation.withR import RComparison, compareWithR, findRscript

__all__ = ["Case", "CaseOutcome", "FigureOutcome", "RComparison", "cases", "compareWithR", "dataFolder", "findRscript", "runCases"]
