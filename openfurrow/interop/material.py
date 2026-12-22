# SPDX-License-Identifier: Apache-2.0
"""The plant material of a trial, as the exchange formats of plant breeding ask for it."""

from __future__ import annotations

from dataclasses import dataclass

from openfurrow.schema.trialPackage import TrialPackage


@dataclass(frozen=True)
class Material:
  """What grew in a plot: the crop, and which cultivar of it where that is known."""

  code: str
  name: str
  cultivar: str | None


def materials(package: TrialPackage) -> dict[str | None, Material]:
  """The material of each treatment and, under None, of the check plots: one cultivar throughout, or, where none is recorded and no treatment has a product, the treatments themselves."""
  cultivar = None if package.planting is None else package.planting.cultivar
  if cultivar is None and not package.factors and not any(treatment.lines for treatment in package.treatments):
    return {one.treatmentCode: Material(one.treatmentCode, one.name, one.name) for one in package.treatments}
  only = Material(cultivar or package.trial.crop, cultivar or package.trial.crop, cultivar)
  return {code: only for code in (None, *(one.treatmentCode for one in package.treatments))}
