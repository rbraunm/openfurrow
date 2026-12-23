# SPDX-License-Identifier: Apache-2.0
"""The facade's operations on the crops' trait dictionaries: importing one, and finding a variable to make a rating from."""

from __future__ import annotations

from pathlib import Path

from openfurrow.identity.model import Permission
from openfurrow.importers.traitDictionary import readTraitDictionary
from openfurrow.schema.assessment import Assessment, Rating
from openfurrow.schema.traitDictionary import TraitVariable, codeFor
from openfurrow.store import traitDictionary as kept
from openfurrow.store.database import StoreError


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

  def addRatingFromVariable(self, trialCode: str, variableIdentifier: str, confirmed: frozenset[str] = frozenset()):
    """Add a rating to the trial from a dictionary's variable, with an assessment of it, as changing the record does."""
    variable = self.traitVariable(variableIdentifier)
    if variable is None:
      raise StoreError(f"no variable '{variableIdentifier}' is held; read its crop's dictionary in first")
    package = self.loadPackage(trialCode)
    taken = {one.ratingCode for one in package.ratings} | {one.assessmentCode for one in package.assessments}
    rating = Rating.model_validate(variable.rating(codeFor(variable, taken)))
    after = package.model_copy(update={
      "ratings": [*package.ratings, rating],
      "assessments": [*package.assessments, Assessment(assessmentCode=rating.ratingCode, ratingCode=rating.ratingCode)]})
    return self.editPackage(trialCode, after, confirmed)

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
