# SPDX-License-Identifier: Apache-2.0
"""Planned contrasts: questions put to the treatment means before the trial has a value."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ContrastTerm(BaseModel):
  """A treatment's weight in a contrast; one side of the comparison is positive, the other negative."""

  model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)

  treatmentCode: str = Field(min_length=1)
  coefficient: float = Field(description="E.g. 1 for each of three products and -3 for the check.")

  @field_validator("coefficient")
  @classmethod
  def coefficientWeighs(cls, coefficient: float) -> float:
    if coefficient == 0.0:
      raise ValueError("a coefficient of 0 leaves the treatment out; leave out its line instead")
    return coefficient


class Contrast(BaseModel):
  """A comparison between treatment means that was decided on in advance."""

  model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

  contrastCode: str = Field(min_length=1, description="Stable per-trial code, e.g. 'C1'.")
  name: str = Field(min_length=1, description="The question, e.g. 'Seed treatments against none'.")
  terms: list[ContrastTerm] = Field(min_length=2)

  @field_validator("terms")
  @classmethod
  def coefficientsAddUpToNothing(cls, terms: list[ContrastTerm]) -> list[ContrastTerm]:
    codes = [term.treatmentCode for term in terms]
    if len(set(codes)) != len(codes):
      raise ValueError("a contrast names each treatment once")
    if abs(sum(term.coefficient for term in terms)) > 1.0e-9 * max(abs(term.coefficient) for term in terms):
      raise ValueError("the coefficients of a contrast add up to 0; whole numbers say it exactly, e.g. 1, 1, 1 and -3 rather than 0.33 and -1")
    return terms
