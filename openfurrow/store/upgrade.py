# SPDX-License-Identifier: Apache-2.0
"""Bringing a store of an earlier version to this build's, one version at a time, all of it or none."""

from __future__ import annotations

from collections.abc import Callable

from sqlalchemy import (
  BigInteger,
  Boolean,
  Column,
  Connection,
  Date,
  DateTime,
  Float,
  ForeignKey,
  ForeignKeyConstraint,
  Index,
  Integer,
  LargeBinary,
  MetaData,
  String,
  Table,
  Text,
  inspect,
  text,
)

from openfurrow.store.database import StoreError, displayLocation, openEngine, storeVersion

oldestVersion = 24


def _to25(connection: Connection) -> None:
  """Several holds on a trial, analysis runs that are kept, attachments."""
  tables = MetaData()
  Table("trial", tables, Column("trialCode", String, primary_key=True))
  Table(
    "trialHold", tables,
    Column("holdID", Integer, primary_key=True, autoincrement=True),
    Column("trialCode", ForeignKey("trial.trialCode"), nullable=False, index=True),
    Column("reason", Text, nullable=False),
    Column("heldByKind", String, nullable=False),
    Column("heldByName", String),
    Column("heldAt", DateTime, nullable=False),
  )
  Table(
    "analysisRun", tables,
    Column("trialCode", ForeignKey("trial.trialCode", ondelete="CASCADE"), primary_key=True),
    Column("number", Integer, primary_key=True, autoincrement=False),
    Column("keptAt", DateTime, nullable=False),
    Column("actorKind", String, nullable=False),
    Column("actorName", String),
    Column("note", Text, nullable=False),
    Column("published", Boolean, nullable=False),
    Column("contentHash", String, nullable=False),
    Column("runHash", String, nullable=False),
    Column("softwareVersion", String, nullable=False),
    Column("environmentJSON", Text, nullable=False),
    Column("settingsJSON", Text, nullable=False),
    Column("documentJSON", Text, nullable=False),
    Column("resultsJSON", Text, nullable=False),
    Column("reportMarkdown", Text, nullable=False),
  )
  Table(
    "attachment", tables,
    Column("attachmentID", Integer, primary_key=True, autoincrement=True),
    Column("trialCode", ForeignKey("trial.trialCode", ondelete="CASCADE"), nullable=False, index=True),
    Column("caption", Text, nullable=False),
    Column("takenOn", Date),
    Column("plotNumber", Integer),
    Column("assessmentCode", String),
    Column("fileName", String, nullable=False),
    Column("mediaType", String, nullable=False),
    Column("sha256", String, nullable=False),
    Column("sizeBytes", BigInteger, nullable=False),
    Column("content", LargeBinary, nullable=False),
    Column("addedByKind", String, nullable=False),
    Column("addedByName", String),
    Column("addedAt", DateTime, nullable=False),
  )
  tables.create_all(connection, tables=[table for name, table in tables.tables.items() if name != "trial"])
  connection.execute(text(
    'INSERT INTO "trialHold" ("trialCode", "reason", "heldByKind", "heldByName", "heldAt") '
    'SELECT "trialCode", "reason", "heldByKind", "heldByName", "heldAt" FROM "retentionHold"'))
  connection.execute(text('DROP TABLE "retentionHold"'))


def _to26(connection: Connection) -> None:
  """Schema 0.16.0: the year and protocol of a trial, how its plots stand in the field, soil layers, the doses applied."""
  _addColumns(connection, "trial", {"year": Integer, "protocolCode": String, "protocolVersion": Integer, "plotsAcross": Integer, "walking": String})
  _addColumns(connection, "plot", {"fieldRow": Integer, "fieldColumn": Integer})
  _addColumns(connection, "checkPlot", {"fieldRow": Integer, "fieldColumn": Integer})
  _addColumns(connection, "soil", {"layers": Text})
  _addColumns(connection, "application", {"actualDoses": Text})
  connection.execute(text('UPDATE "trial" SET "schemaVersion" = :version'), {"version": "0.16.0"})


def _addColumns(connection: Connection, table: str, columns: dict[str, type]) -> None:
  for name, kind in columns.items():
    connection.execute(text(f'ALTER TABLE "{table}" ADD COLUMN "{name}" {kind().compile(dialect=connection.dialect)}'))


def _to27(connection: Connection) -> None:
  """Protocols and the product catalog."""
  tables = MetaData()
  Table(
    "protocol", tables,
    Column("protocolCode", String, primary_key=True),
    Column("version", Integer, primary_key=True, autoincrement=False),
    Column("title", String, nullable=False),
    Column("crop", String, nullable=False),
    Column("protocolJSON", Text, nullable=False),
    Column("note", Text, nullable=False),
    Column("addedByKind", String, nullable=False),
    Column("addedByName", String),
    Column("addedAt", DateTime, nullable=False),
  )
  Table(
    "product", tables,
    Column("nameKey", String, primary_key=True),
    Column("name", String, nullable=False),
    Column("productJSON", Text, nullable=False),
    Column("changedByKind", String, nullable=False),
    Column("changedByName", String),
    Column("changedAt", DateTime, nullable=False),
  )
  tables.create_all(connection)


def _to28(connection: Connection) -> None:
  """Invitations to a trial."""
  tables = MetaData()
  Table("trial", tables, Column("trialCode", String, primary_key=True))
  Table("account", tables, Column("accountID", Integer, primary_key=True))
  Table(
    "invitation", tables,
    Column("invitationID", Integer, primary_key=True, autoincrement=True),
    Column("tokenHash", String, nullable=False, unique=True),
    Column("trialCode", ForeignKey("trial.trialCode", ondelete="CASCADE"), nullable=False, index=True),
    Column("roleCode", String, nullable=False),
    Column("note", Text, nullable=False),
    Column("guests", Boolean, nullable=False),
    Column("usesAllowed", Integer, nullable=False),
    Column("createdByKind", String, nullable=False),
    Column("createdByName", String),
    Column("createdAt", DateTime, nullable=False),
    Column("expiresAt", DateTime, nullable=False),
    Column("withdrawnAt", DateTime),
  )
  Table(
    "invitationUse", tables,
    Column("invitationID", ForeignKey("invitation.invitationID", ondelete="CASCADE"), primary_key=True),
    Column("accountID", ForeignKey("account.accountID", ondelete="CASCADE"), primary_key=True),
    Column("usedAt", DateTime, nullable=False),
    Column("guest", Boolean, nullable=False),
  )
  tables.create_all(connection, tables=[tables.tables["invitation"], tables.tables["invitationUse"]])


def _to29(connection: Connection) -> None:
  """What each score of a rating means."""
  connection.execute(text('ALTER TABLE rating ADD COLUMN "scoreMeanings" TEXT'))


def _to30(connection: Connection) -> None:
  """Sign-offs of assessments."""
  tables = MetaData()
  Table("trial", tables, Column("trialCode", String, primary_key=True))
  Table(
    "signOff", tables,
    Column("signOffID", Integer, primary_key=True, autoincrement=True),
    Column("trialCode", ForeignKey("trial.trialCode", ondelete="CASCADE"), nullable=False, index=True),
    Column("assessmentCode", String, nullable=False),
    Column("signedAt", DateTime, nullable=False),
    Column("signedByKind", String, nullable=False),
    Column("signedByName", String),
    Column("valuesDigest", String, nullable=False),
    Column("note", Text, nullable=False),
  )
  tables.create_all(connection, tables=[tables.tables["signOff"]])


def _to31(connection: Connection) -> None:
  """Planned contrasts."""
  tables = MetaData()
  Table("trial", tables, Column("trialCode", String, primary_key=True))
  Table(
    "contrast", tables,
    Column("trialCode", ForeignKey("trial.trialCode", ondelete="CASCADE"), primary_key=True),
    Column("contrastCode", String, primary_key=True),
    Column("ordinal", Integer, nullable=False),
    Column("name", String, nullable=False),
    Column("terms", Text, nullable=False),
  )
  tables.create_all(connection, tables=[tables.tables["contrast"]])


def _to32(connection: Connection) -> None:
  """What tells one state of a trial's record from another."""
  _addColumns(connection, "trial", {"recordMark": String})


def _to33(connection: Connection) -> None:
  """Who answers for a trial."""
  _addColumns(connection, "trial", {"responsibleID": Integer})


def _to34(connection: Connection) -> None:
  """The address a change came from, and how far the audit log was sent on."""
  _addColumns(connection, "auditEvent", {"address": String})
  tables = MetaData()
  Table("scheduledTask", tables, Column("name", String, primary_key=True))
  Table("auditForward", tables, Column("taskName", ForeignKey("scheduledTask.name", ondelete="CASCADE"), primary_key=True),
        Column("lastEventID", Integer, nullable=False))
  tables.create_all(connection, tables=[tables.tables["auditForward"]])


def _to35(connection: Connection) -> None:
  """Files that runs of tasks wrote."""
  tables = MetaData()
  Table("taskRun", tables, Column("runID", Integer, primary_key=True))
  Table(
    "runFile", tables,
    Column("fileID", Integer, primary_key=True, autoincrement=True),
    Column("runID", ForeignKey("taskRun.runID", ondelete="CASCADE"), nullable=False, index=True),
    Column("fileName", String, nullable=False),
    Column("mediaType", String, nullable=False),
    Column("sizeBytes", Integer, nullable=False),
    Column("digest", String, nullable=False),
    Column("content", LargeBinary, nullable=False),
  )
  tables.create_all(connection, tables=[tables.tables["runFile"]])


def _to36(connection: Connection) -> None:
  """The country a site is in."""
  _addColumns(connection, "site", {"country": String})


def _to37(connection: Connection) -> None:
  """The incomplete blocks of an alpha-lattice."""
  _addColumns(connection, "trial", {"incompleteBlocks": Integer})
  _addColumns(connection, "plot", {"incompleteBlock": Integer})


def _to38(connection: Connection) -> None:
  """How an assessment is worked out from others."""
  _addColumns(connection, "assessment", {"calculation": String})


def _to39(connection: Connection) -> None:
  """The whole a count is a part of."""
  _addColumns(connection, "assessment", {"outOfNumber": Integer, "outOfAssessmentCode": String})


def _to40(connection: Connection) -> None:
  """The images a BrAPI client announces before it sends their bytes."""
  tables = MetaData()
  Table("trial", tables, Column("trialCode", String, primary_key=True))
  Table("attachment", tables, Column("attachmentID", Integer, primary_key=True))
  Table(
    "brapiImage", tables,
    Column("imageID", Integer, primary_key=True, autoincrement=True),
    Column("trialCode", ForeignKey("trial.trialCode", ondelete="CASCADE"), nullable=False, index=True),
    Column("plotNumber", Integer),
    Column("subsample", Integer),
    Column("observationDbIds", String, nullable=False),
    Column("fileName", String, nullable=False),
    Column("description", Text, nullable=False),
    Column("takenAt", String),
    Column("attachmentID", ForeignKey("attachment.attachmentID", ondelete="SET NULL")),
    Column("addedByKind", String, nullable=False),
    Column("addedByName", String),
    Column("addedAt", DateTime, nullable=False),
  )
  tables.create_all(connection, tables=[tables.tables["brapiImage"]])


def _to41(connection: Connection) -> None:
  """The score of a rating that a picture shows."""
  _addColumns(connection, "attachment", {"score": Integer})


def _to42(connection: Connection) -> None:
  """Instruments, the records that say they were fit to measure with, and what was measured with them."""
  _addColumns(connection, "assessment", {"instrumentCode": String})
  _addColumns(connection, "application", {"instrumentCode": String})
  tables = MetaData()
  Table(
    "instrument", tables,
    Column("instrumentCode", String, primary_key=True),
    Column("name", String, nullable=False),
    Column("place", String),
    Column("instrumentJSON", Text, nullable=False),
    Column("changedByKind", String, nullable=False),
    Column("changedByName", String),
    Column("changedAt", DateTime, nullable=False),
  )
  Table(
    "serviceRecord", tables,
    Column("recordID", Integer, primary_key=True, autoincrement=True),
    Column("instrumentCode", ForeignKey("instrument.instrumentCode", ondelete="CASCADE"), nullable=False, index=True),
    Column("kind", String, nullable=False),
    Column("servicedOn", Date, nullable=False),
    Column("servicedBy", String, nullable=False),
    Column("routine", Boolean, nullable=False),
    Column("found", Text, nullable=False),
    Column("done", Text, nullable=False),
    Column("dueAgainOn", Date),
  )
  tables.create_all(connection)


def _to43(connection: Connection) -> None:
  """The archive: trials closed to change, and what has been taken out of it."""
  tables = MetaData()
  Table("trial", tables, Column("trialCode", String, primary_key=True))
  Table(
    "archivedTrial", tables,
    Column("trialCode", ForeignKey("trial.trialCode", ondelete="CASCADE"), primary_key=True),
    Column("archivedAt", DateTime, nullable=False),
    Column("archivedByKind", String, nullable=False),
    Column("archivedByName", String),
    Column("rawDataAt", Text, nullable=False),
    Column("reportAt", Text, nullable=False),
    Column("alsoHeld", Text, nullable=False),
  )
  Table(
    "archiveRemoval", tables,
    Column("removalID", Integer, primary_key=True, autoincrement=True),
    Column("trialCode", ForeignKey("trial.trialCode", ondelete="CASCADE"), nullable=False, index=True),
    Column("item", Text, nullable=False),
    Column("reason", Text, nullable=False),
    Column("takenBy", String, nullable=False),
    Column("takenAt", DateTime, nullable=False),
    Column("recordedByKind", String, nullable=False),
    Column("recordedByName", String),
    Column("returnedAt", DateTime),
  )
  tables.create_all(connection, tables=[tables.tables["archivedTrial"], tables.tables["archiveRemoval"]])


def _to44(connection: Connection) -> None:
  """Batches of a product, where each went, what was mixed from it, and the mixture of an application."""
  _addColumns(connection, "application", {"mix": Text})
  tables = MetaData()
  Table(
    "batch", tables,
    Column("productKey", String, primary_key=True),
    Column("batchCode", String, primary_key=True),
    Column("product", String, nullable=False),
    Column("batchJSON", Text, nullable=False),
    Column("changedByKind", String, nullable=False),
    Column("changedByName", String),
    Column("changedAt", DateTime, nullable=False),
  )
  Table(
    "batchMovement", tables,
    Column("movementID", Integer, primary_key=True, autoincrement=True),
    Column("productKey", String, nullable=False, index=True),
    Column("batchCode", String, nullable=False),
    Column("kind", String, nullable=False),
    Column("happenedOn", Date, nullable=False),
    Column("amountValue", Float),
    Column("amountUnit", String),
    Column("party", String, nullable=False),
    Column("trialCode", String),
    Column("note", Text, nullable=False),
    ForeignKeyConstraint(["productKey", "batchCode"], ["batch.productKey", "batch.batchCode"], ondelete="CASCADE"),
  )
  Table(
    "mixAnalysis", tables,
    Column("analysisID", Integer, primary_key=True, autoincrement=True),
    Column("productKey", String, nullable=False, index=True),
    Column("batchCode", String, nullable=False),
    Column("trialCode", String, nullable=False, index=True),
    Column("applicationCode", String),
    Column("sampledOn", Date, nullable=False),
    Column("determinedBy", String, nullable=False),
    Column("expectedValue", Float),
    Column("expectedUnit", String),
    Column("foundValue", Float),
    Column("foundUnit", String),
    Column("uniformityPercent", Float),
    Column("stableForHours", Float),
    Column("documentReference", String),
    ForeignKeyConstraint(["productKey", "batchCode"], ["batch.productKey", "batch.batchCode"], ondelete="CASCADE"),
  )
  tables.create_all(connection)


def _to45(connection: Connection) -> None:
  """The inspections of the quality assurance unit."""
  tables = MetaData()
  Table("trial", tables, Column("trialCode", String, primary_key=True))
  Table(
    "inspection", tables,
    Column("inspectionID", Integer, primary_key=True, autoincrement=True),
    Column("trialCode", ForeignKey("trial.trialCode", ondelete="CASCADE"), nullable=False, index=True),
    Column("kind", String, nullable=False),
    Column("phase", String),
    Column("inspectedOn", Date, nullable=False),
    Column("inspectedBy", String, nullable=False),
    Column("findings", Text, nullable=False),
    Column("unauthorizedDeparture", Boolean, nullable=False),
    Column("reportedToManagementOn", Date),
    Column("reportedToDirectorOn", Date),
    Column("recordedByKind", String, nullable=False),
    Column("recordedByName", String),
    Column("recordedAt", DateTime, nullable=False),
  )
  tables.create_all(connection, tables=[tables.tables["inspection"]])


def _to46(connection: Connection) -> None:
  """The qualifications of the installation."""
  tables = MetaData()
  Table(
    "qualificationRun", tables,
    Column("runID", Integer, primary_key=True, autoincrement=True),
    Column("ranAt", DateTime, nullable=False),
    Column("softwareVersion", String, nullable=False),
    Column("filesDigest", String, nullable=False),
    Column("verdict", String, nullable=False),
    Column("reportJSON", Text, nullable=False),
    Column("ranByKind", String, nullable=False),
    Column("ranByName", String),
  )
  tables.create_all(connection)


def _to47(connection: Connection) -> None:
  """The index the audit log of one trial or place is read by."""
  tables = MetaData()
  held = Table(
    "auditEvent", tables,
    Column("eventID", Integer, primary_key=True, autoincrement=True),
    Column("scope", String, nullable=False),
  )
  Index("auditEventByScope", held.c.scope, held.c.eventID).create(connection)


def _to48(connection: Connection) -> None:
  """The notes people write about single plots."""
  tables = MetaData()
  Table("trial", tables, Column("trialCode", String, primary_key=True))
  Table(
    "plotNote", tables,
    Column("trialCode", ForeignKey("trial.trialCode", ondelete="CASCADE"), primary_key=True),
    Column("number", Integer, primary_key=True, autoincrement=False),
    Column("plotNumber", Integer, nullable=False),
    Column("assessmentCode", String),
    Column("text", Text, nullable=False),
    Column("writtenOn", Date, nullable=False),
    Column("writtenBy", String, nullable=False),
  )
  tables.create_all(connection, tables=[tables.tables["plotNote"]])


def _to49(connection: Connection) -> None:
  """The ontology term a rating may name."""
  for column in ("termOntology", "termIdentifier", "termLabel", "termRelease"):
    connection.execute(text(f'ALTER TABLE "rating" ADD COLUMN "{column}" VARCHAR'))


def _to50(connection: Connection) -> None:
  """The mark that says somebody looked and there was nothing to record."""
  connection.execute(text('ALTER TABLE "observation" ADD COLUMN "notAvailable" BOOLEAN NOT NULL DEFAULT FALSE'))


def _to51(connection: Connection) -> None:
  """The rows of each replication of a row-column design."""
  _addColumns(connection, "trial", {"rowsInReplicate": Integer})


def _to52(connection: Connection) -> None:
  """How many treatments of a partially replicated design stand on two plots."""
  _addColumns(connection, "trial", {"replicatedEntries": Integer})


def _to53(connection: Connection) -> None:
  """The approvals of a protocol, of its changes and of a final report."""
  tables = MetaData()
  Table("trial", tables, Column("trialCode", String, primary_key=True))
  Table(
    "approval", tables,
    Column("approvalID", Integer, primary_key=True, autoincrement=True),
    Column("trialCode", ForeignKey("trial.trialCode", ondelete="CASCADE"), nullable=False, index=True),
    Column("what", String, nullable=False),
    Column("contentHash", String, nullable=False),
    Column("protocolCode", String),
    Column("protocolVersion", Integer),
    Column("runNumber", Integer),
    Column("approvedOn", Date, nullable=False),
    Column("approvedBy", String, nullable=False),
    Column("position", String, nullable=False),
    Column("changes", Text, nullable=False),
    Column("signedByKind", String, nullable=False),
    Column("signedByName", String),
    Column("signedAt", DateTime, nullable=False),
  ).create(connection)


def _to54(connection: Connection) -> None:
  """The deposits of a trial's dataset with a repository."""
  tables = MetaData()
  Table("trial", tables, Column("trialCode", String, primary_key=True))
  Table(
    "deposit", tables,
    Column("depositID", Integer, primary_key=True, autoincrement=True),
    Column("trialCode", ForeignKey("trial.trialCode", ondelete="CASCADE"), nullable=False, index=True),
    Column("target", String, nullable=False),
    Column("depositionID", String, nullable=False),
    Column("doi", String, nullable=False),
    Column("recordURL", String, nullable=False),
    Column("archiveSha256", String, nullable=False),
    Column("sizeBytes", BigInteger, nullable=False),
    Column("depositedByKind", String, nullable=False),
    Column("depositedByName", String),
    Column("depositedAt", DateTime, nullable=False),
  ).create(connection)


def _to55(connection: Connection) -> None:
  """The variables of a crop's trait dictionary."""
  tables = MetaData()
  Table(
    "traitVariable", tables,
    Column("variableIdentifier", String, primary_key=True),
    Column("variableName", String, nullable=False),
    Column("crop", String, nullable=False, index=True),
    Column("traitIdentifier", String),
    Column("traitName", String, nullable=False),
    Column("traitClass", String),
    Column("traitDescription", Text, nullable=False),
    Column("entity", String),
    Column("methodIdentifier", String),
    Column("methodName", String),
    Column("methodClass", String),
    Column("methodDescription", Text, nullable=False),
    Column("scaleIdentifier", String),
    Column("scaleName", String),
    Column("scaleClass", String, nullable=False),
    Column("decimalPlaces", Integer),
    Column("lowerLimit", Float),
    Column("upperLimit", Float),
    Column("categoriesText", Text, nullable=False),
    Column("addedByKind", String, nullable=False),
    Column("addedByName", String),
    Column("addedAt", DateTime, nullable=False),
  ).create(connection)


def _to56(connection: Connection) -> None:
  """Samples taken from plots and the submissions that carried them to a laboratory."""
  tables = MetaData()
  Table("trial", tables, Column("trialCode", String, primary_key=True))
  Table(
    "sample", tables,
    Column("trialCode", String, ForeignKey("trial.trialCode", ondelete="CASCADE"), primary_key=True),
    Column("sampleCode", String, primary_key=True),
    Column("plotNumber", Integer, nullable=False),
    Column("subsample", Integer),
    Column("material", Text, nullable=False),
    Column("takenOn", Date, nullable=False),
    Column("takenBy", String, nullable=False),
    Column("amountValue", Float),
    Column("amountUnit", String),
    Column("storage", Text),
    Column("assessmentCodes", Text, nullable=False),
    Column("note", Text),
  ).create(connection)
  Table(
    "submission", tables,
    Column("trialCode", String, ForeignKey("trial.trialCode", ondelete="CASCADE"), primary_key=True),
    Column("submissionCode", String, primary_key=True),
    Column("laboratory", String, nullable=False),
    Column("sentOn", Date, nullable=False),
    Column("sentBy", String, nullable=False),
    Column("consignment", String),
    Column("sampleCodes", Text, nullable=False),
    Column("receivedOn", Date),
    Column("reportedOn", Date),
    Column("reportReference", Text),
  ).create(connection)


def _to57(connection: Connection) -> None:
  """Whether whoever rates a trial's plots is told which treatment each has."""
  connection.execute(text("""ALTER TABLE "trial" ADD COLUMN "assessmentKnowledge" VARCHAR NOT NULL DEFAULT 'open'"""))


def _to58(connection: Connection) -> None:
  """Whether the report analyses an assessment."""
  connection.execute(text("""ALTER TABLE "assessment" ADD COLUMN "analysed" BOOLEAN NOT NULL DEFAULT TRUE"""))


def _to59(connection: Connection) -> None:
  """The words a field of the trial record may hold."""
  Table(
    "wordListEntry", MetaData(),
    Column("field", String, primary_key=True),
    Column("word", String, primary_key=True),
    Column("setByKind", String, nullable=False),
    Column("setByName", String),
    Column("setAt", DateTime, nullable=False),
  ).create(connection)


def _to60(connection: Connection) -> None:
  """The trial a protocol version was made from, where it was made from one."""
  connection.execute(text("""ALTER TABLE "protocol" ADD COLUMN "fromTrialCode" VARCHAR"""))


steps: dict[int, Callable[[Connection], None]] = {24: _to25, 25: _to26, 26: _to27, 27: _to28, 28: _to29, 29: _to30, 30: _to31, 31: _to32, 32: _to33, 33: _to34, 34: _to35, 35: _to36, 36: _to37, 37: _to38, 38: _to39, 39: _to40, 40: _to41, 41: _to42, 42: _to43, 43: _to44, 44: _to45, 45: _to46, 46: _to47, 47: _to48, 48: _to49, 49: _to50, 50: _to51, 51: _to52, 52: _to53, 53: _to54, 54: _to55, 55: _to56, 56: _to57, 57: _to58, 58: _to59, 59: _to60}


def versionOf(location: str) -> int:
  """The version of the store at `location`."""
  engine = openEngine(location)
  try:
    if "storeVersion" not in inspect(engine).get_table_names():
      raise StoreError(f"'{displayLocation(location)}' holds no OpenFurrow store with a version")
    with engine.connect() as connection:
      return connection.execute(text('SELECT version FROM "storeVersion"')).scalar_one()
  finally:
    engine.dispose()


def upgradeStore(location: str) -> tuple[int, int]:
  """Take the store at `location` to this build's version in one transaction; the versions before and after."""
  before = versionOf(location)
  if before > storeVersion:
    raise StoreError(f"'{displayLocation(location)}' is of store version {before}, written by a later OpenFurrow than this one, "
                     f"which reads version {storeVersion}")
  if before < oldestVersion:
    raise StoreError(f"'{displayLocation(location)}' is of store version {before}, from before the first store that can be "
                     f"upgraded ({oldestVersion}); export its trials with the build that wrote it and import them")
  engine = openEngine(location)
  try:
    with engine.connect() as connection:
      if engine.dialect.name == "sqlite":
        connection.exec_driver_sql("BEGIN IMMEDIATE")
      for version in range(before, storeVersion):
        steps[version](connection)
        connection.execute(text('UPDATE "storeVersion" SET version = :to'), {"to": version + 1})
      connection.commit()
  finally:
    engine.dispose()
  return before, storeVersion
