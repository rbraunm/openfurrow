# SPDX-License-Identifier: Apache-2.0
"""Units of measure and the conversions between the metric system and the units customary in the United States, by the exact factors of NIST SP 811."""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum


class UnitSystem(str, Enum):
  metric = "metric"
  unitedStates = "unitedStates"


class UnitKind(str, Enum):
  mass = "mass"
  volume = "volume"
  length = "length"
  area = "area"


@dataclass(frozen=True)
class Unit:
  """A unit, how many of the base unit of its kind it is (kg, L, m, m2), and the system it belongs to."""

  name: str
  kind: UnitKind
  system: UnitSystem
  size: float


# The international pound, foot and gallon are exact, and every other unit here follows from them.
_pound, _foot, _gallon = 0.45359237, 0.3048, 3.785411784
_known: list[Unit] = [
  Unit("mg", UnitKind.mass, UnitSystem.metric, 1e-6), Unit("g", UnitKind.mass, UnitSystem.metric, 0.001), Unit("kg", UnitKind.mass, UnitSystem.metric, 1.0),
  Unit("q", UnitKind.mass, UnitSystem.metric, 100.0), Unit("dt", UnitKind.mass, UnitSystem.metric, 100.0), Unit("t", UnitKind.mass, UnitSystem.metric, 1000.0),
  Unit("Mg", UnitKind.mass, UnitSystem.metric, 1000.0), Unit("tonne", UnitKind.mass, UnitSystem.metric, 1000.0),
  Unit("oz", UnitKind.mass, UnitSystem.unitedStates, _pound / 16), Unit("lb", UnitKind.mass, UnitSystem.unitedStates, _pound),
  Unit("lbs", UnitKind.mass, UnitSystem.unitedStates, _pound), Unit("cwt", UnitKind.mass, UnitSystem.unitedStates, 100 * _pound),
  Unit("ton", UnitKind.mass, UnitSystem.unitedStates, 2000 * _pound),
  Unit("uL", UnitKind.volume, UnitSystem.metric, 1e-6), Unit("mL", UnitKind.volume, UnitSystem.metric, 0.001), Unit("L", UnitKind.volume, UnitSystem.metric, 1.0),
  Unit("hL", UnitKind.volume, UnitSystem.metric, 100.0), Unit("m3", UnitKind.volume, UnitSystem.metric, 1000.0),
  Unit("fl oz", UnitKind.volume, UnitSystem.unitedStates, _gallon / 128), Unit("pt", UnitKind.volume, UnitSystem.unitedStates, _gallon / 8),
  Unit("qt", UnitKind.volume, UnitSystem.unitedStates, _gallon / 4), Unit("gal", UnitKind.volume, UnitSystem.unitedStates, _gallon),
  Unit("mm", UnitKind.length, UnitSystem.metric, 0.001), Unit("cm", UnitKind.length, UnitSystem.metric, 0.01), Unit("m", UnitKind.length, UnitSystem.metric, 1.0),
  Unit("km", UnitKind.length, UnitSystem.metric, 1000.0),
  Unit("in", UnitKind.length, UnitSystem.unitedStates, _foot / 12), Unit("ft", UnitKind.length, UnitSystem.unitedStates, _foot),
  Unit("yd", UnitKind.length, UnitSystem.unitedStates, 3 * _foot), Unit("mi", UnitKind.length, UnitSystem.unitedStates, 5280 * _foot),
  Unit("cm2", UnitKind.area, UnitSystem.metric, 1e-4), Unit("m2", UnitKind.area, UnitSystem.metric, 1.0), Unit("ha", UnitKind.area, UnitSystem.metric, 10_000.0),
  Unit("in2", UnitKind.area, UnitSystem.unitedStates, (_foot / 12) ** 2), Unit("ft2", UnitKind.area, UnitSystem.unitedStates, _foot ** 2),
  Unit("yd2", UnitKind.area, UnitSystem.unitedStates, 9 * _foot ** 2), Unit("ac", UnitKind.area, UnitSystem.unitedStates, 43_560 * _foot ** 2),
  Unit("acre", UnitKind.area, UnitSystem.unitedStates, 43_560 * _foot ** 2),
]
_spelled = {"m\N{SUPERSCRIPT TWO}": "m2", "cm\N{SUPERSCRIPT TWO}": "cm2", "ft\N{SUPERSCRIPT TWO}": "ft2", "in\N{SUPERSCRIPT TWO}": "in2", "yd\N{SUPERSCRIPT TWO}": "yd2",
            "m\N{SUPERSCRIPT THREE}": "m3", "sq ft": "ft2", "floz": "fl oz", "fl.oz.": "fl oz", "liter": "L", "litre": "L", "ml": "mL", "l": "L"}
# What a unit becomes in the other system when it stands under the line, where one of each is the amount a rate is given on.
_counterpart = {"ha": "ac", "m2": "ft2", "cm2": "in2", "ac": "ha", "acre": "ha", "ft2": "m2", "in2": "cm2", "yd2": "m2", "L": "gal", "hL": "gal", "mL": "fl oz", "m3": "gal",
                "gal": "L", "qt": "L", "pt": "L", "fl oz": "mL", "kg": "lb", "g": "oz", "t": "ton", "Mg": "ton", "q": "cwt", "dt": "cwt", "tonne": "ton",
                "lb": "kg", "lbs": "kg", "oz": "g", "ton": "t", "cwt": "q", "m": "ft", "cm": "in", "mm": "in", "km": "mi", "ft": "m", "in": "cm", "yd": "m", "mi": "km"}
# Which units a converted amount is given in, smallest first: those a label or a report writes, so that pints and hectolitres are read but not written.
_shown: dict[tuple[UnitKind, UnitSystem], tuple[str, ...]] = {
  (UnitKind.mass, UnitSystem.metric): ("mg", "g", "kg", "t"), (UnitKind.mass, UnitSystem.unitedStates): ("oz", "lb", "ton"),
  (UnitKind.volume, UnitSystem.metric): ("mL", "L"), (UnitKind.volume, UnitSystem.unitedStates): ("fl oz", "gal"),
  (UnitKind.length, UnitSystem.metric): ("mm", "cm", "m", "km"), (UnitKind.length, UnitSystem.unitedStates): ("in", "ft", "yd", "mi"),
  (UnitKind.area, UnitSystem.metric): ("cm2", "m2", "ha"), (UnitKind.area, UnitSystem.unitedStates): ("in2", "ft2", "ac"),
}
# Half of the larger unit still reads better than many of the smaller one: 0.89 lb/ac, not 14 oz/ac.
_smallest = 0.5
_byName = {unit.name: unit for unit in _known}


def unitNamed(text: str) -> Unit | None:
  """The unit a text names, or None where it names none here; mg is a milligram and Mg a tonne, so case decides where it must."""
  name = text.strip()
  name = _spelled.get(name, name)
  if name in _byName:
    return _byName[name]
  lowered = {one.name.lower(): one for one in _known if one.name.lower() != "mg"}
  return lowered.get(name.lower())


def sizeIn(text: str, kind: UnitKind) -> float:
  """How many base units of `kind` a unit is; a unit of another kind or none is refused."""
  unit = unitNamed(text)
  if unit is None or unit.kind is not kind:
    raise ValueError(f"{text!r} is no unit of {kind.value}; there are {', '.join(one.name for one in _known if one.kind is kind)}")
  return unit.size


def partsOf(text: str) -> tuple[str, str | None]:
  """A unit as what is measured and what it is measured on, such as kg and ha of kg/ha."""
  over, slash, under = (part.strip() for part in text.partition("/"))
  return over, under if slash else None


def _bestUnit(value: float, kind: UnitKind, system: UnitSystem) -> tuple[str, float]:
  """The unit of the system that shows an amount of `value` base units best, and the amount in it."""
  names = _shown[(kind, system)]
  chosen = names[0]
  for name in names:
    if abs(value) / _byName[name].size >= _smallest:
      chosen = name
  return chosen, value / _byName[chosen].size


def inOtherSystem(value: float, unit: str) -> tuple[float, str] | None:
  """The same amount in the other system of units, or None where the unit is not one of these or already mixes the two.

  An amount on its own becomes its counterpart, as the tables of factors have it: a hectare is 2.471 acres. A rate such as kg/ha keeps its shape: the amount it is given on becomes
  the counterpart, and the amount itself goes in the unit a label writes, the largest that leaves half a unit or more. A ratio of one kind, such as mg/kg, is the same number in
  both systems and has no conversion.
  """
  over, under = partsOf(unit)
  if not over:
    return None
  overUnit, underUnit = unitNamed(over), None if under is None else unitNamed(under)
  if overUnit is None and underUnit is None:
    return None
  if overUnit is not None and underUnit is not None and overUnit.kind is underUnit.kind:
    return None
  systems = {one.system for one in (overUnit, underUnit) if one is not None}
  if len(systems) > 1:
    return None
  other = UnitSystem.unitedStates if systems == {UnitSystem.metric} else UnitSystem.metric
  if underUnit is not None:
    counterpart = _byName[_counterpart[underUnit.name]]
    value, under = value * counterpart.size / underUnit.size, counterpart.name
  if overUnit is not None and underUnit is None:
    counterpart = _byName[_counterpart[overUnit.name]]
    over, value = counterpart.name, value * overUnit.size / counterpart.size
  elif overUnit is not None:
    over, value = _bestUnit(value * overUnit.size, overUnit.kind, other)
  if not math.isfinite(value):
    return None
  return value, over if under is None else f"{over}/{under}"
