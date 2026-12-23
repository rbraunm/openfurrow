# SPDX-License-Identifier: Apache-2.0
"""The facade's exports for other statistics programs."""

from __future__ import annotations

import re
import secrets

from openfurrow.i18n import sourceLocale, translatorFor
from openfurrow.interop.analysisFiles import analysisFiles, trialWorkbook
from openfurrow.interop.dataset import DatasetFacts, datasetArchive, withoutNames
from openfurrow.interop.miappe import miappeOf, miappeWorkbook
from openfurrow.settings import jsonValue


class AnalysisFileOperations:
  def analysisFiles(self, trialCode: str) -> bytes:
    """The trial's data and scripts for R, SAS and Excel, in a zip archive, by the trial's analysis settings."""
    trial = self._analysed(trialCode)
    return analysisFiles(self._documentOf(trial), {one.key: jsonValue(one.key, one.value) for one in trial.settings.effective})

  def wordReport(self, trialCode: str, locale: str = sourceLocale) -> bytes:
    """The trial's report as a Word file, its charts among the text, on the sheet the setting report.paperSize names."""
    from openfurrow.reports.rendering import reportInWord
    built = self.buildReportWithCharts(trialCode, secrets.token_hex(12), locale)
    return reportInWord(built, translatorFor(locale), self._analysed(trialCode).settings.paperSize)

  def dataset(self, trialCode: str, facts: DatasetFacts) -> bytes:
    """The trial as a dataset to publish: tables, dictionary, methods, licence and checksums, without the names of people."""
    from openfurrow.reports.rendering import reportInWord
    from openfurrow.reports.report import buildReportWithCharts
    trial = self._analysed(trialCode)
    document = self._documentOf(trial)
    nameless = withoutNames(document)
    options = self._reportOptions(trial, sourceLocale) | {
      "deviations": nameless.deviations, "plotNotes": nameless.plotNotes, "samples": nameless.samples,
      "submissions": nameless.submissions, "attachments": (), "protocolDifferences": None}
    built = buildReportWithCharts(nameless.package, trial.layout, trial.observations, secrets.token_hex(12), **options)
    markdown = re.sub(rf"^{built.marker}\d+\n\n?", "", built.markdown, flags=re.M)
    settings = {one.key: jsonValue(one.key, one.value) for one in trial.settings.effective}
    return datasetArchive(document, settings, facts, markdown, reportInWord(built, translatorFor(sourceLocale)))

  def miappe(self, trialCode: str) -> bytes:
    """The trial after MIAPPE 1.2, as a workbook with the sheets of its template."""
    return miappeWorkbook(miappeOf(self._documentFor(trialCode), closedOn=self.closedOn(trialCode)))

  def trialWorkbook(self, trialCode: str) -> bytes:
    """The trial as an Excel workbook."""
    return trialWorkbook(self._documentFor(trialCode))
