# SPDX-License-Identifier: Apache-2.0
"""Observation schema: the long-format observation atom."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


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
