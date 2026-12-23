# SPDX-License-Identifier: Apache-2.0
"""One trial kept in two stores: the values one has and the other lacks, and those they disagree about."""

from __future__ import annotations

import json
from typing import Any

from pydantic import BaseModel, ConfigDict

from openfurrow.schema.deviation import Deviation
from openfurrow.schema.document import TrialDocument
from openfurrow.schema.observation import Observation


class ValueDisagreement(BaseModel):
  """A plot both stores have a value for, and they are not the same value."""

  model_config = ConfigDict(extra="forbid")

  plotNumber: int
  assessmentCode: str
  subsample: int | None
  here: float | str | None
  there: float | str | None


class DeviationDisagreement(BaseModel):
  """A deviation both stores recorded, where one withdrew it and the other did not, or withdrew it otherwise."""

  model_config = ConfigDict(extra="forbid")

  hereNumber: int
  thereNumber: int
  description: str
  withdrawnHere: bool
  withdrawnThere: bool


class MergeReport(BaseModel):
  """What merging one trial brought in, what was already the same, and what the two stores disagree about."""

  model_config = ConfigDict(extra="forbid")

  trialCode: str
  added: int
  same: int
  disagreements: list[ValueDisagreement]
  deviationsAdded: int = 0
  deviationsSame: int = 0
  deviationsDisagreed: list[DeviationDisagreement] = []

  @property
  def settled(self) -> bool:
    return not self.disagreements and not self.deviationsDisagreed


def sharedParts(document: TrialDocument) -> dict[str, Any]:
  """What the two stores must agree on before their values mean the same thing: who was compared, where, and what was rated."""
  package = document.package
  held = package.model_dump(mode="json")
  return {"trial code": package.trial.trialCode, "factors": held["factors"], "treatments": held["treatments"], "design": held["design"], "ratings": held["ratings"],
          "assessments": held["assessments"], "layout": [plot.model_dump(mode="json") for plot in document.layout],
          "check plots": [plot.model_dump(mode="json") for plot in document.checkPlots]}


def partsThatDiffer(here: TrialDocument, there: TrialDocument) -> list[str]:
  """The parts of two stores' copies of one trial that are not the same."""
  own, other = sharedParts(here), sharedParts(there)
  return [name for name in own if own[name] != other[name]]


def deviationsToMerge(here: list[Deviation], there: list[Deviation]) -> tuple[list[Deviation], int, list[DeviationDisagreement]]:
  """The deviations of `there` this store lacks, how many it already has as they are, and those whose withdrawal differs."""
  held = {_deviationKey(one): one for one in here}
  added, same, disagreements = [], 0, []
  for one in sorted(there, key=lambda one: one.number):
    own = held.get(_deviationKey(one))
    if own is None:
      added.append(one)
    elif own.withdrawal == one.withdrawal:
      same += 1
    else:
      disagreements.append(DeviationDisagreement(
        hereNumber=own.number, thereNumber=one.number, description=one.description,
        withdrawnHere=own.withdrawal is not None, withdrawnThere=one.withdrawal is not None))
  return added, same, disagreements


def _deviationKey(deviation: Deviation) -> str:
  """What says two stores recorded the same deviation: everything a person stated about it, but not its number or its withdrawal."""
  return json.dumps(deviation.facts().model_dump(mode="json"), sort_keys=True)


def _state(observation: Observation) -> tuple:
  return observation.value, observation.outOfRangeConfirmed


def valuesToMerge(here: list[Observation], there: list[Observation]) -> tuple[list[Observation], int, list[ValueDisagreement]]:
  """The values of `there` this store lacks, how many it already has as they are, and where the two disagree."""
  held = {(one.plotNumber, one.assessmentCode, one.subsample): one for one in here}
  added, same, disagreements = [], 0, []
  for one in sorted(there, key=lambda one: (one.plotNumber, one.assessmentCode, one.subsample or 0)):
    key = (one.plotNumber, one.assessmentCode, one.subsample)
    own = held.get(key)
    if own is None:
      if one.value is not None:
        added.append(one)
      continue
    if _state(own) == _state(one):
      same += 1
    else:
      disagreements.append(ValueDisagreement(plotNumber=one.plotNumber, assessmentCode=one.assessmentCode, subsample=one.subsample, here=own.value, there=one.value))
  return added, same, disagreements
