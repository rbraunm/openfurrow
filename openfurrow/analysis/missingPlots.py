# SPDX-License-Identifier: Apache-2.0
"""What an analysis does with a plot that has no value, and the record of what it did."""

from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, ConfigDict, Field

from openfurrow.schema.deviation import DeviationKind

coveredDesigns = (
  "missing plots are handled (setting analysis.missingPlots) only for a single-factor RCBD and a completely "
  "randomized design, without untreated checks beside the plots and without subsamples"
)


class MissingPlotPolicy(str, Enum):
  """What an analysis does with a plot that has no value."""

  refuse = "refuse"
  estimate = "estimate"
  leastSquares = "leastSquares"


class MissingHandling(str, Enum):
  """How one missing plot was handled."""

  leftOut = "leftOut"
  estimated = "estimated"


class ExcludingDeviation(BaseModel):
  """A deviation in force that excludes a plot's values from an analysis."""

  model_config = ConfigDict(extra="forbid")

  number: int
  kind: DeviationKind
  description: str


class MissingCell(BaseModel):
  """One plot without a value on the analysed scale, and what the analysis did about it."""

  model_config = ConfigDict(extra="forbid")

  plotNumber: int
  treatmentCode: str
  block: int
  handling: MissingHandling
  estimate: float | None = None
  excludedBy: list[ExcludingDeviation] = Field(default_factory=list)


class SumsOfSquares(str, Enum):
  """Which sums of squares an ANOVA table holds."""

  balanced = "balanced"
  typeIII = "typeIII"
  completedTable = "completedTable"


class MissingPlotEstimation(BaseModel):
  """How Yates' estimates were reached, and the bias taken off the treatment sum of squares."""

  model_config = ConfigDict(extra="forbid")

  cycles: int
  tolerance: float
  treatmentBias: float
