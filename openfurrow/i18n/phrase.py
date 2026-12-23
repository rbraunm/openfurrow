# SPDX-License-Identifier: Apache-2.0
"""A phrase: a message of the catalog and what fills it, said in the reader's language where it is shown."""

from __future__ import annotations

import datetime
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Phrase:
  """A message of the catalog and what fills it: text, a date, a list of codes, or another phrase."""

  key: str
  values: dict[str, Any] = field(default_factory=dict)

  def said(self, translator) -> str:
    def shown(value) -> str:
      if isinstance(value, Phrase):
        return value.said(translator)
      if isinstance(value, datetime.date):
        return translator.date(value)
      if isinstance(value, (list, tuple)):
        return ", ".join(shown(item) for item in value)
      return str(value)

    return translator.text(self.key, **{name: shown(value) for name, value in self.values.items()})
