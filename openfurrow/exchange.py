# SPDX-License-Identifier: Apache-2.0
"""Portable exchange: JSON and CSV import/export for trial documents."""

from __future__ import annotations

import csv
import datetime
import io
import json
import zipfile
from typing import Any

from pydantic import BaseModel, ConfigDict, ValidationError

from openfurrow.attachments import AttachmentRecord
from openfurrow.analysisRuns import AnalysisRun, hashOf, written
from openfurrow.received import ReceivedFileRecord, sha256Of
from openfurrow.retention import HoldRecord
from openfurrow.schema.deviation import DeviationError, excludedPlots
from openfurrow.schema.document import TrialDocument, contentHash
from openfurrow.schema.layout import TrialLayout
from openfurrow.schema.valueRecord import ValueRevision
from openfurrow.store.signOffs import SignOff

bundleVersion = 2
documentMember = "trial.json"
manifestMember = "manifest.json"
contextMember = "context.json"
receivedFolder = "received/"
attachmentFolder = "attachments/"


class ExchangeError(ValueError):
  """A file is not a trial document that can be imported."""


def documentBytes(document: TrialDocument) -> bytes:
  """A trial document as deterministic, human-readable JSON: UTF-8 with LF line endings on every platform."""
  return (json.dumps(document.canonicalDict(), sort_keys=True, indent=2) + "\n").encode("utf-8")


def exportJson(document: TrialDocument, path: str) -> None:
  """Write a trial document to a JSON file."""
  with open(path, "wb") as handle:
    handle.write(documentBytes(document))


def readDocument(data: bytes) -> TrialDocument:
  """Validate a trial document's JSON bytes."""
  try:
    content = json.loads(data.decode("utf-8"))
  except (UnicodeDecodeError, json.JSONDecodeError) as error:
    raise ExchangeError(f"not valid JSON: {error}") from error
  try:
    return TrialDocument.model_validate(content)
  except ValidationError as error:
    raise ExchangeError(f"not a valid trial document: {error}") from error


def importJson(path: str) -> TrialDocument:
  """Read and validate a trial document from a JSON file."""
  with open(path, "rb") as handle:
    return readDocument(handle.read())


class BundleManifest(BaseModel):
  model_config = ConfigDict(extra="forbid")

  bundleVersion: int
  trialCode: str
  contentHash: str
  contextSHA256: str
  receivedFiles: list[ReceivedFileRecord]
  attachments: list[AttachmentRecord]


class CarriedSetting(BaseModel):
  """A setting in force for the trial where the bundle was made, and where it was set there."""

  model_config = ConfigDict(extra="forbid")

  key: str
  value: Any
  source: str


class CarriedRun(BaseModel):
  """A kept analysis with everything that was kept of it."""

  model_config = ConfigDict(extra="forbid")

  run: AnalysisRun
  document: dict[str, Any]
  results: dict[str, Any]
  report: str


class BundleContext(BaseModel):
  """What a store knows of a trial beside its document and its files; accounts, permissions and the audit log are not in it."""

  model_config = ConfigDict(extra="forbid")

  closedOn: datetime.date | None = None
  holds: list[HoldRecord] = []
  settings: list[CarriedSetting] = []
  valueHistory: list[ValueRevision] = []
  analysisRuns: list[CarriedRun] = []
  signOffs: list[SignOff] = []


def _json(value: Any) -> bytes:
  return (json.dumps(value, sort_keys=True, indent=2) + "\n").encode("utf-8")


def _member(name: str) -> zipfile.ZipInfo:
  # Fixed, so the archive's bytes depend on the trial alone: zipfile would otherwise write the present time and the
  # system it runs on.
  info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
  info.compress_type = zipfile.ZIP_STORED
  info.create_system = 3
  info.external_attr = 0o644 << 16
  return info


def bundleBytes(document: TrialDocument, files: list[tuple[ReceivedFileRecord, bytes]], context: BundleContext,
                attachments: list[tuple[AttachmentRecord, bytes]]) -> bytes:
  """A trial bundle: the document, a manifest, what the store knows beside them, and the received files' bytes."""
  told = _json(context.model_dump(mode="json"))
  manifest = BundleManifest(bundleVersion=bundleVersion, trialCode=document.package.trial.trialCode,
                            contentHash=contentHash(document), contextSHA256=sha256Of(told), receivedFiles=[record for record, _ in files],
                            attachments=[record for record, _ in attachments])
  for record, content in [*files, *attachments]:
    if len(content) != record.sizeBytes or sha256Of(content) != record.sha256:
      raise ExchangeError(f"file '{record.fileName}' is not the bytes its record names")
  contents = {receivedFolder + record.sha256: content for record, content in files}
  contents |= {attachmentFolder + record.sha256: content for record, content in attachments}
  archive = io.BytesIO()
  with zipfile.ZipFile(archive, "w") as bundle:
    bundle.writestr(_member(documentMember), documentBytes(document))
    bundle.writestr(_member(manifestMember), _json(manifest.model_dump(mode="json")))
    bundle.writestr(_member(contextMember), told)
    for name in sorted(contents):
      bundle.writestr(_member(name), contents[name])
  return archive.getvalue()


def _contextIn(content: bytes, manifest: BundleManifest, document: TrialDocument) -> BundleContext:
  """A bundle's context, checked against the manifest and against the document it is told of."""
  if sha256Of(content) != manifest.contextSHA256:
    raise ExchangeError(f"the bundle's {contextMember} is not the one its manifest names")
  try:
    context = BundleContext.model_validate_json(content)
  except ValidationError as error:
    raise ExchangeError(f"the bundle's {contextMember} is not a trial's context: {error}") from error
  latest = {}
  for one in context.valueHistory:
    key = (one.plotNumber, one.assessmentCode, one.subsample)
    if one.revision != (latest[key].revision if key in latest else 0) + 1:
      raise ExchangeError(f"the bundle's value history of plot {one.plotNumber}, {one.assessmentCode}, is not in one row")
    latest[key] = one
  told = {key: one.value for key, one in latest.items() if not one.removed}
  if told != {(one.plotNumber, one.assessmentCode, one.subsample): one.value for one in document.observations}:
    raise ExchangeError("the bundle's value history does not end in the values of its document")
  for carried in context.analysisRuns:
    run = carried.run
    if run.trialCode != document.package.trial.trialCode or (
      contentHash(TrialDocument.model_validate(carried.document)), hashOf(run.contentHash, run.settings, run.softwareVersion, written(carried.results))
    ) != (run.contentHash, run.runHash):
      raise ExchangeError(f"the bundle's analysis run {run.number} is not the one its hash names")
  return context


def readBundle(data: bytes, maximumMemberBytes: int) -> tuple[
  TrialDocument, list[tuple[ReceivedFileRecord, bytes]], BundleContext, list[tuple[AttachmentRecord, bytes]],
]:
  """The document, received files, context and attachments of a trial bundle, each checked against the manifest."""
  try:
    archive = zipfile.ZipFile(io.BytesIO(data))
  except zipfile.BadZipFile as error:
    raise ExchangeError("not a trial bundle: not a zip archive") from error
  with archive:
    def read(name: str) -> bytes:
      try:
        return archive.read(name)
      except (zipfile.BadZipFile, RuntimeError, NotImplementedError) as error:
        raise ExchangeError(f"bundle member '{name}' cannot be read: {error}") from error

    sizes: dict[str, int] = {}
    for info in archive.infolist():
      if info.filename in sizes:
        raise ExchangeError(f"not a trial bundle: member '{info.filename}' is there twice")
      if info.file_size > maximumMemberBytes:
        raise ExchangeError(f"bundle member '{info.filename}' is {info.file_size} bytes; the limit for a file is "
                            f"{maximumMemberBytes}")
      sizes[info.filename] = info.file_size
    if sum(sizes.values()) > 4 * len(data) + 64 * 1024 * 1024:
      raise ExchangeError(f"the bundle's {len(data)} bytes unpack to {sum(sizes.values())}, more than a trial's files do")
    lacking = [name for name in (documentMember, manifestMember, contextMember) if name not in sizes]
    if lacking:
      raise ExchangeError(f"not a trial bundle: it has no {' and no '.join(lacking)}")
    try:
      told = json.loads(read(manifestMember).decode("utf-8"))
      if isinstance(told, dict) and told.get("bundleVersion") != bundleVersion:
        raise ExchangeError(f"the bundle is of version {told.get('bundleVersion')}, and this build reads version {bundleVersion}")
      manifest = BundleManifest.model_validate(told)
    except (UnicodeDecodeError, json.JSONDecodeError, ValidationError) as error:
      raise ExchangeError(f"the bundle's {manifestMember} is not a manifest: {error}") from error
    document = readDocument(read(documentMember))
    if (document.package.trial.trialCode, contentHash(document)) != (manifest.trialCode, manifest.contentHash):
      raise ExchangeError(
        f"the bundle's {documentMember} is trial '{document.package.trial.trialCode}' with content hash "
        f"{contentHash(document)}; its manifest names '{manifest.trialCode}' with {manifest.contentHash}"
      )
    named = {receivedFolder + record.sha256 for record in manifest.receivedFiles}
    named |= {attachmentFolder + record.sha256 for record in manifest.attachments}
    stray = sorted(set(sizes) - named - {documentMember, manifestMember, contextMember})
    if stray:
      raise ExchangeError(f"the bundle holds members its manifest does not name: {stray}")

    def filesOf(folder: str, records: list, what: str) -> list[tuple]:
      files = []
      for record in records:
        member = folder + record.sha256
        if member not in sizes:
          raise ExchangeError(f"the bundle lacks '{member}', the bytes of {what} '{record.fileName}'")
        content = read(member)
        if len(content) != record.sizeBytes or sha256Of(content) != record.sha256:
          raise ExchangeError(f"bundle member '{member}' is not the {record.sizeBytes} bytes with that SHA-256 the "
                              f"manifest names for {what} '{record.fileName}'")
        files.append((record, content))
      return files

    files = filesOf(receivedFolder, manifest.receivedFiles, "received file")
    attachments = filesOf(attachmentFolder, manifest.attachments, "attachment")
    context = _contextIn(read(contextMember), manifest, document)
  return document, files, context, attachments


def exportObservationsCsv(document: TrialDocument, path: str) -> None:
  """Write observations as long-format CSV, annotated with block and treatment."""
  layout = TrialLayout.forPackage(document.package, document.layout, document.checkPlots)
  try:
    excludedBy = {
      assessmentCode: excludedPlots(assessmentCode, document.package, layout, document.deviations)
      for assessmentCode in sorted({observation.assessmentCode for observation in document.observations})
    }
  except DeviationError as error:
    raise ExchangeError(f"the observations cannot be written with what excludes them: {error}") from error
  plotInfo = {plot.plotNumber: (plot.block, plot.treatmentCode, "") for plot in document.layout}
  plotInfo |= {
    check.plotNumber: (check.block, "", " ".join(str(number) for number in check.pairedPlots))
    for check in document.checkPlots
  }
  orderedObservations = sorted(
    document.observations, key=lambda row: (row.plotNumber, row.assessmentCode, row.subsample or 0),
  )

  with open(path, "w", encoding="utf-8", newline="") as handle:
    writer = csv.writer(handle)
    writer.writerow([
      "plotNumber", "block", "treatment", "checkFor", "assessmentCode", "subsample", "value", "excludedBy",
    ])
    for observation in orderedObservations:
      block, treatment, checkFor = plotInfo[observation.plotNumber]
      value = "" if observation.value is None else observation.value
      subsample = "" if observation.subsample is None else observation.subsample
      excluding = excludedBy[observation.assessmentCode].get(observation.plotNumber, [])
      writer.writerow([
        observation.plotNumber, block, treatment, checkFor, observation.assessmentCode, subsample, value,
        " ".join(str(deviation.number) for deviation in excluding),
      ])
