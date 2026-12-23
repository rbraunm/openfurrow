# SPDX-License-Identifier: Apache-2.0
"""The facade's operations on the approvals a study is run under: the protocol, its changes, the final report and its amendments."""

from __future__ import annotations

import hashlib

from openfurrow.identity.model import ActorKind, Permission
from openfurrow.received import Importer
from openfurrow.schema.approval import Approval, ApprovalOf, ApprovalRecord
from openfurrow.schema.dateAndTime import CalendarDate
from openfurrow.schema.document import canonicalText
from openfurrow.store import approvals as kept
from openfurrow.store import registry as registryStore
from openfurrow.store.database import StoreError
from openfurrow.store.repository import loadPackage


def protocolHash(protocol) -> str:
  """The SHA-256 of a protocol's own text, as the store holds it."""
  return hashlib.sha256(canonicalText(protocol.model_dump(mode="json", exclude_defaults=True)).encode("utf-8")).hexdigest()


class ApprovalOperations:
  def approve(
    self, trialCode: str, what: ApprovalOf, approvedBy: str, position: str, approvedOn: CalendarDate | str | None = None,
    protocolVersion: int | None = None, runNumber: int | None = None, changes: str | None = None,
  ) -> Approval:
    """Record that a named person approved the exact text of the trial's protocol, of a change to it, or of a kept analysis' report.

    The hash is the store's own of that text; it is never taken from the caller, so an approval can only ever name text the store holds.
    """
    scope = f"trial:{trialCode}"
    with self._acting(Permission.approveStudy, scope) as session:
      if self.actor.kind is not ActorKind.account:
        raise StoreError(f"{self.actor.label} is not a person signed in as themselves; an approval names who gave it (40 CFR 160.120(a)(14))")
      package = loadPackage(session, trialCode)
      if what.isOfAProtocol:
        if package.trial.protocol is None:
          raise StoreError(f"trial '{trialCode}' is run under no protocol, so there is none to approve")
        version = package.trial.protocol.version if protocolVersion is None else protocolVersion
        held = registryStore.protocolVersion(session, package.trial.protocol.protocolCode, version)
        contentHash, protocolCode = protocolHash(held.protocol), package.trial.protocol.protocolCode
        if what is ApprovalOf.protocolChange and version == 1:
          raise StoreError(f"version 1 of protocol '{protocolCode}' is the protocol itself, not a change to it")
      else:
        if runNumber is None:
          raise StoreError(f"an approval of a {what.value} names the kept analysis whose report it approves")
        run = self.analysisRun(trialCode, runNumber)
        contentHash, protocolCode, version = run.runHash, None, None
      moment = self._clock()
      record = ApprovalRecord(
        what=what, contentHash=contentHash, protocolCode=protocolCode, protocolVersion=version, runNumber=runNumber,
        approvedOn=approvedOn or moment.date(), approvedBy=approvedBy, position=position, changes=changes,
        signedBy=Importer(kind=self.actor.kind, name=self.actor.name), signedAt=moment)
      written = kept.addApproval(session, trialCode, record)
      self._audit(session, "study.approve", scope, {
        "approval": written.approvalID, "what": written.what.value, "contentHash": written.contentHash, "approvedBy": written.approvedBy,
        "position": written.position, "approvedOn": written.approvedOn.isoformat(), "protocolCode": written.protocolCode,
        "protocolVersion": written.protocolVersion, "runNumber": written.runNumber})
      return written

  def approvals(self, trialCode: str) -> list[Approval]:
    """The trial's approvals, the latest given first."""
    with self._acting(Permission.view, f"trial:{trialCode}") as session:
      return kept.approvals(session, trialCode)
