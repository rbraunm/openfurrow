# SPDX-License-Identifier: Apache-2.0
"""The body of a request that records values."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict

from openfurrow.schema.observation import Observation
from openfurrow.schema.valueRecord import Circumstance


class GivenValue(BaseModel):
  """One value of a request: where it goes, what it is, what it was opened as and how it was observed."""

  model_config = ConfigDict(extra="forbid")

  plotNumber: int
  subsample: int | None = None
  value: float | str | None
  outOfRangeConfirmed: bool = False
  opened: float | str | None = None
  observedAt: str | None = None
  observedBy: str | None = None
  observedWhere: str | None = None

  @property
  def key(self) -> tuple[int, int | None]:
    return self.plotNumber, self.subsample

  @property
  def circumstance(self) -> Circumstance:
    return Circumstance(observedAt=self.observedAt, observedBy=self.observedBy, observedWhere=self.observedWhere)

  def observation(self, assessmentCode: str) -> Observation:
    return Observation(plotNumber=self.plotNumber, assessmentCode=assessmentCode, subsample=self.subsample,
                       value=self.value, outOfRangeConfirmed=self.outOfRangeConfirmed)


class GivenValues(BaseModel):
  model_config = ConfigDict(extra="forbid")

  values: list[GivenValue]
  reason: str | None = None
