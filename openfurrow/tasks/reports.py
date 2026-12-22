# SPDX-License-Identifier: Apache-2.0
"""The kinds `trialReports` and `auditSummary`: files written on a schedule and kept with the run that wrote them."""

from __future__ import annotations

import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from openfurrow.i18n import availableLocales, sourceLocale, translatorFor
from openfurrow.tasks.model import RunContext, TaskKind

wordType = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
mostTrials = 500


class _Written(BaseModel):
  model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

  format: Literal["docx", "md"] = Field(default="docx", description="docx for Word, md for Markdown.")
  locale: str = Field(default=sourceLocale, description="The language, e.g. en-US or es.")

  @field_validator("locale")
  @classmethod
  def aLocaleWeHave(cls, locale: str) -> str:
    if locale not in availableLocales():
      raise ValueError(f"'{locale}' is not one of the locales {availableLocales()}")
    return locale

  def file(self, name: str, markdown: str, word) -> tuple[str, str, bytes]:
    return (f"{name}.docx", wordType, word()) if self.format == "docx" else (f"{name}.md", "text/markdown", markdown.encode("utf-8"))


class TrialReportsParameters(_Written):
  trial: str | None = Field(default=None, min_length=1, description="The report of this trial.")
  place: str | None = Field(default=None, min_length=1, description="The reports of every trial in this place, given by its path.")
  onlyChanged: bool = Field(default=True, description="Leave out a trial whose report would say what the last one kept says.")

  @model_validator(mode="after")
  def oneOfThem(self) -> TrialReportsParameters:
    if (self.trial is None) == (self.place is None):
      raise ValueError("name a trial or a place")
    return self


class AuditSummaryParameters(_Written):
  days: int = Field(default=7, ge=1, le=366, description="How many days back it looks.")


def _trialReports(context: RunContext, parameters: TrialReportsParameters) -> str:
  workspace = context.workspace
  codes = [parameters.trial] if parameters.trial is not None else [code for code, _ in workspace.trialsIn(parameters.place)]
  if len(codes) > mostTrials:
    raise ValueError(f"'{parameters.place}' holds {len(codes)} trials; one run writes at most {mostTrials} reports")
  kept = 0
  for code in codes:
    markdown = workspace.buildReport(code, parameters.locale)
    name, mediaType, content = parameters.file(code, markdown, lambda: workspace.wordReport(code, parameters.locale))
    if workspace.keepRunFile(context.taskName, context.runID, name, mediaType, content, markdown, parameters.onlyChanged):
      context.logger.info("kept %s (%s bytes)", name, len(content))
      kept += 1
  return f"{kept} of {len(codes)} reports kept" + (f"; {len(codes) - kept} say what the last one said" if kept < len(codes) else "")


def _auditSummary(context: RunContext, parameters: AuditSummaryParameters) -> str:
  from openfurrow.reports.auditSummary import auditSummary
  from openfurrow.reports.rendering import reportInWord
  from openfurrow.reports.report import ReportWithCharts
  until = context.workspace.now()
  since = until - datetime.timedelta(days=parameters.days)
  translator = translatorFor(parameters.locale)
  events = context.workspace.auditEventsBetween(since, until)
  markdown = auditSummary(events, since, until, translator)
  name, mediaType, content = parameters.file(f"audit-{until:%Y-%m-%d}", markdown, lambda: reportInWord(ReportWithCharts(markdown, "none", []), translator))
  context.workspace.keepRunFile(context.taskName, context.runID, name, mediaType, content, markdown, False)
  return f"{len(events)} events of {parameters.days} days in {name}"


trialReports = TaskKind("trialReports", TrialReportsParameters, "30 5 * * 1", 3600, _trialReports)
auditSummaryKind = TaskKind("auditSummary", AuditSummaryParameters, "0 6 * * 1", 600, _auditSummary)
