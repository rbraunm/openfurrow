# SPDX-License-Identifier: Apache-2.0
"""The facade's exports for other statistics programs."""

from __future__ import annotations

from openfurrow.interop.analysisFiles import analysisFiles, trialWorkbook
from openfurrow.settings import jsonValue


class AnalysisFileOperations:
  def analysisFiles(self, trialCode: str) -> bytes:
    """The trial's data and scripts for R, SAS and Excel, in a zip archive, by the trial's analysis settings."""
    trial = self._analysed(trialCode)
    return analysisFiles(self._documentOf(trial), {one.key: jsonValue(one.key, one.value) for one in trial.settings.effective})

  def trialWorkbook(self, trialCode: str) -> bytes:
    """The trial as an Excel workbook."""
    return trialWorkbook(self._documentFor(trialCode))
