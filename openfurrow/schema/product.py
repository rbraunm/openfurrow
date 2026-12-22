# SPDX-License-Identifier: Apache-2.0
"""A product as a catalog holds it: what it is made of, its registration, and the rates its label allows."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, model_validator

from openfurrow.schema.quantity import Quantity, requirePositive
from openfurrow.schema.treatment import ActiveSubstance, ProductKind, TreatmentLine
from openfurrow.schema.trialPackage import TrialPackage


class LabelRate(BaseModel):
  """A use the label allows: on which crop, against what, how much and how often."""

  model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)

  crop: str | None = Field(default=None, min_length=1, description="The crop as the trials name it; every crop when left out.")
  target: str | None = Field(default=None, min_length=1)
  lowest: Quantity | None = None
  highest: Quantity
  perSeason: Quantity | None = Field(default=None, description="The most that may be applied in one season.")
  preHarvestDays: int | None = Field(default=None, ge=0, description="Days from the last application to harvest.")
  reEntryHours: int | None = Field(default=None, ge=0)
  notes: str | None = Field(default=None, min_length=1)

  @model_validator(mode="after")
  def amountsAgree(self) -> LabelRate:
    requirePositive(self.highest, "the highest rate")
    for name in ("lowest", "perSeason"):
      quantity = requirePositive(getattr(self, name), name)
      if quantity is not None and quantity.unit != self.highest.unit:
        raise ValueError(f"{name} is in {quantity.unit}, the highest rate in {self.highest.unit}; give a label's rates in one unit")
    if self.lowest is not None and self.lowest.value > self.highest.value:
      raise ValueError(f"the lowest rate {self.lowest.value:g} is above the highest {self.highest.value:g}")
    return self


class Product(BaseModel):
  """A product, by the name treatments use for it."""

  model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

  name: str = Field(min_length=1, max_length=200)
  kind: ProductKind | None = None
  formulationType: str | None = Field(default=None, min_length=1, description="E.g. EC, SC, WG.")
  activeSubstances: list[ActiveSubstance] = Field(default_factory=list)
  registrationNumber: str | None = Field(default=None, min_length=1, description="E.g. EPA Reg. No. 100-1098.")
  registrant: str | None = Field(default=None, min_length=1)
  labelRates: list[LabelRate] = Field(default_factory=list)
  notes: str | None = Field(default=None, min_length=1)

  def filled(self, line: TreatmentLine) -> TreatmentLine:
    """The line with what the catalog knows wherever the line says nothing."""
    missing = {name: getattr(self, name) for name in ("kind", "formulationType", "activeSubstances") if not getattr(line, name) and getattr(self, name)}
    return line.model_copy(update=missing) if missing else line


def labelFindings(package: TrialPackage, products: dict[str, Product]) -> list[str]:
  """Where a planned rate is above what the product's label in the catalog allows, or cannot be held against it."""
  crop = package.trial.crop.casefold()
  found = []
  for treatment in package.treatments:
    for line in treatment.lines:
      product = products.get(line.product.casefold())
      uses = [use for use in product.labelRates if use.crop is None or use.crop.casefold() == crop] if product else []
      if product is None or not product.labelRates:
        continue
      where = f"treatment {treatment.treatmentCode}, {line.product}"
      if not uses:
        found.append(f"{where}: the label in the catalog has no use on {package.trial.crop}")
        continue
      comparable = [use for use in uses if use.highest.unit == line.rate.unit]
      if not comparable:
        found.append(f"{where}: the rate is in {line.rate.unit}, the label's in {uses[0].highest.unit}; they are not compared")
        continue
      highest = max(use.highest.value for use in comparable)
      if line.rate.value > highest:
        found.append(f"{where}: {line.rate.value:g} {line.rate.unit} is above the label's {highest:g} {line.rate.unit}")
      season = max((use.perSeason.value for use in comparable if use.perSeason is not None), default=None)
      total = line.rate.value * len(line.applicationCodes)
      if season is not None and total > season:
        found.append(f"{where}: {total:g} {line.rate.unit} over {len(line.applicationCodes)} applications is above the label's "
                     f"{season:g} {line.rate.unit} a season")
  return found
