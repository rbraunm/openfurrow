# SPDX-License-Identifier: Apache-2.0
"""Variance-stabilizing transforms for numeric assessments."""

from __future__ import annotations

import math
from collections.abc import Sequence

from openfurrow.schema.assessment import MeasurementKind, Transform

compatibleTransforms: dict[MeasurementKind, frozenset[Transform]] = {
  MeasurementKind.count: frozenset({Transform.sqrt, Transform.log, Transform.log10}),
  MeasurementKind.proportion: frozenset({Transform.arcsinSqrt, Transform.logit}),
  MeasurementKind.continuous: frozenset({Transform.sqrt, Transform.log, Transform.log10}),
}

preferredTransform: dict[MeasurementKind, Transform] = {
  MeasurementKind.count: Transform.sqrt,
  MeasurementKind.proportion: Transform.arcsinSqrt,
  MeasurementKind.continuous: Transform.log,
}


class TransformError(ValueError):
  """A transform could not be applied: a domain violation or an incompatible kind."""


def _requireDomain(transform: Transform, values: list[float], predicate, requirement: str) -> None:
  offending = [value for value in values if not predicate(value)]
  if offending:
    shown = ", ".join(f"{value:g}" for value in offending[:5])
    more = "" if len(offending) <= 5 else f" (and {len(offending) - 5} more)"
    raise TransformError(
      f"{transform.value} transform requires {requirement}; offending values: {shown}{more}"
    )


def applyTransform(transform: Transform, values: Sequence[float], offset: float) -> list[float]:
  """Apply a transform, after adding `offset`, to numeric values, returning transformed floats."""
  data = [float(value) for value in values]
  if offset != 0.0 and transform not in (Transform.log, Transform.log10, Transform.sqrt):
    raise TransformError(f"{transform.value} transform takes no offset, got {offset:g}")
  shifted = [value + offset for value in data]
  plus = f" + {offset:g}" if offset else ""
  if transform is Transform.none:
    return data
  if transform is Transform.sqrt:
    _requireDomain(transform, data, lambda v: v + offset >= 0.0, f"values{plus} >= 0")
    return [math.sqrt(v) for v in shifted]
  if transform in (Transform.log, Transform.log10):
    _requireDomain(transform, data, lambda v: v + offset > 0.0, f"values{plus} > 0")
    function = math.log if transform is Transform.log else math.log10
    return [function(v) for v in shifted]
  if transform is Transform.arcsinSqrt:
    _requireDomain(transform, data, lambda v: 0.0 <= v <= 1.0, "proportions in [0, 1]")
    return [math.asin(math.sqrt(v)) for v in data]
  if transform is Transform.logit:
    _requireDomain(transform, data, lambda v: 0.0 < v < 1.0, "proportions in the open interval (0, 1)")
    return [math.log(v / (1.0 - v)) for v in data]
  raise TransformError(f"unknown transform: {transform}")


def backTransformInterval(transform: Transform, low: float, high: float, offset: float) -> tuple[float, float]:
  """Back-transform an interval on the analysed scale to the original scale."""
  if low > high:
    raise TransformError(f"interval ends out of order: {low} > {high}")
  if transform is Transform.sqrt:
    low, high = max(low, 0.0), max(high, 0.0)
  elif transform is Transform.arcsinSqrt:
    low, high = min(max(low, 0.0), math.pi / 2), min(max(high, 0.0), math.pi / 2)
  return backTransformMean(transform, low, offset), backTransformMean(transform, high, offset)


def backTransformMean(transform: Transform, value: float, offset: float) -> float:
  """Back-transform a value from the transformed scale to the original scale, taking the offset off."""
  scalar = float(value)
  if transform is Transform.none:
    return scalar
  if transform is Transform.sqrt:
    return scalar * scalar - offset
  if transform is Transform.log:
    return math.exp(scalar) - offset
  if transform is Transform.log10:
    return 10.0 ** scalar - offset
  if transform is Transform.arcsinSqrt:
    return math.sin(scalar) ** 2
  if transform is Transform.logit:
    return 1.0 / (1.0 + math.exp(-scalar))
  raise TransformError(f"unknown transform: {transform}")


def checkTransformKind(transform: Transform, measurementKind: MeasurementKind) -> None:
  """Raise if a declared transform is incompatible with the declared measurement kind."""
  if transform is Transform.none or measurementKind is MeasurementKind.unspecified:
    return
  allowed = compatibleTransforms.get(measurementKind, frozenset())
  if transform not in allowed:
    appropriate = ", ".join(sorted(candidate.value for candidate in allowed)) or "none"
    raise TransformError(
      f"{transform.value} transform is not appropriate for {measurementKind.value} data "
      f"(appropriate: {appropriate})"
    )
