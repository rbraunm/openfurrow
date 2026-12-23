# SPDX-License-Identifier: Apache-2.0
"""Word lists: the words an institution allows in a field of the trial record that is otherwise free text.

ARM calls these validation lists. Their point is that two trials of the same crop say the crop's name the same way, so
that one search finds both; a rating says what it measures by its term from a trait dictionary, and this says the rest.
"""

from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, ConfigDict, Field, field_validator

from openfurrow.schema.trialPackage import TrialPackage


class ListedField(str, Enum):
  """A field of the trial record whose words a list may govern."""

  crop = "trial.crop"
  season = "trial.season"
  site = "trial.site"
  investigator = "trial.investigator"
  organization = "trial.organization"
  targetName = "target.name"
  applicationMethod = "application.method"
  applicationPlacement = "application.placement"
  applicationEquipment = "application.equipment"
  applicationNozzle = "application.nozzle"
  applicationSprayQuality = "application.sprayQuality"


class WordList(BaseModel):
  """The words one field may hold. A field with no list holds what anybody types, as every field does until a list is made."""

  model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

  field: ListedField
  words: list[str] = Field(min_length=1)

  @field_validator("words")
  @classmethod
  def _distinct(cls, words: list[str]) -> list[str]:
    if any(not word.strip() for word in words):
      raise ValueError("a word of a list is not empty")
    folded = [word.casefold() for word in words]
    if len(set(folded)) != len(folded):
      raise ValueError(f"a list holds each word once: {sorted({word for word in folded if folded.count(word) > 1})}")
    return sorted(words)


def _wordsIn(package: TrialPackage, field: ListedField) -> list[tuple[str, str]]:
  """What the trial holds in `field`, each with where it holds it."""
  trial = package.trial
  if field is ListedField.crop:
    return [(trial.crop, "the trial's crop")]
  if field is ListedField.season:
    return [(trial.season, "the trial's season")]
  if field is ListedField.site:
    return [(trial.site, "the trial's site")]
  if field is ListedField.investigator:
    return [(trial.investigator, "the trial's investigator")] if trial.investigator else []
  if field is ListedField.organization:
    return [(trial.organization, "the trial's organization")] if trial.organization else []
  if field is ListedField.targetName:
    return [(target.name, f"target '{target.targetCode}'") for target in package.targets]
  attribute = {
    ListedField.applicationMethod: "method",
    ListedField.applicationPlacement: "placement",
    ListedField.applicationEquipment: "equipment",
    ListedField.applicationNozzle: "nozzle",
    ListedField.applicationSprayQuality: "sprayQuality",
  }[field]
  return [
    (getattr(application, attribute), f"application '{application.applicationCode}'")
    for application in package.applications if getattr(application, attribute)
  ]


def wordsRefused(package: TrialPackage, lists: dict[ListedField, list[str]]) -> list[str]:
  """What the trial holds that its fields' lists do not, each said in full; nothing where every word is listed."""
  refusals = []
  for field, words in lists.items():
    allowed = {word.casefold(): word for word in words}
    for held, where in _wordsIn(package, field):
      if held.casefold() in allowed:
        spelt = allowed[held.casefold()]
        if held != spelt:
          refusals.append(f"{where} is '{held}', and the list for {field.value} spells it '{spelt}'")
        continue
      shown = ", ".join(f"'{word}'" for word in sorted(words)[:8])
      more = f", and {len(words) - 8} more" if len(words) > 8 else ""
      refusals.append(f"{where} is '{held}', which the list for {field.value} does not hold; it holds {shown}{more}")
  return refusals
