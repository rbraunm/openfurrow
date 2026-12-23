# SPDX-License-Identifier: Apache-2.0
"""The sheet a report is printed on: what a page is, in the units a Word file and a style sheet each take."""

from __future__ import annotations

from enum import Enum


class PaperSize(str, Enum):
  """The sheet a printed report is laid out for."""

  letter = "letter"
  a4 = "a4"

  @property
  def twips(self) -> tuple[int, int]:
    """The sheet's width and height in twentieths of a point, as OOXML states a page."""
    return (12240, 15840) if self is PaperSize.letter else (11906, 16838)

  @property
  def cssSize(self) -> str:
    """The sheet as the CSS @page rule names it."""
    return "letter" if self is PaperSize.letter else "A4"
