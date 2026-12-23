# SPDX-License-Identifier: Apache-2.0
"""Observation schema: the long-format observation atom."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Observation(BaseModel):
  """A single recorded value, keyed by plot and assessment."""

  model_config = ConfigDict(extra="forbid", strict=True)

  plotNumber: int = Field(gt=0, description="Plot this value was collected on.")
  assessmentCode: str = Field(min_length=1, description="Assessment this value belongs to.")
  value: float | str | None = Field(description="Typed value; None means explicitly missing.")
  subsample: int | None = Field(
    default=None, ge=1, description="Which subsample of the plot, when the assessment takes subsamples.",
  )
  outOfRangeConfirmed: bool = Field(
    default=False,
    description="A person confirmed this value although it is outside its rating's limits.",
  )
  notAvailable: bool = Field(
    default=False,
    description="Somebody looked and there was nothing to record: no plant, no sample, nothing to score. Told apart from a plot nobody has reached yet.",
  )

  @model_validator(mode="after")
  def nothingToRecordHasNoValue(self) -> Observation:
    if self.notAvailable and self.value is not None:
      raise ValueError(f"plot {self.plotNumber} of assessment '{self.assessmentCode}': a value and 'nothing to record' are not both true")
    return self
