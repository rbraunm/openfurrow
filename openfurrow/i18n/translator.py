# SPDX-License-Identifier: Apache-2.0
"""The translator: one object a user-facing surface uses to produce localized text."""

from __future__ import annotations

import math

from datetime import date, datetime, time

from openfurrow.i18n.catalog import (
  Catalog,
  MessageError,
  MessageStatus,
  loadCatalog,
  placeholdersIn,
)
from openfurrow.i18n.formatting import (
  formatDate,
  formatFor,
  formatInteger,
  formatMoment,
  formatNumber,
  formatTime,
  textDirection,
)


class Translator:
  """Resolves keyed messages and formats values for one locale."""

  def __init__(self, catalog: Catalog) -> None:
    self._catalog = catalog

  @property
  def locale(self) -> str:
    return self._catalog.locale

  @property
  def decimalSeparator(self) -> str:
    """The decimal mark this locale writes numbers with."""
    return formatFor(self._catalog.locale).decimalSeparator

  @property
  def direction(self) -> str:
    """The base text direction for this locale: 'rtl' or 'ltr'."""
    return textDirection(self._catalog.locale)

  @property
  def isAuthoritative(self) -> bool:
    """False if any string in this locale is an unreviewed machine draft."""
    return self._catalog.isAuthoritative

  def statusSummary(self) -> dict[MessageStatus, int]:
    return self._catalog.statusSummary()

  def text(self, key: str, **placeholders: object) -> str:
    """The localized text for `key`, with its placeholders filled in."""
    template = self._catalog.text(key)
    expected = placeholdersIn(template)
    supplied = set(placeholders)

    if expected - supplied:
      raise MessageError(
        f"message '{key}' ({self.locale}) needs placeholder(s) "
        f"{sorted(expected - supplied)} that were not supplied"
      )
    if supplied - expected:
      raise MessageError(
        f"message '{key}' ({self.locale}) was given placeholder(s) "
        f"{sorted(supplied - expected)} that it does not use"
      )
    return template.format(**placeholders)

  def template(self, key: str) -> str:
    """A message with its placeholders still in it, for a page that fills them in itself."""
    return self._catalog.text(key)

  def number(
    self,
    value: float | None,
    decimals: int,
    useGrouping: bool = False,
    absent: str = "-",
  ) -> str:
    """Format a number for display in this locale."""
    return formatNumber(value, self.locale, decimals, useGrouping=useGrouping, absent=absent)

  def significant(self, value: float, digits: int = 4) -> str:
    """A number to so many significant digits, for a figure of any size."""
    return self.number(value, decimals=0 if value == 0.0 else max(0, digits - 1 - math.floor(math.log10(abs(value)))))

  def integer(self, value: int, useGrouping: bool = False) -> str:
    """Format an integer for display in this locale."""
    return formatInteger(value, self.locale, useGrouping=useGrouping)

  def date(self, value: date) -> str:
    """Format a date for display in this locale."""
    return formatDate(value, self.locale)

  def time(self, value: time) -> str:
    """Format a time of day for display in this locale."""
    return formatTime(value, self.locale)

  def moment(self, value: datetime) -> str:
    """Format a date with its time for display in this locale."""
    return formatMoment(value, self.locale)


def translatorFor(locale: str) -> Translator:
  """Build the translator for `locale`; raises if it has no catalog."""
  return Translator(loadCatalog(locale))
