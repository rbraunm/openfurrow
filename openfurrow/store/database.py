# SPDX-License-Identifier: Apache-2.0
"""Canonical store: SQLAlchemy schema and engine."""

from __future__ import annotations

import datetime
import logging
import re
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, ForeignKeyConstraint, Index, LargeBinary, Text, case, cast, column, event, insert, inspect, select, update, values
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship

storeVersion = 60
log = logging.getLogger("openfurrow.store")


class StoreError(RuntimeError):
  """A store operation could not be completed as requested."""


class NumberTakenError(StoreError):
  """The number a record was to take is in the store already, because another writer took it first."""


class NotFoundError(StoreError):
  """A trial, place or other named thing is not in the store, or not visible to whoever asks."""


class TrialNotFoundError(NotFoundError):
  """The named trial is not in the store."""


class Base(DeclarativeBase):
  """Declarative base for the store's ORM models."""


class StoreVersionRow(Base):
  """The version of this schema the database was written under; exactly one row."""

  __tablename__ = "storeVersion"

  version: Mapped[int] = mapped_column(primary_key=True)


class HierarchyLevelRow(Base):
  """One level of the hierarchy; a built-in level has no name of its own."""

  __tablename__ = "hierarchyLevel"

  levelCode: Mapped[str] = mapped_column(primary_key=True)
  ordinal: Mapped[int] = mapped_column(unique=True)
  name: Mapped[str | None]


class PlaceRow(Base):
  """A place at one level, inside a place of the level above (none for the first level)."""

  __tablename__ = "place"

  placeID: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
  levelCode: Mapped[str] = mapped_column(ForeignKey("hierarchyLevel.levelCode"))
  parentID: Mapped[int | None] = mapped_column(ForeignKey("place.placeID"))
  code: Mapped[str]
  name: Mapped[str]


class SettingValueRow(Base):
  """A setting's value at one scope: 'server', 'place:<placeID>' or 'trial:<trialCode>'."""

  __tablename__ = "settingValue"

  scope: Mapped[str] = mapped_column(primary_key=True)
  key: Mapped[str] = mapped_column(primary_key=True)
  valueJSON: Mapped[str]


class AccountRow(Base):
  """A person who signs in; the user name is stored lower-case."""

  __tablename__ = "account"

  accountID: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
  userName: Mapped[str] = mapped_column(unique=True)
  displayName: Mapped[str]
  email: Mapped[str | None]
  locale: Mapped[str | None]
  active: Mapped[bool]
  passwordHash: Mapped[str | None]
  createdAt: Mapped[datetime.datetime]


class AccountGroupRow(Base):
  """A named group of accounts; roles given to it hold for its members."""

  __tablename__ = "accountGroup"

  groupID: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
  name: Mapped[str] = mapped_column(unique=True)
  providerName: Mapped[str | None] = mapped_column(ForeignKey("identityProvider.providerName", ondelete="CASCADE"))


class GroupMemberRow(Base):
  __tablename__ = "groupMember"

  groupID: Mapped[int] = mapped_column(ForeignKey("accountGroup.groupID", ondelete="CASCADE"), primary_key=True)
  accountID: Mapped[int] = mapped_column(ForeignKey("account.accountID", ondelete="CASCADE"), primary_key=True)


class CustomRoleRow(Base):
  """A role an organization defined; its permissions are a JSON list."""

  __tablename__ = "customRole"

  roleCode: Mapped[str] = mapped_column(primary_key=True)
  name: Mapped[str]
  permissionsJSON: Mapped[str]


class WorkloadRuleRow(Base):
  """A trusted workload: the issuer whose tokens it accepts and, as a JSON object."""

  __tablename__ = "workloadRule"

  ruleName: Mapped[str] = mapped_column(primary_key=True)
  issuer: Mapped[str]
  claimsJSON: Mapped[str] = mapped_column(Text)
  enabled: Mapped[bool]
  certificateAuthority: Mapped[str | None]
  createdAt: Mapped[datetime.datetime]


def _named(columnName: str):
  return case((column(columnName).is_(None), 0), else_=1)


class RoleAssignmentRow(Base):
  """A role given to exactly one of an account, a group or a workload rule."""

  __tablename__ = "roleAssignment"
  __table_args__ = (CheckConstraint(_named("accountID") + _named("groupID") + _named("ruleName") == 1,
                                    name="roleAssignmentHasOneHolder"),)

  assignmentID: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
  roleCode: Mapped[str]
  scope: Mapped[str]
  accountID: Mapped[int | None] = mapped_column(ForeignKey("account.accountID", ondelete="CASCADE"))
  groupID: Mapped[int | None] = mapped_column(ForeignKey("accountGroup.groupID", ondelete="CASCADE"))
  ruleName: Mapped[str | None] = mapped_column(ForeignKey("workloadRule.ruleName", ondelete="CASCADE"))


class AuthTokenRow(Base):
  """A session or an API token, kept only as its SHA-256."""

  __tablename__ = "authToken"

  tokenHash: Mapped[str] = mapped_column(primary_key=True)
  accountID: Mapped[int] = mapped_column(ForeignKey("account.accountID", ondelete="CASCADE"))
  kind: Mapped[str]
  name: Mapped[str | None]
  createdAt: Mapped[datetime.datetime]
  expiresAt: Mapped[datetime.datetime | None]


class IdentityProviderRow(Base):
  """A configured identity provider; its settings are JSON, its secrets are not stored."""

  __tablename__ = "identityProvider"

  providerName: Mapped[str] = mapped_column(primary_key=True)
  kind: Mapped[str]
  settingsJSON: Mapped[str] = mapped_column(Text)
  enabled: Mapped[bool]
  tokenHash: Mapped[str | None]


class ExternalIdentityRow(Base):
  """An account's identity at one provider, by the provider's own stable subject."""

  __tablename__ = "externalIdentity"

  providerName: Mapped[str] = mapped_column(ForeignKey("identityProvider.providerName", ondelete="CASCADE"),
                                            primary_key=True)
  subject: Mapped[str] = mapped_column(primary_key=True)
  accountID: Mapped[int] = mapped_column(ForeignKey("account.accountID", ondelete="CASCADE"))


class ProvisionedResourceRow(Base):
  """A user or group a provider keeps here by SCIM: its SCIM document and the account or group it is."""

  __tablename__ = "provisionedResource"

  providerName: Mapped[str] = mapped_column(ForeignKey("identityProvider.providerName", ondelete="CASCADE"),
                                            primary_key=True)
  resourceType: Mapped[str] = mapped_column(primary_key=True)
  resourceID: Mapped[str] = mapped_column(primary_key=True)
  accountID: Mapped[int | None] = mapped_column(ForeignKey("account.accountID", ondelete="CASCADE"))
  groupID: Mapped[int | None] = mapped_column(ForeignKey("accountGroup.groupID", ondelete="CASCADE"))
  documentJSON: Mapped[str] = mapped_column(Text)


class PendingSignInRow(Base):
  """A sign-in sent to a provider and not yet back; found by the SHA-256 of its browser cookie, used once."""

  __tablename__ = "pendingSignIn"

  keyHash: Mapped[str] = mapped_column(primary_key=True)
  providerName: Mapped[str] = mapped_column(ForeignKey("identityProvider.providerName", ondelete="CASCADE"))
  stateJSON: Mapped[str] = mapped_column(Text)
  expiresAt: Mapped[datetime.datetime]


class ProviderSessionRow(Base):
  """The provider session a session token was issued for, kept so a sign-out at either end ends the other."""

  __tablename__ = "providerSession"
  __table_args__ = (Index("providerSessionByID", "providerName", "sessionID"),
                    Index("providerSessionBySubject", "providerName", "subject"))

  tokenHash: Mapped[str] = mapped_column(ForeignKey("authToken.tokenHash", ondelete="CASCADE"), primary_key=True)
  providerName: Mapped[str] = mapped_column(ForeignKey("identityProvider.providerName", ondelete="CASCADE"))
  subject: Mapped[str]
  sessionID: Mapped[str | None]
  detailJSON: Mapped[str] = mapped_column(Text)


class ReplayClaimRow(Base):
  """A message identifier used once (a SAML assertion or LogoutRequest, an OpenID Connect logout token)."""

  __tablename__ = "replayClaim"

  scope: Mapped[str] = mapped_column(primary_key=True)
  identifier: Mapped[str] = mapped_column(primary_key=True)
  expiresAt: Mapped[datetime.datetime] = mapped_column(index=True)


class DiscoveryListRow(Base):
  """A federation provider's discovery list: when its aggregate was last read, and until when it held."""

  __tablename__ = "discoveryList"

  providerName: Mapped[str] = mapped_column(ForeignKey("identityProvider.providerName", ondelete="CASCADE"),
                                            primary_key=True)
  fetchedAt: Mapped[datetime.datetime]
  validUntil: Mapped[datetime.datetime]


class DiscoveredInstitutionRow(Base):
  """An institution a federation's aggregate offers for discovery."""

  __tablename__ = "discoveredInstitution"

  providerName: Mapped[str] = mapped_column(ForeignKey("discoveryList.providerName", ondelete="CASCADE"),
                                            primary_key=True)
  entityID: Mapped[str] = mapped_column(primary_key=True)
  displayNamesJSON: Mapped[str] = mapped_column(Text)
  scopesJSON: Mapped[str] = mapped_column(Text)
  registrationAuthority: Mapped[str | None]
  searchText: Mapped[str] = mapped_column(Text)


class ScheduledTaskRow(Base):
  """A configured task of a kind defined in code."""

  __tablename__ = "scheduledTask"
  __table_args__ = (CheckConstraint(_named("ownerProvider") + _named("ownerFeature") <= 1, name="scheduledTaskHasOneOwner"),)

  name: Mapped[str] = mapped_column(primary_key=True)
  kind: Mapped[str]
  parametersJSON: Mapped[str] = mapped_column(Text)
  schedule: Mapped[str]
  enabled: Mapped[bool]
  timeLimitSeconds: Mapped[int]
  nextRunAt: Mapped[datetime.datetime | None]
  createdAt: Mapped[datetime.datetime]
  ownerProvider: Mapped[str | None] = mapped_column(ForeignKey("identityProvider.providerName"))
  ownerFeature: Mapped[str | None]


class TaskRunRow(Base):
  """One run of a task: requested, then claimed by one scheduler (running), then succeeded."""

  __tablename__ = "taskRun"
  __table_args__ = (Index("taskRunByTask", "taskName", "requestedAt"), Index("taskRunByState", "state"))

  runID: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
  taskName: Mapped[str] = mapped_column(ForeignKey("scheduledTask.name", ondelete="CASCADE"))
  requestedBy: Mapped[str]
  requestedAt: Mapped[datetime.datetime]
  startedAt: Mapped[datetime.datetime | None]
  finishedAt: Mapped[datetime.datetime | None]
  state: Mapped[str]
  summary: Mapped[str | None] = mapped_column(Text)
  output: Mapped[str] = mapped_column(Text)
  host: Mapped[str | None]
  schedulerProcessID: Mapped[int | None]
  processID: Mapped[int | None]


class RunFileRow(Base):
  """A file a run wrote, such as a report; `digest` is of what it says, whatever format it says it in."""

  __tablename__ = "runFile"

  fileID: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
  runID: Mapped[int] = mapped_column(ForeignKey("taskRun.runID", ondelete="CASCADE"), index=True)
  fileName: Mapped[str]
  mediaType: Mapped[str]
  sizeBytes: Mapped[int]
  digest: Mapped[str]
  content: Mapped[bytes] = mapped_column(LargeBinary)


class SchedulerRow(Base):
  """A scheduler that checks in, one row for each by its host and process."""

  __tablename__ = "scheduler"

  host: Mapped[str] = mapped_column(primary_key=True)
  processID: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
  lastSeenAt: Mapped[datetime.datetime]
  lastSucceededAt: Mapped[datetime.datetime | None]
  lastFailedAt: Mapped[datetime.datetime | None]
  lastFailure: Mapped[str | None] = mapped_column(Text)


class AuditEventRow(Base):
  """One change, who made it and from where; never updated, and removed only by retention."""

  __tablename__ = "auditEvent"
  # The page of one trial's or one place's changes reads the newest first; without this it walks back over every other scope's.
  __table_args__ = (Index("auditEventByScope", "scope", "eventID"),)

  eventID: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
  at: Mapped[datetime.datetime]
  actorKind: Mapped[str]
  actorName: Mapped[str | None]
  surface: Mapped[str]
  action: Mapped[str]
  scope: Mapped[str]
  detailJSON: Mapped[str]
  address: Mapped[str | None]


class AuditForwardRow(Base):
  """How far a task that sends the audit log on has come."""

  __tablename__ = "auditForward"

  taskName: Mapped[str] = mapped_column(ForeignKey("scheduledTask.name", ondelete="CASCADE"), primary_key=True)
  lastEventID: Mapped[int]


class SignOffRow(Base):
  """That an assessment's values were looked over by someone answerable, and the digest they had then."""

  __tablename__ = "signOff"

  signOffID: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
  trialCode: Mapped[str] = mapped_column(ForeignKey("trial.trialCode", ondelete="CASCADE"), index=True)
  assessmentCode: Mapped[str]
  signedAt: Mapped[datetime.datetime]
  signedByKind: Mapped[str]
  signedByName: Mapped[str | None]
  valuesDigest: Mapped[str]
  note: Mapped[str] = mapped_column(Text)


class TrialRow(Base):
  """A trial: its metadata and design, folded into one row (the relation is 1:1)."""

  __tablename__ = "trial"

  trialCode: Mapped[str] = mapped_column(primary_key=True)
  placeID: Mapped[int | None] = mapped_column(ForeignKey("place.placeID"))
  closedOn: Mapped[datetime.date | None]
  documentBytes: Mapped[int] = mapped_column(BigInteger, default=0)
  # Another one with every change to the trial's package or layout, so that both can be kept in memory.
  recordMark: Mapped[str | None]
  # The account that answers for the trial; accounts are switched off, never deleted.
  responsibleID: Mapped[int | None]
  title: Mapped[str]
  crop: Mapped[str]
  season: Mapped[str]
  site: Mapped[str]
  objective: Mapped[str]
  investigator: Mapped[str | None]
  organization: Mapped[str | None]
  year: Mapped[int | None]
  assessmentKnowledge: Mapped[str]
  protocolCode: Mapped[str | None]
  protocolVersion: Mapped[int | None]
  schemaVersion: Mapped[str]
  designType: Mapped[str]
  replications: Mapped[int]
  incompleteBlocks: Mapped[int | None]
  rowsInReplicate: Mapped[int | None]
  replicatedEntries: Mapped[int | None]
  randomizationMethod: Mapped[str]
  randomizationSeed: Mapped[int | None]
  firstBlockInTreatmentOrder: Mapped[bool]
  checkArrangement: Mapped[str]
  mainPlotFactor: Mapped[str | None]
  subPlotFactor: Mapped[str | None]
  plotsAcross: Mapped[int | None]
  walking: Mapped[str | None]

  siteDetails: Mapped[SiteRow | None] = relationship(
    back_populates="trial", cascade="all, delete-orphan"
  )
  plotDimensions: Mapped[PlotDimensionsRow | None] = relationship(
    back_populates="trial", cascade="all, delete-orphan"
  )
  planting: Mapped[PlantingRow | None] = relationship(
    back_populates="trial", cascade="all, delete-orphan"
  )
  soil: Mapped[SoilRow | None] = relationship(
    back_populates="trial", cascade="all, delete-orphan"
  )
  weather: Mapped[list[WeatherRow]] = relationship(
    back_populates="trial", cascade="all, delete-orphan"
  )
  factors: Mapped[list[FactorRow]] = relationship(
    back_populates="trial", cascade="all, delete-orphan"
  )
  factorLevels: Mapped[list[FactorLevelRow]] = relationship(
    back_populates="trial", cascade="all, delete-orphan"
  )
  targets: Mapped[list[TargetRow]] = relationship(
    back_populates="trial", cascade="all, delete-orphan"
  )
  treatments: Mapped[list[TreatmentRow]] = relationship(
    back_populates="trial", cascade="all, delete-orphan"
  )
  treatmentLines: Mapped[list[TreatmentLineRow]] = relationship(
    back_populates="trial", cascade="all, delete-orphan"
  )
  applications: Mapped[list[ApplicationRow]] = relationship(
    back_populates="trial", cascade="all, delete-orphan"
  )
  ratings: Mapped[list[RatingRow]] = relationship(
    back_populates="trial", cascade="all, delete-orphan"
  )
  assessments: Mapped[list[AssessmentRow]] = relationship(
    back_populates="trial", cascade="all, delete-orphan"
  )
  contrasts: Mapped[list[ContrastRow]] = relationship(
    back_populates="trial", cascade="all, delete-orphan"
  )
  checkPlots: Mapped[list[CheckPlotRow]] = relationship(
    back_populates="trial", cascade="all, delete-orphan"
  )
  plots: Mapped[list[PlotRow]] = relationship(
    back_populates="trial", cascade="all, delete-orphan"
  )
  observations: Mapped[list[ObservationRow]] = relationship(
    back_populates="trial", cascade="all, delete-orphan"
  )
  deviations: Mapped[list[DeviationRow]] = relationship(
    back_populates="trial", cascade="all, delete-orphan"
  )
  plotNotes: Mapped[list[PlotNoteRow]] = relationship(
    back_populates="trial", cascade="all, delete-orphan"
  )
  samples: Mapped[list[SampleRow]] = relationship(
    back_populates="trial", cascade="all, delete-orphan"
  )
  submissions: Mapped[list[SubmissionRow]] = relationship(
    back_populates="trial", cascade="all, delete-orphan"
  )


class SiteRow(Base):
  """The site's address, position and character; at most one row per trial."""

  __tablename__ = "site"

  trialCode: Mapped[str] = mapped_column(
    ForeignKey("trial.trialCode", ondelete="CASCADE"), primary_key=True
  )
  address: Mapped[str | None]
  country: Mapped[str | None]
  latitude: Mapped[float | None]
  longitude: Mapped[float | None]
  elevationValue: Mapped[float | None]
  elevationUnit: Mapped[str | None]
  setting: Mapped[str | None]
  exposure: Mapped[str | None]
  slope: Mapped[str | None]

  trial: Mapped[TrialRow] = relationship(back_populates="siteDetails")


class PlotDimensionsRow(Base):
  """The size of the plots and the zones between them; at most one row per trial."""

  __tablename__ = "plotDimensions"

  trialCode: Mapped[str] = mapped_column(
    ForeignKey("trial.trialCode", ondelete="CASCADE"), primary_key=True
  )
  grossLengthValue: Mapped[float | None]
  grossLengthUnit: Mapped[str | None]
  grossWidthValue: Mapped[float | None]
  grossWidthUnit: Mapped[str | None]
  netLengthValue: Mapped[float | None]
  netLengthUnit: Mapped[str | None]
  netWidthValue: Mapped[float | None]
  netWidthUnit: Mapped[str | None]
  alleyWidthValue: Mapped[float | None]
  alleyWidthUnit: Mapped[str | None]
  notes: Mapped[str | None]

  trial: Mapped[TrialRow] = relationship(back_populates="plotDimensions")


class PlantingRow(Base):
  """How the crop was established; at most one row per trial."""

  __tablename__ = "planting"

  trialCode: Mapped[str] = mapped_column(
    ForeignKey("trial.trialCode", ondelete="CASCADE"), primary_key=True
  )
  cultivar: Mapped[str | None]
  cropEPPOCode: Mapped[str | None]
  sowingDate: Mapped[datetime.date | None]
  seedingRateValue: Mapped[float | None]
  seedingRateUnit: Mapped[str | None]
  plantDensityValue: Mapped[float | None]
  plantDensityUnit: Mapped[str | None]
  rowSpacingValue: Mapped[float | None]
  rowSpacingUnit: Mapped[str | None]
  inRowSpacingValue: Mapped[float | None]
  inRowSpacingUnit: Mapped[str | None]
  sowingDepthValue: Mapped[float | None]
  sowingDepthUnit: Mapped[str | None]
  emergenceDate: Mapped[datetime.date | None]
  precedingCrop: Mapped[str | None]
  tillage: Mapped[str | None]
  trainingSystem: Mapped[str | None]
  rootstock: Mapped[str | None]
  plantedYear: Mapped[int | None]
  notes: Mapped[str | None]

  trial: Mapped[TrialRow] = relationship(back_populates="planting")


class SoilRow(Base):
  """The soil of the site; at most one row per trial."""

  __tablename__ = "soil"

  trialCode: Mapped[str] = mapped_column(
    ForeignKey("trial.trialCode", ondelete="CASCADE"), primary_key=True
  )
  soilType: Mapped[str | None]
  texture: Mapped[str | None]
  pH: Mapped[float | None]
  pHMethod: Mapped[str | None]
  organicMatter: Mapped[float | None]
  seedbedQuality: Mapped[str | None]
  fertilizerRegime: Mapped[str | None]
  layers: Mapped[str | None] = mapped_column(Text)
  notes: Mapped[str | None]

  trial: Mapped[TrialRow] = relationship(back_populates="soil")


class WeatherRow(Base):
  """One day of the weather log."""

  __tablename__ = "weather"

  trialCode: Mapped[str] = mapped_column(
    ForeignKey("trial.trialCode", ondelete="CASCADE"), primary_key=True
  )
  date: Mapped[datetime.date] = mapped_column(primary_key=True)
  rainfallValue: Mapped[float | None]
  rainfallUnit: Mapped[str | None]
  irrigationValue: Mapped[float | None]
  irrigationUnit: Mapped[str | None]
  minimumTemperatureValue: Mapped[float | None]
  minimumTemperatureUnit: Mapped[str | None]
  maximumTemperatureValue: Mapped[float | None]
  maximumTemperatureUnit: Mapped[str | None]
  notes: Mapped[str | None]

  trial: Mapped[TrialRow] = relationship(back_populates="weather")


class FactorRow(Base):
  """One factor of a factorial trial."""

  __tablename__ = "factor"

  trialCode: Mapped[str] = mapped_column(
    ForeignKey("trial.trialCode", ondelete="CASCADE"), primary_key=True
  )
  factorCode: Mapped[str] = mapped_column(primary_key=True)
  ordinal: Mapped[int]
  name: Mapped[str]

  trial: Mapped[TrialRow] = relationship(back_populates="factors")


class FactorLevelRow(Base):
  """One level of a factor."""

  __tablename__ = "factorLevel"

  trialCode: Mapped[str] = mapped_column(
    ForeignKey("trial.trialCode", ondelete="CASCADE"), primary_key=True
  )
  factorCode: Mapped[str] = mapped_column(primary_key=True)
  levelCode: Mapped[str] = mapped_column(primary_key=True)
  ordinal: Mapped[int]
  name: Mapped[str]

  trial: Mapped[TrialRow] = relationship(back_populates="factorLevels")


class ContrastRow(Base):
  """A planned contrast; its terms are kept as JSON, in order."""

  __tablename__ = "contrast"

  trialCode: Mapped[str] = mapped_column(ForeignKey("trial.trialCode", ondelete="CASCADE"), primary_key=True)
  contrastCode: Mapped[str] = mapped_column(primary_key=True)
  ordinal: Mapped[int]
  name: Mapped[str]
  terms: Mapped[str] = mapped_column(Text)

  trial: Mapped[TrialRow] = relationship(back_populates="contrasts")


class TargetRow(Base):
  """One target of the trial."""

  __tablename__ = "target"

  trialCode: Mapped[str] = mapped_column(
    ForeignKey("trial.trialCode", ondelete="CASCADE"), primary_key=True
  )
  targetCode: Mapped[str] = mapped_column(primary_key=True)
  ordinal: Mapped[int]
  name: Mapped[str]
  kind: Mapped[str]
  scientificName: Mapped[str | None]
  eppoCode: Mapped[str | None]

  trial: Mapped[TrialRow] = relationship(back_populates="targets")


class TreatmentRow(Base):
  """One treatment under comparison."""

  __tablename__ = "treatment"

  trialCode: Mapped[str] = mapped_column(
    ForeignKey("trial.trialCode", ondelete="CASCADE"), primary_key=True
  )
  treatmentCode: Mapped[str] = mapped_column(primary_key=True)
  ordinal: Mapped[int]
  name: Mapped[str]
  role: Mapped[str | None]
  factorLevels: Mapped[str] = mapped_column(Text)

  trial: Mapped[TrialRow] = relationship(back_populates="treatments")


class TreatmentLineRow(Base):
  """One product line of a treatment."""

  __tablename__ = "treatmentLine"

  trialCode: Mapped[str] = mapped_column(
    ForeignKey("trial.trialCode", ondelete="CASCADE"), primary_key=True
  )
  treatmentCode: Mapped[str] = mapped_column(primary_key=True)
  ordinal: Mapped[int] = mapped_column(primary_key=True)
  product: Mapped[str]
  kind: Mapped[str | None]
  formulationType: Mapped[str | None]
  activeSubstances: Mapped[str] = mapped_column(Text)
  rateValue: Mapped[float]
  rateUnit: Mapped[str]
  rateBasis: Mapped[str]
  applicationCodes: Mapped[str] = mapped_column(Text)

  trial: Mapped[TrialRow] = relationship(back_populates="treatmentLines")


class ApplicationRow(Base):
  """One application: its plan, and what was done and found when it was made."""

  __tablename__ = "application"

  trialCode: Mapped[str] = mapped_column(
    ForeignKey("trial.trialCode", ondelete="CASCADE"), primary_key=True
  )
  applicationCode: Mapped[str] = mapped_column(primary_key=True)
  ordinal: Mapped[int]
  timing: Mapped[str | None]
  date: Mapped[datetime.date | None]
  time: Mapped[datetime.time | None]
  method: Mapped[str | None]
  placement: Mapped[str | None]
  equipment: Mapped[str | None]
  nozzle: Mapped[str | None]
  pressureValue: Mapped[float | None]
  pressureUnit: Mapped[str | None]
  sprayQuality: Mapped[str | None]
  travelSpeedValue: Mapped[float | None]
  travelSpeedUnit: Mapped[str | None]
  sprayVolumeValue: Mapped[float | None]
  sprayVolumeUnit: Mapped[str | None]
  cropStage: Mapped[str | None]
  targetStage: Mapped[str | None]
  airTemperatureValue: Mapped[float | None]
  airTemperatureUnit: Mapped[str | None]
  relativeHumidity: Mapped[float | None]
  windSpeedValue: Mapped[float | None]
  windSpeedUnit: Mapped[str | None]
  cloudCover: Mapped[float | None]
  soilMoisture: Mapped[str | None]
  actualDoses: Mapped[str | None] = mapped_column(Text)
  mix: Mapped[str | None] = mapped_column(Text)
  instrumentCode: Mapped[str | None]
  notes: Mapped[str | None]

  trial: Mapped[TrialRow] = relationship(back_populates="applications")


class RatingRow(Base):
  """What is rated and its rules."""

  __tablename__ = "rating"

  trialCode: Mapped[str] = mapped_column(
    ForeignKey("trial.trialCode", ondelete="CASCADE"), primary_key=True
  )
  ratingCode: Mapped[str] = mapped_column(primary_key=True)
  ordinal: Mapped[int]
  name: Mapped[str]
  ratingType: Mapped[str | None]
  partRated: Mapped[str | None]
  method: Mapped[str | None]
  targetCode: Mapped[str | None]
  dataType: Mapped[str]
  unit: Mapped[str | None]
  minValue: Mapped[float | None]
  maxValue: Mapped[float | None]
  scoreMeanings: Mapped[str | None] = mapped_column(Text)
  allowedValues: Mapped[str | None] = mapped_column(Text)
  measurementKind: Mapped[str]
  termOntology: Mapped[str | None]
  termIdentifier: Mapped[str | None]
  termLabel: Mapped[str | None]
  termRelease: Mapped[str | None]
  transform: Mapped[str]
  transformOffset: Mapped[float]

  trial: Mapped[TrialRow] = relationship(back_populates="ratings")


class AssessmentRow(Base):
  """One occasion a rating is taken; observations are keyed by its code."""

  __tablename__ = "assessment"

  trialCode: Mapped[str] = mapped_column(
    ForeignKey("trial.trialCode", ondelete="CASCADE"), primary_key=True
  )
  assessmentCode: Mapped[str] = mapped_column(primary_key=True)
  ordinal: Mapped[int]
  ratingCode: Mapped[str]
  timing: Mapped[str | None]
  date: Mapped[datetime.date | None]
  cropStage: Mapped[str | None]
  targetStage: Mapped[str | None]
  timedFromApplicationCode: Mapped[str | None]
  assessedBy: Mapped[str | None]
  sampleSizeValue: Mapped[float | None]
  sampleSizeUnit: Mapped[str | None]
  notes: Mapped[str | None]
  efficacyMethod: Mapped[str | None]
  efficacyBaselineAssessmentCode: Mapped[str | None]
  untreatedCheck: Mapped[str]
  analysed: Mapped[bool]
  subsampleCount: Mapped[int | None]
  subsampleRule: Mapped[str | None]
  instrumentCode: Mapped[str | None]
  calculation: Mapped[str | None]
  outOfNumber: Mapped[int | None]
  outOfAssessmentCode: Mapped[str | None]

  trial: Mapped[TrialRow] = relationship(back_populates="assessments")


class PlotRow(Base):
  """One plot of the layout: a treatment at a position within a block."""

  __tablename__ = "plot"

  trialCode: Mapped[str] = mapped_column(
    ForeignKey("trial.trialCode", ondelete="CASCADE"), primary_key=True
  )
  plotNumber: Mapped[int] = mapped_column(primary_key=True)
  block: Mapped[int]
  positionInBlock: Mapped[int]
  mainPlot: Mapped[int | None]
  incompleteBlock: Mapped[int | None]
  treatmentCode: Mapped[str]
  fieldRow: Mapped[int | None]
  fieldColumn: Mapped[int | None]

  trial: Mapped[TrialRow] = relationship(back_populates="plots")


class CheckPlotRow(Base):
  """An untreated check plot; `pairedPlots` is a JSON list of the plots it serves."""

  __tablename__ = "checkPlot"

  trialCode: Mapped[str] = mapped_column(
    ForeignKey("trial.trialCode", ondelete="CASCADE"), primary_key=True
  )
  plotNumber: Mapped[int] = mapped_column(primary_key=True)
  block: Mapped[int]
  pairedPlots: Mapped[str] = mapped_column(Text)
  fieldRow: Mapped[int | None]
  fieldColumn: Mapped[int | None]

  trial: Mapped[TrialRow] = relationship(back_populates="checkPlots")


class ObservationRow(Base):
  """One recorded value, keyed by plot and assessment."""

  __tablename__ = "observation"

  trialCode: Mapped[str] = mapped_column(
    ForeignKey("trial.trialCode", ondelete="CASCADE"), primary_key=True
  )
  plotNumber: Mapped[int] = mapped_column(primary_key=True)
  assessmentCode: Mapped[str] = mapped_column(primary_key=True)
  subsample: Mapped[int] = mapped_column(primary_key=True)
  numericValue: Mapped[float | None]
  textValue: Mapped[str | None]
  outOfRangeConfirmed: Mapped[bool]
  notAvailable: Mapped[bool] = mapped_column(default=False)

  trial: Mapped[TrialRow] = relationship(back_populates="observations")


class ObservationRevisionRow(Base):
  """One state a plot's value has had; never updated. Subsample 0 is the plot's own value."""

  __tablename__ = "observationRevision"

  trialCode: Mapped[str] = mapped_column(ForeignKey("trial.trialCode", ondelete="CASCADE"), primary_key=True)
  plotNumber: Mapped[int] = mapped_column(primary_key=True)
  assessmentCode: Mapped[str] = mapped_column(primary_key=True)
  subsample: Mapped[int] = mapped_column(primary_key=True)
  revision: Mapped[int] = mapped_column(primary_key=True)
  numericValue: Mapped[float | None]
  textValue: Mapped[str | None]
  removed: Mapped[bool]
  outOfRangeConfirmed: Mapped[bool]
  recordedAt: Mapped[datetime.datetime]
  actorKind: Mapped[str]
  actorName: Mapped[str | None]
  surface: Mapped[str]
  source: Mapped[str]
  reason: Mapped[str | None]
  observedAt: Mapped[str | None]
  observedBy: Mapped[str | None]
  observedWhere: Mapped[str | None]


class DeviationRow(Base):
  """One deviation of a trial, part of its document and its content hash."""

  __tablename__ = "deviation"
  __table_args__ = (CheckConstraint(
    (_named("withdrawnOn") + _named("withdrawnBy") + _named("withdrawalReason")).in_((0, 3)),
    name="deviationWithdrawalWhole",
  ),)

  trialCode: Mapped[str] = mapped_column(
    ForeignKey("trial.trialCode", ondelete="CASCADE"), primary_key=True
  )
  number: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
  kind: Mapped[str]
  noticedOn: Mapped[datetime.date]
  noticedBy: Mapped[str]
  description: Mapped[str] = mapped_column(Text)
  extent: Mapped[str]
  blocks: Mapped[str] = mapped_column(Text)
  plotNumbers: Mapped[str] = mapped_column(Text)
  applicationCode: Mapped[str | None]
  assessmentCode: Mapped[str | None]
  appliedTreatmentCode: Mapped[str | None]
  consequence: Mapped[str]
  excludedFrom: Mapped[datetime.date | None]
  excludedAssessmentCodes: Mapped[str] = mapped_column(Text)
  withdrawnOn: Mapped[datetime.date | None]
  withdrawnBy: Mapped[str | None]
  withdrawalReason: Mapped[str | None] = mapped_column(Text)

  trial: Mapped[TrialRow] = relationship(back_populates="deviations")


class PlotNoteRow(Base):
  """One note about one plot, part of the trial's document."""

  __tablename__ = "plotNote"

  trialCode: Mapped[str] = mapped_column(
    ForeignKey("trial.trialCode", ondelete="CASCADE"), primary_key=True
  )
  number: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
  plotNumber: Mapped[int]
  assessmentCode: Mapped[str | None]
  text: Mapped[str] = mapped_column(Text)
  writtenOn: Mapped[datetime.date]
  writtenBy: Mapped[str]

  trial: Mapped[TrialRow] = relationship(back_populates="plotNotes")


class SampleRow(Base):
  """One sample taken from a plot, part of the trial's document."""

  __tablename__ = "sample"

  trialCode: Mapped[str] = mapped_column(
    ForeignKey("trial.trialCode", ondelete="CASCADE"), primary_key=True
  )
  sampleCode: Mapped[str] = mapped_column(primary_key=True)
  plotNumber: Mapped[int]
  subsample: Mapped[int | None]
  material: Mapped[str] = mapped_column(Text)
  takenOn: Mapped[datetime.date]
  takenBy: Mapped[str]
  amountValue: Mapped[float | None]
  amountUnit: Mapped[str | None]
  storage: Mapped[str | None] = mapped_column(Text)
  assessmentCodes: Mapped[str] = mapped_column(Text)
  note: Mapped[str | None] = mapped_column(Text)

  trial: Mapped[TrialRow] = relationship(back_populates="samples")


class SubmissionRow(Base):
  """One set of samples sent to a laboratory, part of the trial's document."""

  __tablename__ = "submission"
  __table_args__ = (CheckConstraint(
    _named("reportReference") <= _named("reportedOn"), name="submissionReferenceWithReport",
  ),)

  trialCode: Mapped[str] = mapped_column(
    ForeignKey("trial.trialCode", ondelete="CASCADE"), primary_key=True
  )
  submissionCode: Mapped[str] = mapped_column(primary_key=True)
  laboratory: Mapped[str]
  sentOn: Mapped[datetime.date]
  sentBy: Mapped[str]
  consignment: Mapped[str | None]
  sampleCodes: Mapped[str] = mapped_column(Text)
  receivedOn: Mapped[datetime.date | None]
  reportedOn: Mapped[datetime.date | None]
  reportReference: Mapped[str | None] = mapped_column(Text)

  trial: Mapped[TrialRow] = relationship(back_populates="submissions")


class StagedUploadRow(Base):
  """An uploaded file whose preview is open; its key is kept as a SHA-256."""

  __tablename__ = "stagedUpload"

  keyHash: Mapped[str] = mapped_column(primary_key=True)
  trialCode: Mapped[str] = mapped_column(ForeignKey("trial.trialCode", ondelete="CASCADE"))
  actorKind: Mapped[str]
  actorName: Mapped[str | None]
  fileName: Mapped[str]
  content: Mapped[bytes] = mapped_column(LargeBinary)
  expiresAt: Mapped[datetime.datetime] = mapped_column(index=True)


class ReceivedFileRow(Base):
  """A file as an import received it."""

  __tablename__ = "receivedFile"
  __table_args__ = (Index("receivedFileByTrial", "trialCode", "fileID"),)

  fileID: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
  trialCode: Mapped[str] = mapped_column(ForeignKey("trial.trialCode", ondelete="CASCADE"))
  kind: Mapped[str]
  fileName: Mapped[str | None]
  sheetName: Mapped[str | None]
  sha256: Mapped[str]
  sizeBytes: Mapped[int] = mapped_column(BigInteger)
  content: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
  mappingJSON: Mapped[str] = mapped_column(Text)
  producedJSON: Mapped[str] = mapped_column(Text)
  importedByKind: Mapped[str]
  importedByName: Mapped[str | None]
  importedAt: Mapped[datetime.datetime]


class TrialHoldRow(Base):
  """A hold on a trial: while one stands nothing of the trial is pruned, and the trial is not deleted."""

  __tablename__ = "trialHold"

  holdID: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
  trialCode: Mapped[str] = mapped_column(ForeignKey("trial.trialCode"), index=True)
  reason: Mapped[str] = mapped_column(Text)
  heldByKind: Mapped[str]
  heldByName: Mapped[str | None]
  heldAt: Mapped[datetime.datetime]


class ArchivedTrialRow(Base):
  """A trial in the archive: closed to change, and found again by where its raw data and its report are held."""

  __tablename__ = "archivedTrial"

  trialCode: Mapped[str] = mapped_column(ForeignKey("trial.trialCode", ondelete="CASCADE"), primary_key=True)
  archivedAt: Mapped[datetime.datetime]
  archivedByKind: Mapped[str]
  archivedByName: Mapped[str | None]
  rawDataAt: Mapped[str] = mapped_column(Text)
  reportAt: Mapped[str] = mapped_column(Text)
  alsoHeld: Mapped[str] = mapped_column(Text)


class ArchiveRemovalRow(Base):
  """Something of an archived trial that is out of the archive, and the day it came back."""

  __tablename__ = "archiveRemoval"

  removalID: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
  trialCode: Mapped[str] = mapped_column(ForeignKey("trial.trialCode", ondelete="CASCADE"), index=True)
  item: Mapped[str] = mapped_column(Text)
  reason: Mapped[str] = mapped_column(Text)
  takenBy: Mapped[str]
  takenAt: Mapped[datetime.datetime]
  recordedByKind: Mapped[str]
  recordedByName: Mapped[str | None]
  returnedAt: Mapped[datetime.datetime | None]


class AnalysisRunRow(Base):
  """An analysis kept as it was: what it was computed from, by which software, and what came out; never updated but for `published`."""

  __tablename__ = "analysisRun"

  trialCode: Mapped[str] = mapped_column(ForeignKey("trial.trialCode", ondelete="CASCADE"), primary_key=True)
  number: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
  keptAt: Mapped[datetime.datetime]
  actorKind: Mapped[str]
  actorName: Mapped[str | None]
  note: Mapped[str] = mapped_column(Text)
  published: Mapped[bool]
  contentHash: Mapped[str]
  runHash: Mapped[str]
  softwareVersion: Mapped[str]
  environmentJSON: Mapped[str] = mapped_column(Text)
  settingsJSON: Mapped[str] = mapped_column(Text)
  documentJSON: Mapped[str] = mapped_column(Text)
  resultsJSON: Mapped[str] = mapped_column(Text)
  reportMarkdown: Mapped[str] = mapped_column(Text)


class AttachmentRow(Base):
  """A photograph or document of a trial, beside its record and outside its content hash."""

  __tablename__ = "attachment"

  attachmentID: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
  trialCode: Mapped[str] = mapped_column(ForeignKey("trial.trialCode", ondelete="CASCADE"), index=True)
  caption: Mapped[str] = mapped_column(Text)
  takenOn: Mapped[datetime.date | None]
  plotNumber: Mapped[int | None]
  assessmentCode: Mapped[str | None]
  score: Mapped[int | None]
  fileName: Mapped[str]
  mediaType: Mapped[str]
  sha256: Mapped[str]
  sizeBytes: Mapped[int] = mapped_column(BigInteger)
  content: Mapped[bytes] = mapped_column(LargeBinary)
  addedByKind: Mapped[str]
  addedByName: Mapped[str | None]
  addedAt: Mapped[datetime.datetime]


class BrAPIImageRow(Base):
  """A picture a BrAPI client announced; its bytes are the attachment it names, once they have come."""

  __tablename__ = "brapiImage"

  imageID: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
  trialCode: Mapped[str] = mapped_column(ForeignKey("trial.trialCode", ondelete="CASCADE"), index=True)
  plotNumber: Mapped[int | None]
  subsample: Mapped[int | None]
  observationDbIds: Mapped[str]
  fileName: Mapped[str]
  description: Mapped[str] = mapped_column(Text)
  takenAt: Mapped[str | None]
  attachmentID: Mapped[int | None] = mapped_column(ForeignKey("attachment.attachmentID", ondelete="SET NULL"))
  addedByKind: Mapped[str]
  addedByName: Mapped[str | None]
  addedAt: Mapped[datetime.datetime]


class ProtocolRow(Base):
  """One version of a protocol; never updated."""

  __tablename__ = "protocol"

  protocolCode: Mapped[str] = mapped_column(primary_key=True)
  version: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
  title: Mapped[str]
  crop: Mapped[str]
  protocolJSON: Mapped[str] = mapped_column(Text)
  note: Mapped[str] = mapped_column(Text)
  fromTrialCode: Mapped[str | None]
  addedByKind: Mapped[str]
  addedByName: Mapped[str | None]
  addedAt: Mapped[datetime.datetime]


class ProductRow(Base):
  """A product of the catalog, found by its name whatever its case."""

  __tablename__ = "product"

  nameKey: Mapped[str] = mapped_column(primary_key=True)
  name: Mapped[str]
  productJSON: Mapped[str] = mapped_column(Text)
  changedByKind: Mapped[str]
  changedByName: Mapped[str | None]
  changedAt: Mapped[datetime.datetime]


class QualificationRunRow(Base):
  """One qualification of the installation: what was installed, and what each check found."""

  __tablename__ = "qualificationRun"

  runID: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
  ranAt: Mapped[datetime.datetime]
  softwareVersion: Mapped[str]
  filesDigest: Mapped[str]
  verdict: Mapped[str]
  reportJSON: Mapped[str] = mapped_column(Text)
  ranByKind: Mapped[str]
  ranByName: Mapped[str | None]


class InspectionRow(Base):
  """An inspection of a trial by the quality assurance unit, kept as it was signed."""

  __tablename__ = "inspection"

  inspectionID: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
  trialCode: Mapped[str] = mapped_column(ForeignKey("trial.trialCode", ondelete="CASCADE"), index=True)
  kind: Mapped[str]
  phase: Mapped[str | None]
  inspectedOn: Mapped[datetime.date]
  inspectedBy: Mapped[str]
  findings: Mapped[str] = mapped_column(Text)
  unauthorizedDeparture: Mapped[bool]
  reportedToManagementOn: Mapped[datetime.date | None]
  reportedToDirectorOn: Mapped[datetime.date | None]
  recordedByKind: Mapped[str]
  recordedByName: Mapped[str | None]
  recordedAt: Mapped[datetime.datetime]


class ApprovalRow(Base):
  """One approval of a trial's protocol, of a change to it, or of a final report; never updated."""

  __tablename__ = "approval"

  approvalID: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
  trialCode: Mapped[str] = mapped_column(ForeignKey("trial.trialCode", ondelete="CASCADE"), index=True)
  what: Mapped[str]
  contentHash: Mapped[str]
  protocolCode: Mapped[str | None]
  protocolVersion: Mapped[int | None]
  runNumber: Mapped[int | None]
  approvedOn: Mapped[datetime.date]
  approvedBy: Mapped[str]
  position: Mapped[str]
  changes: Mapped[str] = mapped_column(Text)
  signedByKind: Mapped[str]
  signedByName: Mapped[str | None]
  signedAt: Mapped[datetime.datetime]


class WordListRow(Base):
  """One word a field of the trial record may hold, where an institution says what its words are."""

  __tablename__ = "wordListEntry"

  field: Mapped[str] = mapped_column(primary_key=True)
  word: Mapped[str] = mapped_column(primary_key=True)
  setByKind: Mapped[str]
  setByName: Mapped[str | None]
  setAt: Mapped[datetime.datetime]


class TraitVariableRow(Base):
  """One variable of a crop's trait dictionary, as the dictionary publishes it."""

  __tablename__ = "traitVariable"

  variableIdentifier: Mapped[str] = mapped_column(primary_key=True)
  variableName: Mapped[str]
  crop: Mapped[str] = mapped_column(index=True)
  traitIdentifier: Mapped[str | None]
  traitName: Mapped[str]
  traitClass: Mapped[str | None]
  traitDescription: Mapped[str] = mapped_column(Text)
  entity: Mapped[str | None]
  methodIdentifier: Mapped[str | None]
  methodName: Mapped[str | None]
  methodClass: Mapped[str | None]
  methodDescription: Mapped[str] = mapped_column(Text)
  scaleIdentifier: Mapped[str | None]
  scaleName: Mapped[str | None]
  scaleClass: Mapped[str]
  decimalPlaces: Mapped[int | None]
  lowerLimit: Mapped[float | None]
  upperLimit: Mapped[float | None]
  categoriesText: Mapped[str] = mapped_column(Text)
  addedByKind: Mapped[str]
  addedByName: Mapped[str | None]
  addedAt: Mapped[datetime.datetime]


class DepositRow(Base):
  """One deposit of a trial's dataset with a repository that gave it a DOI; never updated."""

  __tablename__ = "deposit"

  depositID: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
  trialCode: Mapped[str] = mapped_column(ForeignKey("trial.trialCode", ondelete="CASCADE"), index=True)
  target: Mapped[str]
  depositionID: Mapped[str]
  doi: Mapped[str]
  recordURL: Mapped[str]
  archiveSha256: Mapped[str]
  sizeBytes: Mapped[int] = mapped_column(BigInteger)
  depositedByKind: Mapped[str]
  depositedByName: Mapped[str | None]
  depositedAt: Mapped[datetime.datetime]


class BatchRow(Base):
  """A batch of a product of the catalog, by the lot it carries."""

  __tablename__ = "batch"

  productKey: Mapped[str] = mapped_column(primary_key=True)
  batchCode: Mapped[str] = mapped_column(primary_key=True)
  product: Mapped[str]
  batchJSON: Mapped[str] = mapped_column(Text)
  changedByKind: Mapped[str]
  changedByName: Mapped[str | None]
  changedAt: Mapped[datetime.datetime]


class BatchMovementRow(Base):
  """An amount of a batch received, given out, returned, disposed of, or held back as a reserve sample."""

  __tablename__ = "batchMovement"
  __table_args__ = (ForeignKeyConstraint(["productKey", "batchCode"], ["batch.productKey", "batch.batchCode"], ondelete="CASCADE"),)

  movementID: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
  productKey: Mapped[str] = mapped_column(index=True)
  batchCode: Mapped[str]
  kind: Mapped[str]
  happenedOn: Mapped[datetime.date]
  amountValue: Mapped[float | None]
  amountUnit: Mapped[str | None]
  party: Mapped[str]
  trialCode: Mapped[str | None]
  note: Mapped[str] = mapped_column(Text)


class MixAnalysisRow(Base):
  """What a mixture of a batch with its carrier was found to be."""

  __tablename__ = "mixAnalysis"
  __table_args__ = (ForeignKeyConstraint(["productKey", "batchCode"], ["batch.productKey", "batch.batchCode"], ondelete="CASCADE"),)

  analysisID: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
  productKey: Mapped[str] = mapped_column(index=True)
  batchCode: Mapped[str]
  trialCode: Mapped[str] = mapped_column(index=True)
  applicationCode: Mapped[str | None]
  sampledOn: Mapped[datetime.date]
  determinedBy: Mapped[str]
  expectedValue: Mapped[float | None]
  expectedUnit: Mapped[str | None]
  foundValue: Mapped[float | None]
  foundUnit: Mapped[str | None]
  uniformityPercent: Mapped[float | None]
  stableForHours: Mapped[float | None]
  documentReference: Mapped[str | None]


class InstrumentRow(Base):
  """An instrument that generates or measures what a trial records."""

  __tablename__ = "instrument"

  instrumentCode: Mapped[str] = mapped_column(primary_key=True)
  name: Mapped[str]
  place: Mapped[str | None]
  instrumentJSON: Mapped[str] = mapped_column(Text)
  changedByKind: Mapped[str]
  changedByName: Mapped[str | None]
  changedAt: Mapped[datetime.datetime]


class ServiceRecordRow(Base):
  """What was done to an instrument on a day: a calibration, maintenance, an inspection or a repair."""

  __tablename__ = "serviceRecord"

  recordID: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
  instrumentCode: Mapped[str] = mapped_column(ForeignKey("instrument.instrumentCode", ondelete="CASCADE"), index=True)
  kind: Mapped[str]
  servicedOn: Mapped[datetime.date]
  servicedBy: Mapped[str]
  routine: Mapped[bool]
  found: Mapped[str] = mapped_column(Text)
  done: Mapped[str] = mapped_column(Text)
  dueAgainOn: Mapped[datetime.date | None]


class InvitationRow(Base):
  """A link that gives a role on one trial; only the hash of its token is kept."""

  __tablename__ = "invitation"

  invitationID: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
  tokenHash: Mapped[str] = mapped_column(unique=True)
  trialCode: Mapped[str] = mapped_column(ForeignKey("trial.trialCode", ondelete="CASCADE"), index=True)
  roleCode: Mapped[str]
  note: Mapped[str] = mapped_column(Text)
  guests: Mapped[bool]
  usesAllowed: Mapped[int]
  createdByKind: Mapped[str]
  createdByName: Mapped[str | None]
  createdAt: Mapped[datetime.datetime]
  expiresAt: Mapped[datetime.datetime]
  withdrawnAt: Mapped[datetime.datetime | None]


class InvitationUseRow(Base):
  """An account that came by an invitation; a guest's was made for it."""

  __tablename__ = "invitationUse"

  invitationID: Mapped[int] = mapped_column(ForeignKey("invitation.invitationID", ondelete="CASCADE"), primary_key=True)
  accountID: Mapped[int] = mapped_column(ForeignKey("account.accountID", ondelete="CASCADE"), primary_key=True)
  usedAt: Mapped[datetime.datetime]
  guest: Mapped[bool]


postgresqlScheme = "postgresql+pg8000://"


def isDatabaseURL(location: str) -> bool:
  """True for a database URL, False for a SQLite file path; any URL but PostgreSQL's is refused."""
  if "://" not in location:
    return False
  if not location.startswith(postgresqlScheme):
    raise StoreError(f"a store URL starts with '{postgresqlScheme}'; got '{location.split('://')[0]}://'")
  return True


def displayLocation(location: str) -> str:
  """The location without a password, for messages."""
  return re.sub(r"://([^:/@]+):[^@]*@", r"://\1:***@", location)


def openEngine(location: str) -> Engine:
  """An engine on the store's database, foreign keys enforced on both engines."""
  from sqlalchemy import create_engine

  if not isDatabaseURL(location):
    # One writes at a time; the others wait their turn rather than fail.
    engine = create_engine(f"sqlite:///{location}", connect_args={"timeout": 60})
    event.listen(engine, "connect", _sqlitePragmas)
    return engine
  return create_engine(location, pool_pre_ping=True)


def createDatabase(location: str, create: bool = True) -> Engine:
  """Open the store at `location`, creating its tables in an empty database when `create`."""
  # SQLite makes the file it is asked to open, so a mistyped path would leave an empty one behind.
  if not create and not isDatabaseURL(location) and not Path(location).exists():
    raise StoreError(f"database '{location}' does not exist; create it first")
  engine = openEngine(location)
  try:
    existingTables = set(inspect(engine).get_table_names())
  except DBAPIError as error:
    engine.dispose()
    raise StoreError(f"the database '{displayLocation(location)}' cannot be read: {error.orig}") from error
  if not existingTables:
    if not create:
      raise StoreError(f"database '{displayLocation(location)}' holds no OpenFurrow store; create it first")
    from openfurrow.schema.hierarchy import defaultLevelCodes
    from openfurrow.store.tasks import createFeatureTasks
    with engine.connect() as connection:
      if engine.dialect.name == "sqlite":
        # Python's SQLite driver opens no transaction for CREATE statements, so each table and index would be written
        # to disk on its own; begun explicitly, the store's creation is one write, and all of it or none.
        connection.exec_driver_sql("BEGIN")
      Base.metadata.create_all(connection)
      with Session(bind=connection, join_transaction_mode="create_savepoint") as session:
        session.add(StoreVersionRow(version=storeVersion))
        session.add_all(
          HierarchyLevelRow(levelCode=code, ordinal=ordinal, name=None) for ordinal, code in enumerate(defaultLevelCodes)
        )
        createFeatureTasks(session, datetime.datetime.now(datetime.UTC))
        session.commit()
      connection.commit()
    return engine

  if StoreVersionRow.__tablename__ not in existingTables:
    raise StoreError(
      f"database '{displayLocation(location)}' was written by an earlier build of OpenFurrow, before stores "
      f"carried a version. Export its trials with that build and import them into a new "
      f"database."
    )
  with Session(engine) as session:
    versions = session.execute(select(StoreVersionRow.version)).scalars().all()
  if versions != [storeVersion]:
    engine.dispose()
    held = versions[0] if versions else 0
    raise StoreError(
      f"database '{displayLocation(location)}' holds store version {held}, and this build reads version {storeVersion}. "
      + ("Bring it up to date with: openfurrow upgrade <store>" if held < storeVersion
         else "A later OpenFurrow wrote it; open it with that one")
    )
  return engine


serializationFailure = "40001"
_retriedStates = frozenset({"57P01", "57P02", "57P03", serializationFailure, "40P01"})
_lockedWords = ("database is locked", "database table is locked")
_unreachableWords = ("network error", "connection is closed", "Can't create a connection", "communication error")


def sqlState(error: DBAPIError) -> str | None:
  """The SQLSTATE a PostgreSQL error carries; None for an error that has none, as every SQLite error."""
  told = error.orig.args[0] if error.orig is not None and error.orig.args else None
  return told.get("C") if isinstance(told, dict) else None


def transientFault(error: Exception) -> str | None:
  """What a known transient database error is, in a line."""
  if not isinstance(error, DBAPIError) or error.orig is None:
    return None
  said = " ".join(str(error.orig).split())
  if isinstance(error.orig, sqlite3.OperationalError):
    return said if any(words in said for words in _lockedWords) else None
  state = sqlState(error)
  if state is not None:
    return f"{state}: {error.orig.args[0].get('M', '')}" if state.startswith("08") or state in _retriedStates else None
  if error.connection_invalidated or any(words in said for words in _unreachableWords):
    return said
  return None


@event.listens_for(Session, "loaded_as_persistent")
def _keepWhatEverythingAsksFor(session: Session, instance) -> None:
  """A session forgets rows nobody holds; the trial's and its places' are asked for again by every step of a change."""
  if isinstance(instance, (TrialRow, PlaceRow)):
    session.info.setdefault("kept", []).append(instance)


@contextmanager
def readSnapshot(engine: Engine) -> Iterator[Session]:
  """A session for reading whose every query sees the store as it was at one moment."""
  with engine.connect() as connection:
    if engine.dialect.name == "sqlite":
      connection.exec_driver_sql("BEGIN")
    else:
      connection = connection.execution_options(isolation_level="REPEATABLE READ")
    with Session(bind=connection) as session:
      yield session
    connection.rollback()


# PostgreSQL answers every statement over the network, so many rows go in one INSERT; its limit is 65,535 placeholders.
# SQLite is in the same process and reuses a prepared statement, where one INSERT of many values is three times slower
# than the same rows given to one statement (measured on a layout of 2,000 plots and 2,000 values).
_valuesAtOnce = {"postgresql": 60000}


def _sameShape(table, rows: list[dict]) -> None:
  """Rows written together are compiled from the first, so a row of another shape would be written wrong."""
  wanted = set(rows[0])
  odd = next((row for row in rows if set(row) != wanted), None)
  if odd is not None:
    raise StoreError(f"rows written to '{table.__tablename__}' together name {sorted(wanted)} and {sorted(odd)}; they are written one shape at a time")


def insertRows(session: Session, table, rows: list[dict]) -> None:
  """Add rows in as few statements as the database it is written to answers fastest."""
  if not rows:
    return
  _sameShape(table, rows)
  placeholders = _valuesAtOnce.get(session.get_bind().dialect.name)
  if placeholders is None:
    session.execute(insert(table), rows)
    return
  atATime = max(1, placeholders // max(max(len(row) for row in rows), 1))
  for start in range(0, len(rows), atATime):
    session.execute(insert(table).values(rows[start:start + atATime]))


def changeRows(session: Session, table, keyNames: tuple[str, ...], rows: list[dict]) -> None:
  """Write many rows over the ones their keys name, in as few statements as the database answers fastest.

  On PostgreSQL every statement costs a turn of the network, so the rows are given as values one UPDATE reads from; SQLite
  takes them one at a time through a statement it prepares once.
  """
  if not rows:
    return
  _sameShape(table, rows)
  columns = [name for name in rows[0] if name not in keyNames]
  if session.get_bind().dialect.name != "postgresql":
    session.execute(update(table), rows)
    return
  atATime = max(1, _valuesAtOnce["postgresql"] // max(len(rows[0]), 1))
  held = {column.name: column for column in table.__table__.columns}
  for start in range(0, len(rows), atATime):
    chunk = rows[start:start + atATime]
    given = values(*(column(name, held[name].type) for name in (*keyNames, *columns)), name="given").data(
      [tuple(row[name] for name in (*keyNames, *columns)) for row in chunk])
    # A column of the values list that is null in every row has no type of its own there, so each is cast to the column's.
    session.execute(update(table).where(
      *(held[name] == given.c[name] for name in keyNames)).values({name: cast(given.c[name], held[name].type) for name in columns}))


def _sqlitePragmas(dbapiConnection, connectionRecord) -> None:
  """Foreign keys on, and the write-ahead log, which commits in a fraction of the time with the same durability."""
  cursor = dbapiConnection.cursor()
  cursor.execute("PRAGMA foreign_keys=ON")
  cursor.execute("PRAGMA journal_mode=WAL")
  held = cursor.fetchone()
  cursor.execute("PRAGMA synchronous=FULL")
  cursor.close()
  if held is not None and held[0].lower() not in ("wal", "memory"):
    # A store on a network share cannot take the write-ahead log; SQLite keeps the journal it had and so do we.
    log.warning("the store keeps its journal mode '%s': the write-ahead log is not available where it is", held[0])
