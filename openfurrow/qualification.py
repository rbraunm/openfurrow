# SPDX-License-Identifier: Apache-2.0
"""Qualifying an installation: what is installed, whether it is whole, and whether it still computes what it says."""

from __future__ import annotations

import base64
import datetime
import hashlib
import platform
import sys
from importlib import metadata
from pathlib import Path
from typing import Any

from packaging.requirements import Requirement
from packaging.version import Version
from pydantic import BaseModel, ConfigDict

from openfurrow.health import Check, Level, worst
from openfurrow.i18n import availableLocales, loadCatalog, sourceLocale
from openfurrow.store.database import storeVersion
from openfurrow.version import schemaVersion, softwareVersion

qualificationTaskName = "qualify"
_root = Path(__file__).resolve().parent
_kept = (".py", ".json", ".html", ".css", ".js", ".txt")


class QualificationReport(BaseModel):
  """What one qualification run found: the installation, and whether it is whole and computes what it says."""

  model_config = ConfigDict(extra="forbid")

  at: datetime.datetime
  softwareVersion: str
  schemaVersion: str
  storeVersion: int
  pythonVersion: str
  platform: str
  installedAt: str
  filesDigest: str
  dependencies: dict[str, str]
  checks: list[Check]

  @property
  def verdict(self) -> Level:
    return worst(self.checks)


def installedFiles() -> list[tuple[str, str]]:
  """Every file of the installed package with its SHA-256, by its path below the package."""
  found = []
  for path in sorted(_root.rglob("*")):
    if path.is_file() and path.suffix in _kept and "__pycache__" not in path.parts:
      found.append((path.relative_to(_root).as_posix(), hashlib.sha256(path.read_bytes()).hexdigest()))
  return found


def filesDigest(files: list[tuple[str, str]]) -> str:
  """One digest over the installed files: any file added, changed or taken away gives another."""
  return hashlib.sha256("\n".join(f"{name} {digest}" for name, digest in files).encode("utf-8")).hexdigest()


def _recordedHashes() -> dict[str, str] | None:
  """What the installed distribution's RECORD says each of the package's files hashes to, or None where there is no record."""
  try:
    distribution = metadata.distribution("openfurrow")
  except metadata.PackageNotFoundError:
    return None
  recorded = {}
  for file in distribution.files or []:
    if file.hash is None or file.hash.mode != "sha256" or not str(file).startswith("openfurrow/"):
      continue
    padded = file.hash.value + "=" * (-len(file.hash.value) % 4)
    recorded[str(file).split("/", 1)[1]] = base64.urlsafe_b64decode(padded).hex()
  return recorded or None


def _filesCheck(files: list[tuple[str, str]], digest: str, before: tuple[str, str, datetime.datetime] | None) -> Check:
  """Whether what is installed is what was installed at the last qualification."""
  facts: dict[str, Any] = {"files": len(files), "digest": digest}
  if before is None:
    return Check(name="files", state="first", level=Level.ok, facts=facts)
  wasVersion, wasDigest, wasAt = before
  if wasDigest == digest:
    return Check(name="files", state="unchanged", level=Level.ok, facts=facts | {"wasAt": wasAt})
  if wasVersion == softwareVersion:
    return Check(name="files", state="changedWithinAVersion", level=Level.failed,
                 facts=facts | {"wasDigest": wasDigest, "wasAt": wasAt})
  return Check(name="files", state="changedWithTheVersion", level=Level.ok,
               facts=facts | {"wasVersion": wasVersion, "wasAt": wasAt})


def _recordCheck(files: list[tuple[str, str]]) -> Check:
  """Whether every file of the package hashes to what the installation recorded for it."""
  recorded = _recordedHashes()
  if recorded is None:
    return Check(name="record", state="noRecord", level=Level.warning, facts={"installedAt": str(_root)})
  held = dict(files)
  differ = sorted(name for name, digest in recorded.items() if held.get(name) != digest)
  missing = sorted(name for name in held if name not in recorded)
  if differ:
    return Check(name="record", state="differs", level=Level.failed,
                 facts={"recorded": len(recorded), "differing": len(differ), "differ": differ[:20]})
  return Check(name="record", state="whole", level=Level.ok, facts={"recorded": len(recorded), "unrecorded": len(missing)})


def dependencyVersions() -> dict[str, str]:
  """Each package OpenFurrow requires at run time, with the version installed beside it."""
  found = {}
  for text in metadata.requires("openfurrow") or []:
    requirement = Requirement(text)
    if requirement.marker is not None and not requirement.marker.evaluate():
      continue
    try:
      found[requirement.name] = metadata.version(requirement.name)
    except metadata.PackageNotFoundError:
      found[requirement.name] = ""
  return found


def _dependencyCheck(versions: dict[str, str]) -> Check:
  """Whether every required package is installed at a version its requirement allows."""
  absent, outside = [], []
  for text in metadata.requires("openfurrow") or []:
    requirement = Requirement(text)
    if requirement.marker is not None and not requirement.marker.evaluate():
      continue
    held = versions.get(requirement.name, "")
    if not held:
      absent.append(requirement.name)
    elif requirement.specifier and not requirement.specifier.contains(Version(held), prereleases=True):
      outside.append(f"{requirement.name} {held} is not {requirement.specifier}")
  if absent or outside:
    return Check(name="dependencies", state="unmet", level=Level.failed,
                 facts={"required": len(versions), "absent": absent, "outside": outside})
  return Check(name="dependencies", state="met", level=Level.ok, facts={"required": len(versions)})


def _localeCheck() -> Check:
  """Whether every shipped locale answers for every message of the source locale."""
  wanted = set(loadCatalog(sourceLocale).keys)
  lacking = {}
  for locale in availableLocales():
    missing = sorted(wanted - set(loadCatalog(locale).keys))
    if missing:
      lacking[locale] = missing[:10]
  facts: dict[str, Any] = {"locales": sorted(availableLocales()), "messages": len(wanted)}
  if lacking:
    return Check(name="locales", state="lacking", level=Level.failed, facts=facts | {"lacking": lacking})
  return Check(name="locales", state="whole", level=Level.ok, facts=facts)


def _storeCheck(found: int) -> Check:
  if found == storeVersion:
    return Check(name="store", state="current", level=Level.ok, facts={"store": found})
  return Check(name="store", state="behind" if found < storeVersion else "ahead", level=Level.failed,
               facts={"store": found, "build": storeVersion})


def _figuresCheck(agreeing: int, figures: int, analyses: int) -> Check:
  facts = {"agreeing": agreeing, "figures": figures, "analyses": analyses}
  if agreeing == figures:
    return Check(name="figures", state="reproduced", level=Level.ok, facts={"figures": figures, "analyses": analyses})
  return Check(name="figures", state="differ", level=Level.failed, facts=facts)


def _roundTripCheck(matches: bool, storedHash: str, roundTripHash: str) -> Check:
  if matches:
    return Check(name="roundTrip", state="same", level=Level.ok, facts={"contentHash": storedHash})
  return Check(name="roundTrip", state="differs", level=Level.failed, facts={"contentHash": storedHash, "roundTripHash": roundTripHash})


def installationFacts(at: datetime.datetime, storeAt: int, checks: list[Check]) -> QualificationReport:
  """The report of one run: what is installed, and what each check found."""
  files = installedFiles()
  return QualificationReport(
    at=at, softwareVersion=softwareVersion, schemaVersion=schemaVersion, storeVersion=storeAt,
    pythonVersion=platform.python_version(), platform=f"{platform.system()} {platform.release()} ({sys.platform})",
    installedAt=str(_root), filesDigest=filesDigest(files), dependencies=dependencyVersions(), checks=checks)


def qualificationChecks(storeAt: int, before: tuple[str, str, datetime.datetime] | None, figures: tuple[int, int, int],
                        roundTrip: tuple[bool, str, str], health: list[Check]) -> list[Check]:
  """Every check of a qualification: what is installed, then what it computes."""
  files = installedFiles()
  return [
    _filesCheck(files, filesDigest(files), before),
    _recordCheck(files),
    _dependencyCheck(dependencyVersions()),
    _localeCheck(),
    _storeCheck(storeAt),
    _figuresCheck(*figures),
    _roundTripCheck(*roundTrip),
    *[check.model_copy(update={"name": f"health.{check.name}"}) for check in health],
  ]


def qualificationMarkdown(report: QualificationReport, translator) -> str:
  """The report as a document the facility keeps, in the reader's language."""
  lines = [
    f"# {translator.text('qualification.heading')}", "",
    translator.text("qualification.intro", software=report.softwareVersion, at=translator.moment(report.at)), "",
    f"## {translator.text('qualification.installation')}", "",
    "| " + translator.text("qualification.column.fact") + " | " + translator.text("qualification.column.value") + " |", "|---|---|",
    f"| {translator.text('qualification.fact.softwareVersion')} | {report.softwareVersion} |",
    f"| {translator.text('qualification.fact.schemaVersion')} | {report.schemaVersion} |",
    f"| {translator.text('qualification.fact.storeVersion')} | {translator.integer(report.storeVersion)} |",
    f"| {translator.text('qualification.fact.pythonVersion')} | {report.pythonVersion} |",
    f"| {translator.text('qualification.fact.platform')} | {report.platform} |",
    f"| {translator.text('qualification.fact.installedAt')} | {report.installedAt} |",
    f"| {translator.text('qualification.fact.filesDigest')} | {report.filesDigest} |",
    "",
    f"## {translator.text('qualification.dependencies')}", "",
    "| " + translator.text("qualification.column.package") + " | " + translator.text("qualification.column.version") + " |", "|---|---|",
    *[f"| {name} | {version or translator.text('qualification.absent')} |" for name, version in sorted(report.dependencies.items())],
    "",
    f"## {translator.text('qualification.checks')}", "",
    "| " + translator.text("qualification.column.check") + " | " + translator.text("qualification.column.outcome") + " |", "|---|---|",
  ]
  for check in report.checks:
    lines.append(f"| {checkName(check, translator)} | {checkText(check, translator)} |")
  lines += ["", translator.text(f"qualification.verdict.{report.verdict.value}"), ""]
  return "\n".join(lines)


def checkName(check: Check, translator) -> str:
  if check.name.startswith("health."):
    return translator.text(f"web.status.part.{check.name.split('.', 1)[1]}")
  return translator.text(f"qualification.check.{check.name}")


def checkText(check: Check, translator) -> str:
  if check.name.startswith("health."):
    from openfurrow.health import checkText as healthText
    return healthText(check.model_copy(update={"name": check.name.split(".", 1)[1]}), translator)
  def shown(value: Any) -> str:
    if isinstance(value, list):
      return ", ".join(str(one) for one in value)
    if isinstance(value, dict):
      return "; ".join(f"{one}: {', '.join(more)}" for one, more in value.items())
    if isinstance(value, datetime.datetime):
      return translator.moment(value)
    return translator.integer(value) if isinstance(value, int) and not isinstance(value, bool) else str(value)

  return translator.text(f"qualification.state.{check.name}.{check.state}",
                         **{name: shown(value) for name, value in check.facts.items()})
