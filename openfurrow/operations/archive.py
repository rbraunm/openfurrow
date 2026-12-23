# SPDX-License-Identifier: Apache-2.0
"""The facade's operations on the archive: what is in it, what left it, and the index of it."""

from __future__ import annotations

from openfurrow.identity.model import Permission
from openfurrow.store import archive as kept
from openfurrow.store.archive import ArchivedTrial, ArchiveError, ArchiveRemoval, IndexEntry
from openfurrow.store.identity import permissionsAt


class ArchiveOperations:
  def archiveOf(self, trialCode: str) -> ArchivedTrial | None:
    """Where the trial is held in the archive, or None while it is not archived."""
    with self._acting(Permission.view, f"trial:{trialCode}") as session:
      return kept.archiveOf(session, trialCode)

  def archiveTrial(self, trialCode: str, rawDataAt: str, reportAt: str = "", alsoHeld: str = "") -> ArchivedTrial:
    """Take a closed trial into the archive; from then on nothing of its record changes until the archivist takes it out."""
    scope = f"trial:{trialCode}"
    with self._acting(Permission.manageArchive, scope) as session:
      held = kept.putInArchive(session, trialCode, rawDataAt, reportAt, alsoHeld, self.actor, self._clock())
      self._audit(session, "archive.put", scope, {
        "rawDataAt": held.rawDataAt, "reportAt": held.reportAt, "alsoHeld": held.alsoHeld})
      return held

  def takeOutOfArchive(self, trialCode: str, reason: str) -> ArchivedTrial:
    """Take the trial out of the archive, saying why; its record follows the edit rules again."""
    scope = f"trial:{trialCode}"
    with self._acting(Permission.manageArchive, scope) as session:
      if not reason.strip():
        raise ArchiveError(f"taking trial '{trialCode}' out of the archive is recorded with the reason for it")
      was = kept.takeOutOfArchive(session, trialCode)
      self._audit(session, "archive.take", scope, {
        "reason": reason.strip(), "rawDataAt": was.rawDataAt, "reportAt": was.reportAt, "alsoHeld": was.alsoHeld,
        "archivedAt": was.archivedAt.isoformat(), "archivedByKind": was.archivedByKind, "archivedByName": was.archivedByName})
      return was

  def recordRemoval(self, trialCode: str, item: str, reason: str, takenBy: str) -> ArchiveRemoval:
    """Record that something of an archived trial is out of the archive and who holds it."""
    scope = f"trial:{trialCode}"
    with self._acting(Permission.manageArchive, scope) as session:
      removal = kept.addRemoval(session, trialCode, item, reason, takenBy, self.actor, self._clock())
      self._audit(session, "archive.removal", scope, {
        "removal": removal.removalID, "item": removal.item, "reason": removal.reason, "takenBy": removal.takenBy})
      return removal

  def returnToArchive(self, trialCode: str, removalID: int) -> ArchiveRemoval:
    """Record that what was taken out of the archive is back in it."""
    scope = f"trial:{trialCode}"
    with self._acting(Permission.manageArchive, scope) as session:
      standing = next((one for one in kept.removals(session, trialCode) if one.removalID == removalID), None)
      if standing is None:
        raise ArchiveError(f"trial '{trialCode}' has no removal {removalID}")
      removal = kept.returnRemoval(session, removalID, self._clock())
      self._audit(session, "archive.return", scope, {"removal": removalID, "item": removal.item})
      return removal

  def archiveRemovals(self, trialCode: str, outOnly: bool = False) -> list[ArchiveRemoval]:
    """What has been taken out of the trial's part of the archive, the latest first."""
    with self._acting(Permission.view, f"trial:{trialCode}") as session:
      return kept.removals(session, trialCode, outOnly)

  def archiveIndex(self) -> list[IndexEntry]:
    """The index of the archive, of the trials the actor may see."""
    with self._actingAnywhere(Permission.view) as session:
      return [entry for entry in kept.indexEntries(session)
              if Permission.view in permissionsAt(session, self.actor, f"trial:{entry.trialCode}")]
