# SPDX-License-Identifier: Apache-2.0
"""The facade's analysis of several trials together."""

from __future__ import annotations

from openfurrow.analysis import CombinedResult, Environments, StabilityResult, TrialInputs, analyzeAcrossTrials, analyzeStability
from openfurrow.i18n import sourceLocale
from openfurrow.reports.acrossTrials import buildCombinedReport
from openfurrow.reports.report import ReportWithCharts


class AcrossTrialsOperations:
  def _inputsOf(self, trialCodes: list[str]) -> list[TrialInputs]:
    held = [self._analysed(code) for code in trialCodes]
    return [TrialInputs(trial.package, trial.layout, trial.observations, trial.deviations) for trial in held]

  def analyzeAcrossTrials(self, trialCodes: list[str], assessmentCode: str, environments: Environments = Environments.random) -> CombinedResult:
    """One assessment of several trials analysed together, by the server's analysis settings."""
    settings = self._analysisDefaults()
    return analyzeAcrossTrials(assessmentCode, self._inputsOf(trialCodes), environments, settings["missingPlots"], settings["significanceLevel"])

  def stabilityAcrossTrials(self, trialCodes: list[str], assessmentCode: str, environments: Environments = Environments.random) -> StabilityResult:
    """How each treatment of several trials answers the environment, by the server's analysis settings."""
    settings = self._analysisDefaults()
    result = analyzeAcrossTrials(assessmentCode, self._inputsOf(trialCodes), environments, settings["missingPlots"], settings["significanceLevel"])
    held = {row.source: row for row in result.anova.table}
    return analyzeStability(
      assessmentCode, [mean.treatmentCode for mean in result.anova.treatmentMeans], [one.trialCode for one in result.trials],
      [one.means for one in result.trials], [one.replications for one in result.trials], held["error"].meanSquare, held["error"].degreesOfFreedom,
      held["treatmentByEnvironment"].sumOfSquares, settings["significanceLevel"])

  def _analysisDefaults(self) -> dict:
    held = {setting.key: setting.value for setting in self.effectiveSettings("server")}
    return {name: held[f"analysis.{name}"] for name in ("significanceLevel", "meanComparison", "missingPlots", "stability")}

  def reportAcrossTrials(self, trialCodes: list[str], assessmentCode: str, environments: Environments = Environments.random,
                         locale: str = sourceLocale, marker: str | None = None) -> ReportWithCharts:
    """The report of an assessment over several trials; with `marker`, a line where each chart goes."""
    settings, trials = self._analysisDefaults(), self._inputsOf(trialCodes)
    result = analyzeAcrossTrials(assessmentCode, trials, environments, settings["missingPlots"], settings["significanceLevel"])
    return buildCombinedReport(result, trials, settings["significanceLevel"], settings["meanComparison"], locale, marker, settings["stability"])
