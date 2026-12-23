# SPDX-License-Identifier: Apache-2.0
"""The facade's operations on batches of a substance: what they are, where they went, and what was mixed from them."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict

from openfurrow.identity.model import Permission
from openfurrow.schema.batch import Batch, BatchMovement, MixAnalysis, MovementKind
from openfurrow.store import batches as kept
from openfurrow.store.database import StoreError, TrialNotFoundError, TrialRow
from openfurrow.store.registry import productNamed


class BatchesOfATrial(BaseModel):
  """What a trial says of the batches its mixtures were made from."""

  model_config = ConfigDict(extra="forbid")

  batches: list[Batch]
  missing: list[str]
  reserveSamplesDue: list[str]


class BatchOperations:
  def _knownProduct(self, session, product: str) -> str:
    """The product's name as the catalog spells it; a batch of a product the catalog does not hold is refused."""
    return productNamed(session, product).name

  def _knownTrial(self, session, trialCode: str | None) -> None:
    if trialCode is not None and session.get(TrialRow, trialCode) is None:
      raise TrialNotFoundError(f"trial '{trialCode}' not found")

  def batches(self, product: str | None = None) -> list[Batch]:
    """Every batch, by its product and lot; of one product where it is named."""
    with self._actingAnywhere(Permission.view) as session:
      return kept.listBatches(session, product)

  def batch(self, product: str, batchCode: str) -> Batch:
    with self._actingAnywhere(Permission.view) as session:
      return kept.batchNamed(session, product, batchCode)

  def saveBatch(self, batch: Batch) -> None:
    """Add a batch of a product in the catalog, or change the one of its lot."""
    with self._actingAnywhere(Permission.manageRegistry) as session:
      batch = batch.model_copy(update={"product": self._knownProduct(session, batch.product)})
      before = kept.saveBatch(session, batch, self.actor, self._clock())
      self._audit(session, "batch.save", "server", {
        "before": None if before is None else before.model_dump(mode="json", exclude_defaults=True), "after": batch.model_dump(mode="json", exclude_defaults=True)})

  def deleteBatch(self, product: str, batchCode: str) -> None:
    """Take a batch out; one whose amounts or mixtures are recorded stays."""
    with self._actingAnywhere(Permission.manageRegistry) as session:
      gone = kept.deleteBatch(session, product, batchCode)
      self._audit(session, "batch.delete", "server", {"batch": gone.model_dump(mode="json", exclude_defaults=True)})

  def recordMovement(self, movement: BatchMovement) -> BatchMovement:
    """Record an amount of a batch received, given out, returned, disposed of, or held back as a reserve sample."""
    with self._actingAnywhere(Permission.manageRegistry) as session:
      movement = movement.model_copy(update={"product": self._knownProduct(session, movement.product)})
      self._knownTrial(session, movement.trialCode)
      written = kept.addMovement(session, movement)
      self._audit(session, "batch.movement", "server" if movement.trialCode is None else f"trial:{movement.trialCode}", {
        "product": written.product, "batch": written.batchCode, "movement": written.movementID, "kind": written.kind.value,
        "happenedOn": written.happenedOn.isoformat(), "party": written.party})
      return written

  def batchMovements(self, product: str | None = None, batchCode: str | None = None, trialCode: str | None = None) -> list[BatchMovement]:
    """Where amounts of the batches went, the latest first."""
    with self._actingAnywhere(Permission.view) as session:
      if batchCode is not None and product is None:
        raise StoreError("a lot is a lot of one product; name the product with it")
      return kept.movements(session, product, batchCode, trialCode)

  def recordMixAnalysis(self, analysis: MixAnalysis) -> MixAnalysis:
    """Record what a mixture of a batch with its carrier was found to be."""
    with self._actingAnywhere(Permission.manageRegistry) as session:
      analysis = analysis.model_copy(update={"product": self._knownProduct(session, analysis.product)})
      self._knownTrial(session, analysis.trialCode)
      written = kept.addMixAnalysis(session, analysis)
      self._audit(session, "batch.mixAnalysis", f"trial:{analysis.trialCode}", {
        "product": written.product, "batch": written.batchCode, "analysis": written.analysisID,
        "applicationCode": written.applicationCode, "sampledOn": written.sampledOn.isoformat(), "determinedBy": written.determinedBy})
      return written

  def mixAnalyses(self, product: str | None = None, batchCode: str | None = None, trialCode: str | None = None) -> list[MixAnalysis]:
    """What mixtures were found to be, the latest first."""
    with self._actingAnywhere(Permission.view) as session:
      if batchCode is not None and product is None:
        raise StoreError("a lot is a lot of one product; name the product with it")
      return kept.mixAnalyses(session, product, batchCode, trialCode)

  def batchesInTheMixtures(self, trialCode: str) -> BatchesOfATrial:
    """What a trial says of the batches its mixtures were made from: those the store holds, those it does not, and the reserve samples due."""
    package = self.loadPackage(trialCode)
    named = sorted({(one.product, one.batchCode) for application in package.applications for one in application.mix})
    if not named:
      return BatchesOfATrial(batches=[], missing=[], reserveSamplesDue=[])
    days = [application.date for application in package.applications if application.date is not None]
    days += [assessment.date for assessment in package.assessments if assessment.date is not None]
    overFourWeeks = len(days) >= 2 and (max(days) - min(days)).days > 28
    with self._actingAnywhere(Permission.view) as session:
      held = {(batch.product.casefold(), batch.batchCode): batch for batch in kept.listBatches(session)}
      reserved = ({(one.product.casefold(), one.batchCode) for one in kept.movements(session, trialCode=trialCode)
                   if one.kind is MovementKind.reserved} if overFourWeeks else set())
    return BatchesOfATrial(
      batches=[held[(product.casefold(), batchCode)] for product, batchCode in named if (product.casefold(), batchCode) in held],
      missing=[f"{product} {batchCode}" for product, batchCode in named if (product.casefold(), batchCode) not in held],
      reserveSamplesDue=([f"{product} {batchCode}" for product, batchCode in named if (product.casefold(), batchCode) not in reserved]
                         if overFourWeeks else []))

  def batchesOf(self, trialCode: str) -> list[Batch]:
    """The batches the trial's applications say its mixtures were made from, by product and lot."""
    return self.batchesInTheMixtures(trialCode).batches

  def batchesMissing(self, trialCode: str) -> list[str]:
    """The lots the trial's applications name that the store holds no batch for."""
    return self.batchesInTheMixtures(trialCode).missing

  def reserveSamplesDue(self, trialCode: str) -> list[str]:
    """The batches of a trial whose work ran over four weeks and which no reserve sample is recorded for."""
    return self.batchesInTheMixtures(trialCode).reserveSamplesDue
