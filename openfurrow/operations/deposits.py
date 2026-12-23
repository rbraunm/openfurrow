# SPDX-License-Identifier: Apache-2.0
"""The facade's operation on depositing a trial's dataset with a repository that gives it a DOI."""

from __future__ import annotations

import hashlib
import os

from openfurrow.identity.model import Permission
from openfurrow.interop.dataset import DatasetFacts
from openfurrow.interop.deposit import (
  DepositError,
  DepositRecord,
  DepositTarget,
  Exchange,
  HTTPSExchange,
  depositDataset,
  depositedToday,
  tokenVariable,
  zenodoMetadata,
)
from openfurrow.received import Importer
from openfurrow.store import deposits as kept


class DepositOperations:
  def depositDataset(
    self, trialCode: str, facts: DatasetFacts, target: DepositTarget = DepositTarget.zenodoSandbox, exchange: Exchange | None = None,
    address: str | None = None, token: str | None = None,
  ) -> DepositRecord:
    """Deposit the trial's dataset with a repository and keep the DOI it gives back; the token comes from the environment unless one is handed in."""
    held = token or os.environ.get(tokenVariable)
    if not held:
      raise DepositError(f"the environment variable {tokenVariable}, which holds the repository's token, is not set, so nothing can be deposited")
    archive = self.dataset(trialCode, facts)
    fileName = f"{trialCode}.zip"
    metadata = zenodoMetadata(facts, trialCode)
    number, doi, record = depositDataset(target, held, fileName, archive, metadata, exchange or HTTPSExchange(), address)
    scope = f"trial:{trialCode}"
    with self._acting(Permission.manageTrials, scope) as session:
      written = kept.addDeposit(session, trialCode, depositedToday(
        target, number, doi, record, hashlib.sha256(archive).hexdigest(), len(archive),
        Importer(kind=self.actor.kind, name=self.actor.name), self._clock()))
      self._audit(session, "dataset.deposit", scope, {
        "target": target.value, "deposition": number, "doi": doi, "record": record, "sha256": written.archiveSha256, "bytes": written.sizeBytes})
      return written

  def deposits(self, trialCode: str) -> list[DepositRecord]:
    """What the trial's dataset was deposited as, the latest first."""
    with self._acting(Permission.view, f"trial:{trialCode}") as session:
      return kept.deposits(session, trialCode)
