# SPDX-License-Identifier: Apache-2.0
"""The OpenFurrow core facade -- the single surface every non-core caller uses."""

from __future__ import annotations

import base64
import dataclasses
import datetime
import hashlib
import hmac
import io
import json
import random
import tempfile
import time
import zipfile
from collections.abc import Callable
from typing import Any
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from carnelian.cas import CASRefused, Pending as CASPending, readLogoutRequest as _readCASLogout
from carnelian.ldap import DirectoryRefused
from carnelian.oidc import Pending as OpenIDConnectPending, SignInRefused
from carnelian.saml import Pending as SAMLPending, SAMLRefused, claimedIssuer as _claimedSAMLIssuer
from carnelian.scim import SCIMService
from pydantic import BaseModel, ConfigDict

from openfurrow.analysis import (
  AnalysisError,
  AnovaResult,
  Assumptions,
  DunnettResult,
  FactorSeparation,
  FactorialResult,
  MeanComparison,
  MeanSeparation,
  MissingPlotPolicy,
  SplitPlotResult,
  analyzeTreatments as _analyzeTreatments,
  compareWithControl as _compareWithControl,
  analyzeFactorial as _analyzeFactorial,
  separateFactorialMeans as _separateFactorialMeans,
  analyzeSplitPlot as _analyzeSplitPlot,
  separateFactorMeans as _separateFactorMeans,
  OverTimeResult,
  analyzeOverTime as _analyzeOverTime,
  assessAssumptions as _assessAssumptions,
  BlockEffects,
  EqualVarianceTest,
  CountModel,
  GeneralizedResult,
  DoseResponse,
  DoseResponseResult,
  QuantalLink,
  QuantalResult,
  SeparableResult,
  SpatialMethod,
  SpatialResult,
  analyzeSeparableAR1 as _analyzeSeparableAR1,
  analyzeSpatially as _analyzeSpatially,
  PlannedDesign,
  ReplicationPlan,
  ReplicationQuestion,
  ValueSummary,
  CorrelationResult,
  CorrelationTables,
  RankResult,
  RankTests,
  ContrastResult,
  RandomBlocksResult,
  analyzeRandomBlocks as _analyzeRandomBlocks,
  analyzeCorrelations as _analyzeCorrelations,
  analyzeDoseResponse as _analyzeDoseResponse,
  analyzeQuantal as _analyzeQuantal,
  analyzeGeneralized as _analyzeGeneralized,
  planReplications as _planReplications,
  summarizeValues as _summarizeValues,
  analyzeRanks as _analyzeRanks,
  estimateContrasts as _estimateContrasts,
  separateMeans as _separateMeans,
)
from openfurrow.config import ImportProfile, defaultMaxUploadBytes
from openfurrow.editing import (
  AreaEditing,
  ConfirmationNeeded,
  Consequence,
  EditArea,
  Editing,
  EditOutcome,
  EditRefused,
  Phrase,
  TrialState as _TrialState,
  areasChanged as _areasChanged,
  changesBetween as _changesBetween,
  lockOn as _lockOn,
  permissionOf as _editPermissionOf,
  planEdit as _planEdit,
  settingKey as _editSettingKey,
  touchedAssessments as _touchedAssessments,
)
from openfurrow.importers.laboratory import resultsFromFile as _resultsFromFile
from openfurrow.importers.layoutCsv import LayoutFileError, readLayoutCsv as _readLayoutCsv
from openfurrow.importers.weatherCsv import WeatherFileError, readWeatherCsv as _readWeatherCsv
from openfurrow.design import generateLayout as _generateLayout
from openfurrow.fieldWork import WorkItem, workDue as _workDue
from openfurrow.merge import (
  MergeReport,
  deviationsToMerge as _deviationsToMerge,
  notesToMerge as _notesToMerge,
  partsThatDiffer,
  samplesToMerge as _samplesToMerge,
  submissionsToMerge as _submissionsToMerge,
  valuesToMerge,
)
from openfurrow.exchange import (
  BundleContext as _BundleContext,
  CarriedSetting as _CarriedSetting,
  ExchangeError,
  bundleBytes as _bundleBytes,
  exportJson as _exportJson,
  exportObservationsCsv as _exportObservationsCsv,
  importJson as _importJson,
  readBundle as _readBundle,
)
from openfurrow.i18n import MessageError, availableLocales, sourceLocale
from openfurrow.importers import (
  AssessmentCount,
  ImportResult,
  ObservationImportError,
  SheetTable,
  SpreadsheetError,
  countByAssessment as _countByAssessment,
  importTable as _importTable,
  readTable as _readTable,
)
from openfurrow.interop.fieldbook import (
  fieldBookImportProfile as _fieldBookImportProfile,
  fieldImportText as _fieldImportText,
  traitFileText as _traitFileText,
  writeFieldImport as _writeFieldImport,
  writeTraitFile as _writeTraitFile,
)
from openfurrow.reports import buildReport as _buildReport
from openfurrow.reports.paper import PaperSize
from openfurrow.reports.sections import sectionsIn
from openfurrow.reports.report import ReportWithCharts, buildReportWithCharts as _buildReportWithCharts
from openfurrow.schema import (
  Observation,
  RandomizationMethod,
  TrialDocument,
  TrialLayout,
  TrialPackage,
  contentHash as _contentHash,
)
from openfurrow.schema.assessment import Transform
from openfurrow.schema.treatment import TreatmentRole
from openfurrow.schema.wordList import wordsRefused as _wordsRefused
from openfurrow.schema.trialPackage import DesignType, Knowledge
from openfurrow.schema.deviation import (
  Deviation,
  DeviationError,
  DeviationFacts,
  Withdrawal,
  checkDeviations as _checkDeviations,
  deviationsByPlot as _deviationsByPlot,
  excludedPlots as _excludedPlots,
  numbered as _numbered,
)
from openfurrow.schema.document import ValueRefused as _ValueRefused, checkObservationValues as _checkObservationValues
from openfurrow.schema.plotNote import (
  PlotNote,
  PlotNoteError,
  PlotNoteFacts,
  checkPlotNotes as _checkPlotNotes,
  notesByPlot as _notesByPlot,
  numbered as _numberedNote,
)
from openfurrow.schema.sample import (
  Sample,
  SampleError,
  Submission,
  checkSamples as _checkSamples,
  sampleFrom as _sampleFrom,
  samplesAwaited as _samplesAwaited,
  samplesHeld as _samplesHeld,
  submissionFrom as _submissionFrom,
  submissionOfSample as _submissionOfSample,
)
from openfurrow.identity.model import (
  APIToken,
  Account,
  Actor,
  ActorKind,
  Group,
  IdentityError,
  Permission,
  AccessEntry,
  PasswordSignIn,
  RoleAssignment,
  RoleDefinition,
  SignInMode,
  foldedUserName as _foldedUserName,
)
from openfurrow.attachments import Attachment
from openfurrow.received import ReceivedFile, ReceivedFileKind
from openfurrow.retention import (
  DestroyedRecord, Hold, PruneReport, RetainedTrial, RetentionError, RetentionStatus, StorageArea, destroyedLines as _destroyedLines)
from openfurrow.schema.hierarchy import HierarchyLevel, Place
from openfurrow.settings import EffectiveSetting, definitionFor as _definitionFor, jsonValue as _jsonValue
from openfurrow.store.attachments import addAttachment as _addAttachment, attachmentContent as _attachmentContent, listAttachments as _listAttachments
from openfurrow.store.audit import (
  AuditEvent, EventFilter, clearAddresses as _clearAddresses, events as _auditEvents, eventsForwarded as _eventsForwarded, eventsToForward as _eventsToForward, record as _record)
from openfurrow.store.database import AnalysisRunRow, TrialRow, readSnapshot as _readSnapshot
from openfurrow.store.registry import wordLists as _wordLists
from openfurrow.store.reshape import LevelAddition, Reshaping, addLevel as _addLevel, removeLevel as _removeLevel
from openfurrow.store.identity import (
  accountsHolding as _accountsHolding,
  actorForToken as _actorForToken,
  assignRole as _assignRole,
  assignmentsOfRule as _assignmentsOfRule,
  createAccount as _createAccount,
  createGroup as _createGroup,
  defineRole as _defineRole,
  endTokens as _endTokens,
  requirePassword as _requirePassword,
  deleteGroup as _deleteGroup,
  deleteRole as _deleteRole,
  issueToken as _issueToken,
  listAPITokens as _listAPITokens,
  listAccounts as _listAccounts,
  listAssignments as _listAssignments,
  listGroups as _listGroups,
  permissionsAt as _permissionsAt,
  revokeAPIToken as _revokeAPIToken,
  revokeToken as _revokeToken,
  takeCode as _takeCode,
  roles as _roles,
  scopesGranting as _scopesGranting,
  scopesWithAssignments as _scopesWithAssignments,
  setActive as _setActive,
  setDetails as _setAccountDetails,
  setLocale as _setLocale,
  setMembership as _setMembership,
  setPassword as _setPassword,
  signIn as _signIn,
)
from openfurrow.identity.providers import (
  ProvidedIdentity,
  Provider,
  ProviderFailure,
  ProviderKind,
  casServer as _casServer,
  directory as _directory,
  federationMetadata as _federationMetadata,
  samlMetadata as _samlMetadata,
  federationServiceProvider as _federationServiceProvider,
  fromCAS as _fromCAS,
  fromDirectory as _fromDirectory,
  fetchDiscovery as _fetchDiscovery,
  fromFederation as _fromFederation,
  institution as _institution,
  askingForMultiFactor as _askingForMultiFactor,
  fromOpenIDConnect as _fromOpenIDConnect,
  fromSAML as _fromSAML,
  relyingParty as _relyingParty,
  serviceProvider as _serviceProvider,
)
from openfurrow.store.providers import (
  LinkedIdentity,
  ProviderHoldings,
  StoredReplays as _StoredReplays,
  addProvider as _addProvider,
  changeSettings as _changeProviderSettings,
  claimOnce as _claimOnce,
  completeSignIn as _completeSignIn,
  endProviderSessions as _endProviderSessions,
  holdingsOf as _providerHoldings,
  identitiesOf as _identitiesOf,
  issueProvisioningToken as _issueProvisioningToken,
  linkIdentity as _linkIdentity,
  listProviders as _listProviders,
  provider as _providerNamed,
  providerSessionOf as _providerSessionOf,
  provisioningTokenMatches as _provisioningTokenMatches,
  recordProviderSession as _recordProviderSession,
  removeProvider as _removeProvider,
  setProviderEnabled as _setProviderEnabled,
  startPending as _startPending,
  takePending as _takePending,
  unlinkIdentity as _unlinkIdentity,
)
from openfurrow.store.provisioning import ProvisioningStore
from openfurrow.identity.workloads import (
  WorkloadRule,
  WorkloadTokenRefused,
  acceptingRule as _acceptingRule,
  claimedIssuer as _claimedWorkloadIssuer,
  couldAcceptOneToken as _couldAcceptOneToken,
  isWorkloadToken as _isWorkloadToken,
  runOf as _runOf,
)
from openfurrow.store.workloads import (
  addRule as _addWorkloadRule,
  enabledRulesOf as _enabledRulesOf,
  listRules as _listWorkloadRules,
  removeRule as _removeWorkloadRule,
  rule as _workloadRuleNamed,
  setRuleEnabled as _setWorkloadRuleEnabled,
)
from openfurrow.store.deviations import (
  loadDeviations as _loadDeviations,
  replaceDeviation as _replaceDeviation,
  saveDeviations as _saveDeviations,
)
from openfurrow.store.plotNotes import (
  loadPlotNotes as _loadPlotNotes,
  savePlotNotes as _savePlotNotes,
)
from openfurrow.store.samples import (
  loadSamples as _loadSamples,
  loadSubmissions as _loadSubmissions,
  replaceSample as _replaceSample,
  replaceSubmission as _replaceSubmission,
  saveSamples as _saveSamples,
  saveSubmissions as _saveSubmissions,
)
from openfurrow.store.discovery import (
  discoveryList as _discoveryList,
  forgetDiscovery as _forgetDiscovery,
  isDiscovered as _isDiscovered,
  replaceDiscovery as _replaceDiscovery,
  searchDiscovery as _searchDiscovery,
)
from openfurrow.store.receivedFiles import (
  fileContent as _fileContent,
  keepFile as _keepFile,
  listFiles as _listFiles,
  restoreFile as _restoreFile,
)
from openfurrow.store.retention import (
  closedOn as _closedOn,
  holdsOn as _holdsOn,
  restoreHold as _restoreHold,
  retained as _retained,
  prune as _prune,
  releaseHold as _releaseHold,
  selection as _selection,
  setClosedOn as _setClosedOn,
  setHold as _setHold,
  status as _retentionStatus,
  written as _written,
)
from openfurrow.store.archive import ArchiveError, archiveOf as _archiveOf
from openfurrow.store.signOffs import restoreSignOff as _restoreSignOff, signOffs as _signOffs
from openfurrow.operations.archive import ArchiveOperations
from openfurrow.operations.batches import BatchOperations
from openfurrow.operations.inspections import InspectionOperations
from openfurrow.operations.qualification import QualificationOperations
from openfurrow.schema.batch import Batch
from openfurrow.store.batches import listBatches as _listBatches
from openfurrow.interop.deposit import DepositRecord
from openfurrow.schema.approval import Approval, ApprovalOf
from openfurrow.schema.inspection import Inspection
from openfurrow.store.approvals import approvals as _keptApprovals
from openfurrow.store.deposits import deposits as _keptDeposits
from openfurrow.store.inspections import inspections as _keptInspections
from openfurrow.operations.acrossTrials import AcrossTrialsOperations
from openfurrow.operations.analysisFiles import AnalysisFileOperations
from openfurrow.operations.analysisRuns import AnalysisRunOperations
from openfurrow.operations.approvals import ApprovalOperations
from openfurrow.operations.deposits import DepositOperations
from openfurrow.operations.traitDictionary import TraitDictionaryOperations
from openfurrow.operations.attachments import AttachmentOperations
from openfurrow.operations.brapi import BrAPIOperations
from openfurrow.operations.brapiImages import BrAPIImageOperations
from openfurrow.operations.instruments import InstrumentOperations
from openfurrow.operations.health import HealthOperations
from openfurrow.operations.invitations import InvitationOperations
from openfurrow.operations.quality import QualityOperations
from openfurrow.operations.registry import RegistryOperations
from openfurrow.operations.responsibility import ResponsibilityOperations
from openfurrow.store.stagedUploads import discard as _discardUpload, stage as _stage, staged as _staged
from openfurrow.importers.reconciliation import ReconciledRow, reconcile as _reconcile, sameColumns as _sameColumns
from openfurrow.schema.valueRecord import (
  ChangeReason,
  Circumstance,
  HeldValue,
  ValueConflict,
  ValueConflictDetail,
  ValueRevision,
  ValueSource,
)
from openfurrow.store.trialSearch import TrialMatch, findTrials as _findTrials, ratedBy as _ratedBy
from openfurrow.store.trialList import TrialEntry, plotCounts as _plotCounts, plotNumbersOf as _plotNumbersOf, trialEntries as _trialEntries, valuesRecorded as _valuesRecorded
from openfurrow.store.valueHistory import ValueKey as _ValueKey, restoreRevisions as _restoreRevisions, revisions as _valueRevisions, writeRevisions as _writeRevisions
from openfurrow.store.tasks import (
  keepFile as _keepFileOfRun,
  runFile as _runFile,
  createTask as _createTask,
  deleteTask as _deleteTask,
  deleteTasksKeptFor as _deleteTasksKeptFor,
  hasActiveRun as _hasActiveRun,
  listTasks as _listTasks,
  requestRun as _requestRun,
  rescheduleAll as _rescheduleAll,
  runs as _taskRuns,
  schedulers as _schedulers,
  setEnabled as _setTaskEnabled,
  setSchedule as _setSchedule,
  setTimeLimit as _setTimeLimit,
  stored as _stored,
  task as _taskNamed,
)
from openfurrow.tasks.kinds import registeredKinds as _registeredTaskKinds
from openfurrow.tasks.model import RunFile, SchedulerHeartbeat, Task, TaskError, TaskKind, TaskRun

_redirectKinds = (ProviderKind.openIDConnect, ProviderKind.saml, ProviderKind.samlFederation, ProviderKind.cas)
from openfurrow.store.hierarchy import (
  addPlace as _addPlace,
  deletePlace as _deletePlace,
  listPlaces as _listPlaces,
  loadLevels as _loadLevels,
  moveTrial as _moveTrial,
  scopeChain as _scopeChain,
  replaceLevels as _replaceLevels,
  trialPlace as _trialPlace,
  trialsIn as _trialsIn,
)
from openfurrow.store.settingValues import (
  clearValue as _clearValue,
  effectiveSettings as _effectiveSettings,
  setValue as _setValue,
)
from openfurrow.store import (
  NotFoundError,
  NumberTakenError,
  StoreError,
  createDatabase as _createDatabase,
  deleteTrial as _deleteTrial,
  listTrials as _listTrials,
  loadCheckPlots as _loadCheckPlots,
  changeObservations as _changeObservations,
  replaceLayout as _replaceLayout,
  replacePackage as _replacePackage,
  replaceWeather as _replaceWeather,
  loadLayout as _loadLayout,
  loadObservations as _loadObservations,
  valueCounts as _valueCounts,
  loadPackage as _loadPackage,
  loadPackages as _loadPackages,
  readAgain as _readAgain,
  savePackage as _savePackage,
  saveObservations as _saveObservations,
  recordMarkOf as _recordMarkOf,
  sessionScope as _sessionScope,
  takeWriteLock as _takeWriteLock,
)

__all__ = [
  "AnalysisError",
  "ConfirmationNeeded",
  "DeviationError",
  "EditRefused",
  "EventFilter",
  "ExchangeError",
  "MessageError",
  "IdentityError",
  "LayoutFileError",
  "NotFoundError",
  "NotPermitted",
  "ObservationImportError",
  "PlotNoteError",
  "RetentionError",
  "RoundTripCheck",
  "SignOutOutcome",
  "StoreError",
  "TaskError",
  "WeatherFileError",
  "Workspace",
  "availableLocales",
  "sourceLocale",
]


def _jsonSetting(setting: EffectiveSetting | None) -> dict | None:
  if setting is None:
    return None
  return {"value": _jsonValue(setting.key, setting.value), "source": setting.source}


class NotPermitted(PermissionError):
  """The actor does not hold the permission an operation needs where it acts."""

  def __init__(self, who: str, permission: Permission, scope: str) -> None:
    super().__init__(f"{who} may not {permission.value} at {scope}")
    self.permission = permission
    self.scope = scope


institutionSearchLimit = 50
unnamedCSV = "upload.csv"


def federationRefreshTaskName(providerName: str) -> str:
  return f"federationRefresh-{providerName}"


def _utcNow() -> datetime.datetime:
  return datetime.datetime.now(datetime.UTC)


class ReasonNeeded(ValueError):
  """A recorded value is changed without the reason the setting asks for."""


@dataclasses.dataclass(frozen=True)
class KnownVariation:
  """What an earlier trial says of the variation to expect."""

  design: PlannedDesign
  treatments: int
  coefficientOfVariation: float


@dataclasses.dataclass(frozen=True)
class AnalysisSettings:
  """The settings a trial's analyses run under, and every effective setting with where it was set."""

  significanceLevel: float
  meanComparison: MeanComparison
  dunnettCheck: TreatmentRole
  missingPlots: MissingPlotPolicy
  blocks: BlockEffects
  equalVariance: EqualVarianceTest
  rankTests: RankTests
  correlations: CorrelationTables
  doseResponse: DoseResponse
  countModels: CountModel
  quantalCurve: QuantalLink
  spatial: SpatialMethod
  sections: str
  letterhead: str | None
  boxPlots: bool
  meanIntervals: bool
  otherUnits: bool
  paperSize: PaperSize
  effective: list[EffectiveSetting]


@dataclasses.dataclass(frozen=True)
class ProtocolTrial:
  """One trial made from a protocol, and how far it has come."""

  trialCode: str
  title: str
  site: str
  season: str
  version: int | None
  isLatestVersion: bool
  plots: int
  values: int
  assessments: int
  finished: int
  closedOn: datetime.date | None
  waitingFor: WorkItem | None


@dataclasses.dataclass(frozen=True)
class AnalysedTrial:
  """Everything an analysis or a report of a trial is computed from, as the store held it at one moment."""

  package: TrialPackage
  layout: TrialLayout
  observations: list[Observation]
  deviations: list[Deviation]
  settings: AnalysisSettings
  attachments: list[Attachment]
  protocolDifferences: list[str] | None
  batches: list[Batch]
  inspections: list[Inspection]
  approvals: list[Approval]
  deposits: list[DepositRecord]
  plotNotes: list[PlotNote]
  samples: list[Sample]
  submissions: list[Submission]


mostAppDays = 180
# How often a write that lost a row to another writer reads again before it gives up, and how long it waits between tries.
_tries = 8
_waitSeconds = 0.05


@dataclasses.dataclass(frozen=True)
class InstitutionChoices:
  """What a federation's choose-institution page shows."""

  searchable: bool
  loaded: bool
  institutions: list[tuple[str, str]]
  more: bool


@dataclasses.dataclass(frozen=True)
class DiscoveryOutcome:
  offered: int
  hidden: int
  skipped: list[tuple[str, str]]
  validUntil: datetime.datetime


@dataclasses.dataclass(frozen=True)
class SignOutOutcome:
  """A sign-out, the session here already ended."""

  provider: str | None
  address: str | None = None
  pendingKey: str | None = None
  problem: str | None = None


class RoundTripCheck(BaseModel):
  """The result of a reproducibility round-trip: export to JSON and re-import."""

  model_config = ConfigDict(extra="forbid")

  matches: bool
  storedHash: str
  roundTripHash: str


class Workspace(AcrossTrialsOperations, AnalysisRunOperations, AnalysisFileOperations, ApprovalOperations, ArchiveOperations, AttachmentOperations, BatchOperations,
                DepositOperations,
                BrAPIOperations, BrAPIImageOperations,
                InspectionOperations, InstrumentOperations, HealthOperations, InvitationOperations, QualificationOperations, QualityOperations, RegistryOperations,
                ResponsibilityOperations, TraitDictionaryOperations):
  """One store of trials -- a SQLite file or a PostgreSQL database -- and the trial loop over it."""

  def __init__(self, engine, actor: Actor | None = None, clock: Callable[[], datetime.datetime] = _utcNow,
               maximumFileBytes: int = defaultMaxUploadBytes) -> None:
    self._engine = engine
    self.actor = actor if actor is not None else Actor.operator("library")
    self._clock = clock
    self.maximumFileBytes = maximumFileBytes

  @classmethod
  def create(cls, location: str, actor: Actor | None = None, clock: Callable[[], datetime.datetime] = _utcNow,
             maximumFileBytes: int = defaultMaxUploadBytes) -> "Workspace":
    """Create (or open) the store at `location` and ensure its schema."""
    return cls(_createDatabase(location), actor, clock, maximumFileBytes)

  @classmethod
  def open(cls, location: str, actor: Actor | None = None, clock: Callable[[], datetime.datetime] = _utcNow,
           maximumFileBytes: int = defaultMaxUploadBytes) -> "Workspace":
    """Open an existing store; raise if the file does not exist or the database holds none."""
    return cls(_createDatabase(location, create=False), actor, clock, maximumFileBytes)

  def close(self) -> None:
    """Let go of the store's file or its connections."""
    self._engine.dispose()

  def actingAs(self, actor: Actor) -> "Workspace":
    """The same store, acting as `actor`."""
    return Workspace(self._engine, actor, self._clock, self.maximumFileBytes)

  def _require(self, session, permission: Permission, scope: str) -> None:
    held = _permissionsAt(session, self.actor, scope)
    if permission in held:
      return
    if Permission.view not in held and scope != "server":
      kind, _, name = scope.partition(":")
      raise NotFoundError(f"{kind} '{name}' not found")
    raise NotPermitted(self.actor.label, permission, scope)

  @staticmethod
  def _againIfLost(work: Callable[[], Any]) -> Any:
    """Run `work`, and again where the store refused the row another writer had taken first.

    Two people recording at the same moment both read a plot without a value, or both read the same next number, and
    both write; the store keeps one and refuses the other. Reading again is what settles it: the second pass writes
    over the value that appeared, says it was changed elsewhere, or takes the number after it.
    """
    for attempt in range(1, _tries):
      try:
        return work()
      except (IntegrityError, NumberTakenError):
        # The first reading again is at once: a value is settled by seeing the one that appeared. Writers that are all
        # taking the same next number collide again, so from the second each waits a little, and a different little.
        time.sleep(random.uniform(0.0, _waitSeconds * (attempt - 1)))
    return work()

  @contextmanager
  def _acting(self, permission: Permission, scope: str):
    with _sessionScope(self._engine) as session:
      self._require(session, permission, scope)
      yield session

  @contextmanager
  def _takingAccessAway(self, scope: str, what: str):
    """`_acting` with manageAccess, for a change that takes access away."""
    with self._acting(Permission.manageAccess, scope) as session:
      yield session
      session.flush()
      self._requireAWayInForEmergencies(session)
      if self.actor.kind not in (ActorKind.account, ActorKind.workload) or self._signInModeIn(session) is not SignInMode.accounts:
        return
      session.flush()
      if not _accountsHolding(session, Permission.manageAccess):
        raise IdentityError(
          f"{what} is refused: it would leave the server without an active account that holds manageAccess there, "
          f"and with sign-in by accounts nobody could manage access again. Give a role that carries manageAccess at "
          f"the server to another active account first")

  def _recordAs(self, session, actor: Actor, action: str, scope: str, detail: dict) -> None:
    _record(session, actor, action, scope, detail, self._clock())

  def _requireListedWords(self, session, package: TrialPackage) -> None:
    """Refuse a trial that holds words the lists of its fields do not."""
    refusals = _wordsRefused(package, _wordLists(session))
    if refusals:
      raise StoreError(
        f"trial '{package.trial.trialCode}' holds words its fields' lists do not: " + "; ".join(refusals))

  def _savePackage(self, session, package: TrialPackage, layout, checkPlots, place: str | None) -> None:
    """Store a trial; whoever adds it with an account answers for it until it is handed over."""
    self._requireListedWords(session, package)
    _savePackage(session, package, layout, checkPlots, place)
    if self.actor.kind is ActorKind.account:
      session.get(TrialRow, package.trial.trialCode).responsibleID = self.actor.accountID

  def _audit(self, session, action: str, scope: str, detail: dict) -> None:
    self._recordAs(session, self.actor, action, scope, detail)

  def _requireAllocation(self, session, package: TrialPackage) -> None:
    """Refuse the whole trial of a study run blind to whoever may not see which treatment stands on which plot."""
    if package.trial.assessmentKnowledge is Knowledge.open:
      return
    self._require(session, Permission.seeAllocation, f"trial:{package.trial.trialCode}")

  def showsAllocation(self, trialCode: str) -> bool:
    """Whether this actor is shown which treatment stands on which plot of this trial."""
    with _readSnapshot(self._engine) as session:
      self._require(session, Permission.view, f"trial:{trialCode}")
      if _loadPackage(session, trialCode).trial.assessmentKnowledge is Knowledge.open:
        return True
      return Permission.seeAllocation in _permissionsAt(session, self.actor, f"trial:{trialCode}")

  def permissionsAt(self, scope: str) -> frozenset[Permission]:
    """What this workspace's actor may do at a scope."""
    with _sessionScope(self._engine) as session:
      return _permissionsAt(session, self.actor, scope)

  def require(self, permission: Permission, scope: str) -> None:
    """Refuse unless this workspace's actor holds a permission at a scope."""
    with self._acting(permission, scope):
      pass

  def scopesGranting(self, permission: Permission) -> list[str]:
    """The scopes where a role given to this workspace's actor carries a permission, the server first."""
    with _sessionScope(self._engine) as session:
      return _scopesGranting(session, self.actor, permission)

  def auditEvents(self, scope: str = "server", limit: int = 200, chosen: EventFilter = EventFilter()) -> list[AuditEvent]:
    """The latest audit events at a scope and inside it, newest first: at the server every event."""
    with self._acting(Permission.viewAudit, scope) as session:
      kind, _, name = scope.partition(":")
      if scope == "server":
        return _auditEvents(session, limit=limit, chosen=chosen)
      found = _auditEvents(session, name, [code for code, _ in _trialsIn(session, name)], limit, chosen) if kind == "place" else _auditEvents(session, None, [name], limit, chosen)
      # Where people are reached from is for those who look after the whole server.
      return [event.model_copy(update={"address": None}) for event in found]

  def addPackage(self, package: TrialPackage, place: str | None) -> None:
    """Persist a validated trial package and the layout generated from its seed, in `place`."""
    if package.design.randomizationMethod is RandomizationMethod.imported:
      raise StoreError(
        f"trial '{package.trial.trialCode}' declares an imported layout; supply it as a "
        f"trial document, which carries the plots"
      )
    layout = _generateLayout(package)
    scope = "server" if place is None else f"place:{place}"
    with self._acting(Permission.manageTrials, scope) as session:
      self._savePackage(session, package, layout.plots, layout.checkPlots, place)
      self._audit(session, "trial.add", f"trial:{package.trial.trialCode}", {"place": place})

  def addPackageAsPlanted(self, package: TrialPackage, place: str | None, fileName: str, data: bytes) -> None:
    """Persist a trial laid out elsewhere, from a CSV of its plots as planted, and keep the file."""
    self._checkSize(fileName, len(data))
    planted = _readLayoutCsv(data)
    document = TrialDocument(package=package, layout=planted.plots, observations=[])
    trialCode = package.trial.trialCode
    with self._acting(Permission.manageTrials, "server" if place is None else f"place:{place}") as session:
      self._savePackage(session, document.package, document.layout, document.checkPlots, place)
      kept = _keepFile(
        session, trialCode, ReceivedFileKind.layout, fileName, None, data,
        {"columns": planted.columns, "unreadColumns": planted.unreadColumns}, {"plots": len(planted.plots)},
        self.actor, self._clock(),
      )
      self._audit(session, "trial.add", f"trial:{trialCode}", {
        "place": place, "layoutFile": fileName, "receivedFile": kept.fileID, "sha256": kept.sha256})

  def findTrials(self, question: dict[str, str]) -> list[TrialMatch]:
    """The trials that answer a question about what was applied, where, when, to which crop, under which protocol, what was rated or what was targeted."""
    with self._acting(Permission.view, "server") as session:
      found = _findTrials(session, question)
      rated = _ratedBy(session, [one.trialCode for one in found])
    return [one.model_copy(update={"matched": one.matched | {"rated": rated.get(one.trialCode, [])}}) for one in found]

  def listTrials(self) -> list[tuple[str, str]]:
    """The trials the actor may view, as (trialCode, title) pairs."""
    with _sessionScope(self._engine) as session:
      return [
        (code, title) for code, title in _listTrials(session)
        if Permission.view in _permissionsAt(session, self.actor, f"trial:{code}")
      ]

  def trialList(self) -> list[TrialEntry]:
    """The trials the actor may view, by what their own records say of them."""
    with _sessionScope(self._engine) as session:
      return [entry for entry in _trialEntries(session) if Permission.view in _permissionsAt(session, self.actor, f"trial:{entry.trialCode}")]

  def loadPackage(self, trialCode: str) -> TrialPackage:
    """The trial package for `trialCode`; raises if the trial is unknown."""
    with self._acting(Permission.view, f"trial:{trialCode}") as session:
      return _loadPackage(session, trialCode)

  def valueCount(self, trialCode: str) -> int:
    """How many values the trial holds, counted in the store rather than read."""
    with self._acting(Permission.view, f"trial:{trialCode}") as session:
      return sum(_valueCounts(session, trialCode).values())

  def loadObservations(self, trialCode: str) -> list[Observation]:
    """The stored observations for `trialCode` (empty if none imported yet)."""
    with self._acting(Permission.view, f"trial:{trialCode}") as session:
      return _loadObservations(session, trialCode)

  def retainedUntil(self, trialCode: str) -> RetainedTrial | None:
    """The rule that keeps the trial's record still, or None where a trial manager may delete it."""
    with self._acting(Permission.view, f"trial:{trialCode}") as session:
      return _retained(session, trialCode, self._clock())

  def deleteTrial(self, trialCode: str, despiteRule: str | None = None) -> None:
    """Delete a trial with its observations and its files; refused under a hold, and while a retention rule keeps its record unless
    a holder of manageRetention says why it goes sooner."""
    scope = f"trial:{trialCode}"
    with self._acting(Permission.manageTrials, scope) as session:
      place = _trialPlace(session, trialCode)
      if _archiveOf(session, trialCode) is not None:
        raise ArchiveError(f"trial '{trialCode}' is in the archive and is not deleted; the archivist takes it out first")
      standing = _holdsOn(session, trialCode)
      if standing:
        raise RetentionError(f"trial '{trialCode}' is under a hold and is not deleted: {'; '.join(hold.reason for hold in standing)}")
      published = sorted(row.number for row in session.execute(
        select(AnalysisRunRow).where(AnalysisRunRow.trialCode == trialCode, AnalysisRunRow.published).order_by(
          AnalysisRunRow.number)).scalars())
      if published:
        raise RetentionError(
          f"trial '{trialCode}' has published analyses somebody may be reading ({', '.join(str(one) for one in published)}); "
          f"take the publication back first")
      deposited = _keptDeposits(session, trialCode)
      if deposited:
        raise RetentionError(
          f"trial '{trialCode}' is deposited under {', '.join(one.doi for one in deposited)}, which names it for good; "
          f"it is not deleted")
      retained = _retained(session, trialCode, self._clock())
      reason = (despiteRule or "").strip()
      if retained is not None:
        if not reason:
          raise RetentionError(f"trial '{trialCode}' is kept by the rule {retained.rule} set at {retained.source}: {retained.words}. A holder of "
                               f"manageRetention may delete it sooner by saying why")
        self._require(session, Permission.manageRetention, scope)
      receivedFiles = len(_listFiles(session, trialCode))
      _deleteTrial(session, trialCode)
      self._audit(session, "trial.delete", scope, {"place": place, "receivedFiles": receivedFiles} | (
        {} if retained is None else {"rule": retained.rule, "ruleSource": retained.source, "despiteRule": reason}))

  def hierarchyLevels(self) -> list[HierarchyLevel]:
    """The hierarchy's levels, top first; the trial is always below the last."""
    with _sessionScope(self._engine) as session:
      return _loadLevels(session)

  def setHierarchyLevels(self, levels: list[HierarchyLevel]) -> None:
    """Replace the levels; only while the store holds no places and no trials."""
    with self._acting(Permission.manageStructure, "server") as session:
      _replaceLevels(session, levels)
      self._audit(session, "levels.set", "server", {"levels": [level.levelCode for level in levels]})

  def reshapeLevels(self, change: LevelAddition | str, apply: bool = True) -> Reshaping:
    """Add a level to a hierarchy that holds trials, or take the level of a code out; with `apply` False only what would come of it."""
    with _sessionScope(self._engine) as session:
      self._require(session, Permission.manageStructure, "server")
      done = _removeLevel(session, change) if isinstance(change, str) else _addLevel(session, change)
      if not apply:
        session.rollback()
        return done
      self._audit(session, "levels.remove" if isinstance(change, str) else "levels.add", "server", {
        "level": change if isinstance(change, str) else change.level.levelCode, "levels": done.levels, "trials": done.trials, "carriedDown": done.carriedDown,
        "places": [[one.before, one.after] for one in done.places]})
      return done

  def addPlace(self, parent: str | None, code: str, name: str) -> Place:
    """A new place inside `parent` (None for the first level)."""
    with self._acting(Permission.manageStructure, "server" if parent is None else f"place:{parent}") as session:
      place = _addPlace(session, parent, code, name)
      self._audit(session, "place.add", f"place:{place.path}", {"name": place.name})
      return place

  def places(self) -> list[Place]:
    """The places the actor may see: where it holds view, and the places above those."""
    with _sessionScope(self._engine) as session:
      every = _listPlaces(session)
      if self.actor.holdsEverything:
        return every
      visible = {place.path for place in every if Permission.view in _permissionsAt(session, self.actor, f"place:{place.path}")}
      for scope in _scopesWithAssignments(session, self.actor):
        if scope.startswith("trial:"):
          path = _trialPlace(session, scope.split(":", 1)[1])
        elif scope.startswith("place:"):
          path = scope.split(":", 1)[1]
        else:
          continue
        while path:
          visible.add(path)
          path = path.rpartition("/")[0]
      return [place for place in every if place.path in visible]

  def deletePlace(self, path: str) -> None:
    """Delete a place that holds no places and no trials."""
    with self._acting(Permission.manageStructure, f"place:{path}") as session:
      _deletePlace(session, path)
      self._audit(session, "place.delete", f"place:{path}", {})

  def placeOf(self, trialCode: str) -> str | None:
    with self._acting(Permission.view, f"trial:{trialCode}") as session:
      return _trialPlace(session, trialCode)

  def moveTrial(self, trialCode: str, place: str | None) -> None:
    """Put a trial in another place; the trial and its content hash are unchanged."""
    with self._acting(Permission.manageTrials, f"trial:{trialCode}") as session:
      self._require(session, Permission.manageTrials, "server" if place is None else f"place:{place}")
      before = _trialPlace(session, trialCode)
      _moveTrial(session, trialCode, place)
      self._audit(session, "trial.move", f"trial:{trialCode}", {"before": before, "after": place})

  def trialsIn(self, place: str) -> list[tuple[str, str]]:
    """The trials the actor may view anywhere inside a place, as (trialCode, title)."""
    with _sessionScope(self._engine) as session:
      return [
        (code, title) for code, title in _trialsIn(session, place)
        if Permission.view in _permissionsAt(session, self.actor, f"trial:{code}")
      ]

  def setSetting(self, scope: str, key: str, value) -> None:
    """Set a setting at 'server', 'place:<path>' or 'trial:<code>'; it takes the permission the setting names."""
    with self._acting(_definitionFor(key).permission, scope) as session:
      before = {setting.key: setting for setting in _effectiveSettings(session, scope)}.get(key)
      _setValue(session, scope, key, value)
      after = {setting.key: setting for setting in _effectiveSettings(session, scope)}[key]
      if key == "identity.signInMode" and after.value is SignInMode.accounts:
        self._requireAnAdministrator(session)
      if key == "tasks.timeZone":
        _rescheduleAll(session, self._clock())
      self._audit(session, "setting.set", scope, {"key": key, "before": _jsonSetting(before), "after": _jsonSetting(after)})
      if key in ("audit.addresses", "audit.addressDays"):
        self._keepAddressesByTheRules(session)
      if key in ("identity.passwordSignIn", "identity.emergencyAccount"):
        self._requireAWayInForEmergencies(session)

  def clearSetting(self, scope: str, key: str) -> None:
    with self._acting(_definitionFor(key).permission, scope) as session:
      _clearValue(session, scope, key)
      after = {setting.key: setting for setting in _effectiveSettings(session, scope)}[key]
      if key == "identity.signInMode" and after.value is SignInMode.accounts:
        self._requireAnAdministrator(session)
      if key == "tasks.timeZone":
        _rescheduleAll(session, self._clock())
      self._audit(session, "setting.clear", scope, {"key": key, "after": _jsonSetting(after)})
      if key in ("audit.addresses", "audit.addressDays"):
        self._keepAddressesByTheRules(session)
      if key in ("identity.passwordSignIn", "identity.emergencyAccount"):
        self._requireAWayInForEmergencies(session)

  def paperSizeFor(self, trialCode: str) -> PaperSize:
    """The sheet this trial's printed pages are laid out for (setting report.paperSize)."""
    with _readSnapshot(self._engine) as session:
      self._require(session, Permission.view, f"trial:{trialCode}")
      for setting in _effectiveSettings(session, f"trial:{trialCode}"):
        if setting.key == "report.paperSize":
          return setting.value
    raise StoreError("the setting report.paperSize is not defined")

  def effectiveSettings(self, scope: str) -> list[EffectiveSetting]:
    """Every setting's value at a scope, and where it was set."""
    with self._acting(Permission.view, scope) if scope != "server" else _sessionScope(self._engine) as session:
      return _effectiveSettings(session, scope)

  @staticmethod
  def _signInModeIn(session) -> SignInMode:
    return {s.key: s.value for s in _effectiveSettings(session, "server")}["identity.signInMode"]

  def _requireAWayInForEmergencies(self, session) -> None:
    """Passwords are for the emergency account alone only while there is one, active, that can put things right."""
    values = {one.key: one.value for one in _effectiveSettings(session, "server")}
    if values["identity.passwordSignIn"] is not PasswordSignIn.emergencyOnly:
      return
    name = values["identity.emergencyAccount"]
    if name is None or name not in _accountsHolding(session, Permission.manageAccess):
      raise IdentityError("name with identity.emergencyAccount an active account that holds manageAccess at the server first: with "
                          "identity.passwordSignIn emergencyOnly it is the one way in when the provider cannot be reached")

  def _keepAddressesByTheRules(self, session) -> None:
    values = {one.key: one.value for one in _effectiveSettings(session, "server")}
    _clearAddresses(session, self._clock() - datetime.timedelta(days=values["audit.addressDays"]) if values["audit.addresses"] else None)

  def requestRules(self) -> tuple[SignInMode, int | None]:
    """How the service knows who acts, and for how many days it keeps the address a change comes from; None when it keeps none."""
    with _sessionScope(self._engine) as session:
      values = {one.key: one.value for one in _effectiveSettings(session, "server")}
      return values["identity.signInMode"], values["audit.addressDays"] if values["audit.addresses"] else None

  def eventsToForward(self, taskName: str, limit: int) -> list[AuditEvent]:
    """What a task that sends the audit log on has not sent yet."""
    with self._acting(Permission.viewAudit, "server") as session:
      return _eventsToForward(session, taskName, limit)

  def eventsForwarded(self, taskName: str, lastEventID: int) -> None:
    with self._acting(Permission.viewAudit, "server") as session:
      _eventsForwarded(session, taskName, lastEventID)

  def passwordSignIn(self) -> PasswordSignIn:
    """Who may sign in with a password this server holds; the sign-in page asks before anyone has signed in."""
    with _sessionScope(self._engine) as session:
      return {one.key: one.value for one in _effectiveSettings(session, "server")}["identity.passwordSignIn"]

  def signInMode(self) -> SignInMode:
    """How the service knows who acts: everyone (open) or signed-in accounts."""
    with _sessionScope(self._engine) as session:
      return self._signInModeIn(session)

  def _requireAnAdministrator(self, session) -> None:
    if not _accountsHolding(session, Permission.manageAccess):
      raise IdentityError(
        "sign-in by accounts needs an active account that holds manageAccess at the server first, as the "
        "administrator role gives it, to the account or to a group it is in; otherwise nobody could sign in to "
        "manage the store"
      )

  @staticmethod
  def _batchesOfPackage(session, package: TrialPackage) -> list[Batch]:
    """The batches the package's mixtures were made from, as the store holds them."""
    named = {(one.product.casefold(), one.batchCode) for application in package.applications for one in application.mix}
    if not named:
      return []
    return [batch for batch in _listBatches(session) if (batch.product.casefold(), batch.batchCode) in named]

  def _analysed(self, trialCode: str) -> AnalysedTrial:
    scope = f"trial:{trialCode}"
    with _readSnapshot(self._engine) as session:
      self._require(session, Permission.view, scope)
      package = _loadPackage(session, trialCode)
      self._requireAllocation(session, package)
      every = _effectiveSettings(session, scope)
      effective = [setting for setting in every if setting.key.startswith("analysis.")]
      values = {setting.key: setting.value for setting in every}
      return AnalysedTrial(
        package, self._layoutIn(session, package), _loadObservations(session, trialCode), _loadDeviations(session, trialCode),
        AnalysisSettings(
          significanceLevel=values["analysis.significanceLevel"], meanComparison=values["analysis.meanComparison"],
          dunnettCheck=values["analysis.dunnettCheck"],
          missingPlots=values["analysis.missingPlots"], blocks=values["analysis.blocks"],
          equalVariance=values["analysis.equalVariance"],
          rankTests=values["analysis.rankTests"], correlations=values["analysis.correlations"], doseResponse=values["analysis.doseResponse"], countModels=values["analysis.countModels"], quantalCurve=values["analysis.quantalCurve"], spatial=values["analysis.spatial"], sections=values["report.sections"], letterhead=values["report.letterhead"], boxPlots=values["report.boxPlots"], meanIntervals=values["report.meanIntervals"], otherUnits=values["report.otherUnits"], paperSize=values["report.paperSize"], effective=effective,
        ), _listAttachments(session, trialCode), self._protocolDifferencesIn(session, package), self._batchesOfPackage(session, package), _keptInspections(session, trialCode), _keptApprovals(session, trialCode),
        _keptDeposits(session, trialCode), _loadPlotNotes(session, trialCode), _loadSamples(session, trialCode),
        _loadSubmissions(session, trialCode))

  def createAccount(self, userName: str, displayName: str, email: str | None = None, password: str | None = None) -> Account:
    with self._acting(Permission.manageAccess, "server") as session:
      account = _createAccount(session, userName, displayName, email, password)
      self._audit(session, "account.create", "server", {"userName": account.userName})
      return account

  def accounts(self) -> list[Account]:
    with self._acting(Permission.manageAccess, "server") as session:
      return _listAccounts(session)

  def _selfOrManager(self, session, userName: str) -> None:
    if self.actor.kind is ActorKind.account and self.actor.userName == _foldedUserName(userName):
      return
    self._require(session, Permission.manageAccess, "server")

  def setPassword(self, userName: str, password: str, current: str | None = None, keepSession: str | None = None,
                  revokeTokens: bool = False) -> int:
    """A person sets their own password by giving the present one; an access manager sets anyone's. The account's other sessions
    end, and its API tokens if asked; how many went."""
    with _sessionScope(self._engine) as session:
      self._selfOrManager(session, userName)
      if self.actor.kind is ActorKind.account and self.actor.userName == _foldedUserName(userName):
        _requirePassword(session, userName, current)
      _setPassword(session, userName, password)
      ended = _endTokens(session, userName, keepSession, revokeTokens)
      self._audit(session, "account.password", "server", {"userName": userName, "ended": ended, "tokensRevoked": revokeTokens})
      return ended

  def setAccountActive(self, userName: str, active: bool) -> None:
    """Deactivating an account ends its sessions and tokens."""
    acting = (self._acting(Permission.manageAccess, "server") if active
              else self._takingAccessAway("server", f"deactivating '{userName}'"))
    with acting as session:
      _setActive(session, userName, active)
      self._audit(session, "account.active", "server", {"userName": userName, "active": active})

  def setAccountDetails(self, userName: str, displayName: str, email: str | None) -> Account:
    """Change an account's display name and e-mail; an empty e-mail is none."""
    with self._acting(Permission.manageAccess, "server") as session:
      before, after = _setAccountDetails(session, userName, displayName, email)
      self._audit(session, "account.details", "server", {
        "userName": after.userName, "before": {"displayName": before.displayName, "email": before.email},
        "after": {"displayName": after.displayName, "email": after.email}})
      return after

  def setPreferredLocale(self, userName: str, locale: str | None) -> None:
    """A person sets their own language; an access manager sets anyone's."""
    from openfurrow.i18n import availableLocales
    if locale is not None and locale not in availableLocales():
      raise IdentityError(f"'{locale}' is not one of the locales {availableLocales()}")
    with _sessionScope(self._engine) as session:
      self._selfOrManager(session, userName)
      _setLocale(session, userName, locale)
      self._audit(session, "account.locale", "server", {"userName": _foldedUserName(userName), "locale": locale})

  def createGroup(self, name: str) -> Group:
    with self._acting(Permission.manageAccess, "server") as session:
      group = _createGroup(session, name)
      self._audit(session, "group.create", "server", {"group": group.name})
      return group

  def setMembership(self, groupName: str, userName: str, member: bool) -> None:
    acting = (self._acting(Permission.manageAccess, "server") if member
              else self._takingAccessAway("server", f"taking '{userName}' out of group '{groupName}'"))
    with acting as session:
      _setMembership(session, groupName, userName, member)
      self._audit(session, "group.member", "server", {"group": groupName, "userName": userName, "member": member})

  def groups(self) -> list[Group]:
    with self._acting(Permission.manageAccess, "server") as session:
      return _listGroups(session)

  def deleteGroup(self, name: str) -> None:
    """Delete a group and, with it, its memberships and every role given to it."""
    with self._takingAccessAway("server", f"deleting group '{name}'") as session:
      given = _deleteGroup(session, name)
      self._audit(session, "group.delete", "server", {
        "group": name, "roles": [{"roleCode": roleCode, "scope": scope} for roleCode, scope in given]})

  def defineRole(self, role: RoleDefinition) -> None:
    with self._takingAccessAway("server", f"changing role '{role.roleCode}'") as session:
      _defineRole(session, role)
      self._audit(session, "role.define", "server", {"role": role.roleCode, "permissions": sorted(p.value for p in role.permissions)})

  def deleteRole(self, roleCode: str) -> None:
    with self._takingAccessAway("server", f"deleting role '{roleCode}'") as session:
      _deleteRole(session, roleCode)
      self._audit(session, "role.delete", "server", {"role": roleCode})

  def roles(self) -> dict[str, RoleDefinition]:
    with _sessionScope(self._engine) as session:
      return _roles(session)

  def assignRole(self, assignment: RoleAssignment) -> None:
    """Give a role at a scope; an access manager there may give it."""
    with self._acting(Permission.manageAccess, assignment.scope) as session:
      _assignRole(session, assignment)
      self._audit(session, "role.assign", assignment.scope, assignment.model_dump(exclude_none=True))

  def unassignRole(self, assignment: RoleAssignment) -> None:
    what = f"taking role '{assignment.roleCode}' back at {assignment.scope}"
    with self._takingAccessAway(assignment.scope, what) as session:
      _assignRole(session, assignment, given=False)
      self._audit(session, "role.unassign", assignment.scope, assignment.model_dump(exclude_none=True))

  def assignments(self) -> list[RoleAssignment]:
    """Every role given, to whom and where."""
    return self.assignmentsWithin("server")

  def assignmentsWithin(self, scope: str) -> list[RoleAssignment]:
    """The roles given at a scope and inside it, for whoever manages access there: at the server every one."""
    with self._acting(Permission.manageAccess, scope) as session:
      every = _listAssignments(session)
      kind, _, name = scope.partition(":")
      if scope == "server":
        return every
      inside = {scope}
      if kind == "place":
        inside |= {f"trial:{code}" for code, _ in _trialsIn(session, name)}
      return [given for given in every
              if given.scope in inside or (kind == "place" and given.scope.startswith(f"place:{name}/"))]

  def accessWithin(self, scope: str) -> list[AccessEntry]:
    """The people a place or a trial is open to, by a role given there, inside it or above it, for whoever manages access there."""
    given = self.assignmentsWithin(scope)
    with _sessionScope(self._engine) as session:
      above = [written for _, written in _scopeChain(session, scope) if written != scope]
      accounts, groups = {account.userName: account for account in _listAccounts(session)}, {group.name: group.members for group in _listGroups(session)}
      every = given + [one for one in _listAssignments(session) if one.scope in above and one not in given]
    entries = [
      AccessEntry(userName=userName, displayName=accounts[userName].displayName, active=accounts[userName].active, roleCode=one.roleCode, scope=one.scope,
                  groupName=one.groupName, above=one.scope in above and one.scope != scope)
      for one in every for userName in ([one.userName] if one.userName is not None else groups[one.groupName] if one.groupName is not None else [])]
    return sorted(entries, key=lambda one: (one.displayName.casefold(), one.userName, one.above, one.scope))

  def signIn(self, userName: str, password: str, surface: str) -> tuple[Account, str]:
    """Check a user name and password; return the account and a new session token."""
    with _sessionScope(self._engine) as session:
      rules = {s.key: s.value for s in _effectiveSettings(session, "server")}
      hours, emergency = rules["identity.sessionHours"], rules["identity.passwordSignIn"] is PasswordSignIn.emergencyOnly
      try:
        if emergency and _foldedUserName(userName) != rules["identity.emergencyAccount"]:
          raise IdentityError("this server takes no password of its own; sign in through your institution")
        account = _signIn(session, userName, password)
      except IdentityError:
        self._recordAs(session, Actor.everyone(surface), "signIn.refused", "server",
                       {"userName": _foldedUserName(userName)})
        session.commit()
        raise
      token = _issueToken(session, account.userName, "session", datetime.timedelta(hours=hours), None)
      self._recordAs(session, Actor(kind=ActorKind.account, accountID=account.accountID, userName=account.userName,
                                    surface=surface), "signIn", "server", {"emergency": True} if emergency else {})
      return account, token

  def actorForSession(self, token: str, surface: str) -> Actor:
    with _sessionScope(self._engine) as session:
      return _actorForToken(session, token, "session", surface)

  def actorForAPIToken(self, token: str, surface: str) -> Actor:
    with _sessionScope(self._engine) as session:
      return _actorForToken(session, token, "api", surface)

  def actorForBearerToken(self, token: str, surface: str) -> Actor:
    """Who a request's bearer token stands for."""
    if _isWorkloadToken(token):
      return self.actorForWorkloadToken(token, surface)
    return self.actorForAPIToken(token, surface)

  def longestTokenDays(self) -> int:
    with _sessionScope(self._engine) as session:
      return self._longestTokenDaysIn(session)

  @staticmethod
  def _longestTokenDaysIn(session) -> int:
    return {setting.key: setting.value for setting in _effectiveSettings(session, "server")}["identity.longestTokenDays"]

  def issueAPIToken(self, name: str, days: int | None = None) -> str:
    """A token for this workspace's own account, to use from scripts; it lives as long as the server allows unless `days` is less."""
    if self.actor.kind is not ActorKind.account:
      raise IdentityError("an API token belongs to an account; sign in first")
    with _sessionScope(self._engine) as session:
      longest = self._longestTokenDaysIn(session)
      days = longest if days is None else days
      if not 1 <= days <= longest:
        raise IdentityError(f"an API token lives from 1 to {longest} days here (setting identity.longestTokenDays), not {days}")
      token = _issueToken(session, self.actor.userName, "api", datetime.timedelta(days=days), name)
      self._audit(session, "token.issue", "server", {"name": name.strip(), "days": days})
      return token

  def authorizeApp(self, challenge: str) -> str:
    """A code by which an app the account has allowed takes a token of its own within five minutes; the challenge is the SHA-256 of a secret only the app has."""
    if self.actor.kind is not ActorKind.account:
      raise IdentityError("an app acts for an account; sign in first")
    with _sessionScope(self._engine) as session:
      return _issueToken(session, self.actor.userName, "code", datetime.timedelta(minutes=5), challenge)

  def tokenForApp(self, code: str, verifier: str, appName: str) -> tuple[str, int]:
    """An API token for the app that shows the secret its code was asked for with, and the seconds it lives. A code serves once, also when the secret is wrong."""
    with _sessionScope(self._engine) as session:
      try:
        userName, challenge = _takeCode(session, code)
      except IdentityError:
        session.commit()
        raise
      shown = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("utf-8")).digest()).decode("ascii").rstrip("=")
      if not hmac.compare_digest(shown, challenge):
        session.commit()
        raise IdentityError("the app did not show the secret the code was asked for with")
      days = min(mostAppDays, self._longestTokenDaysIn(session))
      name = f"{appName} {self._clock():%Y-%m-%d %H:%M:%S}"
      token = _issueToken(session, userName, "api", datetime.timedelta(days=days), name)
      self._recordAs(session, _actorForToken(session, token, "api", "web"), "token.issue", "server", {"name": name, "days": days})
      return token, days * 86400

  def apiTokens(self, userName: str) -> list[APIToken]:
    """An account's API tokens by name, with when each was made and when it expires; never a token itself."""
    with _sessionScope(self._engine) as session:
      self._selfOrManager(session, userName)
      return _listAPITokens(session, userName)

  def revokeAPIToken(self, userName: str, name: str) -> None:
    """End one of an account's API tokens, by its name: the account its own, an access manager anyone's."""
    with _sessionScope(self._engine) as session:
      self._selfOrManager(session, userName)
      _revokeAPIToken(session, userName, name)
      self._audit(session, "token.revoke", "server", {"userName": _foldedUserName(userName), "name": name})

  def signOut(self, token: str, surface: str) -> SignOutOutcome:
    """End a session here; when it came from a provider whose signOutEverywhere is set."""
    with _sessionScope(self._engine) as session:
      try:
        actor = _actorForToken(session, token, "session", surface)
      except IdentityError:
        return SignOutOutcome(provider=None)
      held = _providerSessionOf(session, token)
      provider = _providerNamed(session, held.providerName) if held is not None else None
      everywhere = provider is not None and provider.kind in _redirectKinds and provider.settings.signOutEverywhere
      _revokeToken(session, token)
      detail = {"everywhere": everywhere} | ({"provider": provider.name} if provider is not None else {})
      self._recordAs(session, actor, "signOut", "server", detail)
      session.commit()
      if not everywhere:
        return SignOutOutcome(provider=provider.name if provider is not None else None)
      try:
        address, key = self._signOutAt(session, provider, held, actor)
      except (SignInRefused, SAMLRefused, CASRefused, IdentityError) as error:
        session.rollback()
        self._recordAs(session, actor, "signOut.atProvider.failed", "server", {"provider": provider.name, "why": str(error)})
        return SignOutOutcome(provider=provider.name, problem=str(error))
      self._recordAs(session, actor, "signOut.atProvider", "server", {"provider": provider.name})
      return SignOutOutcome(provider=provider.name, address=address, pendingKey=key)

  def _signOutAt(self, session, provider: Provider, held, actor: Actor) -> tuple[str, str | None]:
    settings = provider.settings
    if provider.kind is ProviderKind.openIDConnect:
      return _relyingParty(settings).logoutAddress(held.detail["idToken"], settings.signedOutURL), None
    if provider.kind is ProviderKind.cas:
      return _casServer(settings).logoutAddress(settings.signedOutURL), None
    institution = held.detail.get("institution")
    address, pending = self._samlServiceProvider(provider, institution).beginSignOut(
      held.detail["nameID"], held.detail["nameIDFormat"], held.detail["sessionIndex"])
    key = _startPending(session, provider.name, {"purpose": "signOut", "protocol": dataclasses.asdict(pending),
                                                 "institution": institution, "accountID": actor.accountID,
                                                 "userName": actor.userName})
    return address, key

  def _samlServiceProvider(self, provider: Provider, institution: str | None):
    if provider.kind is ProviderKind.saml:
      return _serviceProvider(provider.settings, _StoredReplays(self._engine))
    return _federationServiceProvider(provider.settings, _institution(provider.settings, institution),
                                      _StoredReplays(self._engine))

  def finishProviderSignOut(self, name: str, key: str, query: str | None, samlResponse: str | None,
                            surface: str) -> tuple[str | None, str | None]:
    """A SAML identity provider's answer to signing out there."""
    with _sessionScope(self._engine) as session:
      pendingName, state = _takePending(session, key)
      session.commit()
      if pendingName != name or state["purpose"] != "signOut":
        raise IdentityError(f"this browser is not signing out at {name}")
      actor = Actor(kind=ActorKind.account, accountID=state["accountID"], userName=state["userName"], surface=surface)
      provider = _providerNamed(session, name)
      try:
        self._samlServiceProvider(provider, state["institution"]).finishSignOut(
          SAMLPending(**state["protocol"]), query=query, samlResponse=samlResponse)
      except (SAMLRefused, IdentityError) as error:
        self._recordAs(session, actor, "signOut.atProvider.failed", "server", {"provider": name, "why": str(error)})
        return None, str(error)
      self._recordAs(session, actor, "signOut.atProvider.finished", "server", {"provider": name})
      return provider.settings.signedOutURL, None

  def _signedOutByProvider(self, session, name: str, how: str, ended: int, surface: str) -> None:
    self._recordAs(session, Actor.everyone(surface), "signOut.fromProvider", "server",
            {"provider": name, "how": how, "sessionsEnded": ended})

  def _refusedSignOutFromProvider(self, session, name: str, how: str, why: str, surface: str) -> None:
    session.rollback()
    self._recordAs(session, Actor.everyone(surface), "signOut.fromProvider.refused", "server",
            {"provider": name, "how": how, "why": why})
    session.commit()

  def backChannelSignOut(self, name: str, logoutToken: str, surface: str) -> int:
    """An OpenID Connect provider's back-channel logout token (Back-Channel Logout 1.0)."""
    with _sessionScope(self._engine) as session:
      provider = self._enabledProvider(session, name, (ProviderKind.openIDConnect,))
      try:
        notice = _relyingParty(provider.settings).checkLogoutToken(logoutToken)
      except SignInRefused as error:
        self._refusedSignOutFromProvider(session, name, "backChannel", str(error), surface)
        raise ProviderFailure(str(error)) from None
      scope = json.dumps(["openIDConnect", notice.issuer, notice.clientID])
      if not _claimOnce(self._engine, scope, notice.tokenID, notice.rememberUntil, time.time()):
        why = f"logout token {notice.tokenID!r} was already used"
        self._refusedSignOutFromProvider(session, name, "backChannel", why, surface)
        raise ProviderFailure(why)
      if notice.sessionID is not None:
        ended = _endProviderSessions(session, name, subject=notice.subject, sessionIDs=(notice.sessionID,))
      else:
        ended = _endProviderSessions(session, name, subject=notice.subject)
      self._signedOutByProvider(session, name, "backChannel", ended, surface)
      return ended

  def samlSignOutRequest(self, name: str, query: str | None, samlRequest: str | None, relayState: str | None,
                         surface: str) -> str:
    """A SAML identity provider's LogoutRequest."""
    with _sessionScope(self._engine) as session:
      provider = self._enabledProvider(session, name, (ProviderKind.saml, ProviderKind.samlFederation))
      try:
        institution = None
        if provider.kind is ProviderKind.samlFederation:
          # Only chooses whose keys check the request: an institution's name forged here fails at its own keys.
          institution = _claimedSAMLIssuer("SAMLRequest", query=query, posted=samlRequest)
          self._requireOffered(session, provider, institution)
        serviceProvider = self._samlServiceProvider(provider, institution)
        asked = serviceProvider.readSignOutRequest(query=query, samlRequest=samlRequest, relayState=relayState)
      except (SAMLRefused, IdentityError) as error:
        self._refusedSignOutFromProvider(session, name, "saml", str(error), surface)
        raise ProviderFailure(f"{name}'s logout request is refused: {error}") from None
      if institution is None:
        ended = _endProviderSessions(session, name, subject=asked.nameID, sessionIDs=asked.sessionIndexes or None)
      else:
        ended = _endProviderSessions(session, name, sessionIDs=asked.sessionIndexes or None,
                                     detail={"institution": institution, "nameID": asked.nameID})
      self._signedOutByProvider(session, name, "saml", ended, surface)
      session.commit()
      return serviceProvider.answerSignOut(asked)

  def casSignOut(self, name: str, logoutRequest: str, surface: str) -> int:
    """A CAS server's single-logout notice: the one session its service ticket started ended here, and how many."""
    with _sessionScope(self._engine) as session:
      self._enabledProvider(session, name, (ProviderKind.cas,))
      try:
        ticket = _readCASLogout(logoutRequest)
      except CASRefused as error:
        self._refusedSignOutFromProvider(session, name, "cas", str(error), surface)
        raise ProviderFailure(f"{name}'s logout notice is refused: {error}") from None
      ended = _endProviderSessions(session, name, sessionIDs=(ticket,))
      self._signedOutByProvider(session, name, "cas", ended, surface)
      return ended

  def account(self) -> Account | None:
    """The signed-in account this workspace acts as, if any."""
    if self.actor.kind is not ActorKind.account:
      return None
    with _sessionScope(self._engine) as session:
      return next(a for a in _listAccounts(session) if a.accountID == self.actor.accountID)

  def _workloadAudience(self, session) -> str | None:
    return {s.key: s.value for s in _effectiveSettings(session, "server")}["identity.workloadAudience"]

  def addWorkloadRule(self, name: str, issuer: str, claims: dict[str, str],
                      certificateAuthority: str | None = None) -> WorkloadRule:
    """Trust the jobs whose tokens `issuer` signs with exactly these claims."""
    with self._acting(Permission.manageAccess, "server") as session:
      if self._workloadAudience(session) is None:
        raise IdentityError("set the server setting identity.workloadAudience before adding a workload rule: it is "
                            "the audience every workload token must name, and it has no default")
      rule = WorkloadRule(name=name, issuer=issuer, claims=claims, certificateAuthority=certificateAuthority,
                          createdAt=self._clock().replace(tzinfo=None))
      for other in _listWorkloadRules(session):
        if other.name != rule.name and _couldAcceptOneToken(rule, other):
          raise IdentityError(
            f"workload rule '{rule.name}' could accept a token that rule '{other.name}' accepts: both are for "
            f"{rule.issuer}, and no claim is required by both with different values. A token must match exactly "
            f"one rule, enabled or not, so require in '{rule.name}' a claim that '{other.name}' requires with "
            f"another value, or remove '{other.name}'")
      _addWorkloadRule(session, rule)
      self._audit(session, "workload.add", "server", {"rule": rule.name, "issuer": rule.issuer, "claims": rule.claims,
                                                      "certificateAuthority": rule.certificateAuthority})
      return rule

  def workloadRules(self) -> list[WorkloadRule]:
    with self._acting(Permission.manageAccess, "server") as session:
      return _listWorkloadRules(session)

  def workloadRule(self, name: str) -> tuple[WorkloadRule, list[RoleAssignment]]:
    """A rule and the roles given to it."""
    with self._acting(Permission.manageAccess, "server") as session:
      return _workloadRuleNamed(session, name), _assignmentsOfRule(session, name)

  def setWorkloadRuleEnabled(self, name: str, enabled: bool) -> None:
    """A disabled rule accepts no token and holds nothing; its roles wait for it to be enabled again."""
    with self._acting(Permission.manageAccess, "server") as session:
      _setWorkloadRuleEnabled(session, name, enabled)
      self._audit(session, "workload.enable", "server", {"rule": name, "enabled": enabled})

  def removeWorkloadRule(self, name: str) -> None:
    """Remove a rule and, with it, every role given to it."""
    with self._acting(Permission.manageAccess, "server") as session:
      given = _assignmentsOfRule(session, name)
      _removeWorkloadRule(session, name)
      self._audit(session, "workload.remove", "server", {
        "rule": name, "roles": [{"roleCode": assignment.roleCode, "scope": assignment.scope} for assignment in given]})

  def actorForWorkloadToken(self, token: str, surface: str) -> Actor:
    """The workload a platform's token proves."""
    with _sessionScope(self._engine) as session:
      audience = self._workloadAudience(session)
      if audience is None:
        raise WorkloadTokenRefused("workload tokens are not accepted here: the server setting "
                                   "identity.workloadAudience is not set")
      candidates = _enabledRulesOf(session, _claimedWorkloadIssuer(token))
    rule, identity = _acceptingRule(token, candidates, audience)
    return Actor.workload(rule.name, _runOf(identity), surface)

  def addProvider(self, provider: Provider) -> None:
    """Add a provider; a federation read from a discovery aggregate gets its refresh task."""
    with self._acting(Permission.manageAccess, "server") as session:
      _addProvider(session, provider)
      self._audit(session, "provider.add", "server", {"provider": provider.name, "kind": provider.kind.value})
      if provider.kind is ProviderKind.samlFederation and provider.settings.discoveryAggregate is not None:
        name, at = federationRefreshTaskName(provider.name), self._clock()
        _createTask(session, name, "federationRefresh", {"provider": provider.name}, at, ownerProvider=provider.name)
        runID = _requestRun(session, name, self.actor.label, at)
        self._audit(session, "task.create", "server", {"task": name, "kind": "federationRefresh",
                                                       "ownerProvider": provider.name, "runID": runID})

  def providers(self) -> list[Provider]:
    with self._acting(Permission.manageAccess, "server") as session:
      return _listProviders(session)

  def setProviderSettings(self, name: str, settings: dict) -> Provider:
    """Replace a provider's settings, checked as a new provider's are."""
    with self._acting(Permission.manageAccess, "server") as session:
      current = _providerNamed(session, name)
      changed = Provider.of(name, current.kind, settings, current.enabled)
      before = _changeProviderSettings(session, changed)
      was, now = before.settings.model_dump(mode="json"), changed.settings.model_dump(mode="json")
      differences = {setting: {"before": was[setting], "after": now[setting]}
                     for setting in sorted(was) if was[setting] != now[setting]}
      if not differences:
        raise IdentityError(f"provider '{name}' has these settings already; nothing is changed")
      if "discoveryAggregate" in differences:
        self._followDiscoveryAggregate(session, changed, hadOne=was["discoveryAggregate"] is not None)
      self._audit(session, "provider.settings", "server", {"provider": name, "changed": differences})
      return changed

  def _followDiscoveryAggregate(self, session, provider: Provider, hadOne: bool) -> None:
    taskName, at = federationRefreshTaskName(provider.name), self._clock()
    _forgetDiscovery(session, provider.name)
    if provider.settings.discoveryAggregate is None:
      _deleteTasksKeptFor(session, provider.name)
      self._audit(session, "task.delete", "server", {"task": taskName, "kind": "federationRefresh",
                                                     "ownerProvider": provider.name})
      return
    if not hadOne:
      _createTask(session, taskName, "federationRefresh", {"provider": provider.name}, at, ownerProvider=provider.name)
      self._audit(session, "task.create", "server", {"task": taskName, "kind": "federationRefresh",
                                                     "ownerProvider": provider.name})
    if not _hasActiveRun(session, taskName):
      runID = _requestRun(session, taskName, self.actor.label, at)
      self._audit(session, "task.run", "server", {"task": taskName, "runID": runID})

  def providerHoldings(self, name: str) -> ProviderHoldings:
    """What a provider keeps here, which is what removing it takes away."""
    with self._acting(Permission.manageAccess, "server") as session:
      return _providerHoldings(session, name)

  def removeProvider(self, name: str) -> ProviderHoldings:
    """Remove a provider with what it keeps here."""
    with self._takingAccessAway("server", f"removing provider '{name}'") as session:
      kind = _providerNamed(session, name).kind
      gone = _removeProvider(session, name)
      self._audit(session, "provider.remove", "server", {"provider": name, "kind": kind.value} | dataclasses.asdict(gone))
      return gone

  def setProviderEnabled(self, name: str, enabled: bool) -> None:
    with self._acting(Permission.manageAccess, "server") as session:
      _setProviderEnabled(session, name, enabled)
      self._audit(session, "provider.enable", "server", {"provider": name, "enabled": enabled})

  def issueProvisioningToken(self, name: str) -> str:
    """A new bearer token for a SCIM provider, replacing the old one; shown once."""
    with self._acting(Permission.manageAccess, "server") as session:
      token = _issueProvisioningToken(session, name)
      self._audit(session, "provider.token", "server", {"provider": name})
      return token

  def linkIdentity(self, name: str, subject: str, userName: str) -> None:
    with self._acting(Permission.manageAccess, "server") as session:
      _linkIdentity(session, name, subject, userName)
      self._audit(session, "provider.link", "server", {"provider": name, "subject": subject, "userName": userName})

  def unlinkIdentity(self, name: str, subject: str) -> None:
    """Take away the link from a provider's identity to its account; the sessions that identity started end."""
    with self._acting(Permission.manageAccess, "server") as session:
      userName, ended = _unlinkIdentity(session, name, subject)
      self._audit(session, "provider.unlink", "server", {"provider": name, "subject": subject, "userName": userName,
                                                         "sessionsEnded": ended})

  def linkedIdentities(self, userName: str) -> list[LinkedIdentity]:
    """The providers' identities an account is linked to."""
    with self._acting(Permission.manageAccess, "server") as session:
      return _identitiesOf(session, userName)

  def signInProviders(self) -> list[tuple[str, ProviderKind]]:
    """The enabled providers a person can sign in with, for the sign-in page."""
    with _sessionScope(self._engine) as session:
      return [(provider.name, provider.kind) for provider in _listProviders(session)
              if provider.enabled and provider.kind is not ProviderKind.scim]

  def _enabledProvider(self, session, name: str, kinds: tuple[ProviderKind, ...]) -> Provider:
    provider = _providerNamed(session, name)
    if not provider.enabled or provider.kind not in kinds:
      raise IdentityError(f"'{name}' is not a provider to sign in with here")
    return provider

  def federationChoices(self, name: str, locale: str, query: str) -> InstitutionChoices:
    """The institutions a federation provider offers, as (entity ID, display name in the locale)."""
    with _sessionScope(self._engine) as session:
      provider = self._enabledProvider(session, name, (ProviderKind.samlFederation,))
      if provider.settings.discoveryAggregate is not None:
        if _discoveryList(session, name) is None:
          return InstitutionChoices(searchable=True, loaded=False, institutions=[], more=False)
        found = _searchDiscovery(session, name, query, locale, institutionSearchLimit)
        return InstitutionChoices(searchable=True, loaded=True, institutions=found.institutions, more=found.more)
    chosen = [_institution(provider.settings, entityID) for entityID in provider.settings.institutions]
    return InstitutionChoices(searchable=False, loaded=True, more=False, institutions=sorted(
      ((one.entityID, one.displayName(locale)) for one in chosen), key=lambda pair: pair[1].casefold()))

  def _requireOffered(self, session, provider: Provider, entityID: str) -> None:
    if provider.settings.discoveryAggregate is not None:
      offered = _isDiscovered(session, provider.name, entityID)
    else:
      offered = entityID in provider.settings.institutions
    if not offered:
      raise IdentityError(f"'{entityID}' is not an institution offered here")

  def refreshFederationDiscovery(self, name: str) -> DiscoveryOutcome:
    """Read a federation provider's discovery aggregate and, once it has verified."""
    with self._acting(Permission.manageAccess, "server") as session:
      provider = _providerNamed(session, name)
    if provider.kind is not ProviderKind.samlFederation:
      raise IdentityError(f"'{name}' is not a federation provider")
    discovery = _fetchDiscovery(name, provider.settings)
    with self._acting(Permission.manageAccess, "server") as session:
      _replaceDiscovery(session, name, discovery, self._clock().replace(tzinfo=None))
      outcome = DiscoveryOutcome(offered=len(discovery.institutions), hidden=discovery.hidden,
                                 skipped=list(discovery.skipped),
                                 validUntil=datetime.datetime.fromtimestamp(discovery.validUntil, datetime.UTC))
      self._audit(session, "provider.discovery", "server", {"provider": name, "offered": outcome.offered,
                                                            "hidden": outcome.hidden, "skipped": len(outcome.skipped)})
      return outcome

  def samlMetadata(self, name: str) -> bytes:
    """The metadata a SAML identity provider, or a federation, registers for this service."""
    with _sessionScope(self._engine) as session:
      provider = self._enabledProvider(session, name, (ProviderKind.saml, ProviderKind.samlFederation))
    if provider.kind is ProviderKind.saml:
      return _samlMetadata(provider.settings)
    return _federationMetadata(provider.settings)

  def beginProviderSignIn(self, name: str, next: str, institution: str | None = None) -> tuple[str, str]:
    """Where to send the browser for a provider's sign-in, and the key its pending-sign-in cookie carries."""
    with _sessionScope(self._engine) as session:
      provider = self._enabledProvider(session, name, _redirectKinds)
      if (institution is not None) != (provider.kind is ProviderKind.samlFederation):
        raise IdentityError("an institution is chosen for a federation, and only for one")
      if institution is not None:
        self._requireOffered(session, provider, institution)
      if provider.kind is ProviderKind.openIDConnect:
        address, pending = _relyingParty(provider.settings).beginSignIn()
        address = _askingForMultiFactor(provider.settings, address)
      elif provider.kind is ProviderKind.cas:
        address, pending = _casServer(provider.settings).beginSignIn()
      else:
        asked = {"authenticationContexts": tuple(provider.settings.multiFactorContexts)} if provider.settings.requireMultiFactor else {}
        address, pending = self._samlServiceProvider(provider, institution).beginSignIn(**asked)
      key = _startPending(session, name, {"purpose": "signIn", "protocol": dataclasses.asdict(pending), "next": next,
                                          "institution": institution})
      return address, key

  def finishProviderSignIn(self, key: str, answer: dict[str, str], surface: str) -> tuple[Account, str, str]:
    """The provider's answer checked: the account, a new session token, and where the person was going."""
    with _sessionScope(self._engine) as session:
      name, state = _takePending(session, key)
      session.commit()
      if state["purpose"] != "signIn":
        raise IdentityError("this browser is signing out, not in; start again")
      provider = self._enabledProvider(session, name, _redirectKinds)
      try:
        if provider.kind is ProviderKind.openIDConnect:
          identity = _fromOpenIDConnect(provider.settings, _relyingParty(provider.settings).finishSignIn(
            OpenIDConnectPending(**state["protocol"]), answer))
        elif provider.kind is ProviderKind.cas:
          identity = _fromCAS(provider.settings, _casServer(provider.settings).finishSignIn(
            CASPending(**state["protocol"]), answer))
        else:
          if "SAMLResponse" not in answer:
            raise IdentityError("the provider's answer has no SAMLResponse")
          replays = _StoredReplays(self._engine)
          if provider.kind is ProviderKind.saml:
            identity = _fromSAML(provider.settings, _serviceProvider(provider.settings, replays).finishSignIn(
              SAMLPending(**state["protocol"]), answer["SAMLResponse"]))
          else:
            chosen = _institution(provider.settings, state["institution"])
            identity = _fromFederation(provider.settings, chosen, _federationServiceProvider(
              provider.settings, chosen, replays).finishSignIn(SAMLPending(**state["protocol"]), answer["SAMLResponse"]))
      except (SignInRefused, SAMLRefused, CASRefused, ProviderFailure) as error:
        self._refusedSignIn(session, name, surface, str(error))
        raise ProviderFailure(f"{name} refused the sign-in: {error}") from None
      account, token = self._providerSession(session, provider, identity, surface)
      return account, token, state["next"]

  def signInWithDirectory(self, name: str, userName: str, password: str, surface: str) -> tuple[Account, str]:
    with _sessionScope(self._engine) as session:
      provider = self._enabledProvider(session, name, (ProviderKind.ldap,))
      try:
        identity = _fromDirectory(_directory(provider.settings).signIn(userName, password))
      except DirectoryRefused as error:
        self._refusedSignIn(session, name, surface, str(error), _foldedUserName(userName))
        raise IdentityError(str(error)) from None
      return self._providerSession(session, provider, identity, surface)

  def _refusedSignIn(self, session, name: str, surface: str, why: str, userName: str | None = None) -> None:
    detail = {"provider": name, "why": why}
    if userName is not None:
      detail["userName"] = userName
    self._recordAs(session, Actor.everyone(surface), "signIn.refused", "server", detail)
    session.commit()

  def _providerSession(self, session, provider: Provider, identity: ProvidedIdentity, surface: str) -> tuple[Account, str]:
    try:
      account = _completeSignIn(session, provider, identity)
    except IdentityError as error:
      session.rollback()
      self._refusedSignIn(session, provider.name, surface, str(error), identity.userName)
      raise
    hours = {s.key: s.value for s in _effectiveSettings(session, "server")}["identity.sessionHours"]
    token = _issueToken(session, account.userName, "session", datetime.timedelta(hours=hours), None)
    _recordProviderSession(session, token, provider.name, identity)
    self._recordAs(session, Actor(kind=ActorKind.account, accountID=account.accountID, userName=account.userName,
                           surface=surface), "signIn", "server", {"provider": provider.name, "multiFactor": identity.multiFactor})
    return account, token

  def handleProvisioning(self, name: str, method: str, path: str, query: str, headers: dict[str, str], body: bytes):
    """One SCIM request from a provider, answered by Carnelian over this store, in one transaction."""
    with _sessionScope(self._engine) as session:
      try:
        provider = _providerNamed(session, name)
      except IdentityError:
        raise NotFoundError(f"no provisioning at '{name}'") from None
      if provider.kind is not ProviderKind.scim or not provider.enabled:
        raise NotFoundError(f"no provisioning at '{name}'")
      service = SCIMService(ProvisioningStore(session, provider), provider.settings.baseURL,
                            lambda token: _provisioningTokenMatches(session, name, token))
      response = service.handle(method, path, query, headers, body)
      if response.status >= 400:
        session.rollback()
        if response.status != 401:
          self._recordAs(session, Actor(kind=ActorKind.everyone, surface="provisioning"), "provision.refused", "server",
                  {"provider": name, "method": method, "path": path, "status": response.status})
        return response
      self._recordAs(session, Actor(kind=ActorKind.everyone, surface="provisioning"), "provision", "server",
              {"provider": name, "method": method, "path": path, "status": response.status})
      return response

  def createTask(self, name: str, kind: str, parameters: dict) -> Task:
    """Configure a task of a kind, with the kind's default schedule and time limit, enabled."""
    with self._acting(Permission.manageTasks, "server") as session:
      _createTask(session, name, kind, parameters, self._clock())
      created = _taskNamed(session, name)
      self._audit(session, "task.create", "server", {"task": name, "kind": kind, "parameters": created.parameters})
      return created

  def taskKinds(self) -> list[TaskKind]:
    """The kinds a task can be of, by name."""
    with self._acting(Permission.manageTasks, "server"):
      return _registeredTaskKinds()

  def deleteTask(self, name: str) -> None:
    """Delete a task and its runs; refused for a task its feature keeps and while a run of it is requested or running."""
    with self._acting(Permission.manageTasks, "server") as session:
      deleted = _taskNamed(session, name)
      _deleteTask(session, name)
      self._audit(session, "task.delete", "server", {"task": name, "kind": deleted.kind,
                                                     "parameters": deleted.parameters})

  def tasks(self) -> list[Task]:
    with self._acting(Permission.manageTasks, "server") as session:
      return _listTasks(session)

  def task(self, name: str) -> Task:
    with self._acting(Permission.manageTasks, "server") as session:
      return _taskNamed(session, name)

  def setTask(self, name: str, schedule: str | None = None, timeLimitSeconds: int | None = None) -> Task:
    """Change a task's schedule, its time limit, or both."""
    if schedule is None and timeLimitSeconds is None:
      raise TaskError("name a schedule, a time limit or both to change")
    with self._acting(Permission.manageTasks, "server") as session:
      before = _taskNamed(session, name)
      if schedule is not None:
        _setSchedule(session, name, schedule, self._clock())
      if timeLimitSeconds is not None:
        _setTimeLimit(session, name, timeLimitSeconds)
      after = _taskNamed(session, name)
      self._audit(session, "task.set", "server", {
        "task": name, "before": {"schedule": before.schedule, "timeLimitSeconds": before.timeLimitSeconds},
        "after": {"schedule": after.schedule, "timeLimitSeconds": after.timeLimitSeconds}})
      return after

  def setTaskEnabled(self, name: str, enabled: bool) -> Task:
    with self._acting(Permission.manageTasks, "server") as session:
      _setTaskEnabled(session, name, enabled, self._clock())
      self._audit(session, "task.enable", "server", {"task": name, "enabled": enabled})
      return _taskNamed(session, name)

  def runTaskNow(self, name: str) -> int:
    """Request a run of a task at once, recorded as asked for by this actor; the scheduler starts it."""
    with self._acting(Permission.manageTasks, "server") as session:
      runID = _requestRun(session, name, self.actor.label, self._clock())
      self._audit(session, "task.run", "server", {"task": name, "runID": runID})
      return runID

  def taskRuns(self, name: str, limit: int = 50) -> list[TaskRun]:
    """A task's runs, newest first, with their output."""
    with self._acting(Permission.manageTasks, "server") as session:
      return _taskRuns(session, name, limit)

  def runFile(self, fileID: int) -> tuple[RunFile, bytes]:
    """A file a run of a task wrote."""
    with self._acting(Permission.manageTasks, "server") as session:
      return _runFile(session, fileID)

  def keepRunFile(self, taskName: str, runID: int, fileName: str, mediaType: str, content: bytes, says: str, onlyIfNew: bool) -> bool:
    """Keep a file with the run that wrote it; `says` is its text, by which `onlyIfNew` leaves out one that says nothing new."""
    with self._acting(Permission.manageTasks, "server") as session:
      return _keepFileOfRun(session, taskName, runID, fileName, mediaType, content, hashlib.sha256(says.encode("utf-8")).hexdigest(), onlyIfNew)

  def now(self) -> datetime.datetime:
    return self._clock()

  def auditEventsBetween(self, since: datetime.datetime, until: datetime.datetime) -> list[AuditEvent]:
    """Every audit event of a period, newest first."""
    with self._acting(Permission.viewAudit, "server") as session:
      return _auditEvents(session, limit=None, chosen=EventFilter(since=since, until=until))

  def schedulers(self) -> list[SchedulerHeartbeat]:
    """The schedulers that check in, the one seen last first."""
    with self._acting(Permission.manageTasks, "server") as session:
      return _schedulers(session)

  def _editRules(self, session, trialCode: str) -> dict[EditArea, EffectiveSetting]:
    effective = {setting.key: setting for setting in _effectiveSettings(session, f"trial:{trialCode}")}
    return {area: effective[_editSettingKey(area)] for area in EditArea}

  def _archivedOn(self, session, trialCode: str) -> datetime.date | None:
    held = _archiveOf(session, trialCode)
    return None if held is None else held.archivedAt.date()

  def _requireEditable(self, session, trialCode: str, area: EditArea) -> None:
    """Refuse unless the area's edit rule lets the area be edited now."""
    rule = self._editRules(session, trialCode)[area]
    state = _TrialState(_closedOn(session, trialCode), _valueCounts(session, trialCode), self._archivedOn(session, trialCode))
    lock = _lockOn(area, rule.value, rule.source, state)
    if lock is not None:
      raise EditRefused(lock)

  def editing(self, trialCode: str) -> Editing:
    """Each area of the trial's record."""
    scope = f"trial:{trialCode}"
    with self._acting(Permission.view, scope) as session:
      held = _permissionsAt(session, self.actor, scope)
      rules = self._editRules(session, trialCode)
      state = _TrialState(_closedOn(session, trialCode), _valueCounts(session, trialCode), self._archivedOn(session, trialCode))
      return Editing({
        area: AreaEditing(rules[area].value, rules[area].source, _editPermissionOf[area] in held,
                          _lockOn(area, rules[area].value, rules[area].source, state))
        for area in EditArea
      }, state)

  def recordMarkFor(self, trialCode: str) -> str:
    """The mark the trial's record has now, which an editor reads before it changes it and gives back when it writes."""
    with self._acting(Permission.view, f"trial:{trialCode}") as session:
      return _recordMarkOf(session, trialCode)

  def editPackage(self, trialCode: str, package: TrialPackage, confirmed: frozenset[str] = frozenset(),
                  expecting: str | None = None) -> EditOutcome:
    """Replace a stored trial's package with another of the same trial, as importing the changed document would.

    `expecting` is the record's mark as the editor read it; where the record has been written since, nothing is
    changed and the editor is told, rather than writing over what somebody else put there.
    """
    scope = f"trial:{trialCode}"
    with self._acting(Permission.view, scope) as session:
      _takeWriteLock(session, trialCode)
      if expecting is not None and _recordMarkOf(session, trialCode) != expecting:
        raise EditRefused(Phrase("web.record.outOfDate"))
      before = _loadPackage(session, trialCode)
      layout = self._layoutIn(session, before)
      observations = _loadObservations(session, trialCode)
      deviations = _loadDeviations(session, trialCode)
      documentBefore = TrialDocument(package=before, layout=layout.plots, checkPlots=layout.checkPlots,
                                     observations=observations, deviations=deviations)
      hashBefore = _contentHash(documentBefore)
      areas = _areasChanged(before, package)
      if not areas:
        return EditOutcome([], hashBefore, hashBefore, False)
      for area in areas:
        self._require(session, _editPermissionOf[area], scope)
      plan = _planEdit(before, package, layout.plots, layout.checkPlots, observations, deviations)
      rules = self._editRules(session, trialCode)
      state = _TrialState.of(_closedOn(session, trialCode), observations, self._archivedOn(session, trialCode))
      touched = _touchedAssessments(before, package)
      for area in areas:
        lock = _lockOn(area, rules[area].value, rules[area].source, state, touched)
        if lock is not None:
          raise EditRefused(lock)
      document = TrialDocument(package=package, layout=plan.plots, checkPlots=plan.checkPlots, observations=observations,
                               deviations=deviations)
      if any(consequence.token not in confirmed for consequence in plan.consequences):
        raise ConfirmationNeeded(plan.consequences)
      self._requireListedWords(session, package)
      _replacePackage(session, package)
      if plan.redrawn:
        _replaceLayout(session, trialCode, plan.plots, plan.checkPlots)
      hashAfter = _contentHash(document)
      self._audit(session, "record.edit", scope, {
        "areas": [area.value for area in areas], "changes": _changesBetween(before, package),
        "layoutRedrawn": plan.redrawn, "confirmed": [consequence.token for consequence in plan.consequences],
        "contentHash": {"before": hashBefore, "after": hashAfter},
      })
      return EditOutcome(areas, hashBefore, hashAfter, plan.redrawn)

  def workDue(self) -> list[WorkItem]:
    """What every open trial the actor may see is waiting for, the oldest day first and what has no day last."""
    open = [entry for entry in self.trialList() if entry.closedOn is None]
    if not open:
      return []
    found = []
    with _readSnapshot(self._engine) as session:
      packages = _loadPackages(session, [entry.trialCode for entry in open])
      plots = _plotCounts(session, packages)
      recorded = _valuesRecorded(session, packages)
    for entry in open:
      held = {code: count for (trialCode, code), count in recorded.items() if trialCode == entry.trialCode}
      found += _workDue(packages[entry.trialCode], plots[entry.trialCode], held, entry.site)
    return sorted(found, key=lambda one: (one.dueOn is None, one.dueOn or datetime.date.min, one.trialCode, one.code))

  def protocolProgress(self, protocolCode: str) -> list[ProtocolTrial]:
    """The trials made from a protocol that the actor may see, each with its site, its values and what it is waiting for."""
    latest = max((one.version for one in self.protocolVersions(protocolCode)), default=None)
    entries = [entry for entry in self.trialList() if entry.protocolCode == protocolCode]
    if not entries:
      return []
    with _readSnapshot(self._engine) as session:
      packages = _loadPackages(session, [entry.trialCode for entry in entries])
      plots = _plotCounts(session, packages)
      recorded = _valuesRecorded(session, packages)
    found = []
    for entry in entries:
      package, count = packages[entry.trialCode], plots[entry.trialCode]
      held = {code: number for (trialCode, code), number in recorded.items() if trialCode == entry.trialCode}
      taken = [one.assessmentCode for one in package.recordedAssessments]
      waiting = _workDue(package, count, held, entry.site) if entry.closedOn is None else []
      found.append(ProtocolTrial(
        trialCode=entry.trialCode, title=entry.title, site=entry.site, season=entry.season,
        version=entry.protocolVersion, isLatestVersion=entry.protocolVersion == latest, plots=count,
        values=sum(held.get(code, 0) for code in taken), assessments=len(taken),
        finished=sum(1 for code in taken if held.get(code, 0) >= count), closedOn=entry.closedOn,
        waitingFor=waiting[0] if waiting else None))
    return sorted(found, key=lambda one: (one.site, one.trialCode))

  def layoutFor(self, trialCode: str) -> TrialLayout:
    """The trial's recorded layout."""
    with self._acting(Permission.view, f"trial:{trialCode}") as session:
      return self._layoutIn(session, _loadPackage(session, trialCode))

  @staticmethod
  def readObservationTable(fileName: str, data: bytes, sheetName: str | None = None) -> SheetTable:
    """Read a .csv or .xlsx file's bytes into a table to preview and map."""
    try:
      return _readTable(fileName, data, sheetName)
    except SpreadsheetError as error:
      raise ObservationImportError(str(error)) from error

  def _checkSize(self, fileName: str | None, size: int) -> None:
    if size > self.maximumFileBytes:
      raise StoreError(
        f"'{fileName if fileName is not None else unnamedCSV}' is {size} bytes; an import takes, and keeps, a file "
        f"of at most {self.maximumFileBytes} bytes (the configuration's service.maxUploadBytes)"
      )

  def _fileAt(self, path: str) -> tuple[str, bytes]:
    """The name and bytes of a file named to the library or on the command line, sized before it is read."""
    file = Path(path)
    self._checkSize(file.name, file.stat().st_size)
    return file.name, file.read_bytes()

  def importObservations(
    self,
    trialCode: str,
    path: str,
    importProfile: ImportProfile,
    sheetName: str | None = None,
  ) -> ImportResult:
    """Import observations from a .csv or .xlsx file against the trial's layout and save them."""
    fileName, data = self._fileAt(path)
    return self.importObservationFile(trialCode, fileName, data, importProfile, sheetName)

  def importObservationFile(
    self,
    trialCode: str,
    fileName: str | None,
    data: bytes,
    importProfile: ImportProfile,
    sheetName: str | None = None,
  ) -> ImportResult:
    """Import a file's observations against the trial's layout, save them, and keep the file as received."""
    self._checkSize(fileName, len(data))
    table = self.readObservationTable(fileName if fileName is not None else unnamedCSV, data, sheetName)
    with self._acting(Permission.importValues, f"trial:{trialCode}") as session:
      self._requireEditable(session, trialCode, EditArea.values)
      package = _loadPackage(session, trialCode)
      layout = self._layoutIn(session, package)
      result = _importTable(table, package, layout, importProfile)
      stored = {(o.plotNumber, o.assessmentCode, o.subsample) for o in _loadObservations(session, trialCode)}
      clashes = sorted(
        (o.plotNumber, o.assessmentCode) for o in result.observations if (o.plotNumber, o.assessmentCode, o.subsample) in stored
      )
      if clashes:
        shown = ", ".join(f"plot {plot} '{code}'" for plot, code in clashes[:5])
        raise ObservationImportError(
          f"trial '{trialCode}' already holds {len(clashes)} of these values ({shown}"
          f"{', ...' if len(clashes) > 5 else ''}); an import never replaces stored values, so change "
          f"them on the entry page"
        )
      _saveObservations(session, trialCode, result.observations)
      self._writeRevisions(session, trialCode, result.observations, ValueSource.imported, circumstances={
        (o.plotNumber, o.assessmentCode, o.subsample): one
        for o, one in zip(result.observations, result.circumstances) if one is not None})
      counts = _countByAssessment(result, layout)
      kept = _keepFile(
        session, trialCode, ReceivedFileKind.observations, fileName, table.sheetName, data,
        result.mapping.model_dump(mode="json"), {
          "values": sum(count.values for count in counts), "missing": sum(count.missing for count in counts),
          "assessments": {count.assessmentCode: {"values": count.values, "missing": count.missing,
                                                 "plotsWithout": len(count.plotsWithout)} for count in counts},
        }, self.actor, self._clock(),
      )
      self._audit(session, "values.import", f"trial:{trialCode}", {
        "file": fileName, "sheet": table.sheetName, "values": len(result.observations),
        "assessments": sorted({o.assessmentCode for o in result.observations}),
        "receivedFile": kept.fileID, "sha256": kept.sha256,
      })
    return result

  def countImported(self, trialCode: str, result: ImportResult) -> list[AssessmentCount]:
    """Each imported assessment's values against the trial's plots."""
    return _countByAssessment(result, self.layoutFor(trialCode))

  def analyze(self, trialCode: str, assessmentCode: str) -> AnovaResult | SplitPlotResult:
    """Run the ANOVA the trial's design calls for, for one numeric assessment, by the trial's settings."""
    return self._analyzeIn(self._analysed(trialCode), assessmentCode)

  @staticmethod
  def _analyzeIn(trial: AnalysedTrial, assessmentCode: str) -> AnovaResult | SplitPlotResult:
    held = (assessmentCode, trial.package, trial.layout, trial.observations)
    designType = trial.package.design.designType
    if designType.hasStrata:
      return _analyzeSplitPlot(*held, trial.deviations, trial.settings.missingPlots)
    return _analyzeTreatments(*held, trial.settings.missingPlots, trial.deviations)

  def separateFactorMeans(self, trialCode: str, assessmentCode: str, factor: str) -> FactorSeparation:
    """Separate the level means of one factor of a split plot or a factorial, by the trial's settings."""
    trial = self._analysed(trialCode)
    if not trial.package.factors:
      raise AnalysisError(f"trial '{trialCode}' has no factors to separate")
    by = (factor, trial.settings.significanceLevel, trial.settings.meanComparison)
    if trial.package.design.designType.hasStrata:
      return _separateFactorMeans(self._analyzeIn(trial, assessmentCode), *by)
    return _separateFactorialMeans(self._analyzeFactorialIn(trial, assessmentCode), *by)

  def compareWithControl(self, trialCode: str, assessmentCode: str) -> DunnettResult:
    """Dunnett's two-sided test of every treatment against the check the settings name."""
    trial = self._analysed(trialCode)
    result = self._analyzeIn(trial, assessmentCode)
    if isinstance(result, SplitPlotResult):
      raise AnalysisError(f"trial '{trialCode}' compares factor levels, not treatments against a check")
    return _compareWithControl(result, trial.package, trial.settings.significanceLevel, trial.settings.dunnettCheck)

  def analyzeFactorial(self, trialCode: str, assessmentCode: str) -> FactorialResult:
    """The factorial ANOVA of a trial whose treatments are combinations of factors, in blocks or completely randomized."""
    return self._analyzeFactorialIn(self._analysed(trialCode), assessmentCode)

  @staticmethod
  def _analyzeFactorialIn(trial: AnalysedTrial, assessmentCode: str) -> FactorialResult:
    return _analyzeFactorial(
      assessmentCode, trial.package, trial.layout, trial.observations, trial.settings.missingPlots, trial.deviations)

  def separateMeans(self, trialCode: str, assessmentCode: str) -> MeanSeparation:
    """Separate treatment means for one assessment, by the trial's settings."""
    trial = self._analysed(trialCode)
    result = self._analyzeIn(trial, assessmentCode)
    if isinstance(result, SplitPlotResult):
      raise AnalysisError(
        f"trial '{trialCode}' is a split plot; its means are separated for each factor (separateFactorMeans)"
      )
    return _separateMeans(result, trial.settings.significanceLevel, trial.settings.meanComparison)

  def estimateContrasts(self, trialCode: str, assessmentCode: str) -> ContrastResult:
    """The trial's planned contrasts for one assessment, by the trial's settings."""
    trial = self._analysed(trialCode)
    return _estimateContrasts(self._analyzeIn(trial, assessmentCode), trial.package, trial.settings.significanceLevel)

  def analyzeRandomBlocks(self, trialCode: str, assessmentCode: str) -> RandomBlocksResult:
    """The mixed model of one assessment, blocks and whole plots random, by the trial's settings."""
    trial = self._analysed(trialCode)
    return _analyzeRandomBlocks(assessmentCode, trial.package, trial.layout, trial.observations, trial.settings.missingPlots, trial.deviations,
                                trial.settings.significanceLevel, trial.settings.meanComparison)

  def analyzeRanks(self, trialCode: str, assessmentCode: str) -> RankResult:
    """The treatments of one ordinal or numeric assessment compared by ranks, by the trial's settings."""
    trial = self._analysed(trialCode)
    return _analyzeRanks(assessmentCode, trial.package, trial.layout, trial.observations, trial.settings.missingPlots, trial.deviations, trial.settings.significanceLevel)

  def significanceLevel(self) -> float:
    """The level a trial of this server is judged at, where nothing nearer says otherwise."""
    return {setting.key: setting.value for setting in self.effectiveSettings("server")}["analysis.significanceLevel"]

  @staticmethod
  def planReplications(question: ReplicationQuestion) -> ReplicationPlan:
    """How many replications a trial needs."""
    return _planReplications(question)

  def variationOf(self, trialCode: str, assessmentCode: str) -> KnownVariation:
    """What an earlier trial tells the planning of the next: its coefficient of variation, its treatments and whether it had blocks."""
    trial = self._analysed(trialCode)
    result = self._analyzeIn(trial, assessmentCode)
    if isinstance(result, SplitPlotResult):
      raise AnalysisError(f"a {trial.package.design.designType.value} design has a variation for each of its errors, and none of them plans a trial of one factor")
    if result.transform is not Transform.none or result.coefficientOfVariation is None:
      raise AnalysisError(f"assessment '{assessmentCode}' was analysed on a transformed scale or has a mean of zero, so its variation is in no percent of its mean")
    return KnownVariation(design=PlannedDesign.crd if trial.package.design.designType is DesignType.crd else PlannedDesign.rcbd,
                          treatments=len(result.treatmentMeans), coefficientOfVariation=result.coefficientOfVariation)

  def summarizeValues(self, trialCode: str, assessmentCode: str) -> ValueSummary:
    """The values of one assessment by plot and by treatment."""
    trial = self._analysed(trialCode)
    return _summarizeValues(assessmentCode, trial.package, trial.layout, trial.observations, trial.deviations)

  def analyzeGeneralized(self, trialCode: str, assessmentCode: str) -> GeneralizedResult:
    """The generalized linear model of a count, by the trial's setting, or with a dispersion where it asks for none."""
    trial = self._analysed(trialCode)
    model = trial.settings.countModels
    return _analyzeGeneralized(assessmentCode, trial.package, trial.layout, trial.observations, CountModel.quasiLikelihood if model is CountModel.none else model, trial.settings.missingPlots, trial.deviations)

  def analyzeDoseResponse(self, trialCode: str, assessmentCode: str, model: DoseResponse | None = None) -> DoseResponseResult:
    """The dose-response curves of one assessment; the trial's setting says which, or four parameters where it asks for none."""
    trial = self._analysed(trialCode)
    chosen = model or trial.settings.doseResponse
    return _analyzeDoseResponse(assessmentCode, trial.package, trial.layout, trial.observations, DoseResponse.fourParameters if chosen is DoseResponse.none else chosen,
                                trial.settings.missingPlots, trial.deviations, trial.settings.significanceLevel)

  def analyzeQuantal(self, trialCode: str, assessmentCode: str, link: QuantalLink | None = None) -> QuantalResult:
    """The quantal curves of one assessment; the trial's setting says the scale, or the probit where it asks for none."""
    trial = self._analysed(trialCode)
    chosen = link or trial.settings.quantalCurve
    return _analyzeQuantal(assessmentCode, trial.package, trial.layout, trial.observations, QuantalLink.probit if chosen is QuantalLink.none else chosen,
                           trial.settings.missingPlots, trial.deviations, trial.settings.significanceLevel)

  def analyzeSpatially(self, trialCode: str, assessmentCode: str, method: SpatialMethod | None = None) -> SpatialResult:
    """One assessment adjusted for where its plots stood; the trial's setting says how, or the nearest neighbours where it asks for none."""
    trial = self._analysed(trialCode)
    chosen = method or trial.settings.spatial
    return _analyzeSpatially(assessmentCode, trial.package, trial.layout, trial.observations,
                             SpatialMethod.nearestNeighbour if chosen is SpatialMethod.none else chosen,
                             trial.settings.missingPlots, trial.deviations)

  def analyzeFieldError(self, trialCode: str, assessmentCode: str) -> SeparableResult:
    """One assessment under an error correlated along the rows of the field and across them."""
    trial = self._analysed(trialCode)
    return _analyzeSeparableAR1(assessmentCode, trial.package, trial.layout, trial.observations, trial.settings.missingPlots, trial.deviations,
                                trial.settings.significanceLevel)

  def analyzeCorrelations(self, trialCode: str) -> CorrelationResult:
    """How every two numeric assessments of a trial go together."""
    trial = self._analysed(trialCode)
    return _analyzeCorrelations(trial.package, trial.layout, trial.observations, trial.deviations)

  def analyzeOverTime(self, trialCode: str, ratingCode: str) -> OverTimeResult:
    """A rating taken several times, analysed over time by the trial's settings."""
    trial = self._analysed(trialCode)
    return _analyzeOverTime(ratingCode, trial.package, trial.layout, trial.observations, trial.settings.missingPlots, trial.deviations)

  def assessAssumptions(self, trialCode: str, assessmentCode: str) -> Assumptions:
    """Compute the report-only ANOVA assumption diagnostics for one assessment."""
    trial = self._analysed(trialCode)
    return _assessAssumptions(
      assessmentCode, trial.package, trial.layout, trial.observations, trial.settings.significanceLevel,
      trial.settings.missingPlots, trial.deviations, trial.settings.equalVariance,
    )

  @staticmethod
  def _reportOptions(trial: AnalysedTrial, locale: str) -> dict:
    settings = trial.settings
    return {
      "significanceLevel": settings.significanceLevel, "meanComparison": settings.meanComparison, "locale": locale,
      "dunnettCheck": settings.dunnettCheck, "equalVariance": settings.equalVariance,
      "settingsUsed": settings.effective, "missingPlots": settings.missingPlots, "blocks": settings.blocks, "rankTests": settings.rankTests, "correlations": settings.correlations, "doseResponse": settings.doseResponse, "countModels": settings.countModels, "quantalCurve": settings.quantalCurve, "spatial": settings.spatial, "deviations": trial.deviations,
      "attachments": trial.attachments, "protocolDifferences": trial.protocolDifferences, "sections": sectionsIn(settings.sections),
      "letterhead": settings.letterhead, "boxPlots": settings.boxPlots, "meanIntervals": settings.meanIntervals, "otherUnits": settings.otherUnits, "batches": trial.batches, "inspections": trial.inspections, "approvals": trial.approvals, "deposits": trial.deposits, "plotNotes": trial.plotNotes, "samples": trial.samples, "submissions": trial.submissions,
    }

  def buildReport(self, trialCode: str, locale: str = sourceLocale) -> str:
    """Build the full Markdown trial report (the AOV Means Table and provenance), by the trial's settings."""
    trial = self._analysed(trialCode)
    return _buildReport(trial.package, trial.layout, trial.observations, **self._reportOptions(trial, locale))

  def buildReportWithCharts(self, trialCode: str, marker: str, locale: str = sourceLocale) -> ReportWithCharts:
    """The report with a marker line where each chart of means goes, and the charts."""
    trial = self._analysed(trialCode)
    return _buildReportWithCharts(
      trial.package, trial.layout, trial.observations, marker, **self._reportOptions(trial, locale))

  def contentHashFor(self, trialCode: str) -> str:
    """The canonical content hash of the trial: its package, layout, observations and deviations."""
    return _contentHash(self._documentFor(trialCode))

  def exportDocument(self, trialCode: str, jsonPath: str) -> None:
    """Write the trial to a portable, deterministic JSON document."""
    _exportJson(self._documentFor(trialCode), jsonPath)

  def exportObservationsCsv(self, trialCode: str, csvPath: str) -> None:
    """Write the trial's observations as long-format CSV, annotated with block and treatment."""
    _exportObservationsCsv(self._documentFor(trialCode), csvPath)

  def importDocument(self, jsonPath: str, place: str | None) -> str:
    """Import a portable trial document JSON into this store, in `place`; return its trialCode."""
    return self.addDocument(_importJson(jsonPath), place)

  def addDocument(self, document: TrialDocument, place: str | None) -> str:
    """Store a validated trial document (its package, plots, checks, values and deviations) in `place`."""
    trialCode = document.package.trial.trialCode
    with self._acting(Permission.manageTrials, "server" if place is None else f"place:{place}") as session:
      self._savePackage(session, document.package, document.layout, document.checkPlots, place)
      _saveObservations(session, trialCode, document.observations)
      self._writeRevisions(session, trialCode, document.observations, ValueSource.document)
      _saveDeviations(session, trialCode, document.deviations)
      _savePlotNotes(session, trialCode, document.plotNotes)
      _saveSamples(session, trialCode, document.samples)
      _saveSubmissions(session, trialCode, document.submissions)
      self._audit(session, "trial.add", f"trial:{trialCode}", {
        "place": place, "values": len(document.observations), "deviations": len(document.deviations),
        "plotNotes": len(document.plotNotes), "samples": len(document.samples),
        "submissions": len(document.submissions)})
    return trialCode

  def mergeValues(self, trialCode: str, other: TrialDocument, fromWhere: str) -> MergeReport:
    """Bring in the values and the deviations of the same trial kept in another store: those this one lacks, with a reason naming where they came from.

    The two must agree on the package and the layout. A plot both have a value for is left as it is and named in the report, so that whoever
    runs the merge decides; nothing is overwritten here. A deviation both recorded, which one of them withdrew, is named in the same way.
    """
    if other.package.trial.trialCode != trialCode:
      raise StoreError(f"the trial given is '{other.package.trial.trialCode}', not '{trialCode}'")
    here = self._documentFor(trialCode)
    differ = partsThatDiffer(here, other)
    if differ:
      raise StoreError(f"'{trialCode}' is not the same trial in the two stores: its {', '.join(differ)} differ; nothing was merged")
    added, same, disagreements = valuesToMerge(here.observations, other.observations)
    byAssessment: dict[str, list[Observation]] = {}
    for one in added:
      byAssessment.setdefault(one.assessmentCode, []).append(one)
    if added:
      with self._acting(Permission.enterValues, f"trial:{trialCode}") as session:
        self._requireEditable(session, trialCode, EditArea.values)
        _saveObservations(session, trialCode, added)
        self._writeRevisions(session, trialCode, added, ValueSource.merged, reason=f"merged from {fromWhere}")
    carried, deviationsSame, deviationsDisagreed = _deviationsToMerge(here.deviations, other.deviations)
    if carried:
      with self._acting(Permission.editRecord, f"trial:{trialCode}") as session:
        self._requireEditable(session, trialCode, EditArea.values)
        package = _loadPackage(session, trialCode)
        recorded = _loadDeviations(session, trialCode)
        numbered = [_numbered(len(recorded) + place + 1, one.facts(), one.withdrawal) for place, one in enumerate(carried)]
        _checkDeviations(package, self._layoutIn(session, package), recorded + numbered)
        _saveDeviations(session, trialCode, numbered)
        for one in numbered:
          self._audit(session, "deviation.merge", f"trial:{trialCode}", {
            "deviation": one.model_dump(mode="json"), "from": fromWhere})
    broughtNotes, notesSame = _notesToMerge(here.plotNotes, other.plotNotes)
    for one in broughtNotes:
      self.recordPlotNote(trialCode, one.facts())
    broughtSamples, samplesSame, samplesDisagreed = _samplesToMerge(here.samples, other.samples)
    for one in broughtSamples:
      self.takeSample(trialCode, one)
    broughtSubmissions, submissionsSame, submissionsDisagreed = _submissionsToMerge(here.submissions, other.submissions)
    for one in broughtSubmissions:
      self.submitSamples(trialCode, one)
    report = MergeReport(trialCode=trialCode, added=len(added), same=same, disagreements=disagreements,
                         deviationsAdded=len(carried), deviationsSame=deviationsSame, deviationsDisagreed=deviationsDisagreed,
                         notesAdded=len(broughtNotes), notesSame=notesSame,
                         samplesAdded=len(broughtSamples), samplesSame=samplesSame, samplesDisagreed=samplesDisagreed,
                         submissionsAdded=len(broughtSubmissions), submissionsSame=submissionsSame,
                         submissionsDisagreed=submissionsDisagreed)
    with self._acting(Permission.enterValues, f"trial:{trialCode}") as session:
      self._audit(session, "values.merge", f"trial:{trialCode}", {
        "from": fromWhere, "added": report.added, "same": report.same, "disagreements": len(report.disagreements),
        "deviationsAdded": report.deviationsAdded, "deviationsSame": report.deviationsSame, "deviationsDisagreed": len(report.deviationsDisagreed),
        "notesAdded": report.notesAdded, "notesSame": report.notesSame})
    return report

  def bundleFor(self, trialCode: str) -> bytes:
    """The trial as a bundle: its document exactly as `exportDocument` writes it, its received files, and what the store knows
    beside them."""
    document = self._documentFor(trialCode)
    scope = f"trial:{trialCode}"
    with self._acting(Permission.readReceivedFiles, scope) as session:
      kept = [_fileContent(session, trialCode, file.fileID) for file in _listFiles(session, trialCode)]
      attached = [_attachmentContent(session, trialCode, one.attachmentID) for one in _listAttachments(session, trialCode)]
      context = _BundleContext(
        closedOn=_closedOn(session, trialCode), holds=[hold.record() for hold in _holdsOn(session, trialCode)],
        settings=[_CarriedSetting(key=one.key, value=_jsonValue(one.key, one.value), source=one.source)
                  for one in _effectiveSettings(session, scope) if one.key.startswith(("analysis.", "editing."))],
        valueHistory=_valueRevisions(session, trialCode), analysisRuns=self._carriedRuns(session, trialCode), signOffs=_signOffs(session, trialCode))
    return _bundleBytes(document, [(file.record(), content) for file, content in kept], context,
                        [(attachment.record(), content) for attachment, content in attached])

  def exportBundle(self, trialCode: str, bundlePath: str) -> None:
    """Write the trial's bundle to a file."""
    Path(bundlePath).write_bytes(self.bundleFor(trialCode))

  def importBundle(self, bundlePath: str, place: str | None) -> str:
    """Import a trial bundle file into this store, in `place`; return its trialCode."""
    return self.addBundle(Path(bundlePath).read_bytes(), place)

  def addBundle(self, data: bytes, place: str | None) -> str:
    """Store a bundle's trial in `place` with its files, value history, holds, closed date and kept analyses as they were recorded.

    Where the analysis settings in force at `place` differ from those it was analysed by, the trial keeps its own.
    """
    document, files, context, attachments = _readBundle(data, self.maximumFileBytes)
    trialCode = document.package.trial.trialCode
    scope = f"trial:{trialCode}"
    with self._acting(Permission.manageTrials, "server" if place is None else f"place:{place}") as session:
      self._savePackage(session, document.package, document.layout, document.checkPlots, place)
      _saveObservations(session, trialCode, document.observations)
      _restoreRevisions(session, trialCode, context.valueHistory)
      _saveDeviations(session, trialCode, document.deviations)
      _savePlotNotes(session, trialCode, document.plotNotes)
      _saveSamples(session, trialCode, document.samples)
      _saveSubmissions(session, trialCode, document.submissions)
      for record, content in files:
        _restoreFile(session, trialCode, record, content)
      for record, content in attachments:
        _addAttachment(session, trialCode, record, content)
      inForce = {one.key: _jsonValue(one.key, one.value) for one in _effectiveSettings(session, scope)}
      own = {one.key: one.value for one in context.settings if one.key.startswith("analysis.") and one.value != inForce.get(one.key)}
      for key, value in own.items():
        _setValue(session, scope, key, value)
      if context.closedOn is not None:
        _setClosedOn(session, trialCode, context.closedOn, self._clock())
      for hold in context.holds:
        _restoreHold(session, trialCode, hold)
      self._restoreRuns(session, trialCode, context.analysisRuns)
      for signOff in context.signOffs:
        _restoreSignOff(session, trialCode, signOff)
      self._audit(session, "trial.add", scope, {
        "place": place, "values": len(document.observations), "deviations": len(document.deviations),
        "receivedFiles": len(files), "revisions": len(context.valueHistory), "settings": own, "holds": len(context.holds),
        "analysisRuns": len(context.analysisRuns), "attachments": len(attachments), "closedOn": None if context.closedOn is None else context.closedOn.isoformat()})
    return trialCode

  def verifyRoundTrip(self, trialCode: str) -> RoundTripCheck:
    """Check the trial, as the store holds it, exports to JSON and re-imports to the same content hash."""
    _readAgain()
    document = self._documentFor(trialCode)
    storedHash = _contentHash(document)
    with tempfile.TemporaryDirectory() as directory:
      jsonPath = str(Path(directory) / "roundtrip.json")
      _exportJson(document, jsonPath)
      reimported = _importJson(jsonPath)
    roundTripHash = _contentHash(reimported)
    return RoundTripCheck(
      matches=storedHash == roundTripHash,
      storedHash=storedHash,
      roundTripHash=roundTripHash,
    )

  def exportFieldBook(self, trialCode: str, fieldPath: str, traitPath: str) -> None:
    """Write the trial's Field Book field-import CSV and legacy `.trt` trait file."""
    trial = self._analysed(trialCode)
    package, layout, deviations = trial.package, trial.layout, trial.deviations
    _writeFieldImport(package, layout, fieldPath, deviations)
    _writeTraitFile(package, traitPath)

  def fieldBookFiles(self, trialCode: str) -> bytes:
    """The same two files in a zip archive, for a surface that hands a file over rather than writing one."""
    trial = self._analysed(trialCode)
    held = {f"{trialCode}-field.csv": _fieldImportText(trial.package, trial.layout, trial.deviations),
            f"{trialCode}-traits.trt": _traitFileText(trial.package)}
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
      for name, text in held.items():
        info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
        info.compress_type, info.create_system, info.external_attr = zipfile.ZIP_DEFLATED, 3, 0o644 << 16
        archive.writestr(info, text.encode("utf-8"))
    return out.getvalue()

  def _writeRevisions(
    self, session, trialCode: str, observations: list[Observation], source: ValueSource, removed: list[_ValueKey] = [],
    reason: str | None = None, circumstances: dict[_ValueKey, Circumstance] | None = None,
  ) -> None:
    _writeRevisions(session, trialCode, observations, removed, self.actor, source, self._clock(), reason, circumstances)

  def recordValues(
    self, trialCode: str, assessmentCode: str, observations: list[Observation], reason: str | None = None,
    opened: dict[tuple[int, int | None], HeldValue] | None = None,
    circumstances: dict[tuple[int, int | None], Circumstance] | None = None,
  ) -> int:
    """Record values of one assessment, each over what its plot has; a value of None takes the plot's out. Returns how many changed."""
    return self.recordValuesTogether(trialCode, {assessmentCode: (observations, reason, circumstances or {}, opened or {})})

  def recordValuesTogether(
    self, trialCode: str,
    byAssessment: dict[str, tuple[list[Observation], str | None, dict[tuple[int, int | None], Circumstance], dict[tuple[int, int | None], HeldValue]]],
  ) -> int:
    """Record values of several assessments, all of them or none, each with its reason, its circumstances and what it was opened as. Returns how many changed."""
    return self._againIfLost(lambda: self._recordedTogether(trialCode, byAssessment))

  def _recordedTogether(
    self, trialCode: str,
    byAssessment: dict[str, tuple[list[Observation], str | None, dict[tuple[int, int | None], Circumstance], dict[tuple[int, int | None], HeldValue]]],
  ) -> int:
    with self._acting(Permission.enterValues, f"trial:{trialCode}") as session:
      self._requireEditable(session, trialCode, EditArea.values)
      package = _loadPackage(session, trialCode)
      numbers = _plotNumbersOf(session, trialCode)
      return sum(self._recordValuesIn(session, package, numbers, code, *given) for code, given in byAssessment.items())

  def _recordValuesIn(self, session, package: TrialPackage, plotNumbers: set[int], assessmentCode: str, observations: list[Observation], reason: str | None,
                      circumstances: dict[tuple[int, int | None], Circumstance], opened: dict[tuple[int, int | None], HeldValue]) -> int:
    trialCode, scope = package.trial.trialCode, f"trial:{package.trial.trialCode}"
    package.assessmentFor(assessmentCode)
    others = sorted({observation.assessmentCode for observation in observations} - {assessmentCode})
    if others:
      raise ObservationImportError(f"values of {others} were given for assessment '{assessmentCode}'")
    stray = sorted({observation.plotNumber for observation in observations} - plotNumbers)
    if stray:
      raise ObservationImportError(f"plots {stray} are not in trial '{trialCode}'")
    stored = {
      (o.plotNumber, o.subsample): o for o in _loadObservations(session, trialCode, assessmentCode, {o.plotNumber for o in observations})
    }
    given = {(o.plotNumber, o.subsample): o for o in observations}
    if len(given) != len(observations):
      raise ObservationImportError(f"a plot of assessment '{assessmentCode}' was given two values at once")

    def state(observation: Observation | None) -> tuple:
      if observation is None or (observation.value is None and not observation.notAvailable):
        return (None, False, False)
      return (observation.value, observation.outOfRangeConfirmed, observation.notAvailable)

    changed = {key: one for key, one in given.items() if state(one) != state(stored.get(key))}
    self._requireAsOpened(session, trialCode, assessmentCode, changed, stored, opened)
    written = [one for one in changed.values() if one.value is not None or one.notAvailable]
    removed = [(plot, assessmentCode, subsample) for (plot, subsample), one in changed.items() if one.value is None and not one.notAvailable]
    try:
      _checkObservationValues(package, written)
    except _ValueRefused as refused:
      raise ObservationImportError(str(refused), refused.phrase) from refused
    except ValueError as error:
      raise ObservationImportError(str(error)) from error
    replacing = any(state(stored.get(key))[0] is not None for key in changed)
    reason = (reason or "").strip() or None
    if replacing and reason is None:
      held = {setting.key: setting for setting in _effectiveSettings(session, scope)}
      underGLP, rule = held["records.underGLP"], held["editing.changeReason"]
      if underGLP.value:
        raise ReasonNeeded(
          f"changing or removing a recorded value of trial '{trialCode}' needs a reason: the trial runs under GLP (setting records.underGLP, {underGLP.source}), "
          "and 40 CFR 160.130(e) asks the reason of every change")
      if rule.value is ChangeReason.required:
        raise ReasonNeeded(
          f"changing or removing a recorded value of trial '{trialCode}' needs a reason (setting editing.changeReason, {rule.source})")
    if not changed:
      return 0
    _changeObservations(session, trialCode, written, removed)
    self._writeRevisions(session, trialCode, written, ValueSource.entered, removed, reason if replacing else None, {
      (plot, assessmentCode, subsample): one for (plot, subsample), one in circumstances.items()})
    self._audit(session, "values.record", scope, {
      "assessment": assessmentCode, **({} if reason is None else {"reason": reason}), "changes": [
        {"plot": plot, "subsample": subsample, "before": state(stored.get((plot, subsample)))[0], "after": one.value}
        | ({"outOfRangeConfirmed": one.outOfRangeConfirmed}
           if one.outOfRangeConfirmed != state(stored.get((plot, subsample)))[1] else {})
        for (plot, subsample), one in sorted(changed.items(), key=lambda item: (item[0][0], item[0][1] or 0))
      ]})
    return len(changed)

  def recordNewValues(self, trialCode: str, observations: list[Observation], circumstances: dict[_ValueKey, Circumstance]) -> int:
    """Add values that another program collected, all of them or none. One the plot already has is left as it is; another in its place is refused. Returns how many were added."""
    scope = f"trial:{trialCode}"
    with self._acting(Permission.enterValues, scope) as session:
      self._requireEditable(session, trialCode, EditArea.values)
      package = _loadPackage(session, trialCode)
      stray = sorted({o.plotNumber for o in observations} - _plotNumbersOf(session, trialCode))
      if stray:
        raise ObservationImportError(f"plots {stray} are not in trial '{trialCode}'")
      stored = {(o.plotNumber, o.assessmentCode, o.subsample): o.value for o in _loadObservations(session, trialCode)}
      given = {(o.plotNumber, o.assessmentCode, o.subsample): o for o in observations}
      if len(given) != len(observations):
        raise ObservationImportError("a plot was given two values of one assessment at once")
      clashes = [f"plot {plot} '{code}' has {stored[plot, code, sample]!r}, given {one.value!r}" for (plot, code, sample), one in given.items()
                 if (plot, code, sample) in stored and stored[plot, code, sample] != one.value]
      if clashes:
        raise ObservationImportError(f"trial '{trialCode}' already holds other values, and none was saved: {'; '.join(clashes[:5])}{'; ...' if len(clashes) > 5 else ''}")
      new = [one for key, one in given.items() if key not in stored]
      try:
        _checkObservationValues(package, [one for one in new if one.value is not None])
      except ValueError as error:
        raise ObservationImportError(str(error)) from error
      _saveObservations(session, trialCode, new)
      self._writeRevisions(session, trialCode, new, ValueSource.imported, circumstances=circumstances)
      for code in sorted({one.assessmentCode for one in new}):
        self._audit(session, "values.record", scope, {"assessment": code, "changes": [
          {"plot": one.plotNumber, "subsample": one.subsample, "before": None, "after": one.value} for one in new if one.assessmentCode == code]})
      return len(new)

  @staticmethod
  def _requireAsOpened(session, trialCode: str, assessmentCode: str, changed: dict, stored: dict, opened: dict) -> None:
    """Refuse to write over a value someone else changed after it was opened."""
    held = {key: stored[key].value if key in stored else None for key in changed}
    stale = [key for key in changed if key in opened and opened[key].value != held[key]]
    if not stale:
      return
    latest = {(one.plotNumber, one.subsample): one for one in _valueRevisions(session, trialCode, assessmentCode)}
    raise ValueConflict([
      ValueConflictDetail(
        plotNumber=key[0], subsample=key[1], opened=opened[key].value, stored=held[key], given=changed[key].value,
        changedBy=latest[key].actorName or latest[key].actorKind if key in latest else None,
        changedAt=latest[key].recordedAt if key in latest else None)
      for key in sorted(stale, key=lambda key: (key[0], key[1] or 0))
    ])

  def valueHistory(self, trialCode: str, assessmentCode: str | None = None, plotNumber: int | None = None) -> list[ValueRevision]:
    """Every state the trial's values have had, with who recorded it, when and why."""
    with self._acting(Permission.view, f"trial:{trialCode}") as session:
      _loadPackage(session, trialCode)
      return _valueRevisions(session, trialCode, assessmentCode, plotNumber)

  def importWeather(self, trialCode: str, csvPath: str) -> int:
    """Replace the trial's weather log with the days a CSV file lists; return how many."""
    fileName, data = self._fileAt(csvPath)
    return self.importWeatherFile(trialCode, fileName, data)

  def importWeatherFile(self, trialCode: str, fileName: str, data: bytes) -> int:
    """Replace the trial's weather log with the days a CSV lists, and keep the file as received; return how many."""
    self._checkSize(fileName, len(data))
    weather = _readWeatherCsv(data)
    with self._acting(Permission.editRecord, f"trial:{trialCode}") as session:
      self._requireEditable(session, trialCode, EditArea.siteAndConditions)
      package = _loadPackage(session, trialCode)
      changed = package.model_dump(mode="json")
      changed["weather"] = [record.model_dump(mode="json") for record in weather.records]
      TrialPackage.model_validate(changed)
      _replaceWeather(session, trialCode, weather.records)
      kept = _keepFile(
        session, trialCode, ReceivedFileKind.weather, fileName, None, data,
        {"columns": [column.model_dump(mode="json") for column in weather.columns]}, {"days": len(weather.records)},
        self.actor, self._clock(),
      )
      self._audit(session, "weather.import", f"trial:{trialCode}", {
        "file": fileName, "days": len(weather.records), "receivedFile": kept.fileID, "sha256": kept.sha256})
    return len(weather.records)

  def importFieldBook(self, trialCode: str, databaseCsvPath: str) -> ImportResult:
    """Ingest a Field Book database (long) export into the trial's observations."""
    return self.importFieldBookFile(trialCode, *self._fileAt(databaseCsvPath))

  def importFieldBookFile(self, trialCode: str, fileName: str | None, data: bytes) -> ImportResult:
    """Ingest the bytes of a Field Book database (long) export."""
    header = self.readObservationTable(fileName if fileName is not None else unnamedCSV, data).header
    return self.importObservationFile(trialCode, fileName, data, _fieldBookImportProfile(header))

  def plotNotes(self, trialCode: str) -> list[PlotNote]:
    """The notes written about the trial's plots, in the order they were written."""
    with self._acting(Permission.view, f"trial:{trialCode}") as session:
      return _loadPlotNotes(session, trialCode)

  def notesByPlot(self, trialCode: str) -> dict[int, list[PlotNote]]:
    """The notes of each plot of the trial that has one."""
    return _notesByPlot(self.plotNotes(trialCode))

  def recordPlotNote(self, trialCode: str, facts: PlotNoteFacts) -> PlotNote:
    """Write a note about a plot; it takes the next number. Whoever may enter a value may say what they saw."""
    return self._againIfLost(lambda: self._recordedPlotNote(trialCode, facts))

  def _recordedPlotNote(self, trialCode: str, facts: PlotNoteFacts) -> PlotNote:
    scope = f"trial:{trialCode}"
    with self._acting(Permission.enterValues, scope) as session:
      self._requireEditable(session, trialCode, EditArea.values)
      _takeWriteLock(session, trialCode)
      package = _loadPackage(session, trialCode)
      written = _loadPlotNotes(session, trialCode)
      note = _numberedNote(len(written) + 1, facts)
      _checkPlotNotes(package, self._layoutIn(session, package), written + [note])
      _savePlotNotes(session, trialCode, [note])
      self._audit(session, "plotNote.record", scope, {"plotNote": note.model_dump(mode="json")})
      return note

  def samples(self, trialCode: str) -> list[Sample]:
    """The samples taken from the trial's plots, by the day they were taken."""
    with self._acting(Permission.view, f"trial:{trialCode}") as session:
      return _loadSamples(session, trialCode)

  def submissions(self, trialCode: str) -> list[Submission]:
    """The sets of samples the trial sent to laboratories, by the day they were sent."""
    with self._acting(Permission.view, f"trial:{trialCode}") as session:
      return _loadSubmissions(session, trialCode)

  def takeSample(self, trialCode: str, sample: Sample) -> Sample:
    """Record a sample taken from a plot. Whoever may enter a value may take a sample."""
    scope = f"trial:{trialCode}"
    with self._acting(Permission.enterValues, scope) as session:
      self._requireEditable(session, trialCode, EditArea.samples)
      _takeWriteLock(session, trialCode)
      package = _loadPackage(session, trialCode)
      taken = _loadSamples(session, trialCode)
      _checkSamples(package, self._layoutIn(session, package), taken + [sample], _loadSubmissions(session, trialCode))
      _saveSamples(session, trialCode, [sample])
      self._audit(session, "sample.take", scope, {"sample": sample.model_dump(mode="json")})
      return sample

  def takeSamples(self, trialCode: str, samples: list[Sample]) -> list[Sample]:
    """Record a round of samples, all of them or none. Whoever may enter a value may take them."""
    if not samples:
      raise SampleError("a round of samples takes at least one sample")
    scope = f"trial:{trialCode}"
    with self._acting(Permission.enterValues, scope) as session:
      self._requireEditable(session, trialCode, EditArea.samples)
      _takeWriteLock(session, trialCode)
      package = _loadPackage(session, trialCode)
      taken = _loadSamples(session, trialCode)
      _checkSamples(package, self._layoutIn(session, package), taken + samples, _loadSubmissions(session, trialCode))
      _saveSamples(session, trialCode, samples)
      self._audit(session, "sample.round", scope, {
        "samples": [one.sampleCode for one in samples], "material": samples[0].material,
        "takenOn": samples[0].takenOn.isoformat()})
      return samples

  def changeSample(self, trialCode: str, sample: Sample) -> Sample:
    """State a sample anew; one already sent to a laboratory is not changed."""
    scope = f"trial:{trialCode}"
    with self._acting(Permission.enterValues, scope) as session:
      self._requireEditable(session, trialCode, EditArea.samples)
      _takeWriteLock(session, trialCode)
      package = _loadPackage(session, trialCode)
      taken = _loadSamples(session, trialCode)
      submissions = _loadSubmissions(session, trialCode)
      current = self._sampleTaken(taken, trialCode, sample.sampleCode)
      sent = _submissionOfSample(sample.sampleCode, submissions)
      if sent is not None:
        raise SampleError(
          f"sample '{sample.sampleCode}' went to {sent.laboratory} in submission '{sent.submissionCode}' on "
          f"{sent.sentOn} and is not changed; what the laboratory was told belongs in a deviation"
        )
      before, after = current.model_dump(mode="json"), sample.model_dump(mode="json")
      differing = [name for name in after if before[name] != after[name]]
      if not differing:
        raise SampleError(f"sample '{sample.sampleCode}' of trial '{trialCode}' already says exactly that")
      _checkSamples(
        package, self._layoutIn(session, package),
        [sample if one.sampleCode == sample.sampleCode else one for one in taken], submissions,
      )
      _replaceSample(session, trialCode, sample)
      self._audit(session, "sample.change", scope, {
        "sampleCode": sample.sampleCode, "before": {name: before[name] for name in differing},
        "after": {name: after[name] for name in differing}})
      return sample

  def submitSamples(self, trialCode: str, submission: Submission) -> Submission:
    """Record that samples went to a laboratory."""
    scope = f"trial:{trialCode}"
    with self._acting(Permission.enterValues, scope) as session:
      self._requireEditable(session, trialCode, EditArea.samples)
      _takeWriteLock(session, trialCode)
      package = _loadPackage(session, trialCode)
      _checkSamples(
        package, self._layoutIn(session, package), _loadSamples(session, trialCode),
        _loadSubmissions(session, trialCode) + [submission],
      )
      _saveSubmissions(session, trialCode, [submission])
      self._audit(session, "sample.submit", scope, {"submission": submission.model_dump(mode="json")})
      return submission

  def recordLaboratoryReceipt(self, trialCode: str, submissionCode: str, receivedOn: datetime.date) -> Submission:
    """Record the day a laboratory said it had a submission."""
    scope = f"trial:{trialCode}"
    with self._acting(Permission.enterValues, scope) as session:
      self._requireEditable(session, trialCode, EditArea.samples)
      _takeWriteLock(session, trialCode)
      current = self._submissionSent(_loadSubmissions(session, trialCode), trialCode, submissionCode)
      changed = _submissionFrom(current.model_dump(mode="json") | {"receivedOn": receivedOn.isoformat()})
      _replaceSubmission(session, trialCode, changed)
      self._audit(session, "sample.received", scope, {"submissionCode": submissionCode, "receivedOn": receivedOn.isoformat()})
      return changed

  def recordLaboratoryReport(
    self, trialCode: str, submissionCode: str, reportedOn: datetime.date, reportReference: str | None = None,
  ) -> Submission:
    """Record the day a laboratory reported on a submission, and the reference of its report."""
    scope = f"trial:{trialCode}"
    with self._acting(Permission.enterValues, scope) as session:
      self._requireEditable(session, trialCode, EditArea.samples)
      _takeWriteLock(session, trialCode)
      current = self._submissionSent(_loadSubmissions(session, trialCode), trialCode, submissionCode)
      changed = _submissionFrom(current.model_dump(mode="json") | {
        "reportedOn": reportedOn.isoformat(), "reportReference": reportReference})
      _replaceSubmission(session, trialCode, changed)
      self._audit(session, "sample.reported", scope, {
        "submissionCode": submissionCode, "reportedOn": reportedOn.isoformat(), "reportReference": reportReference})
      return changed

  def recordLaboratoryResults(
    self, trialCode: str, submissionCode: str, results: dict[str, dict[str, float | str]],
    reason: str | None = None,
  ) -> int:
    """Write a laboratory's results onto the plots its samples came from; returns how many values changed."""
    with self._acting(Permission.enterValues, f"trial:{trialCode}") as session:
      self._requireEditable(session, trialCode, EditArea.values)
      package = _loadPackage(session, trialCode)
      submission = self._submissionSent(_loadSubmissions(session, trialCode), trialCode, submissionCode)
      return self._recordResultsIn(session, package, submission, results, reason)

  def importLaboratoryFile(
    self, trialCode: str, submissionCode: str, fileName: str, data: bytes, sheetName: str | None = None,
    reason: str | None = None,
  ) -> int:
    """Read the file a laboratory returned onto the plots its samples came from, keeping the file as received; returns how many values changed."""
    self._checkSize(fileName, len(data))
    with self._acting(Permission.enterValues, f"trial:{trialCode}") as session:
      self._requireEditable(session, trialCode, EditArea.values)
      package = _loadPackage(session, trialCode)
      submission = self._submissionSent(_loadSubmissions(session, trialCode), trialCode, submissionCode)
      samples = [one for one in _loadSamples(session, trialCode) if one.sampleCode in submission.sampleCodes]
      results = _resultsFromFile(fileName, data, package, samples, sheetName)
      changed = self._recordResultsIn(session, package, submission, results, reason)
      kept = _keepFile(
        session, trialCode, ReceivedFileKind.laboratory, fileName, sheetName, data,
        {"submissionCode": submissionCode, "assessments": sorted({code for one in results.values() for code in one})},
        {"samples": len(results), "values": changed}, self.actor, self._clock(),
      )
      self._audit(session, "sample.results", f"trial:{trialCode}", {
        "submissionCode": submissionCode, "file": fileName, "samples": len(results), "values": changed,
        "receivedFile": kept.fileID, "sha256": kept.sha256})
      return changed

  def _recordResultsIn(
    self, session, package: TrialPackage, submission: Submission,
    results: dict[str, dict[str, float | str]], reason: str | None,
  ) -> int:
    trialCode = package.trial.trialCode
    if not submission.isReported:
      raise SampleError(
        f"submission '{submission.submissionCode}' of trial '{trialCode}' is not recorded as reported; record the day "
        f"the laboratory reported, and then its results"
      )
    taken = {sample.sampleCode: sample for sample in _loadSamples(session, trialCode)}
    byAssessment: dict[str, list[Observation]] = {}
    for sampleCode, values in results.items():
      if sampleCode not in submission.sampleCodes:
        where = "no sample of this trial" if sampleCode not in taken else "not in this submission"
        raise SampleError(f"submission '{submission.submissionCode}': '{sampleCode}' is {where}")
      sample = taken[sampleCode]
      for assessmentCode, value in values.items():
        if assessmentCode not in sample.assessmentCodes:
          raise SampleError(
            f"sample '{sampleCode}': the laboratory reported '{assessmentCode}', which the sample was not sent for; "
            f"it was sent for {sample.assessmentCodes}"
          )
        byAssessment.setdefault(assessmentCode, []).append(Observation(
          plotNumber=sample.plotNumber, assessmentCode=assessmentCode, value=value, subsample=sample.subsample))
    numbers = _plotNumbersOf(session, trialCode)
    return sum(self._recordValuesIn(session, package, numbers, code, observations, reason, {}, {})
               for code, observations in byAssessment.items())

  @staticmethod
  def _sampleTaken(taken: list[Sample], trialCode: str, sampleCode: str) -> Sample:
    current = next((sample for sample in taken if sample.sampleCode == sampleCode), None)
    if current is None:
      raise NotFoundError(f"trial '{trialCode}' has no sample '{sampleCode}'")
    return current

  @staticmethod
  def _submissionSent(submissions: list[Submission], trialCode: str, submissionCode: str) -> Submission:
    current = next((one for one in submissions if one.submissionCode == submissionCode), None)
    if current is None:
      raise NotFoundError(f"trial '{trialCode}' has no submission '{submissionCode}'")
    return current

  def deviations(self, trialCode: str) -> list[Deviation]:
    """The trial's deviations in the order they were recorded, the withdrawn ones among them."""
    with self._acting(Permission.view, f"trial:{trialCode}") as session:
      return _loadDeviations(session, trialCode)

  def plotDeviations(self, trialCode: str) -> dict[int, list[Deviation]]:
    """The deviations in force that concern each plot and check plot of the trial."""
    with self._acting(Permission.view, f"trial:{trialCode}") as session:
      layout = self._layoutIn(session, _loadPackage(session, trialCode))
      return _deviationsByPlot(layout, _loadDeviations(session, trialCode))

  def excludedPlots(self, trialCode: str, assessmentCode: str) -> dict[int, list[Deviation]]:
    """The plots whose values the deviations in force exclude from one assessment's analysis."""
    with self._acting(Permission.view, f"trial:{trialCode}") as session:
      package = _loadPackage(session, trialCode)
      return _excludedPlots(assessmentCode, package, self._layoutIn(session, package), _loadDeviations(session, trialCode))

  def recordDeviation(self, trialCode: str, facts: DeviationFacts) -> Deviation:
    """Record a deviation; it takes the next number."""
    return self._againIfLost(lambda: self._recordedDeviation(trialCode, facts))

  def _recordedDeviation(self, trialCode: str, facts: DeviationFacts) -> Deviation:
    scope = f"trial:{trialCode}"
    with self._acting(Permission.editRecord, scope) as session:
      self._requireEditable(session, trialCode, EditArea.values)
      _takeWriteLock(session, trialCode)
      package = _loadPackage(session, trialCode)
      recorded = _loadDeviations(session, trialCode)
      deviation = _numbered(len(recorded) + 1, facts)
      _checkDeviations(package, self._layoutIn(session, package), recorded + [deviation])
      _saveDeviations(session, trialCode, [deviation])
      self._audit(session, "deviation.record", scope, {"deviation": deviation.model_dump(mode="json")})
      return deviation

  def changeDeviation(self, trialCode: str, number: int, facts: DeviationFacts) -> Deviation:
    """State a deviation in force anew."""
    scope = f"trial:{trialCode}"
    with self._acting(Permission.editRecord, scope) as session:
      self._requireEditable(session, trialCode, EditArea.values)
      package = _loadPackage(session, trialCode)
      recorded = _loadDeviations(session, trialCode)
      current = self._deviationInForce(recorded, trialCode, number)
      changed = _numbered(number, facts)
      before, after = current.model_dump(mode="json"), changed.model_dump(mode="json")
      differing = [name for name in after if before[name] != after[name]]
      if not differing:
        raise DeviationError(f"deviation {number} of trial '{trialCode}' already says exactly that")
      _checkDeviations(
        package, self._layoutIn(session, package),
        [changed if deviation.number == number else deviation for deviation in recorded],
      )
      _replaceDeviation(session, trialCode, changed)
      self._audit(session, "deviation.change", scope, {
        "number": number, "before": {name: before[name] for name in differing},
        "after": {name: after[name] for name in differing}})
      return changed

  def withdrawDeviation(self, trialCode: str, number: int, withdrawal: Withdrawal) -> Deviation:
    """Withdraw a deviation recorded in error."""
    scope = f"trial:{trialCode}"
    with self._acting(Permission.editRecord, scope) as session:
      self._requireEditable(session, trialCode, EditArea.values)
      current = self._deviationInForce(_loadDeviations(session, trialCode), trialCode, number)
      withdrawn = _numbered(number, current.facts(), withdrawal)
      _replaceDeviation(session, trialCode, withdrawn)
      self._audit(session, "deviation.withdraw", scope, {
        "number": number, "withdrawal": withdrawal.model_dump(mode="json"), "consequence": current.consequence.value})
      return withdrawn

  @staticmethod
  def _deviationInForce(recorded: list[Deviation], trialCode: str, number: int) -> Deviation:
    current = next((deviation for deviation in recorded if deviation.number == number), None)
    if current is None:
      raise NotFoundError(f"trial '{trialCode}' has no deviation {number}")
    if not current.inForce:
      raise DeviationError(
        f"deviation {number} of trial '{trialCode}' was withdrawn on {current.withdrawal.withdrawnOn} and is no "
        f"longer changed; record what happened as a new deviation"
      )
    return current

  def receivedFiles(self, trialCode: str) -> list[ReceivedFile]:
    """What the trial keeps of the files its imports received, in the order they came, without their bytes."""
    with self._acting(Permission.importValues, f"trial:{trialCode}") as session:
      return _listFiles(session, trialCode)

  def receivedFile(self, trialCode: str, fileID: int) -> tuple[ReceivedFile, bytes]:
    """A received file and its bytes exactly as they came, checked against their SHA-256 on the way out."""
    with self._acting(Permission.readReceivedFiles, f"trial:{trialCode}") as session:
      return _fileContent(session, trialCode, fileID)

  def stageUpload(self, trialCode: str, fileName: str, data: bytes) -> str:
    """Hold an uploaded file while its columns are mapped; the key returned is only its uploader's."""
    self._checkSize(fileName, len(data))
    with self._acting(Permission.importValues, f"trial:{trialCode}") as session:
      _loadPackage(session, trialCode)
      return _stage(session, trialCode, self.actor, fileName, data)

  def stagedUpload(self, trialCode: str, key: str) -> tuple[str, bytes]:
    with self._acting(Permission.importValues, f"trial:{trialCode}") as session:
      return _staged(session, trialCode, self.actor, key)

  def discardUpload(self, trialCode: str, key: str) -> None:
    with self._acting(Permission.importValues, f"trial:{trialCode}") as session:
      _discardUpload(session, key)

  def lastMapping(self, trialCode: str, header: list[str]) -> dict | None:
    """How the latest import of values from a file with exactly these columns read them, in this trial or beside it."""
    with self._acting(Permission.importValues, f"trial:{trialCode}") as session:
      place = _trialPlace(session, trialCode)
      codes = [trialCode] + [code for code, _ in _listTrials(session) if code != trialCode and _trialPlace(session, code) == place]
      declared = {assessment.assessmentCode for assessment in _loadPackage(session, trialCode).assessments}
      for code in codes:
        if Permission.importValues not in _permissionsAt(session, self.actor, f"trial:{code}"):
          continue
        for file in reversed(_listFiles(session, code)):
          mapping = file.mapping
          if file.kind is not ReceivedFileKind.observations or not _sameColumns(mapping, header):
            continue
          if {column["assessmentCode"] for column in mapping["assessmentColumns"]} <= declared:
            return mapping
    return None

  def reconcile(self, trialCode: str, fileID: int) -> list[ReconciledRow]:
    """Every value of an imported file as it was read, and each plot and assessment of the file it held nothing for."""
    with self._acting(Permission.importValues, f"trial:{trialCode}") as session:
      file, content = _fileContent(session, trialCode, fileID)
      package = _loadPackage(session, trialCode)
      layout = self._layoutIn(session, package)
    if file.kind is not ReceivedFileKind.observations:
      raise ObservationImportError(f"file {fileID} of trial '{trialCode}' holds no values")
    table = self.readObservationTable(file.fileName or unnamedCSV, content, file.sheetName)
    return _reconcile(table, package, layout, file.mapping)

  def closedOn(self, trialCode: str) -> datetime.date | None:
    """The day the trial was closed; None while it is open."""
    with self._acting(Permission.view, f"trial:{trialCode}") as session:
      return _closedOn(session, trialCode)

  def closeTrial(self, trialCode: str, closedOn: datetime.date, confirmed: frozenset[str] = frozenset()) -> None:
    """Record the day the trial was closed, today or earlier; a laboratory that has not reported is confirmed first."""
    scope = f"trial:{trialCode}"
    with self._acting(Permission.manageTrials, scope) as session:
      awaited = [one for one in _loadSubmissions(session, trialCode) if not one.isReported]
      if awaited and "samplesAwaited" not in confirmed:
        raise ConfirmationNeeded([Consequence("samplesAwaited", Phrase("editing.consequence.samplesAwaited", {
          "submissions": [one.submissionCode for one in awaited],
          "laboratories": sorted({one.laboratory for one in awaited})}))])
      before = _closedOn(session, trialCode)
      _setClosedOn(session, trialCode, closedOn, self._clock())
      self._audit(session, "trial.close", scope, {
        "before": None if before is None else before.isoformat(), "after": closedOn.isoformat()})

  def reopenTrial(self, trialCode: str) -> None:
    """Clear the trial's closed date."""
    scope = f"trial:{trialCode}"
    with self._acting(Permission.manageTrials, scope) as session:
      before = _closedOn(session, trialCode)
      if before is None:
        raise RetentionError(f"trial '{trialCode}' is not closed")
      if _archiveOf(session, trialCode) is not None:
        raise ArchiveError(f"trial '{trialCode}' is in the archive and stays closed; the archivist takes it out first")
      _setClosedOn(session, trialCode, None, self._clock())
      self._audit(session, "trial.reopen", scope, {"before": before.isoformat()})

  def holdsOn(self, trialCode: str) -> list[Hold]:
    """The holds the trial is under, the oldest first."""
    with self._acting(Permission.view, f"trial:{trialCode}") as session:
      return _holdsOn(session, trialCode)

  def holdTrial(self, trialCode: str, reason: str) -> Hold:
    """Put the trial under a hold: until it is released nothing of the trial is pruned."""
    scope = f"trial:{trialCode}"
    with self._acting(Permission.manageRetention, scope) as session:
      hold = _setHold(session, trialCode, reason, self.actor, self._clock())
      self._audit(session, "retention.hold", scope, {"reason": hold.reason})
      return hold

  def releaseHold(self, trialCode: str, reason: str, holdID: int | None = None) -> None:
    """Release one of the trial's holds, or its only one, saying why."""
    scope = f"trial:{trialCode}"
    with self._acting(Permission.manageRetention, scope) as session:
      if not reason.strip():
        raise RetentionError("releasing a hold needs its reason")
      released = _releaseHold(session, trialCode, holdID)
      self._audit(session, "retention.release", scope, {"reason": reason.strip(), "hold": {
        "reason": released.reason, "heldByKind": released.heldByKind, "heldByName": released.heldByName,
        "heldAt": _written(_stored(released.heldAt))}})

  def retentionStatus(self) -> RetentionStatus:
    """Every storage area's count and size, its retention rule and where that was set, and the holds."""
    with self._acting(Permission.manageRetention, "server") as session:
      return _retentionStatus(session)

  def destroyedRecords(self, since: datetime.datetime, until: datetime.datetime) -> list[DestroyedRecord]:
    """What was destroyed between two moments, the latest first: the report a records office files. Whoever looks after retention may read it,
    because it holds the prunings and nothing else of the audit log."""
    with self._acting(Permission.manageRetention, "server") as session:
      found = _auditEvents(session, limit=None, chosen=EventFilter(action="retention.prune", since=since, until=until))
    records = []
    for event in found:
      who = event.actorName or event.actorKind
      for line in _destroyedLines(event):
        records.append(DestroyedRecord(at=event.at, destroyedBy=who, **line))
    return records

  def previewPruning(self) -> PruneReport:
    """Exactly what a pruning now would remove; nothing is changed."""
    at = self._clock()
    with self._acting(Permission.manageRetention, "server") as session:
      return PruneReport(at=at, lines=_selection(session, at).lines)

  def prune(self) -> PruneReport:
    """Remove what the retention rules let go, and record what went."""
    at = self._clock()
    with self._acting(Permission.manageRetention, "server") as session:
      lines = _prune(session, at)
      events = []
      for line in lines:
        said = {"count": line.count, "sizeBytes": line.sizeBytes, "rule": line.rule, "source": line.source} | line.detail
        if line.area is StorageArea.auditLog:
          events.append({"scope": line.scope} | said)
        else:
          self._audit(session, "retention.prune", line.scope, {"area": line.area.value} | said)
      if events:
        self._audit(session, "retention.prune", "server", {
          "area": StorageArea.auditLog.value, "count": sum(event["count"] for event in events),
          "sizeBytes": sum(event["sizeBytes"] for event in events), "scopes": events})
      return PruneReport(at=at, lines=lines)

  @staticmethod
  def _layoutIn(session, package: TrialPackage) -> TrialLayout:
    trialCode = package.trial.trialCode
    return TrialLayout.forPackage(package, _loadLayout(session, trialCode), _loadCheckPlots(session, trialCode))

  def _documentFor(self, trialCode: str) -> TrialDocument:
    return self._documentOf(self._analysed(trialCode))

  @staticmethod
  def _documentOf(trial: AnalysedTrial) -> TrialDocument:
    return TrialDocument(
      package=trial.package, layout=trial.layout.plots, checkPlots=trial.layout.checkPlots,
      observations=trial.observations, deviations=trial.deviations, plotNotes=trial.plotNotes,
      samples=trial.samples, submissions=trial.submissions,
    )
