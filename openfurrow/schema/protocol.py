# SPDX-License-Identifier: Apache-2.0
"""A protocol: what trials that are to be compared have in common, and what is left for each of them to say."""

from __future__ import annotations

import copy
import json
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from openfurrow.schema.trialPackage import ProtocolReference, RandomizationMethod, TrialMetadata, TrialPackage
from openfurrow.version import schemaVersion

# What an application or an assessment says of the day it was done is a trial's own.
_doneOfApplication = ("date", "time", "airTemperature", "relativeHumidity", "windSpeed", "cloudCover", "soilMoisture", "cropStage", "targetStage",
                      "actualDoses", "notes")
_doneOfAssessment = ("date", "cropStage", "targetStage", "assessedBy", "notes")
_ownOfTrial = ("siteDetails", "planting", "soil", "weather")


class Protocol(BaseModel):
  """A version of a protocol. Its `plan` is a trial package without a place, a season and a layout of its own."""

  model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

  protocolCode: str = Field(min_length=1, max_length=64, pattern=r"^[^\s/][^/]*$", description="Short stable identifier, e.g. 'LFW-2026'.")
  title: str = Field(min_length=1)
  crop: str = Field(min_length=1)
  objective: str = Field(min_length=1)
  plan: dict[str, Any] = Field(description="Treatments, factors, targets, applications, design, ratings, assessments and contrasts.")

  @classmethod
  def fromPackage(cls, protocolCode: str, package: TrialPackage) -> Protocol:
    """The protocol a trial was run by, without what only that trial says."""
    return cls(protocolCode=protocolCode, title=package.trial.title, crop=package.trial.crop, objective=package.trial.objective,
               plan=planOf(package))

  def packageFor(self, trial: TrialMetadata, version: int, seed: int) -> TrialPackage:
    """A trial made from this version of the protocol, its layout to be drawn from a seed."""
    plan = copy.deepcopy(self.plan)
    plan["design"] |= {"randomizationMethod": plan["design"].get("randomizationMethod") or RandomizationMethod.sha256FisherYates1.value,
                       "randomizationSeed": seed}
    reference = ProtocolReference(protocolCode=self.protocolCode, version=version)
    return TrialPackage.model_validate(plan | {
      "schemaVersion": schemaVersion, "trial": trial.model_copy(update={"protocol": reference}).model_dump(mode="json")})


def planOf(package: TrialPackage) -> dict[str, Any]:
  """What a package plans, without defaults, the trial's own facts and the layout's seed."""
  plan = package.model_dump(mode="json", exclude_defaults=True, exclude={"schemaVersion", "trial", *_ownOfTrial})
  for part, own in (("applications", _doneOfApplication), ("assessments", _doneOfAssessment)):
    for entry in plan.get(part, []):
      for name in own:
        entry.pop(name, None)
  design = plan["design"]
  design.pop("randomizationSeed", None)
  if design["randomizationMethod"] == RandomizationMethod.imported.value:
    del design["randomizationMethod"]
  return plan


def differencesFrom(protocol: Protocol, package: TrialPackage) -> list[str]:
  """Where a trial's plan is no longer the protocol's, as `part: protocol -> trial`, by the codes of the entries."""
  held, own = protocol.plan, planOf(package)
  for plan in (held := copy.deepcopy(held), own):
    plan["design"].pop("randomizationMethod", None)
    plan["design"].pop("fieldMap", None)
  return _differences(held, own, "")


_codeNames = ("treatmentCode", "factorCode", "levelCode", "targetCode", "applicationCode", "ratingCode", "assessmentCode", "contrastCode", "product")


def _keyed(entries: list) -> dict[str, Any] | None:
  """A list of coded entries by their codes, or None for any other list."""
  if not entries or not all(isinstance(entry, dict) for entry in entries):
    return None
  # An assessment names its rating too, so its own code is looked for first.
  name = next((name for name in ("assessmentCode", *_codeNames) if all(name in entry for entry in entries)), None)
  if name is None or len({entry[name] for entry in entries}) != len(entries):
    return None
  return {str(entry[name]): entry for entry in entries}


def _written(value: Any) -> str:
  if value is None:
    return "-"
  if isinstance(value, dict) and set(value) == {"value", "unit"}:
    return f"{value['value']:g} {value['unit']}"
  return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def _differences(held: Any, own: Any, place: str) -> list[str]:
  if held == own:
    return []
  if isinstance(held, list) or isinstance(own, list):
    byCode, ownByCode = _keyed(held or []), _keyed(own or [])
    if (byCode is None and held) or (ownByCode is None and own):
      return [f"{place}: {_written(held)} -> {_written(own)}"]
    held, own = byCode or {}, ownByCode or {}
  if isinstance(held, dict) and isinstance(own, dict) and set(held) != {"value", "unit"}:
    found = []
    for key in [*held, *(key for key in own if key not in held)]:
      found += _differences(held.get(key), own.get(key), f"{place} {key}".strip())
    return found
  return [f"{place}: {_written(held)} -> {_written(own)}"]
