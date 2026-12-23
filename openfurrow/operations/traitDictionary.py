# SPDX-License-Identifier: Apache-2.0
"""The facade's operations on the crops' trait dictionaries: importing one, and finding a variable to make a rating from."""

from __future__ import annotations

from pathlib import Path

from openfurrow.identity.model import Permission
from openfurrow.importers.traitDictionary import readTraitDictionary
from openfurrow.schema.traitDictionary import TraitVariable
from openfurrow.store import traitDictionary as kept


class TraitDictionaryOperations:
  def importTraitDictionary(self, path: str | Path) -> int:
    """Keep the variables of a crop's trait dictionary, as Crop Ontology publishes it; how many were kept."""
    variables = readTraitDictionary(path)
    with self._acting(Permission.manageRegistry, "server") as session:
      count = kept.addVariables(session, variables, self.actor, self._clock())
      crops = sorted({one.crop for one in variables})
      self._audit(session, "traitDictionary.import", "server", {
        "file": Path(path).name, "variables": count, "crops": crops, "usable": sum(1 for one in variables if one.usable is None)})
      return count

  def traitVariables(self, crop: str | None = None, words: str = "", most: int = 200) -> list[TraitVariable]:
    """The variables held for a crop, those whose name, trait, class or method hold every word asked for."""
    with self._acting(Permission.view, "server") as session:
      return kept.traitVariables(session, crop, words, most)

  def traitCrops(self) -> list[tuple[str, int]]:
    """Each crop a dictionary is held for, and how many variables it has."""
    with self._acting(Permission.view, "server") as session:
      return kept.traitCrops(session)

  def traitVariable(self, variableIdentifier: str) -> TraitVariable | None:
    """One variable by its identifier, or nothing where none is held."""
    with self._acting(Permission.view, "server") as session:
      return kept.traitVariable(session, variableIdentifier)
