# SPDX-License-Identifier: Apache-2.0
"""Locale-aware formatting of numbers and dates for display."""

from __future__ import annotations

from datetime import date, time


class LocaleFormat:
  """How one locale renders numbers and dates for display."""

  def __init__(
    self,
    decimalSeparator: str,
    groupSeparator: str,
    dateOrder: str,
  ) -> None:
    self.decimalSeparator = decimalSeparator
    self.groupSeparator = groupSeparator
    self.dateOrder = dateOrder


class FormattingError(Exception):
  """A locale has no formatting rules, or a value cannot be formatted."""


_localeFormats: dict[str, LocaleFormat] = {
  "en-US": LocaleFormat(decimalSeparator=".", groupSeparator=",", dateOrder="MDY"),
  "en-GB": LocaleFormat(decimalSeparator=".", groupSeparator=",", dateOrder="DMY"),
  "es": LocaleFormat(decimalSeparator=",", groupSeparator=".", dateOrder="DMY"),
  "fr": LocaleFormat(decimalSeparator=",", groupSeparator=" ", dateOrder="DMY"),
  "ar": LocaleFormat(decimalSeparator=".", groupSeparator=",", dateOrder="DMY"),
}


def formatFor(locale: str) -> LocaleFormat:
  """The formatting rules for `locale`; raises if there are none."""
  if locale not in _localeFormats:
    raise FormattingError(
      f"no formatting rules for locale '{locale}'; known: {', '.join(sorted(_localeFormats))}"
    )
  return _localeFormats[locale]


def formatNumber(
  value: float | None,
  locale: str,
  decimals: int,
  useGrouping: bool = False,
  absent: str = "-",
) -> str:
  """Render a number for display in `locale` to a fixed number of decimals."""
  if value is None:
    return absent
  rules = formatFor(locale)
  rendered = f"{value:,.{decimals}f}" if useGrouping else f"{value:.{decimals}f}"

  # Python formats with US conventions; swap in the locale's separators. The temporary
  # placeholder avoids clobbering a locale whose group separator is the US decimal point.
  rendered = rendered.replace(",", "\x00").replace(".", rules.decimalSeparator)
  return rendered.replace("\x00", rules.groupSeparator if useGrouping else "")


def formatInteger(value: int, locale: str, useGrouping: bool = False) -> str:
  """Render an integer for display in `locale`."""
  rules = formatFor(locale)
  if not useGrouping:
    return str(value)
  return f"{value:,}".replace(",", rules.groupSeparator)


def formatDate(value: date, locale: str) -> str:
  """Render a date for display in `locale`."""
  rules = formatFor(locale)
  day, month, year = f"{value.day:02d}", f"{value.month:02d}", f"{value.year:04d}"
  if rules.dateOrder == "MDY":
    return f"{month}/{day}/{year}"
  if rules.dateOrder == "DMY":
    return f"{day}/{month}/{year}"
  if rules.dateOrder == "YMD":
    return f"{year}-{month}-{day}"
  raise FormattingError(f"locale '{locale}' has an unknown date order '{rules.dateOrder}'")


def formatTime(value: time, locale: str) -> str:
  """Render a time of day for display in `locale`."""
  formatFor(locale)
  return value.isoformat(timespec="seconds" if value.second else "minutes")


_rightToLeftLanguages = {"ar", "fa", "ur", "he", "ps", "sd", "ug", "yi"}


def textDirection(locale: str) -> str:
  """The base text direction for `locale`: 'rtl' for right-to-left scripts, else 'ltr'."""
  language = locale.replace("_", "-").split("-")[0].lower()
  return "rtl" if language in _rightToLeftLanguages else "ltr"
