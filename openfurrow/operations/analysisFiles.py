# SPDX-License-Identifier: Apache-2.0
"""The facade's exports for other statistics programs."""

from __future__ import annotations

import secrets

from openfurrow.i18n import sourceLocale, translatorFor
from openfurrow.interop.analysisFiles import analysisFiles, trialWorkbook
from openfurrow.settings import jsonValue


class AnalysisFileOperations:
  def analysisFiles(self, trialCode: str) -> bytes:
    """The trial's data and scripts for R, SAS and Excel, in a zip archive, by the trial's analysis settings."""
    trial = self._analysed(trialCode)
    return analysisFiles(self._documentOf(trial), {one.key: jsonValue(one.key, one.value) for one in trial.settings.effective})

  def wordReport(self, trialCode: str, locale: str = sourceLocale) -> bytes:
    """The trial's report as a Word file, its charts among the text."""
    from openfurrow.reports.rendering import reportInWord
    return reportInWord(self.buildReportWithCharts(trialCode, secrets.token_hex(12), locale), translatorFor(locale))

  def trialWorkbook(self, trialCode: str) -> bytes:
    """The trial as an Excel workbook."""
    return trialWorkbook(self._documentFor(trialCode))
