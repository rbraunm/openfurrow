# SPDX-License-Identifier: Apache-2.0
"""The places trials live in."""

from __future__ import annotations

import re

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

defaultLevelCodes = ("organization", "project", "study")
placeCodePattern = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def checkPlaceCode(code: str) -> str:
  if not placeCodePattern.match(code):
    raise ValueError(f"'{code}' is not a code: letters, digits, '.', '_' and '-', starting with a letter or digit")
  return code


def splitPath(path: str) -> list[str]:
  """The codes of a place path, each checked."""
  codes = path.split("/")
  for code in codes:
    checkPlaceCode(code)
  return codes


class HierarchyLevel(BaseModel):
  """One level of the hierarchy."""

  model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

  levelCode: str
  name: str | None = Field(default=None, min_length=1)

  @field_validator("levelCode")
  @classmethod
  def codeIsACode(cls, levelCode: str) -> str:
    return checkPlaceCode(levelCode)

  @model_validator(mode="after")
  def customLevelIsNamed(self) -> HierarchyLevel:
    if self.name is None and self.levelCode not in defaultLevelCodes:
      raise ValueError(f"level '{self.levelCode}' is not built in, so it needs a name")
    return self


class Place(BaseModel):
  """A place in the hierarchy: its path, its level and its name."""

  model_config = ConfigDict(extra="forbid")

  path: str
  levelCode: str
  name: str
