# SPDX-License-Identifier: Apache-2.0
"""Keeping analyses: the facade's operations on a trial's analysis runs."""

from __future__ import annotations

import json

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from openfurrow.analysis import BlockEffects, CorrelationTables, CountModel, DoseResponse, QuantalLink, RankTests, SpatialMethod
from openfurrow.analysisRuns import AnalysisRun, RunCheck, RunError, computeResults, differencesBetween, environment, hashOf, written
from openfurrow.exchange import CarriedRun
from openfurrow.i18n import sourceLocale
from openfurrow.identity.model import Permission
from openfurrow.reports.report import ReportWithCharts, buildReport, buildReportWithCharts
from openfurrow.schema.document import TrialDocument, canonicalBytes, canonicalText, contentHash
from openfurrow.schema.layout import TrialLayout
from openfurrow.settings import EffectiveSetting, definitionFor, jsonValue
from openfurrow.store.repository import takeWriteLock
from openfurrow.store.database import AnalysisRunRow, NotFoundError
from openfurrow.store.tasks import aware, stored
from openfurrow.version import softwareVersion


def _run(row: AnalysisRunRow) -> AnalysisRun:
  return AnalysisRun(
    trialCode=row.trialCode, number=row.number, keptAt=aware(row.keptAt), actorKind=row.actorKind, actorName=row.actorName,
    note=row.note, published=row.published, contentHash=row.contentHash, runHash=row.runHash, softwareVersion=row.softwareVersion,
    environment=json.loads(row.environmentJSON), settings=json.loads(row.settingsJSON))


def _rowOf(session: Session, trialCode: str, number: int) -> AnalysisRunRow:
  row = session.get(AnalysisRunRow, (trialCode, number))
  if row is None:
    raise NotFoundError(f"trial '{trialCode}' keeps no analysis run {number}")
  return row


class AnalysisRunOperations:
  """What `Workspace` does with analyses that are kept."""

  def keepAnalysis(self, trialCode: str, note: str = "") -> AnalysisRun:
    """Keep the trial's analysis as it comes out now, under the next number: inputs, settings, software, results and report."""
    scope = f"trial:{trialCode}"
    trial = self._analysed(trialCode)
    document = self._documentOf(trial)
    settings = [{"key": one.key, "value": jsonValue(one.key, one.value), "source": one.source} for one in trial.settings.effective]
    resultsJSON = written(computeResults(document, {one["key"]: one["value"] for one in settings}))
    if resultsJSON == "{}":
      raise RunError(f"trial '{trialCode}' has no numeric assessment to analyse")
    report = buildReport(trial.package, trial.layout, trial.observations, **self._reportOptions(trial, sourceLocale))
    held = contentHash(document)
    with self._acting(Permission.keepAnalyses, scope) as session:
      takeWriteLock(session, trialCode)
      number = (session.execute(select(func.max(AnalysisRunRow.number)).where(AnalysisRunRow.trialCode == trialCode)).scalar() or 0) + 1
      row = AnalysisRunRow(
        trialCode=trialCode, number=number, keptAt=stored(self._clock()), actorKind=self.actor.kind.value, actorName=self.actor.name,
        note=note.strip(), published=False, contentHash=held, runHash=hashOf(held, settings, softwareVersion, resultsJSON),
        softwareVersion=softwareVersion, environmentJSON=written(environment()), settingsJSON=written(settings),
        documentJSON=canonicalBytes(document).decode("utf-8"), resultsJSON=resultsJSON, reportMarkdown=report)
      session.add(row)
      session.flush()
      self._audit(session, "analysis.keep", scope, {"number": number, "runHash": row.runHash, "contentHash": held, "note": row.note})
      return _run(row)

  def analysisRuns(self, trialCode: str) -> list[AnalysisRun]:
    """The trial's kept runs, the latest first."""
    with self._acting(Permission.view, f"trial:{trialCode}") as session:
      return [_run(row) for row in session.execute(
        select(AnalysisRunRow).where(AnalysisRunRow.trialCode == trialCode).order_by(AnalysisRunRow.number.desc())).scalars().all()]

  def analysisRun(self, trialCode: str, number: int) -> AnalysisRun:
    with self._acting(Permission.view, f"trial:{trialCode}") as session:
      return _run(_rowOf(session, trialCode, number))

  def keptReport(self, trialCode: str, number: int) -> str:
    """The Markdown report of a kept run, exactly as it was when it was kept."""
    with self._acting(Permission.view, f"trial:{trialCode}") as session:
      return _rowOf(session, trialCode, number).reportMarkdown

  @staticmethod
  def _carriedRuns(session: Session, trialCode: str) -> list[CarriedRun]:
    return [
      CarriedRun(run=_run(row), document=json.loads(row.documentJSON), results=json.loads(row.resultsJSON), report=row.reportMarkdown)
      for row in session.execute(
        select(AnalysisRunRow).where(AnalysisRunRow.trialCode == trialCode).order_by(AnalysisRunRow.number)).scalars().all()]

  @staticmethod
  def _restoreRuns(session: Session, trialCode: str, carried: list[CarriedRun]) -> None:
    for one in carried:
      run = one.run
      session.add(AnalysisRunRow(
        trialCode=trialCode, number=run.number, keptAt=stored(run.keptAt), actorKind=run.actorKind, actorName=run.actorName,
        note=run.note, published=run.published, contentHash=run.contentHash, runHash=run.runHash,
        softwareVersion=run.softwareVersion, environmentJSON=written(run.environment), settingsJSON=written(run.settings),
        documentJSON=canonicalText(one.document), resultsJSON=written(one.results), reportMarkdown=one.report))
    session.flush()

  def _held(self, trialCode: str, number: int) -> tuple[AnalysisRun, TrialDocument, dict]:
    with self._acting(Permission.view, f"trial:{trialCode}") as session:
      row = _rowOf(session, trialCode, number)
      return _run(row), TrialDocument.model_validate_json(row.documentJSON), json.loads(row.resultsJSON)

  def reproduceAnalysis(self, trialCode: str, number: int) -> RunCheck:
    """Compute a kept run again from what was kept with it, whatever the trial and its settings are now."""
    run, document, results = self._held(trialCode, number)
    now = json.loads(written(computeResults(document, {one["key"]: one["value"] for one in run.settings})))
    differences = differencesBetween(results, now)
    return RunCheck(number=number, matches=not differences, differences=differences, keptWith=run.softwareVersion, computedWith=softwareVersion)

  def keptReportWithCharts(self, trialCode: str, number: int, marker: str, locale: str = sourceLocale) -> ReportWithCharts:
    """A kept run's report in the reader's language, computed again from what was kept with it."""
    run, document, _ = self._held(trialCode, number)
    layout = TrialLayout.forPackage(document.package, document.layout, document.checkPlots)
    effective = [EffectiveSetting(key=one["key"], value=definitionFor(one["key"]).adapter.validate_python(one["value"]), source=one["source"])
                 for one in run.settings]
    values = {one.key: one.value for one in effective}
    return buildReportWithCharts(
      document.package, layout, document.observations, marker, significanceLevel=values["analysis.significanceLevel"],
      meanComparison=values["analysis.meanComparison"], locale=locale, settingsUsed=effective,
      missingPlots=values["analysis.missingPlots"], deviations=document.deviations, blocks=values.get("analysis.blocks", BlockEffects.fixed),
      rankTests=values.get("analysis.rankTests", RankTests.ordinal),
      correlations=values.get("analysis.correlations", CorrelationTables.none), doseResponse=values.get("analysis.doseResponse", DoseResponse.none), countModels=values.get("analysis.countModels", CountModel.none), quantalCurve=values.get("analysis.quantalCurve", QuantalLink.none), spatial=values.get("analysis.spatial", SpatialMethod.none),
      otherUnits=values.get("report.otherUnits", False))

  def publishAnalysis(self, trialCode: str, number: int, published: bool) -> AnalysisRun:
    """Mark a kept run as the published one, or take the mark away; one run of a trial carries it at a time."""
    scope = f"trial:{trialCode}"
    with self._acting(Permission.manageTrials, scope) as session:
      chosen = _rowOf(session, trialCode, number)
      for row in session.execute(select(AnalysisRunRow).where(AnalysisRunRow.trialCode == trialCode)).scalars().all():
        row.published = published and row is chosen
      session.flush()
      self._audit(session, "analysis.publish", scope, {"number": number, "published": published})
      return _run(chosen)
