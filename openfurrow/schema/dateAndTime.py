# SPDX-License-Identifier: Apache-2.0
"""Dates and times of day as the record writes them: ISO 8601 and nothing else."""

from __future__ import annotations

import datetime
import re
from typing import Annotated

from pydantic import BeforeValidator

_writtenDate = re.compile(r"\d{4}-\d{2}-\d{2}")
_writtenTime = re.compile(r"\d{2}:\d{2}(:\d{2})?")


def _requireWrittenDate(value: object) -> object:
  if isinstance(value, datetime.date) and not isinstance(value, datetime.datetime):
    return value
  if isinstance(value, str) and _writtenDate.fullmatch(value):
    return value
  raise ValueError(f"a date is written YYYY-MM-DD, got {value!r}")


def _requireWrittenTime(value: object) -> object:
  if isinstance(value, datetime.time) and value.tzinfo is None and value.microsecond == 0:
    return value
  if isinstance(value, str) and _writtenTime.fullmatch(value):
    return value
  raise ValueError(f"a time of day is written HH:MM or HH:MM:SS, got {value!r}")


def isCalendarDay(value: str) -> bool:
  """Whether the text is a day of the calendar, written YYYY-MM-DD."""
  if not _writtenDate.fullmatch(value):
    return False
  try:
    datetime.date.fromisoformat(value)
  except ValueError:
    return False
  return True


CalendarDate = Annotated[datetime.date, BeforeValidator(_requireWrittenDate)]
ClockTime = Annotated[datetime.time, BeforeValidator(_requireWrittenTime)]
