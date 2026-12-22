# SPDX-License-Identifier: Apache-2.0
"""Numbers, dates and times for display, as Unicode's CLDR has each locale write them (cldr.json, made by scripts/cldrFormats.py)."""

from __future__ import annotations

import functools
import json
import re
from dataclasses import dataclass
from datetime import date, datetime, time
from pathlib import Path


class FormattingError(Exception):
  """A locale has no formatting rules, or a value cannot be formatted."""


@dataclass(frozen=True)
class LocaleFormat:
  """How one locale writes numbers and moments; dates and times as CLDR's patterns."""

  decimalSeparator: str
  groupSeparator: str
  minusSign: str
  leastGrouped: int
  date: str
  time: str
  timeWithSeconds: str
  moment: str
  beforeNoon: str
  afterNoon: str


@functools.cache
def _formats() -> dict[str, LocaleFormat]:
  table = json.loads((Path(__file__).parent / "cldr.json").read_text(encoding="utf-8"))
  return {locale: LocaleFormat(**rules) for locale, rules in table["locales"].items()}


def formatFor(locale: str) -> LocaleFormat:
  """The formatting rules for `locale`; raises if there are none."""
  if locale not in _formats():
    raise FormattingError(f"no formatting rules for locale '{locale}'; known: {', '.join(sorted(_formats()))}")
  return _formats()[locale]


def _localized(plain: str, rules: LocaleFormat, useGrouping: bool) -> str:
  """A number Python wrote, with the locale's signs. A number is grouped once as many digits as the locale asks for stand before its first separator."""
  sign, digits = (rules.minusSign, plain[1:]) if plain.startswith("-") else ("", plain)
  whole, point, fraction = digits.partition(".")
  if useGrouping and len(whole) >= 3 + rules.leastGrouped:
    whole = f"{int(whole):,}".replace(",", rules.groupSeparator)
  return sign + whole + (rules.decimalSeparator if point else "") + fraction


def formatNumber(value: float | None, locale: str, decimals: int, useGrouping: bool = False, absent: str = "-") -> str:
  """Render a number for display in `locale` to a fixed number of decimals."""
  return absent if value is None else _localized(f"{value:.{decimals}f}", formatFor(locale), useGrouping)


def formatInteger(value: int, locale: str, useGrouping: bool = False) -> str:
  """Render an integer for display in `locale`."""
  return _localized(str(value), formatFor(locale), useGrouping)


def _byPattern(pattern: str, moment: date | time, rules: LocaleFormat) -> str:
  def part(found: re.Match) -> str:
    token = found[0]
    if token.startswith("'"):
      return token.strip("'") or "'"
    value = {
      "y": lambda: moment.year, "M": lambda: moment.month, "d": lambda: moment.day, "H": lambda: moment.hour, "h": lambda: moment.hour % 12 or 12,
      "m": lambda: moment.minute, "s": lambda: moment.second, "a": lambda: rules.afterNoon if moment.hour >= 12 else rules.beforeNoon}.get(token[0])
    if value is None or (token[0] == "M" and len(token) > 2):
      raise FormattingError(f"the pattern '{pattern}' has a part '{token}' that is not known here")
    return str(value()).zfill(len(token))

  return re.sub(r"'[^']*'|([A-Za-z])\1*", part, pattern)


def formatDate(value: date, locale: str) -> str:
  """Render a date for display in `locale`."""
  rules = formatFor(locale)
  return _byPattern(rules.date, value, rules)


def formatTime(value: time, locale: str) -> str:
  """Render a time of day for display in `locale`, its seconds where it has any."""
  rules = formatFor(locale)
  return _byPattern(rules.timeWithSeconds if value.second else rules.time, value, rules)


def formatMoment(value: datetime, locale: str) -> str:
  """Render a date with its time for display in `locale`."""
  return formatFor(locale).moment.format(formatTime(value.time(), locale), formatDate(value, locale))


_rightToLeftLanguages = {"ar", "fa", "ur", "he", "ps", "sd", "ug", "yi"}


def textDirection(locale: str) -> str:
  """The base text direction for `locale`: 'rtl' for right-to-left scripts, else 'ltr'."""
  language = locale.replace("_", "-").split("-")[0].lower()
  return "rtl" if language in _rightToLeftLanguages else "ltr"
