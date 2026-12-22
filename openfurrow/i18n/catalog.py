# SPDX-License-Identifier: Apache-2.0
"""Keyed message catalogs."""

from __future__ import annotations

import functools
import json
from enum import Enum
from pathlib import Path
from string import Formatter

sourceLocale = "en-US"

_localeDirectory = Path(__file__).parent / "locales"


class MessageStatus(Enum):
  """Provenance of a single translated string."""

  source = "source"
  machineDraft = "machineDraft"
  humanApproved = "humanApproved"


class MessageError(Exception):
  """A message could not be resolved: unknown locale, missing key, bad placeholders."""


class Catalog:
  """The messages for one locale, with each string's translation status."""

  def __init__(self, locale: str, messages: dict[str, tuple[str, MessageStatus]]) -> None:
    self.locale = locale
    self._messages = messages

  @property
  def keys(self) -> set[str]:
    return set(self._messages)

  def text(self, key: str) -> str:
    """The raw (unformatted) text for `key`; raises if the locale does not define it."""
    if key not in self._messages:
      raise MessageError(f"locale '{self.locale}' has no message for key '{key}'")
    return self._messages[key][0]

  def status(self, key: str) -> MessageStatus:
    """The translation status of one string."""
    if key not in self._messages:
      raise MessageError(f"locale '{self.locale}' has no message for key '{key}'")
    return self._messages[key][1]

  @functools.cached_property
  def isAuthoritative(self) -> bool:
    """True only when every string is source or human-approved."""
    return all(
      status is not MessageStatus.machineDraft for _, status in self._messages.values()
    )

  def statusSummary(self) -> dict[MessageStatus, int]:
    """How many strings sit at each status -- the per-locale audit view."""
    summary = {status: 0 for status in MessageStatus}
    for _, status in self._messages.values():
      summary[status] += 1
    return summary


def availableLocales() -> list[str]:
  """Every locale with a catalog on disk."""
  return sorted(path.stem for path in _localeDirectory.glob("*.json"))


def loadCatalog(locale: str) -> Catalog:
  """Load one locale's catalog from disk; raises if it is absent or malformed."""
  path = _localeDirectory / f"{locale}.json"
  if not path.exists():
    raise MessageError(
      f"no catalog for locale '{locale}'; available: {', '.join(availableLocales())}"
    )
  return _readCatalog(path, path.stat().st_mtime_ns)


@functools.lru_cache(maxsize=32)
def _readCatalog(path: Path, changedAt: int) -> Catalog:
  locale = path.stem
  document = json.loads(path.read_text(encoding="utf-8"))
  if document.get("locale") != locale:
    raise MessageError(
      f"catalog '{path.name}' declares locale '{document.get('locale')}', expected '{locale}'"
    )

  messages: dict[str, tuple[str, MessageStatus]] = {}
  for key, entry in document["messages"].items():
    try:
      status = MessageStatus(entry["status"])
    except (KeyError, ValueError) as error:
      raise MessageError(f"message '{key}' in locale '{locale}' has an invalid status") from error
    messages[key] = (entry["text"], status)
  return Catalog(locale, messages)


def placeholdersIn(text: str) -> set[str]:
  """The named placeholders a message text uses, e.g. {'title'} for 'Report: {title}'."""
  return {name for _, name, _, _ in Formatter().parse(text) if name}
