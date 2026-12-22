# SPDX-License-Identifier: Apache-2.0
"""Authored text in a Markdown table."""

from __future__ import annotations

import re

_breaking = re.compile("[ \t\n\r\f\v\x1c-\x1f\x85\u2028\u2029]+")


def cellText(text: str) -> str:
  """Text as a table cell: a pipe or a line break in it would end the cell; a no-break space stays one."""
  return _breaking.sub(" ", text).strip().replace("|", "\\|")
