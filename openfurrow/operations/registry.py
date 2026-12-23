# SPDX-License-Identifier: Apache-2.0
"""The facade's operations on protocols and products, which every trial of a server may draw on."""

from __future__ import annotations

import secrets
from contextlib import contextmanager

from openfurrow.identity.model import Permission
from openfurrow.schema.product import Product, labelFindings
from openfurrow.schema.protocol import Protocol, differencesFrom
from openfurrow.schema.trialPackage import TrialMetadata, TrialPackage
from openfurrow.schema.wordList import ListedField, WordList
from openfurrow.store import registry
from openfurrow.store.database import NotFoundError
from openfurrow.store.repository import loadPackage, sessionScope


class RegistryOperations:
  @contextmanager
  def _actingAnywhere(self, permission: Permission):
    """A session for an actor who holds a permission at the server or anywhere below it."""
    if not self.scopesGranting(permission):
      self.require(permission, "server")
    with sessionScope(self._engine) as session:
      yield session

  def protocols(self) -> list[registry.ProtocolSummary]:
    with self._actingAnywhere(Permission.view) as session:
      return registry.listProtocols(session)

  def protocolVersions(self, protocolCode: str) -> list[registry.ProtocolVersion]:
    """A protocol's versions, the latest first."""
    with self._actingAnywhere(Permission.view) as session:
      return registry.protocolVersions(session, protocolCode)

  def protocolVersion(self, protocolCode: str, version: int) -> registry.ProtocolVersion:
    with self._actingAnywhere(Permission.view) as session:
      return registry.protocolVersion(session, protocolCode, version)

  def addProtocol(self, protocol: Protocol, note: str = "", fromTrialCode: str | None = None) -> registry.ProtocolVersion:
    """Add a protocol, or the next version of one; `fromTrialCode` where a trial's own plan is what it says."""
    return self._againIfLost(lambda: self._addedProtocol(protocol, note, fromTrialCode))

  def _addedProtocol(self, protocol: Protocol, note: str, fromTrialCode: str | None) -> registry.ProtocolVersion:
    with self._actingAnywhere(Permission.manageRegistry) as session:
      added = registry.addProtocolVersion(session, protocol, note, self.actor, self._clock(), fromTrialCode)
      self._audit(session, "protocol.add", "server", {
        "protocol": protocol.protocolCode, "version": added.version, "note": added.note} | (
          {"fromTrial": fromTrialCode} if fromTrialCode else {}))
      return added

  def protocolFromTrial(self, trialCode: str, protocolCode: str, note: str = "") -> registry.ProtocolVersion:
    """Add what a trial plans as a protocol, or as the next version of one; the version keeps the trial it came from."""
    return self.addProtocol(Protocol.fromPackage(protocolCode, self.loadPackage(trialCode)), note, trialCode)

  def addTrialFromProtocol(self, protocolCode: str, version: int, trial: TrialMetadata, place: str | None, seed: int | None = None) -> TrialPackage:
    """Add a trial made from a version of a protocol, its layout drawn from a seed."""
    held = self.protocolVersion(protocolCode, version)
    package = held.protocol.packageFor(trial, version, secrets.randbelow(10 ** 9) if seed is None else seed)
    self.addPackage(package, place)
    return package

  def protocolDifferences(self, trialCode: str) -> list[str] | None:
    """Where the trial's plan is not its protocol's any more; None for a trial that names no protocol this store has."""
    with self._acting(Permission.view, f"trial:{trialCode}") as session:
      return self._protocolDifferencesIn(session, loadPackage(session, trialCode))

  @staticmethod
  def _protocolDifferencesIn(session, package: TrialPackage) -> list[str] | None:
    if package.trial.protocol is None:
      return None
    try:
      held = registry.protocolVersion(session, package.trial.protocol.protocolCode, package.trial.protocol.version)
    except NotFoundError:
      return None
    return differencesFrom(held.protocol, package)

  def products(self) -> list[Product]:
    with self._actingAnywhere(Permission.view) as session:
      return registry.listProducts(session)

  def product(self, name: str) -> Product:
    with self._actingAnywhere(Permission.view) as session:
      return registry.productNamed(session, name)

  def saveProduct(self, product: Product, was: str | None = None) -> None:
    """Add a product to the catalog, or change the one named `was`; no recorded trial changes with it."""
    with self._actingAnywhere(Permission.manageRegistry) as session:
      before = registry.saveProduct(session, product, self.actor, self._clock(), was)
      self._audit(session, "product.save", "server", {
        "before": None if before is None else before.model_dump(mode="json", exclude_defaults=True),
        "after": product.model_dump(mode="json", exclude_defaults=True)})

  def deleteProduct(self, name: str) -> None:
    """Take a product out of the catalog; trials that used it keep what they say of it."""
    with self._actingAnywhere(Permission.manageRegistry) as session:
      gone = registry.deleteProduct(session, name)
      self._audit(session, "product.delete", "server", {"product": gone.model_dump(mode="json", exclude_defaults=True)})

  def labelFindings(self, trialCode: str) -> list[str]:
    """Where the trial's planned rates are above the catalog's labels, or are not compared with them."""
    with self._acting(Permission.view, f"trial:{trialCode}") as session:
      return labelFindings(loadPackage(session, trialCode), {product.name.casefold(): product for product in registry.listProducts(session)})

  def filledFromCatalog(self, trialCode: str) -> TrialPackage:
    """The trial's package with what the catalog knows of its products wherever its own lines say nothing; nothing is stored."""
    with self._acting(Permission.view, f"trial:{trialCode}") as session:
      package = loadPackage(session, trialCode)
      products = {product.name.casefold(): product for product in registry.listProducts(session)}
    treatments = [
      treatment.model_copy(update={"lines": [
        products[line.product.casefold()].filled(line) if line.product.casefold() in products else line for line in treatment.lines]})
      for treatment in package.treatments]
    return package.model_copy(update={"treatments": treatments})


  def setWordList(self, field: ListedField | str, words: list[str]) -> int:
    """Make `words` the words a field of the trial record may hold; how many there now are."""
    listed = WordList(field=ListedField(field), words=words)
    with self._acting(Permission.manageRegistry, "server") as session:
      count = registry.setWordList(session, listed.field, listed.words, self.actor, self._clock())
      self._audit(session, "wordList.set", "server", {"field": listed.field.value, "words": count})
      return count

  def removeWordList(self, field: ListedField | str) -> None:
    """Let a field hold again whatever anybody types."""
    chosen = ListedField(field)
    with self._acting(Permission.manageRegistry, "server") as session:
      if chosen not in registry.wordLists(session):
        raise NotFoundError(f"no list of words is held for {chosen.value}")
      registry.setWordList(session, chosen, [], self.actor, self._clock())
      self._audit(session, "wordList.remove", "server", {"field": chosen.value})

  def wordLists(self) -> dict[ListedField, list[str]]:
    """Each field of the trial record that has a list, with the words it may hold."""
    with self._actingAnywhere(Permission.view) as session:
      return registry.wordLists(session)
