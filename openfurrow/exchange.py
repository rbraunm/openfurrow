# SPDX-License-Identifier: Apache-2.0
"""Portable exchange: JSON and CSV import/export for trial documents."""

from __future__ import annotations

import csv
import io
import json
import zipfile

from pydantic import BaseModel, ConfigDict, ValidationError

from openfurrow.received import ReceivedFileRecord, sha256Of
from openfurrow.schema.deviation import DeviationError, excludedPlots
from openfurrow.schema.document import TrialDocument, contentHash
from openfurrow.schema.layout import TrialLayout

bundleVersion = 1
documentMember = "trial.json"
manifestMember = "manifest.json"
receivedFolder = "received/"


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
  receivedFiles: list[ReceivedFileRecord]


def _member(name: str) -> zipfile.ZipInfo:
  # Fixed, so the archive's bytes depend on the trial alone: zipfile would otherwise write the present time and the
  # system it runs on.
  info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
  info.compress_type = zipfile.ZIP_STORED
  info.create_system = 3
  info.external_attr = 0o644 << 16
  return info


def bundleBytes(document: TrialDocument, files: list[tuple[ReceivedFileRecord, bytes]]) -> bytes:
  """A trial bundle: the document, a manifest, and the received files' bytes."""
  manifest = BundleManifest(bundleVersion=bundleVersion, trialCode=document.package.trial.trialCode,
                            contentHash=contentHash(document), receivedFiles=[record for record, _ in files])
  for record, content in files:
    if len(content) != record.sizeBytes or sha256Of(content) != record.sha256:
      raise ExchangeError(f"received file '{record.fileName}' is not the bytes its record names")
  contents = {record.sha256: content for record, content in files}
  archive = io.BytesIO()
  with zipfile.ZipFile(archive, "w") as bundle:
    bundle.writestr(_member(documentMember), documentBytes(document))
    bundle.writestr(_member(manifestMember),
                    (json.dumps(manifest.model_dump(mode="json"), sort_keys=True, indent=2) + "\n").encode("utf-8"))
    for digest in sorted(contents):
      bundle.writestr(_member(receivedFolder + digest), contents[digest])
  return archive.getvalue()


def readBundle(data: bytes, maximumMemberBytes: int) -> tuple[TrialDocument, list[tuple[ReceivedFileRecord, bytes]]]:
  """The document and received files of a trial bundle, each checked against the manifest."""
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
    lacking = [name for name in (documentMember, manifestMember) if name not in sizes]
    if lacking:
      raise ExchangeError(f"not a trial bundle: it has no {' and no '.join(lacking)}")
    try:
      manifest = BundleManifest.model_validate(json.loads(read(manifestMember).decode("utf-8")))
    except (UnicodeDecodeError, json.JSONDecodeError, ValidationError) as error:
      raise ExchangeError(f"the bundle's {manifestMember} is not a manifest: {error}") from error
    if manifest.bundleVersion != bundleVersion:
      raise ExchangeError(f"the bundle is of version {manifest.bundleVersion}, and this build reads version {bundleVersion}")
    document = readDocument(read(documentMember))
    if (document.package.trial.trialCode, contentHash(document)) != (manifest.trialCode, manifest.contentHash):
      raise ExchangeError(
        f"the bundle's {documentMember} is trial '{document.package.trial.trialCode}' with content hash "
        f"{contentHash(document)}; its manifest names '{manifest.trialCode}' with {manifest.contentHash}"
      )
    named = {receivedFolder + record.sha256 for record in manifest.receivedFiles}
    stray = sorted(set(sizes) - named - {documentMember, manifestMember})
    if stray:
      raise ExchangeError(f"the bundle holds members its manifest does not name: {stray}")
    files = []
    for record in manifest.receivedFiles:
      member = receivedFolder + record.sha256
      if member not in sizes:
        raise ExchangeError(f"the bundle lacks '{member}', the bytes of received file '{record.fileName}'")
      content = read(member)
      if len(content) != record.sizeBytes or sha256Of(content) != record.sha256:
        raise ExchangeError(f"bundle member '{member}' is not the {record.sizeBytes} bytes with that SHA-256 the "
                            f"manifest names for received file '{record.fileName}'")
      files.append((record, content))
  return document, files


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
