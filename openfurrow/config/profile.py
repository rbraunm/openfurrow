# SPDX-License-Identifier: Apache-2.0
"""Configuration schema for an OpenFurrow project."""

from __future__ import annotations

import ipaddress
from enum import Enum
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class ImportFormat(str, Enum):
  """Shape of an observation CSV."""

  long = "long"
  wide = "wide"


class LongColumns(BaseModel):
  """Column names carrying each role in a long-format file."""

  model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

  plotNumber: str = Field(default="plotNumber", min_length=1)
  assessmentCode: str = Field(default="assessmentCode", min_length=1)
  value: str = Field(default="value", min_length=1)
  subsample: str | None = Field(
    default=None, min_length=1, description="The column numbering subsamples, for assessments that take them.",
  )
  observedAt: str | None = Field(default=None, min_length=1, description="The column saying when each value was taken.")
  observedBy: str | None = Field(default=None, min_length=1, description="The column naming who took each value.")
  observedWhere: str | None = Field(default=None, min_length=1, description="The column saying where each value was taken.")

  @model_validator(mode="after")
  def distinctColumns(self) -> LongColumns:
    names = [name for name in (self.plotNumber, self.assessmentCode, self.value, self.subsample, self.observedAt,
                               self.observedBy, self.observedWhere) if name]
    if len(set(names)) != len(names):
      raise ValueError("each role of a long-format file maps to a column of its own")
    return self


class WideColumns(BaseModel):
  """Column roles in a wide-format file."""

  model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

  plotNumber: str = Field(default="plotNumber", min_length=1)
  assessmentColumns: dict[str, str] | None = Field(
    default=None,
    description="Column name to the assessment code it holds; None means every other column, named by its code.",
  )
  ignoreColumns: list[str] = Field(
    default_factory=list, description="Columns to skip (extra metadata such as entry, row, range)."
  )

  @model_validator(mode="after")
  def coherentColumns(self) -> WideColumns:
    if len(set(self.ignoreColumns)) != len(self.ignoreColumns):
      raise ValueError("wide-format ignoreColumns contains duplicates")
    if self.plotNumber in self.ignoreColumns:
      raise ValueError(f"wide-format plot column '{self.plotNumber}' is also listed in ignoreColumns")
    if self.assessmentColumns is not None:
      if not self.assessmentColumns:
        raise ValueError("wide-format assessmentColumns, if given, must be non-empty")
      if self.plotNumber in self.assessmentColumns:
        raise ValueError(f"wide-format plot column '{self.plotNumber}' is also an assessment column")
      overlap = set(self.assessmentColumns) & set(self.ignoreColumns)
      if overlap:
        raise ValueError(f"wide-format columns both assessed and ignored: {sorted(overlap)}")
    return self


class ValueParsing(BaseModel):
  """How raw cell text becomes a typed value."""

  model_config = ConfigDict(extra="forbid")

  decimalSeparator: str = Field(default=".", description="Decimal mark in numeric values; '.' or ','.")
  naTokens: list[str] = Field(
    default_factory=lambda: ["", "NA", "na", "N/A"],
    description="Raw cell values treated as explicitly missing.",
  )

  @field_validator("decimalSeparator")
  @classmethod
  def separatorIsDotOrComma(cls, separator: str) -> str:
    if separator not in {".", ","}:
      raise ValueError("decimalSeparator must be '.' or ','")
    return separator

  @model_validator(mode="after")
  def separatorIsNotNaToken(self) -> ValueParsing:
    if self.decimalSeparator in self.naTokens:
      raise ValueError(f"decimalSeparator '{self.decimalSeparator}' cannot also be an NA token")
    return self


class ImportProfile(BaseModel):
  """How an observation CSV is shaped and parsed."""

  model_config = ConfigDict(extra="forbid")

  format: ImportFormat = ImportFormat.long
  long: LongColumns = Field(default_factory=LongColumns)
  wide: WideColumns = Field(default_factory=WideColumns)
  parsing: ValueParsing = Field(default_factory=ValueParsing)

  def withOverrides(
    self,
    *,
    format: ImportFormat | str | None = None,
    long: dict | None = None,
    wide: dict | None = None,
    parsing: dict | None = None,
  ) -> ImportProfile:
    """Return a copy with the given fields overridden."""
    data = self.model_dump(mode="json")
    if format is not None:
      data["format"] = format.value if isinstance(format, ImportFormat) else format
    if long:
      data["long"].update(long)
    if wide:
      data["wide"].update(wide)
    if parsing:
      data["parsing"].update(parsing)
    return ImportProfile.model_validate(data)


class TLSSettings(BaseModel):
  """HTTPS for the service (optional; off by default)."""

  model_config = ConfigDict(extra="forbid")

  enabled: bool = False
  certificateFile: str | None = Field(
    default=None, description="Path to the PEM certificate (chain) file."
  )
  privateKeyFile: str | None = Field(
    default=None, description="Path to the PEM private key file."
  )

  @model_validator(mode="after")
  def certificateRequiredWhenEnabled(self) -> "TLSSettings":
    if not self.enabled:
      return self
    missing = [
      name for name, value in
      (("certificateFile", self.certificateFile), ("privateKeyFile", self.privateKeyFile))
      if not value
    ]
    if missing:
      raise ValueError(f"tls.enabled is true but {', '.join(missing)} is not set")
    return self


defaultMaxUploadBytes = 16 * 1024 * 1024


def isLoopback(host: str | None) -> bool:
  """Whether a host name or address reaches this machine only."""
  if host is None:
    return False
  if host.lower() == "localhost":
    return True
  try:
    return ipaddress.ip_address(host.strip("[]")).is_loopback
  except ValueError:
    return False


class ServiceSettings(BaseModel):
  """How the web service binds, and the address people reach it at."""

  model_config = ConfigDict(extra="forbid")

  host: str = Field(default="127.0.0.1", min_length=1)
  port: int = Field(default=8420, gt=0, lt=65536)
  maxUploadBytes: int = Field(
    default=defaultMaxUploadBytes, gt=0,
    description="Largest accepted request body. Bounds memory use; oversize requests "
                "are rejected with 413 before being read. Trial packages and observation "
                "CSVs are small, so the default (16 MiB) is generous. It is also the largest "
                "file an import keeps as received, on every surface.",
  )
  tls: TLSSettings = Field(default_factory=TLSSettings)
  threads: int = Field(default=16, ge=1, le=256, description="How many requests are served at once.")
  publicAddress: str | None = Field(
    default=None, description="The address people open, such as https://trials.example.edu; needed behind a reverse proxy.",
  )
  trustedProxies: list[str] = Field(
    default_factory=list, description="Addresses or networks of reverse proxies whose X-Forwarded-For is believed.",
  )
  openToNetwork: bool = Field(
    default=False, description="Serve a store without sign-in to other machines: everyone who reaches it may change everything.",
  )

  @field_validator("publicAddress")
  @classmethod
  def isAnOrigin(cls, value: str | None) -> str | None:
    if value is None:
      return None
    parsed = urlparse(value)
    if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.path.strip("/") or parsed.query or parsed.fragment:
      raise ValueError("a public address is a scheme and a host, such as https://trials.example.edu")
    return f"{parsed.scheme}://{parsed.netloc}"

  @field_validator("trustedProxies")
  @classmethod
  def areNetworks(cls, value: list[str]) -> list[str]:
    for network in value:
      ipaddress.ip_network(network)
    return value


class OpenFurrowConfig(BaseModel):
  """Root of the project configuration file."""

  model_config = ConfigDict(extra="forbid", populate_by_name=True)

  importProfile: ImportProfile = Field(default_factory=ImportProfile, alias="import")
  service: ServiceSettings = Field(default_factory=ServiceSettings)
