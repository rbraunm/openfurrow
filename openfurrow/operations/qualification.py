# SPDX-License-Identifier: Apache-2.0
"""The facade's operations on qualifying the installation, and the record of each qualification."""

from __future__ import annotations

import datetime
import tempfile
from pathlib import Path

from sqlalchemy import select

from openfurrow.health import Level
from openfurrow.identity.model import Permission
from openfurrow.qualification import QualificationReport, installationFacts, qualificationChecks
from openfurrow.store.database import NotFoundError, QualificationRunRow, StoreVersionRow
from openfurrow.store.tasks import aware, stored
from openfurrow.validation.cases import runCases


class QualificationOperations:
  def _lastQualification(self, session) -> tuple[str, str, datetime.datetime] | None:
    row = session.execute(select(QualificationRunRow).order_by(QualificationRunRow.runID.desc()).limit(1)).scalars().first()
    return None if row is None else (row.softwareVersion, row.filesDigest, aware(row.ranAt))

  def qualifyInstallation(self, certificateFile: str | None = None) -> QualificationReport:
    """Run the installation and operational checks, and keep the result as the facility's record of them."""
    with self._acting(Permission.manageTasks, "server") as session:
      before = self._lastQualification(session)
    outcomes = runCases()
    figures = [one for outcome in outcomes for one in outcome.figures]
    roundTrip = self._demonstrationRoundTrip()
    health = self.health(certificateFile)
    with self._acting(Permission.manageTasks, "server") as session:
      storeAt = session.execute(select(StoreVersionRow.version)).scalar_one()
      checks = qualificationChecks(
        storeAt, before, (sum(one.agrees for one in figures), len(figures), len(outcomes)), roundTrip, health)
      report = installationFacts(self._clock(), storeAt, checks)
      session.add(QualificationRunRow(
        ranAt=stored(report.at), softwareVersion=report.softwareVersion, filesDigest=report.filesDigest,
        verdict=report.verdict.value, reportJSON=report.model_dump_json(), ranByKind=self.actor.kind.value,
        ranByName=self.actor.name))
      session.flush()
      self._audit(session, "qualification.run", "server", {
        "verdict": report.verdict.value, "filesDigest": report.filesDigest, "softwareVersion": report.softwareVersion,
        "failed": [check.name for check in report.checks if check.level is Level.failed]})
      return report

  def _demonstrationRoundTrip(self) -> tuple[bool, str, str]:
    """A trial of this build written out and read back: the hashes agree, or the installation does not keep data whole."""
    from openfurrow import Workspace
    from openfurrow.demonstration import addDemonstration

    with tempfile.TemporaryDirectory() as directory:
      aside = Workspace.create(str(Path(directory) / "qualification.db"), actor=self.actor)
      try:
        check = aside.verifyRoundTrip(addDemonstration(aside))
      finally:
        aside.close()
    return check.matches, check.storedHash, check.roundTripHash

  def qualifications(self, limit: int = 50) -> list[QualificationReport]:
    """The qualifications kept, the latest first."""
    with self._acting(Permission.manageTasks, "server") as session:
      rows = session.execute(select(QualificationRunRow).order_by(QualificationRunRow.runID.desc()).limit(limit)).scalars().all()
      return [QualificationReport.model_validate_json(row.reportJSON) for row in rows]

  def qualification(self, runID: int) -> QualificationReport:
    with self._acting(Permission.manageTasks, "server") as session:
      row = session.get(QualificationRunRow, runID)
      if row is None:
        raise NotFoundError(f"there is no qualification {runID}")
      return QualificationReport.model_validate_json(row.reportJSON)
