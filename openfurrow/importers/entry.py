# SPDX-License-Identifier: Apache-2.0
"""Values typed by a person, read against their rating."""

from __future__ import annotations

import re

from openfurrow.schema.dateAndTime import isCalendarDay
from openfurrow.schema.assessment import AssessmentDataType, Rating, longestText

_number = re.compile(r"^[+-]?(\d+(\.\d*)?|\.\d+)$")


class NothingToRecord:
  """What a person writes in a box when they looked and there was nothing to record: no plant, no sample, nothing to score."""

  def __repr__(self) -> str:
    return notAvailableWord


nothingToRecord = NothingToRecord()
notAvailableWord = "NA"


class EntryRefused(ValueError):
  """A typed value that cannot be a value of its rating; `reasonKey` names why for display."""

  def __init__(self, reasonKey: str, **placeholders: str) -> None:
    super().__init__(reasonKey)
    self.reasonKey = reasonKey
    self.placeholders = placeholders


def readEntry(text: str, rating: Rating, decimalSeparator: str) -> float | str | None | NothingToRecord:
  """The value a typed text stands for; None for an empty box, and `nothingToRecord` for a plot that was looked at and holds nothing.

  A rating that allows the word itself as a value keeps it: the rating's own values are read first.
  """
  text = text.strip()
  if not text:
    return None
  if text.upper() == notAvailableWord and text not in (rating.allowedValues or []):
    return nothingToRecord
  if rating.dataType is AssessmentDataType.text:
    if len(text) > longestText:
      raise EntryRefused("web.entry.refused.tooLong", most=str(longestText))
    return text
  if rating.dataType is AssessmentDataType.date:
    if not isCalendarDay(text):
      raise EntryRefused("web.entry.refused.notADay")
    return text
  if rating.dataType is not AssessmentDataType.numeric:
    if text not in rating.allowedValues:
      raise EntryRefused("web.entry.refused.notCategory", values=" / ".join(rating.allowedValues))
    return text
  if decimalSeparator != ".":
    if decimalSeparator in text and "." in text:
      raise EntryRefused("web.entry.refused.twoDecimalMarks")
    text = text.replace(decimalSeparator, ".")
  if not _number.match(text):
    raise EntryRefused("web.entry.refused.notNumber")
  return float(text)


def writeEntry(value: float | str | None, decimalSeparator: str, notAvailable: bool = False) -> str:
  """A stored value as it is shown in an entry box: as entered, in the reader's decimal mark; the word where there was nothing to record."""
  if notAvailable:
    return notAvailableWord
  if value is None:
    return ""
  if isinstance(value, str):
    return value
  written = str(int(value)) if value.is_integer() else repr(value)
  return written.replace(".", decimalSeparator)
