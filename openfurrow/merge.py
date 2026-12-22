# SPDX-License-Identifier: Apache-2.0
"""One trial kept in two stores: the values one has and the other lacks, and those they disagree about."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict

from typing import Any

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


class MergeReport(BaseModel):
  """What merging one trial's values brought in, what was already the same, and what the two stores disagree about."""

  model_config = ConfigDict(extra="forbid")

  trialCode: str
  added: int
  same: int
  disagreements: list[ValueDisagreement]
  deviationsDiffer: bool

  @property
  def settled(self) -> bool:
    return not self.disagreements and not self.deviationsDiffer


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
