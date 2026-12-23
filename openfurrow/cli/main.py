# SPDX-License-Identifier: Apache-2.0
"""OpenFurrow command-line interface."""

from __future__ import annotations

import argparse
import datetime
import io
import json
import logging
import sys
import time
from pathlib import Path

from openfurrow.analysis import PlannedDesign, ReplicationQuestion, planReplications
from openfurrow.analysisRuns import RunError
from openfurrow.editing import ConfirmationNeeded
from openfurrow.cli.deviations import addDeviationCommands, deviationLines
from openfurrow.cli.samples import addSampleCommands, sampleLines
from openfurrow.cli.exchange import addExchangeCommands
from openfurrow.cli.keeping import addKeepingCommands
from openfurrow.cli.plotNotes import addPlotNoteCommands, plotNoteLines
from openfurrow.cli.records import addRecordCommands
from openfurrow.cli.registry import addRegistryCommands
from openfurrow.cli.setup import addDesktopCommand, addSetupCommand, passwordFromInput
from openfurrow.config import defaultConfig, loadConfig
from openfurrow.schema import AssessmentDataType, TrialPackage
from openfurrow.schema.hierarchy import HierarchyLevel
from openfurrow.settings import SettingError
from openfurrow.store.database import storeVersion
from openfurrow.store.environment import storeFromEnvironment, storeWord
from openfurrow.store.hierarchy import ScopeError
from openfurrow.identity import Actor, IdentityError, Permission, RoleAssignment, RoleDefinition
from openfurrow.identity.model import foldedUserName
from openfurrow.identity.providers import Provider, ProviderKind
from openfurrow.identity.workloads import claimsGiven, namedIssuers
from openfurrow.interop.dataset import Creator, DatasetFacts, Licence
from openfurrow.osService.deployment import DeploymentError, Role, ServiceState, serviceName
from openfurrow.retention import RetentionError, summaryOf
from openfurrow.version import schemaVersion, softwareVersion
from openfurrow.store.reshape import LevelAddition
from openfurrow.workspace import (
  AnalysisError,
  DeviationError,
  EditRefused,
  EventFilter,
  ExchangeError,
  MessageError,
  NotPermitted,
  ObservationImportError,
  SampleError,
  StoreError,
  TaskError,
  WeatherFileError,
  Workspace,
  sourceLocale,
)
from pydantic import ValidationError


def main(argv: list[str] | None = None) -> int:
  """Parse arguments and run the requested command; return a process exit code."""
  _useUTF8Streams()
  parser = _buildParser()
  args = parser.parse_args(argv)
  handler = getattr(args, "handler", None)
  if handler is None:
    parser.print_help()
    return 2
  try:
    if getattr(args, "database", None) == storeWord:
      args.database = storeFromEnvironment()
    return handler(args)
  except (
    StoreError, ExchangeError, ObservationImportError, AnalysisError, MessageError,
    ValidationError, OSError, json.JSONDecodeError, WeatherFileError, SettingError, ScopeError, IdentityError,
    NotPermitted, TaskError, RunError, DeploymentError, RetentionError, EditRefused, DeviationError, SampleError,
  ) as error:
    print(f"error: {error}", file=sys.stderr)
    return 1


def _useUTF8Streams() -> None:
  # A report carries text in any shipped locale. Left to the platform, redirected
  # output on Windows is encoded with the ANSI code page: Arabic cannot be encoded at
  # all, and French comes out in an encoding the report does not declare.
  for stream in (sys.stdout, sys.stderr):
    if isinstance(stream, io.TextIOWrapper):
      stream.reconfigure(encoding="utf-8")


def _buildParser() -> argparse.ArgumentParser:
  parser = argparse.ArgumentParser(prog="openfurrow", description="Reproducible agricultural trial management.",
                                   epilog=f"In place of a database, {storeWord} is the store that OPENFURROW_STORE names in the environment.")
  parser.add_argument("--version", action="version", version=f"openfurrow {softwareVersion} (schema {schemaVersion}, store {storeVersion})")
  sub = parser.add_subparsers(dest="command")

  initParser = sub.add_parser("init", help="create a new trial database")
  initParser.add_argument("database")
  initParser.set_defaults(handler=_commandInit)

  addSetupCommand(sub)
  addExchangeCommands(sub)
  addDesktopCommand(sub)

  addParser = sub.add_parser(
    "add", help="add a validated trial package from JSON",
    epilog="Each numeric assessment may declare 'transform' (none/sqrt/log/arcsinSqrt/logit) "
           "and 'measurementKind' in the package JSON; 'info' shows the current values.",
  )
  addParser.add_argument("database")
  addParser.add_argument("package", help="path to a trial package JSON file")
  addParser.add_argument("--place", help="the place the trial goes in, a path such as station/fungicides/wheat2025")
  addParser.set_defaults(handler=_commandAdd)

  levelsParser = sub.add_parser("levels", help="show the hierarchy's levels, set them while the store is empty, or add and take out one while it holds trials")
  levelsParser.add_argument("database")
  levelsParser.add_argument("--set", nargs="*", metavar="CODE[=NAME]",
                            help="the levels, top first; a level not built in needs a name")
  levelsParser.add_argument("--add", metavar="CODE[=NAME]", help="put a level in while the store holds trials; say above which with --above and what its place is with --place")
  levelsParser.add_argument("--above", metavar="CODE", help="the level the new one goes above; the last level when left out")
  levelsParser.add_argument("--place", metavar="CODE=NAME", help="the place at the new level that takes in what is there now")
  levelsParser.add_argument("--remove", metavar="CODE", help="take a level out; what is in its places goes to the places above, with the roles and settings it had")
  levelsParser.add_argument("--yes", action="store_true", help="do it; without this, only what --add or --remove would do is printed")
  levelsParser.set_defaults(handler=_commandLevels)

  placeParser = sub.add_parser("place", help="add, list or delete places of the hierarchy")
  placeSub = placeParser.add_subparsers(dest="placeCommand", required=True)
  placeAdd = placeSub.add_parser("add", help="add a place; its path's last code is the new place")
  placeAdd.add_argument("database")
  placeAdd.add_argument("path")
  placeAdd.add_argument("name")
  placeAdd.set_defaults(handler=_commandPlaceAdd)
  placeList = placeSub.add_parser("list", help="list the places")
  placeList.add_argument("database")
  placeList.set_defaults(handler=_commandPlaceList)
  placeDelete = placeSub.add_parser("delete", help="delete an empty place")
  placeDelete.add_argument("database")
  placeDelete.add_argument("path")
  placeDelete.set_defaults(handler=_commandPlaceDelete)

  moveParser = sub.add_parser("move", help="put a trial in another place")
  moveParser.add_argument("database")
  moveParser.add_argument("trialCode")
  moveParser.add_argument("place")
  moveParser.set_defaults(handler=_commandMove)

  handOverParser = sub.add_parser("hand-over", help="name who answers for a trial, or hand every trial of one person to another")
  handOverParser.add_argument("database")
  handOverParser.add_argument("to", help="the user name of the one who answers from now on")
  handOverWhat = handOverParser.add_mutually_exclusive_group(required=True)
  handOverWhat.add_argument("--trial", dest="trialCode", help="this trial")
  handOverWhat.add_argument("--all-of", dest="fromUserName", metavar="USER", help="every trial this person answers for")
  handOverParser.add_argument("--role", dest="roleCode", help="give them this role on each trial, e.g. trialManager")
  handOverParser.add_argument("--note", default="", help="why, for the audit log")
  handOverParser.set_defaults(handler=_commandHandOver)

  settingParser = sub.add_parser("setting", help="show, set or clear settings at a scope")
  settingSub = settingParser.add_subparsers(dest="settingCommand", required=True)
  settingShow = settingSub.add_parser("show", help="every setting's value at a scope, and where it was set")
  settingShow.add_argument("database")
  settingShow.add_argument("scope", help="'server', 'place:<path>' or 'trial:<code>'")
  settingShow.set_defaults(handler=_commandSettingShow)
  settingSet = settingSub.add_parser("set", help="set a setting at a scope")
  settingSet.add_argument("database")
  settingSet.add_argument("scope")
  settingSet.add_argument("key")
  settingSet.add_argument("value", help="read as JSON when it parses, otherwise as text")
  settingSet.set_defaults(handler=_commandSettingSet)
  settingClear = settingSub.add_parser("clear", help="remove a setting's value at a scope")
  settingClear.add_argument("database")
  settingClear.add_argument("scope")
  settingClear.add_argument("key")
  settingClear.set_defaults(handler=_commandSettingClear)

  listParser = sub.add_parser("list", help="list trials in the database")
  listParser.add_argument("database")
  listParser.set_defaults(handler=_commandList)

  infoParser = sub.add_parser("info", help="show a trial summary")
  infoParser.add_argument("database")
  infoParser.add_argument("trialCode")
  infoParser.set_defaults(handler=_commandInfo)

  randomizeParser = sub.add_parser("randomize", help="print the recorded layout of a trial")
  randomizeParser.add_argument("database")
  randomizeParser.add_argument("trialCode")
  randomizeParser.set_defaults(handler=_commandRandomize)

  importParser = sub.add_parser("import", help="import observations from a CSV file")
  importParser.add_argument("database")
  importParser.add_argument("trialCode")
  importParser.add_argument("csv", help="path to an observations CSV file")
  importParser.add_argument("--config", help="path to a project config file (see examples/openfurrow.yaml)")
  importParser.set_defaults(handler=_commandImport)

  reportParser = sub.add_parser("report", help="build the trial report (AOV Means Table)")
  reportParser.add_argument("database")
  reportParser.add_argument("trialCode")
  reportParser.add_argument("--output", help="write the report to this file instead of stdout")
  reportParser.add_argument(
    "--locale", default=sourceLocale,
    help=f"locale for the report's display text and numbers (default: {sourceLocale})",
  )
  reportParser.set_defaults(handler=_commandReport)

  planParser = sub.add_parser("replications", help="how many replications a trial needs to find a difference worth finding")
  planParser.add_argument("--treatments", type=int, required=True)
  planParser.add_argument("--variation", type=float, required=True, help="the coefficient of variation to expect, in percent")
  planParser.add_argument("--difference", type=float, required=True, help="the difference worth finding, in percent of the mean")
  planParser.add_argument("--design", choices=[one.value for one in PlannedDesign], default=PlannedDesign.rcbd.value)
  planParser.add_argument("--power", type=float, default=0.8, help="the chance of finding it, 0.5 to 0.99 (default: 0.8)")
  planParser.add_argument("--alpha", type=float, default=0.05, help="the significance level (default: 0.05)")
  planParser.set_defaults(handler=_commandReplications)

  exportParser = sub.add_parser("export", help="export a trial to JSON, CSV and/or a bundle with its received files")
  exportParser.add_argument("database")
  exportParser.add_argument("trialCode")
  exportParser.add_argument("--json", dest="jsonPath", help="write the trial document to this JSON file")
  exportParser.add_argument("--csv", dest="csvPath", help="write observations to this CSV file")
  exportParser.add_argument("--bundle", dest="bundlePath",
                            help="write the trial document and its files as received to this zip file")
  exportParser.add_argument("--analysis", dest="analysisPath", help="a zip archive for R, SAS and Excel: plots, columns explained, scripts")
  exportParser.add_argument("--field-book", dest="fieldBookFolder",
                            help="write the field-import CSV and the trait file to load into Field Book, in this folder")
  exportParser.add_argument("--miappe", dest="miappePath", help="a workbook after MIAPPE 1.2, for repositories of plant phenotyping data")
  exportParser.add_argument("--xlsx", dest="workbookPath", help="an Excel workbook of the trial")
  exportParser.add_argument("--dataset", dest="datasetPath", help="a dataset to publish: tables, dictionary, methods, licence, checksums, without people's names")
  exportParser.add_argument("--creator", dest="creators", action="append", metavar="'FAMILY, GIVEN; ORCID; AFFILIATION'", help="with --dataset: whom it is by; may be repeated")
  exportParser.add_argument("--licence", choices=[licence.value for licence in Licence], default=Licence.attribution.value, help="with --dataset")
  exportParser.add_argument("--description", help="with --dataset: what it is about (default: the trial's objective)")
  exportParser.set_defaults(handler=_commandExport)

  weatherParser = sub.add_parser("import-weather", help="replace a trial's weather log from a CSV file")
  weatherParser.add_argument("database")
  weatherParser.add_argument("trialCode")
  weatherParser.add_argument("csv", help="date, then any of rainfall, irrigation, minimumTemperature, "
                              "maximumTemperature with the unit in brackets, and notes")
  weatherParser.add_argument("--config", help="path to a project config file (see examples/openfurrow.yaml)")
  weatherParser.set_defaults(handler=_commandImportWeather)

  importJsonParser = sub.add_parser("import-json", help="import a trial document from JSON into the database")
  importJsonParser.add_argument("database")
  importJsonParser.add_argument("jsonFile", help="path to a trial document JSON file")
  importJsonParser.add_argument("--place", help="the place the trial goes in")
  importJsonParser.set_defaults(handler=_commandImportJson)

  importBundleParser = sub.add_parser("import-bundle", help="import a trial bundle: the trial and its received files")
  importBundleParser.add_argument("database")
  importBundleParser.add_argument("bundleFile", help="path to a bundle written by 'export --bundle'")
  importBundleParser.add_argument("--place", help="the place the trial goes in")
  importBundleParser.add_argument("--config", help="path to a project config file (see examples/openfurrow.yaml)")
  importBundleParser.set_defaults(handler=_commandImportBundle)

  receivedParser = sub.add_parser("received", help="the files a trial's imports received: list, download")
  receivedSub = receivedParser.add_subparsers(dest="receivedCommand", required=True)
  receivedList = receivedSub.add_parser("list", help="each file kept, its hash, column mapping and what it produced")
  receivedList.add_argument("database")
  receivedList.add_argument("trialCode")
  receivedList.set_defaults(handler=_commandReceivedList)
  receivedDownload = receivedSub.add_parser("download", help="write a received file's bytes exactly as they came")
  receivedDownload.add_argument("database")
  receivedDownload.add_argument("trialCode")
  receivedDownload.add_argument("fileID", type=int)
  receivedDownload.add_argument("output", help="the file to write")
  receivedDownload.set_defaults(handler=_commandReceivedDownload)

  closeParser = sub.add_parser("close", help="record the day a trial was closed; retention counts from it")
  closeParser.add_argument("database")
  closeParser.add_argument("trialCode")
  closeParser.add_argument("closedOn", help="the day, YYYY-MM-DD, today or earlier")
  closeParser.add_argument("--anyway", action="store_true",
                           help="close it even though a laboratory has not reported on a consignment")
  closeParser.set_defaults(handler=_commandClose)
  reopenParser = sub.add_parser("reopen", help="clear a trial's closed date")
  reopenParser.add_argument("database")
  reopenParser.add_argument("trialCode")
  reopenParser.set_defaults(handler=_commandReopen)

  archiveParser = sub.add_parser("archive", help="put a closed trial in the archive, saying where what belongs to it is held")
  archiveParser.add_argument("database")
  archiveParser.add_argument("trialCode")
  archiveParser.add_argument("rawDataAt", help="where the raw data of the trial is held")
  archiveParser.add_argument("--report", default="", help="where the final report is held")
  archiveParser.add_argument("--also-held", dest="alsoHeld", default="", help="what else is held with it, such as specimens")
  archiveParser.set_defaults(handler=_commandArchive)
  unarchiveParser = sub.add_parser("unarchive", help="take a trial out of the archive, saying why")
  unarchiveParser.add_argument("database")
  unarchiveParser.add_argument("trialCode")
  unarchiveParser.add_argument("reason")
  unarchiveParser.set_defaults(handler=_commandUnarchive)
  archiveIndexParser = sub.add_parser("archive-index", help="the index of the archive, one line per trial")
  archiveIndexParser.add_argument("database")
  archiveIndexParser.set_defaults(handler=_commandArchiveIndex)

  retentionParser = sub.add_parser(
    "retention", help="what the store holds, what its retention rules let go, holds",
    epilog="A rule is the setting retention.<area>: keep, keepFor:<period> or keepUntilClosed:<period>, a period "
           "being P90D, P18M or P5Y; set one with 'setting set'.",
  )
  retentionSub = retentionParser.add_subparsers(dest="retentionCommand", required=True)
  retentionStatus = retentionSub.add_parser("status", help="each area's count, bytes, rule and where it was set; the holds")
  retentionStatus.add_argument("database")
  retentionStatus.set_defaults(handler=_commandRetentionStatus)
  retentionPreview = retentionSub.add_parser("preview", help="exactly what pruning now would remove; changes nothing")
  retentionPreview.add_argument("database")
  retentionPreview.set_defaults(handler=_commandRetentionPreview)
  retentionPrune = retentionSub.add_parser("prune", help="remove what the retention rules let go")
  retentionPrune.add_argument("database")
  retentionPrune.set_defaults(handler=_commandRetentionPrune)
  retentionHold = retentionSub.add_parser("hold", help="put a trial under a hold: nothing of it is pruned or deleted")
  retentionHold.add_argument("database")
  retentionHold.add_argument("trialCode")
  retentionHold.add_argument("reason")
  retentionHold.set_defaults(handler=_commandRetentionHold)
  retentionRelease = retentionSub.add_parser("release", help="release one of a trial's holds")
  retentionRelease.add_argument("database")
  retentionRelease.add_argument("trialCode")
  retentionRelease.add_argument("reason")
  retentionRelease.add_argument("--hold", type=int, help="which hold, by the number 'retention status' shows, when the trial is under several")
  retentionRelease.set_defaults(handler=_commandRetentionRelease)

  addDeviationCommands(sub)
  addSampleCommands(sub)
  addKeepingCommands(sub)
  addRegistryCommands(sub)
  addRecordCommands(sub)
  addPlotNoteCommands(sub)

  verifyParser = sub.add_parser("verify", help="check a trial round-trips to the same content hash")
  verifyParser.add_argument("database")
  verifyParser.add_argument("trialCode")
  verifyParser.set_defaults(handler=_commandVerify)

  deleteParser = sub.add_parser("delete", help="delete a trial and all its data")
  deleteParser.add_argument("database")
  deleteParser.add_argument("trialCode")
  deleteParser.add_argument("--despite-rule", dest="despiteRule", metavar="REASON",
                            help="why the trial goes although a retention rule still keeps it")
  deleteParser.set_defaults(handler=_commandDelete)

  accountParser = sub.add_parser("account", help="add, list, show, change, activate or deactivate accounts")
  accountSub = accountParser.add_subparsers(dest="accountCommand", required=True)
  accountAdd = accountSub.add_parser("add", help="add an account; its password is read from standard input")
  accountAdd.add_argument("database")
  accountAdd.add_argument("userName")
  accountAdd.add_argument("displayName")
  accountAdd.add_argument("--email")
  accountAdd.add_argument("--no-password", dest="noPassword", action="store_true",
                          help="an account that signs in through an identity provider only")
  accountAdd.set_defaults(handler=_commandAccountAdd)
  accountPassword = accountSub.add_parser("password", help="set an account's password, read from standard input")
  accountPassword.add_argument("database")
  accountPassword.add_argument("userName")
  accountPassword.set_defaults(handler=_commandAccountPassword)
  accountList = accountSub.add_parser("list", help="list the accounts")
  accountList.add_argument("database")
  accountList.set_defaults(handler=_commandAccountList)
  for name, active in (("activate", True), ("deactivate", False)):
    toggle = accountSub.add_parser(name, help=f"{name} an account")
    toggle.add_argument("database")
    toggle.add_argument("userName")
    toggle.set_defaults(handler=_commandAccountActive, active=active)
  accountShow = accountSub.add_parser("show", help="one account in full: its identities, groups, roles and API tokens")
  accountShow.add_argument("database")
  accountShow.add_argument("userName")
  accountShow.set_defaults(handler=_commandAccountShow)
  accountSet = accountSub.add_parser("set", help="change an account's display name, its e-mail, or both")
  accountSet.add_argument("database")
  accountSet.add_argument("userName")
  accountSet.add_argument("--display-name", dest="displayName")
  accountEmail = accountSet.add_mutually_exclusive_group()
  accountEmail.add_argument("--email")
  accountEmail.add_argument("--no-email", dest="noEmail", action="store_true", help="the account has no e-mail")
  accountSet.set_defaults(handler=_commandAccountSet)
  accountLanguage = accountSub.add_parser("language", help="set the language of an account's pages, or clear it")
  accountLanguage.add_argument("database")
  accountLanguage.add_argument("userName")
  accountLanguage.add_argument("locale", nargs="?", help="a locale such as fr; left out, the account has no preference")
  accountLanguage.set_defaults(handler=_commandAccountLanguage)

  tokenParser = sub.add_parser("token", help="an account's API tokens: list them, revoke one")
  tokenSub = tokenParser.add_subparsers(dest="tokenCommand", required=True)
  tokenList = tokenSub.add_parser("list", help="an account's API tokens by name, made and expiring when; never a token")
  tokenList.add_argument("database")
  tokenList.add_argument("userName")
  tokenList.set_defaults(handler=_commandTokenList)
  tokenRevoke = tokenSub.add_parser("revoke", help="end one of an account's API tokens, by its name")
  tokenRevoke.add_argument("database")
  tokenRevoke.add_argument("userName")
  tokenRevoke.add_argument("name")
  tokenRevoke.set_defaults(handler=_commandTokenRevoke)

  groupParser = sub.add_parser("group", help="add and delete groups, and change their members")
  groupSub = groupParser.add_subparsers(dest="groupCommand", required=True)
  groupAdd = groupSub.add_parser("add", help="add a group")
  groupAdd.add_argument("database")
  groupAdd.add_argument("name")
  groupAdd.set_defaults(handler=_commandGroupAdd)
  groupMember = groupSub.add_parser("member", help="put an account in a group, or take it out with --remove")
  groupMember.add_argument("database")
  groupMember.add_argument("group")
  groupMember.add_argument("userName")
  groupMember.add_argument("--remove", action="store_true")
  groupMember.set_defaults(handler=_commandGroupMember)
  groupList = groupSub.add_parser("list", help="list the groups and their members")
  groupList.add_argument("database")
  groupList.set_defaults(handler=_commandGroupList)
  groupDelete = groupSub.add_parser("delete", help="delete a group, its memberships and the roles given to it")
  groupDelete.add_argument("database")
  groupDelete.add_argument("name")
  groupDelete.set_defaults(handler=_commandGroupDelete)

  providerParser = sub.add_parser("provider", help="identity providers: sign-in and provisioning")
  providerSub = providerParser.add_subparsers(dest="providerCommand", required=True)
  providerAdd = providerSub.add_parser("add", help="add a provider from a JSON file of its settings")
  providerAdd.add_argument("database")
  providerAdd.add_argument("name")
  providerAdd.add_argument("kind", choices=[kind.value for kind in ProviderKind])
  providerAdd.add_argument("settingsFile")
  providerAdd.set_defaults(handler=_commandProviderAdd)
  providerList = providerSub.add_parser("list", help="list the providers")
  providerList.add_argument("database")
  providerList.set_defaults(handler=_commandProviderList)
  for name, enabled in (("enable", True), ("disable", False)):
    toggle = providerSub.add_parser(name, help=f"{name} a provider")
    toggle.add_argument("database")
    toggle.add_argument("name")
    toggle.set_defaults(handler=_commandProviderEnabled, enabled=enabled)
  providerToken = providerSub.add_parser("token", help="a new bearer token for a SCIM provider, shown once")
  providerToken.add_argument("database")
  providerToken.add_argument("name")
  providerToken.set_defaults(handler=_commandProviderToken)
  providerLink = providerSub.add_parser("link", help="link a provider's identity (its subject) to an account")
  providerLink.add_argument("database")
  providerLink.add_argument("name")
  providerLink.add_argument("subject")
  providerLink.add_argument("userName")
  providerLink.set_defaults(handler=_commandProviderLink)
  providerUnlink = providerSub.add_parser("unlink", help="take away the link from a provider's identity to its account")
  providerUnlink.add_argument("database")
  providerUnlink.add_argument("name")
  providerUnlink.add_argument("subject")
  providerUnlink.set_defaults(handler=_commandProviderUnlink)
  providerShow = providerSub.add_parser("show", help="one provider, and what it keeps here")
  providerShow.add_argument("database")
  providerShow.add_argument("name")
  providerShow.set_defaults(handler=_commandProviderShow)
  providerSettings = providerSub.add_parser("settings", help="a provider's settings as JSON, as 'set' takes them")
  providerSettings.add_argument("database")
  providerSettings.add_argument("name")
  providerSettings.set_defaults(handler=_commandProviderSettings)
  providerSet = providerSub.add_parser("set", help="replace a provider's settings from a JSON file, checked as at 'add'")
  providerSet.add_argument("database")
  providerSet.add_argument("name")
  providerSet.add_argument("settingsFile")
  providerSet.set_defaults(handler=_commandProviderSet)
  providerRemove = providerSub.add_parser(
    "remove", help="remove a provider with its links, mirrored groups, provisioned records, sessions and tasks")
  providerRemove.add_argument("database")
  providerRemove.add_argument("name")
  providerRemove.set_defaults(handler=_commandProviderRemove)
  providerMetadata = providerSub.add_parser(
    "metadata", help="what a SAML identity provider or a federation registers for this service")
  providerMetadata.add_argument("database")
  providerMetadata.add_argument("name")
  providerMetadata.set_defaults(handler=_commandProviderMetadata)

  workloadParser = sub.add_parser(
    "workload", help="trusted workloads: CI and cloud jobs that prove what they are with their platform's token "
                     "",
    epilog="A rule's roles are given with 'role assign ... --workload <name>'. Every token must name the audience "
           "in the server setting identity.workloadAudience.",
  )
  workloadSub = workloadParser.add_subparsers(dest="workloadCommand", required=True)
  workloadAdd = workloadSub.add_parser("add", help="trust the jobs whose tokens an issuer signs with exactly these claims")
  workloadAdd.add_argument("database")
  workloadAdd.add_argument("name")
  workloadAdd.add_argument("issuer", help=f"{' or '.join(namedIssuers)}, or the https address of an OpenID Connect issuer")
  workloadAdd.add_argument("claims", nargs="+", metavar="CLAIM=VALUE",
                           help="a claim every token must carry with exactly this value, such as repository_id=123456")
  workloadAdd.add_argument("--certificate-authority", dest="certificateAuthority", metavar="FILE",
                           help="a PEM file of the certificate authority of an issuer that has one of its own")
  workloadAdd.set_defaults(handler=_commandWorkloadAdd)
  workloadList = workloadSub.add_parser("list", help="list the workload rules")
  workloadList.add_argument("database")
  workloadList.set_defaults(handler=_commandWorkloadList)
  workloadShow = workloadSub.add_parser("show", help="one rule in full, with the roles given to it")
  workloadShow.add_argument("database")
  workloadShow.add_argument("name")
  workloadShow.set_defaults(handler=_commandWorkloadShow)
  for name, enabled in (("enable", True), ("disable", False)):
    toggle = workloadSub.add_parser(name, help=f"{name} a workload rule")
    toggle.add_argument("database")
    toggle.add_argument("name")
    toggle.set_defaults(handler=_commandWorkloadEnabled, enabled=enabled)
  workloadRemove = workloadSub.add_parser("remove", help="remove a workload rule and the roles given to it")
  workloadRemove.add_argument("database")
  workloadRemove.add_argument("name")
  workloadRemove.set_defaults(handler=_commandWorkloadRemove)

  roleParser = sub.add_parser("role", help="define roles and give them at a scope")
  roleSub = roleParser.add_subparsers(dest="roleCommand", required=True)
  roleList = roleSub.add_parser("list", help="the roles and their permissions")
  roleList.add_argument("database")
  roleList.set_defaults(handler=_commandRoleList)
  roleDefine = roleSub.add_parser("define", help="define or redefine a custom role")
  roleDefine.add_argument("database")
  roleDefine.add_argument("roleCode")
  roleDefine.add_argument("name")
  roleDefine.add_argument("permissions", nargs="+")
  roleDefine.set_defaults(handler=_commandRoleDefine)
  for name, given in (("assign", True), ("unassign", False)):
    assign = roleSub.add_parser(name, help=f"{name} a role to an account, a group or a workload rule at a scope")
    assign.add_argument("database")
    assign.add_argument("roleCode")
    assign.add_argument("scope", help="'server', 'place:<path>' or 'trial:<code>'")
    who = assign.add_mutually_exclusive_group(required=True)
    who.add_argument("--user", dest="userName")
    who.add_argument("--group", dest="groupName")
    who.add_argument("--workload", dest="ruleName", help="a workload rule's name")
    assign.set_defaults(handler=_commandRoleAssign, given=given)
  roleAssignments = roleSub.add_parser("assignments", help="every role given, to whom and where")
  roleAssignments.add_argument("database")
  roleAssignments.add_argument("--scope", default="server",
                               help="only the roles given at 'place:<path>' or 'trial:<code>' and inside it")
  roleAssignments.set_defaults(handler=_commandRoleAssignments)
  roleDelete = roleSub.add_parser("delete", help="delete a custom role nobody holds")
  roleDelete.add_argument("database")
  roleDelete.add_argument("roleCode")
  roleDelete.set_defaults(handler=_commandRoleDelete)

  auditParser = sub.add_parser("audit", help="the latest changes, who made them and from where")
  auditParser.add_argument("database")
  auditParser.add_argument("--scope", default="server", help="'server' (everything), 'place:<path>' or 'trial:<code>'")
  auditParser.add_argument("--limit", type=int, default=50)
  auditParser.add_argument("--actor", help="only what this account, task or workload rule did; or 'operator', 'everyone'")
  auditParser.add_argument("--action", help="only this action, or the actions that begin so, such as 'role.'")
  auditParser.add_argument("--since", help="only from this day on, YYYY-MM-DD (UTC)")
  auditParser.add_argument("--until", help="only up to and with this day, YYYY-MM-DD (UTC)")
  auditParser.add_argument("--before", type=int, metavar="EVENT", help="only the events older than this event number")
  auditParser.set_defaults(handler=_commandAudit)

  schedulerParser = sub.add_parser("scheduler", help="run the scheduler beside the web server")
  schedulerParser.add_argument("database")
  schedulerParser.add_argument("--poll-seconds", dest="pollSeconds", type=float, default=2.0,
                               help="how often it looks for due tasks and requested runs (default 2)")
  schedulerParser.set_defaults(handler=_commandScheduler)

  taskParser = sub.add_parser("task", help="scheduled tasks: kinds, add, list, show, change, enable, disable, run, "
                                           "runs, delete")
  taskSub = taskParser.add_subparsers(dest="taskCommand", required=True)
  taskList = taskSub.add_parser("list", help="every task, its schedule, next run and last outcome")
  taskList.add_argument("database")
  taskList.set_defaults(handler=_commandTaskList)
  taskShow = taskSub.add_parser("show", help="one task in full")
  taskShow.add_argument("database")
  taskShow.add_argument("name")
  taskShow.set_defaults(handler=_commandTaskShow)
  taskSet = taskSub.add_parser("set", help="change a task's schedule or time limit")
  taskSet.add_argument("database")
  taskSet.add_argument("name")
  taskSet.add_argument("--schedule", help="a five-field cron expression, read in the setting tasks.timeZone")
  taskSet.add_argument("--time-limit", dest="timeLimit", help="how long a run may take: 90s, 15m or 2h")
  taskSet.set_defaults(handler=_commandTaskSet)
  for name, enabled in (("enable", True), ("disable", False)):
    toggle = taskSub.add_parser(name, help=f"{name} a task's schedule")
    toggle.add_argument("database")
    toggle.add_argument("name")
    toggle.set_defaults(handler=_commandTaskEnabled, enabled=enabled)
  taskRun = taskSub.add_parser("run", help="request a run now; a running scheduler starts it")
  taskRun.add_argument("database")
  taskRun.add_argument("name")
  taskRun.set_defaults(handler=_commandTaskRun)
  taskRuns = taskSub.add_parser("runs", help="a task's runs, newest first")
  taskRuns.add_argument("database")
  taskRuns.add_argument("name")
  taskRuns.add_argument("--limit", type=int, default=20)
  taskRuns.add_argument("--output", action="store_true", help="print each run's output too")
  taskRuns.set_defaults(handler=_commandTaskRuns)
  taskFile = taskSub.add_parser("file", help="write a file a run made, such as a report, by the number 'runs' prints")
  taskFile.add_argument("database")
  taskFile.add_argument("fileID", type=int)
  taskFile.add_argument("--output", required=True, help="where to write it")
  taskFile.set_defaults(handler=_commandTaskFile)
  taskKinds = taskSub.add_parser("kinds", help="the kinds a task can be of, with the parameters each takes")
  taskKinds.add_argument("database")
  taskKinds.set_defaults(handler=_commandTaskKinds)
  taskAdd = taskSub.add_parser("add", help="add a task of a kind, with the kind's schedule and time limit")
  taskAdd.add_argument("database")
  taskAdd.add_argument("name")
  taskAdd.add_argument("kind")
  taskAdd.add_argument("parameters", nargs="*", metavar="PARAMETER=VALUE",
                       help="a parameter of the kind; the value is read as JSON when it parses, otherwise as text")
  taskAdd.set_defaults(handler=_commandTaskAdd)
  taskDelete = taskSub.add_parser("delete", help="delete a task and its runs, unless a feature keeps it or a run is "
                                                 "under way")
  taskDelete.add_argument("database")
  taskDelete.add_argument("name")
  taskDelete.set_defaults(handler=_commandTaskDelete)

  serveParser = sub.add_parser("serve", help="run the HTTP service over a trial database")
  serveParser.add_argument("database")
  serveParser.add_argument("--config", help="path to a project config file (see examples/openfurrow.yaml)")
  serveParser.add_argument("--host", help="bind address (overrides config; default from config)")
  serveParser.add_argument("--port", type=int, help="bind port (overrides config)")
  serveParser.set_defaults(handler=_commandServe)

  serviceParser = sub.add_parser(
    "service", help="the web server and the scheduler as operating-system services",
    epilog="A deployment is two services on one store: openfurrow-web and openfurrow-scheduler, with -<suffix> "
           "after each name when a suffix is given. Installing, uninstalling, starting and stopping need an "
           "elevated shell.",
  )
  serviceSub = serviceParser.add_subparsers(dest="serviceCommand", required=True)
  serviceInstall = serviceSub.add_parser("install", help="install both services on a store, to start with the machine")
  serviceInstall.add_argument("database", help="the store: a file in a folder of its own, or a PostgreSQL URL that "
                                               "the environment file also holds as OPENFURROW_STORE")
  serviceInstall.add_argument("--host", help="the address the web server listens on (default 127.0.0.1)")
  serviceInstall.add_argument("--port", type=int, help="the port the web server listens on (default 8420)")
  serviceInstall.add_argument("--suffix", help="set this deployment's services apart from another's on this machine")
  serviceInstall.add_argument("--environment-file", dest="environmentFile",
                              help="a file of NAME=value lines the services take their environment from: "
                                   "identity providers' secrets and the like")
  serviceInstall.add_argument("--config", dest="configFile",
                              help="a project config file whose service section says how to serve: HTTPS, the public address, limits")
  serviceInstall.add_argument("--logs", help="the folder for the services' logs (default: logs beside the store)")
  serviceInstall.set_defaults(handler=_commandServiceInstall)
  for name, handler, text in (
    ("uninstall", _commandServiceUninstall, "stop and remove both services; the store, its logs and the environment file stay"),
    ("start", _commandServiceStart, "start both services now"),
    ("stop", _commandServiceStop, "stop both services, the scheduler first; its running tasks finish or are recorded stopped"),
    ("status", _commandServiceStatus, "each service's state, and when the scheduler last checked in"),
  ):
    serviceAction = serviceSub.add_parser(name, help=text)
    serviceAction.add_argument("--suffix", help="the suffix the deployment was installed with")
    serviceAction.set_defaults(handler=handler)

  return parser


def _readPackage(path: str) -> TrialPackage:
  data = json.loads(Path(path).read_text(encoding="utf-8"))
  return TrialPackage.model_validate(data)


def _configFor(args) -> "object":
  configPath = getattr(args, "config", None)
  return loadConfig(configPath) if configPath else defaultConfig()


def _commandInit(args) -> int:
  Workspace.create(args.database, Actor.operator("cli"))
  print(f"Initialized database at {args.database}")
  return 0


def _commandAdd(args) -> int:
  package = _readPackage(args.package)
  workspace = Workspace.create(args.database, Actor.operator("cli"))
  workspace.addPackage(package, args.place)
  plots = workspace.layoutFor(package.trial.trialCode).plots
  print(
    f"Added trial '{package.trial.trialCode}' "
    f"({len(package.treatments)} treatments, {len(package.ratings)} ratings, "
    f"{len(package.assessments)} assessments, {len(plots)} plots)"
  )
  return 0


def _commandLevels(args) -> int:
  workspace = Workspace.open(args.database, Actor.operator("cli"))
  if args.set is not None:
    levels = []
    for entry in args.set:
      code, _, name = entry.partition("=")
      levels.append(HierarchyLevel(levelCode=code, name=name or None))
    workspace.setHierarchyLevels(levels)
  if args.add is not None or args.remove is not None:
    if args.add is not None and args.remove is not None:
      raise StoreError("one change at a time: --add or --remove")
    if args.add is not None and "=" not in (args.place or ""):
      raise StoreError("say with --place CODE=NAME what place at the new level takes in what is there now")
    code, _, name = (args.add or "").partition("=")
    placeCode, _, placeName = (args.place or "").partition("=")
    done = workspace.reshapeLevels(args.remove if args.remove is not None else LevelAddition(
      level=HierarchyLevel(levelCode=code, name=name or None), above=args.above, placeCode=placeCode, placeName=placeName), args.yes)
    for one in done.places:
      print(f"{one.before or '-'}\t{one.after or '-'}")
    for one in done.carriedDown:
      print(f"carried down: {one}")
    print(f"{done.trials} trials get another place" + ("" if args.yes else "; nothing has changed yet: say --yes to do it"))
  for level in workspace.hierarchyLevels():
    print(level.levelCode if level.name is None else f"{level.levelCode}\t{level.name}")
  print("trial")
  return 0


def _commandPlaceAdd(args) -> int:
  parent, _, code = args.path.rpartition("/")
  place = Workspace.open(args.database, Actor.operator("cli")).addPlace(parent or None, code, args.name)
  print(f"Added {place.levelCode} '{place.path}'")
  return 0


def _commandPlaceList(args) -> int:
  places = Workspace.open(args.database, Actor.operator("cli")).places()
  if not places:
    print("(no places)")
  for place in places:
    print(f"{place.path}\t{place.levelCode}\t{place.name}")
  return 0


def _commandPlaceDelete(args) -> int:
  Workspace.open(args.database, Actor.operator("cli")).deletePlace(args.path)
  print(f"Deleted place '{args.path}'")
  return 0


def _commandMove(args) -> int:
  Workspace.open(args.database, Actor.operator("cli")).moveTrial(args.trialCode, args.place)
  print(f"Moved trial '{args.trialCode}' to '{args.place}'")
  return 0


def _commandHandOver(args) -> int:
  workspace = Workspace.open(args.database, Actor.operator("cli"))
  handed = ([workspace.handOver(args.trialCode, args.to, args.note, args.roleCode)] if args.trialCode is not None
            else workspace.handOverAll(args.fromUserName, args.to, args.note, args.roleCode))
  for one in handed:
    print(f"{one.trialCode}\t{one.previous or '-'}\t{one.responsible}")
  print(f"{len(handed)} trials handed over")
  return 0


def _settingValue(text: str):
  try:
    return json.loads(text)
  except json.JSONDecodeError:
    return text


def _commandSettingShow(args) -> int:
  from openfurrow.settings import jsonValue
  for setting in Workspace.open(args.database, Actor.operator("cli")).effectiveSettings(args.scope):
    print(f"{setting.key}\t{json.dumps(jsonValue(setting.key, setting.value))}\t{setting.source}")
  return 0


def _commandSettingSet(args) -> int:
  Workspace.open(args.database, Actor.operator("cli")).setSetting(args.scope, args.key, _settingValue(args.value))
  print(f"Set {args.key} at {args.scope}")
  return 0


def _commandSettingClear(args) -> int:
  Workspace.open(args.database, Actor.operator("cli")).clearSetting(args.scope, args.key)
  print(f"Cleared {args.key} at {args.scope}")
  return 0


def _operator(database: str) -> Workspace:
  return Workspace.open(database, Actor.operator("cli"))


def _importer(args, create: bool = False) -> Workspace:
  """The operator's workspace for a command that reads a file, taking files up to the configuration's limit."""
  start = Workspace.create if create else Workspace.open
  return start(args.database, Actor.operator("cli"), maximumFileBytes=_configFor(args).service.maxUploadBytes)


def _commandAccountAdd(args) -> int:
  password = None if args.noPassword else passwordFromInput()
  account = _operator(args.database).createAccount(args.userName, args.displayName, args.email, password)
  print(f"Added account '{account.userName}'")
  return 0


def _commandAccountPassword(args) -> int:
  _operator(args.database).setPassword(args.userName, passwordFromInput())
  print(f"Set the password of '{args.userName}'")
  return 0


def _commandAccountList(args) -> int:
  for account in _operator(args.database).accounts():
    print(f"{account.userName}\t{account.displayName}\t{'active' if account.active else 'inactive'}")
  return 0


def _commandAccountActive(args) -> int:
  _operator(args.database).setAccountActive(args.userName, args.active)
  print(f"{'Activated' if args.active else 'Deactivated'} '{args.userName}'")
  return 0


def _commandProviderAdd(args) -> int:
  settings = json.loads(Path(args.settingsFile).read_text(encoding="utf-8"))
  _operator(args.database).addProvider(Provider.of(args.name, args.kind, settings))
  print(f"Added {args.kind} provider '{args.name}'")
  return 0


def _commandProviderList(args) -> int:
  for provider in _operator(args.database).providers():
    print(f"{provider.name}\t{provider.kind.value}\t{'enabled' if provider.enabled else 'disabled'}")
  return 0


def _commandProviderEnabled(args) -> int:
  _operator(args.database).setProviderEnabled(args.name, args.enabled)
  print(f"{'Enabled' if args.enabled else 'Disabled'} '{args.name}'")
  return 0


def _commandProviderToken(args) -> int:
  print(_operator(args.database).issueProvisioningToken(args.name))
  return 0


def _commandProviderLink(args) -> int:
  _operator(args.database).linkIdentity(args.name, args.subject, args.userName)
  print(f"Linked {args.name} identity '{args.subject}' to '{args.userName}'")
  return 0


def _commandGroupAdd(args) -> int:
  _operator(args.database).createGroup(args.name)
  print(f"Added group '{args.name}'")
  return 0


def _commandGroupMember(args) -> int:
  _operator(args.database).setMembership(args.group, args.userName, not args.remove)
  print(f"{'Removed' if args.remove else 'Added'} '{args.userName}' {'from' if args.remove else 'to'} '{args.group}'")
  return 0


def _commandGroupList(args) -> int:
  for group in _operator(args.database).groups():
    print(f"{group.name}\t{', '.join(group.members)}")
  return 0


def _commandRoleList(args) -> int:
  for code, role in sorted(_operator(args.database).roles().items()):
    print(f"{code}\t{'built in' if role.builtIn else role.name}\t{' '.join(sorted(p.value for p in role.permissions))}")
  return 0


def _commandRoleDefine(args) -> int:
  role = RoleDefinition(roleCode=args.roleCode, name=args.name, permissions=frozenset(Permission(p) for p in args.permissions))
  _operator(args.database).defineRole(role)
  print(f"Defined role '{args.roleCode}'")
  return 0


def _commandRoleAssign(args) -> int:
  assignment = RoleAssignment(roleCode=args.roleCode, scope=args.scope, userName=args.userName, groupName=args.groupName,
                              ruleName=args.ruleName)
  workspace = _operator(args.database)
  (workspace.assignRole if args.given else workspace.unassignRole)(assignment)
  print(f"{'Gave' if args.given else 'Took back'} '{args.roleCode}' at {args.scope}")
  return 0


def _commandRoleAssignments(args) -> int:
  for assignment in _operator(args.database).assignmentsWithin(args.scope):
    holders = (("user", assignment.userName), ("group", assignment.groupName), ("workload", assignment.ruleName))
    who = next(f"{kind} {name}" for kind, name in holders if name is not None)
    print(f"{assignment.roleCode}\t{assignment.scope}\t{who}")
  return 0


def _ruleLine(rule) -> str:
  claims = " ".join(f"{name}={value}" for name, value in sorted(rule.claims.items()))
  return f"{rule.name}\t{'enabled' if rule.enabled else 'disabled'}\t{rule.issuer}\t{claims}"


def _commandWorkloadAdd(args) -> int:
  rule = _operator(args.database).addWorkloadRule(args.name, args.issuer, claimsGiven(args.claims), args.certificateAuthority)
  print(f"Added workload rule '{rule.name}' for {rule.issuer}; it holds no role until one is given "
        f"(role assign ... --workload {rule.name})")
  return 0


def _commandWorkloadList(args) -> int:
  rules = _operator(args.database).workloadRules()
  if not rules:
    print("(no workload rules)")
  for rule in rules:
    print(_ruleLine(rule))
  return 0


def _commandWorkloadShow(args) -> int:
  rule, given = _operator(args.database).workloadRule(args.name)
  print(f"Workload rule: {rule.name}, {'enabled' if rule.enabled else 'disabled'}")
  print(f"Issuer: {rule.issuer}")
  for name, value in sorted(rule.claims.items()):
    print(f"Requires: {name}={value}")
  if rule.certificateAuthority is not None:
    print(f"Certificate authority: {rule.certificateAuthority}")
  print(f"Added: {_when(rule.createdAt)}")
  if not given:
    print("Roles: none")
  for assignment in given:
    print(f"Role: {assignment.roleCode} at {assignment.scope}")
  return 0


def _commandWorkloadEnabled(args) -> int:
  _operator(args.database).setWorkloadRuleEnabled(args.name, args.enabled)
  print(f"{'Enabled' if args.enabled else 'Disabled'} workload rule '{args.name}'")
  return 0


def _commandWorkloadRemove(args) -> int:
  _operator(args.database).removeWorkloadRule(args.name)
  print(f"Removed workload rule '{args.name}' and the roles given to it")
  return 0


def _day(text: str | None, option: str) -> datetime.datetime | None:
  if text is None:
    return None
  try:
    return datetime.datetime.combine(datetime.date.fromisoformat(text), datetime.time(), datetime.UTC)
  except ValueError:
    raise IdentityError(f"{option} '{text}' is not a day; write it YYYY-MM-DD") from None


def _commandAudit(args) -> int:
  until = _day(args.until, "--until")
  chosen = EventFilter(actor=args.actor, action=args.action, since=_day(args.since, "--since"),
                       until=None if until is None else until + datetime.timedelta(days=1), before=args.before)
  for event in _operator(args.database).auditEvents(args.scope, args.limit, chosen):
    who = event.actorName or event.actorKind
    print(f"{event.at}\t{who}\t{event.surface}\t{event.action}\t{event.scope}\t{json.dumps(event.detail, sort_keys=True)}" + ("" if event.address is None else f"\t{event.address}"))
  return 0


def _commandScheduler(args) -> int:
  from openfurrow.tasks.scheduler import Scheduler
  formatter = logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s", "%Y-%m-%dT%H:%M:%SZ")
  formatter.converter = time.gmtime
  handler = logging.StreamHandler()
  handler.setFormatter(formatter)
  logging.basicConfig(level=logging.INFO, handlers=[handler])
  scheduler = Scheduler(args.database, pollSeconds=args.pollSeconds)
  print(f"Scheduler running on {scheduler.host} (process {scheduler.processID}); Ctrl+C to stop", flush=True)
  scheduler.run()
  print("Scheduler stopped", flush=True)
  return 0


_durationUnits = {"s": 1, "m": 60, "h": 3600}


def _seconds(text: str) -> int:
  if len(text) < 2 or text[-1] not in _durationUnits or not text[:-1].isascii() or not text[:-1].isdigit():
    raise TaskError(f"'{text}' is not a duration: a whole number with s, m or h, such as 90s, 15m or 2h")
  return int(text[:-1]) * _durationUnits[text[-1]]


def _when(moment) -> str:
  return "-" if moment is None else moment.isoformat(timespec="seconds")


def _taskLine(task) -> str:
  last = task.lastRun
  outcome = "-" if last is None else f"{last.state.value} {_when(last.finishedAt or last.requestedAt)}"
  return (f"{task.name}\t{task.kind}\t{task.schedule}\t{'enabled' if task.enabled else 'disabled'}\t"
          f"next {_when(task.nextRunAt)}\tlast {outcome}")


def _commandTaskList(args) -> int:
  tasks = _operator(args.database).tasks()
  if not tasks:
    print("(no tasks)")
  for task in tasks:
    print(_taskLine(task))
  return 0


def _commandTaskShow(args) -> int:
  workspace = _operator(args.database)
  task = workspace.task(args.name)
  schedulers = workspace.schedulers()
  print(f"Task: {task.name}")
  print(f"Kind: {task.kind}  parameters {json.dumps(task.parameters, sort_keys=True)}")
  print(f"Schedule: {task.schedule} ({task.timeZone}), {'enabled' if task.enabled else 'disabled'}")
  print(f"Next run: {_when(task.nextRunAt)}")
  print(f"Time limit: {task.timeLimitSeconds} seconds")
  if task.ownerProvider is not None:
    print(f"Kept for the identity provider '{task.ownerProvider}'")
  if task.ownerFeature is not None:
    print(f"Kept for the store's own {task.ownerFeature}")
  if task.lastRun is not None:
    print(f"Last run: {task.lastRun.runID} {task.lastRun.state.value} {_when(task.lastRun.finishedAt)} "
          f"{task.lastRun.summary or ''}".rstrip())
  for line in _schedulerLines(schedulers):
    print(line)
  return 0


def _schedulerLines(schedulers) -> list[str]:
  """A line for each scheduler that checks in."""
  if not schedulers:
    return ["Scheduler: never checked in"]
  lines = []
  for scheduler in schedulers:
    line = (f"Scheduler: last checked in {_when(scheduler.lastSeenAt)} from {scheduler.host} (process "
            f"{scheduler.processID}); last complete poll {_when(scheduler.lastSucceededAt)}")
    if scheduler.lastFailedAt is not None:
      line += f"; last database error {_when(scheduler.lastFailedAt)}: {scheduler.lastFailure}"
    lines.append(line)
  return lines


def _commandTaskSet(args) -> int:
  limit = None if args.timeLimit is None else _seconds(args.timeLimit)
  task = _operator(args.database).setTask(args.name, args.schedule, limit)
  print(f"Task '{task.name}': {task.schedule} ({task.timeZone}), time limit {task.timeLimitSeconds} seconds, "
        f"next run {_when(task.nextRunAt)}")
  return 0


def _commandTaskEnabled(args) -> int:
  task = _operator(args.database).setTaskEnabled(args.name, args.enabled)
  print(f"{'Enabled' if args.enabled else 'Disabled'} '{task.name}'; next run {_when(task.nextRunAt)}")
  return 0


def _commandTaskRun(args) -> int:
  runID = _operator(args.database).runTaskNow(args.name)
  print(f"Requested run {runID} of '{args.name}'")
  return 0


def _commandTaskRuns(args) -> int:
  runs = _operator(args.database).taskRuns(args.name, args.limit)
  if not runs:
    print("(no runs)")
  for run in runs:
    print(f"{run.runID}\t{run.state.value}\t{run.requestedBy}\trequested {_when(run.requestedAt)}\t"
          f"started {_when(run.startedAt)}\tfinished {_when(run.finishedAt)}\t{run.summary or ''}")
    for file in run.files:
      print(f"  file {file.fileID}\t{file.fileName}\t{file.sizeBytes} bytes")
    if args.output and run.output:
      print(run.output.rstrip("\n"))
  return 0


def _accountNamed(workspace: Workspace, userName: str):
  found = [account for account in workspace.accounts() if account.userName == foldedUserName(userName)]
  if not found:
    raise IdentityError(f"no account '{userName}'")
  return found[0]


def _commandAccountShow(args) -> int:
  workspace = _operator(args.database)
  account = _accountNamed(workspace, args.userName)
  print(f"Account: {account.userName} ({account.displayName}), {'active' if account.active else 'inactive'}")
  print(f"E-mail: {account.email or '-'}")
  print(f"Language: {account.locale or '-'}")
  for identity in workspace.linkedIdentities(account.userName):
    print(f"Identity: {identity.providerName} {identity.subject}")
  memberOf = [group.name for group in workspace.groups() if account.userName in group.members]
  for name in memberOf:
    print(f"Group: {name}")
  for assignment in workspace.assignments():
    if assignment.userName == account.userName:
      print(f"Role: {assignment.roleCode} at {assignment.scope}")
    elif assignment.groupName in memberOf:
      print(f"Role: {assignment.roleCode} at {assignment.scope} through group {assignment.groupName}")
  for token in workspace.apiTokens(account.userName):
    print(_tokenLine(token))
  return 0


def _commandAccountSet(args) -> int:
  if args.displayName is None and args.email is None and not args.noEmail:
    raise IdentityError("name what to change: --display-name, --email or --no-email")
  workspace = _operator(args.database)
  current = _accountNamed(workspace, args.userName)
  displayName = current.displayName if args.displayName is None else args.displayName
  email = None if args.noEmail else current.email if args.email is None else args.email
  account = workspace.setAccountDetails(args.userName, displayName, email)
  print(f"Account '{account.userName}': {account.displayName}, e-mail {account.email or '-'}")
  return 0


def _commandAccountLanguage(args) -> int:
  _operator(args.database).setPreferredLocale(args.userName, args.locale)
  print(f"The pages of '{args.userName}' are in {args.locale}" if args.locale is not None
        else f"'{args.userName}' has no preferred language")
  return 0


def _tokenLine(token) -> str:
  return f"API token: {token.name}\tmade {_when(token.createdAt)}\texpires {_when(token.expiresAt)}"


def _commandTokenList(args) -> int:
  tokens = _operator(args.database).apiTokens(args.userName)
  if not tokens:
    print("(no API tokens)")
  for token in tokens:
    print(_tokenLine(token))
  return 0


def _commandTokenRevoke(args) -> int:
  _operator(args.database).revokeAPIToken(args.userName, args.name)
  print(f"Revoked the API token '{args.name}' of '{args.userName}'")
  return 0


def _commandGroupDelete(args) -> int:
  _operator(args.database).deleteGroup(args.name)
  print(f"Deleted group '{args.name}' and the roles given to it")
  return 0


def _commandRoleDelete(args) -> int:
  _operator(args.database).deleteRole(args.roleCode)
  print(f"Deleted role '{args.roleCode}'")
  return 0


def _providerNamed(workspace: Workspace, name: str):
  found = [provider for provider in workspace.providers() if provider.name == name]
  if not found:
    raise IdentityError(f"no identity provider '{name}'")
  return found[0]


def _holdingLines(holdings) -> list[str]:
  """What a provider keeps here, a line for each kind of thing and for each group it mirrors."""
  lines = [f"Linked identities: {holdings.linkedIdentities}",
           f"Provisioned: {holdings.provisionedUsers} users, {holdings.provisionedGroups} groups",
           f"Sessions: {holdings.sessions}", f"Sign-ins waiting: {holdings.pendingSignIns}",
           f"Institutions in its discovery list: {holdings.discoveredInstitutions}"]
  for group in holdings.mirroredGroups:
    roles = ", ".join(f"{role['roleCode']} at {role['scope']}" for role in group.roles) or "no roles"
    lines.append(f"Mirrored group: {group.name}\t{group.members} members\t{roles}")
  lines += [f"Task: {name}" for name in holdings.tasks]
  return lines


def _commandProviderShow(args) -> int:
  workspace = _operator(args.database)
  provider = _providerNamed(workspace, args.name)
  print(f"Provider: {provider.name} ({provider.kind.value}), {'enabled' if provider.enabled else 'disabled'}")
  for line in _holdingLines(workspace.providerHoldings(provider.name)):
    print(line)
  return 0


def _commandProviderSettings(args) -> int:
  provider = _providerNamed(_operator(args.database), args.name)
  print(json.dumps(provider.settings.model_dump(mode="json"), indent=2, sort_keys=True, ensure_ascii=False))
  return 0


def _commandProviderSet(args) -> int:
  settings = json.loads(Path(args.settingsFile).read_text(encoding="utf-8"))
  provider = _operator(args.database).setProviderSettings(args.name, settings)
  print(f"Changed the settings of {provider.kind.value} provider '{provider.name}'")
  return 0


def _commandProviderRemove(args) -> int:
  gone = _operator(args.database).removeProvider(args.name)
  print(f"Removed provider '{args.name}'; with it went:")
  for line in _holdingLines(gone):
    print(line)
  return 0


def _commandProviderUnlink(args) -> int:
  _operator(args.database).unlinkIdentity(args.name, args.subject)
  print(f"Unlinked {args.name} identity '{args.subject}'")
  return 0


def _commandProviderMetadata(args) -> int:
  print(_operator(args.database).samlMetadata(args.name).decode("utf-8"))
  return 0


def _commandTaskFile(args) -> int:
  file, content = _operator(args.database).runFile(args.fileID)
  Path(args.output).write_bytes(content)
  print(f"wrote {file.fileName} ({file.sizeBytes} bytes) to {args.output}")
  return 0


def _commandTaskKinds(args) -> int:
  for kind in _operator(args.database).taskKinds():
    parameters = " ".join(name if field.is_required() else f"[{name}]" for name, field in kind.parameters.model_fields.items())
    print(f"{kind.name}\t{kind.defaultSchedule}\t{kind.defaultTimeLimitSeconds} seconds\t{parameters or '-'}")
  return 0


def _commandTaskAdd(args) -> int:
  parameters = {}
  for pair in args.parameters:
    name, separator, value = pair.partition("=")
    if not separator or not name or name in parameters:
      raise TaskError(f"'{pair}' is not a parameter: write each once, as PARAMETER=VALUE")
    parameters[name] = _settingValue(value)
  task = _operator(args.database).createTask(args.name, args.kind, parameters)
  print(f"Added task '{task.name}' of kind {task.kind}: {task.schedule} ({task.timeZone}), time limit "
        f"{task.timeLimitSeconds} seconds, next run {_when(task.nextRunAt)}")
  return 0


def _commandTaskDelete(args) -> int:
  _operator(args.database).deleteTask(args.name)
  print(f"Deleted task '{args.name}' and its runs")
  return 0


def _commandList(args) -> int:
  trials = Workspace.open(args.database, Actor.operator("cli")).listTrials()
  if not trials:
    print("(no trials)")
  for trialCode, title in trials:
    print(f"{trialCode}\t{title}")
  return 0


def _commandInfo(args) -> int:
  workspace = Workspace.open(args.database, Actor.operator("cli"))
  package = workspace.loadPackage(args.trialCode)
  observations = workspace.loadObservations(args.trialCode)
  trial = package.trial
  print(f"Trial: {trial.trialCode} - {trial.title}")
  print(f"Crop: {trial.crop}   Season: {trial.season}   Site: {trial.site}")
  print(
    f"Design: {package.design.designType.value}, {package.design.replications} blocks, "
    f"{len(package.treatments)} treatments, {len(workspace.layoutFor(args.trialCode).plots)} plots"
  )
  print(f"Layout: {_layoutOrigin(package.design)}")
  if package.planting is not None:
    print(f"Planting: {_recordedFacts(package.planting)}")
  if package.soil is not None:
    print(f"Soil: {_recordedFacts(package.soil)}")
  if package.weather:
    print(f"Weather: {len(package.weather)} days, {package.weather[0].date} to {package.weather[-1].date}")
  if package.targets:
    print("Targets:")
    for target in package.targets:
      eppo = f"  eppo={target.eppoCode}" if target.eppoCode else ""
      print(f"  {target.targetCode}  {target.kind.value}  {target.name}{eppo}")
  print("Treatments:")
  for treatment in package.treatments:
    print(f"  {_treatmentLine(treatment)}")
  if package.applications:
    print("Applications:")
    for application in package.applications:
      print(f"  {_applicationLine(application)}")
  print("Ratings:")
  for rating in package.ratings:
    print(f"  {_ratingLine(rating)}")
  print("Assessments:")
  for assessment in package.assessments:
    print(f"  {_assessmentLine(package, assessment)}")
  print(f"Observations: {len(observations)}")
  deviations = deviationLines(workspace, args.trialCode)
  if deviations:
    print("Deviations:")
    for line in deviations:
      print(f"  {line}")
  notes = plotNoteLines(workspace, args.trialCode)
  if notes:
    print("Notes from the field:")
    for line in notes:
      print(f"  {line}")
  samples = sampleLines(workspace, args.trialCode)
  if samples:
    print("Samples:")
    for line in samples:
      print(f"  {line}")
  print(f"Content hash: {workspace.contentHashFor(args.trialCode)}")
  return 0


def _recordedFacts(block) -> str:
  """The names of the facts a planting or soil block records, in schema order."""
  return ", ".join(name for name in type(block).model_fields if getattr(block, name) is not None)


def _layoutOrigin(design) -> str:
  """How the recorded layout came to be: the method and its seed, or 'imported'."""
  if design.randomizationSeed is None:
    return design.randomizationMethod.value
  origin = f"{design.randomizationMethod.value}, seed {design.randomizationSeed}"
  if design.firstBlockInTreatmentOrder:
    origin += ", block 1 in treatment order"
  return origin


def _treatmentLine(treatment) -> str:
  """One line for a treatment: its code, its role when stated, and what it is made of."""
  parts = [treatment.treatmentCode]
  if treatment.role is not None:
    parts.append(f"role={treatment.role.value}")
  for line in treatment.lines:
    applications = ",".join(line.applicationCodes)
    parts.append(
      f"{line.product} {line.rate.value} {line.rate.unit} ({line.rateBasis.value}) at {applications}"
    )
  return "  ".join(parts)


def _applicationLine(application) -> str:
  parts = [application.applicationCode]
  if application.timing:
    parts.append(f"timing={application.timing}")
  if application.date is not None:
    parts.append(f"date={application.date.isoformat()}")
  if application.time is not None:
    parts.append(f"time={application.time.isoformat()}")
  return "  ".join(parts)


def _ratingLine(rating) -> str:
  """One line describing a rating, its transform and measurement kind shown even at their defaults."""
  parts = [f"{rating.ratingCode}  {rating.dataType.value}"]
  if rating.targetCode:
    parts.append(f"target={rating.targetCode}")
  if rating.unit:
    parts.append(f"unit={rating.unit}")
  if rating.dataType is AssessmentDataType.numeric:
    if rating.minValue is not None or rating.maxValue is not None:
      low = "" if rating.minValue is None else rating.minValue
      high = "" if rating.maxValue is None else rating.maxValue
      parts.append(f"range=[{low},{high}]")
    parts.append(f"transform={rating.transform.value}")
    parts.append(f"kind={rating.measurementKind.value}")
  elif rating.dataType.isEnumerated:
    parts.append("values=" + "/".join(rating.allowedValues))
  return "  ".join(parts)


def _assessmentLine(package, assessment) -> str:
  parts = [assessment.assessmentCode, f"rating={assessment.ratingCode}"]
  if assessment.timing:
    parts.append(f"timing={assessment.timing}")
  if assessment.date is not None:
    parts.append(f"date={assessment.date.isoformat()}")
  days = package.daysAfterApplication(assessment.assessmentCode)
  if days is not None:
    parts.append(f"{days} days after {assessment.timedFromApplicationCode}")
  if assessment.calculation is not None:
    parts.append(f"worked out as {assessment.calculation.told()}")
  if assessment.outOf is not None:
    parts.append(f"out of {assessment.outOf.told()}")
  return "  ".join(parts)


def _commandRandomize(args) -> int:
  workspace = Workspace.open(args.database, Actor.operator("cli"))
  package = workspace.loadPackage(args.trialCode)
  layout = workspace.layoutFor(args.trialCode)
  print(f"Layout for '{package.trial.trialCode}' ({_layoutOrigin(package.design)}):")
  print("plot\tblock\tposition\ttreatment")
  for plot in sorted(layout.plots, key=lambda plot: plot.plotNumber):
    print(f"{plot.plotNumber}\t{plot.block}\t{plot.positionInBlock}\t{plot.treatmentCode}")
  return 0


def _commandImport(args) -> int:
  result = _importer(args).importObservations(args.trialCode, args.csv, _configFor(args).importProfile)
  print(f"Imported {len(result.observations)} observations for '{args.trialCode}'")
  for warning in result.warnings:
    print(f"  warning: {warning.message}")
  return 0


def _commandReplications(args: argparse.Namespace) -> int:
  try:
    question = ReplicationQuestion(design=args.design, treatments=args.treatments, coefficientOfVariation=args.variation, difference=args.difference, power=args.power, significanceLevel=args.alpha)
  except ValidationError as error:
    print("; ".join(f"{problem['loc'][0]}: {problem['msg']}" for problem in error.errors()), file=sys.stderr)
    return 1
  plan = planReplications(question)
  print(f"{plan.replications} replications" if plan.replications else "More than 100 replications")
  print(f"{'replications':>12} {'plots':>6} {'two treatments':>15} {'F test':>7} {'LSD %':>7} {'found %':>8}")
  for one in plan.options:
    print(f"{one.replications:>12} {one.plots:>6} {one.power:>15.0%} {one.overallPower:>7.0%} {one.leastSignificantDifference:>7.1f} {one.differenceFound:>8.1f}")
  return 0


def _commandReport(args) -> int:
  workspace = Workspace.open(args.database, Actor.operator("cli"))
  if args.output and args.output.lower().endswith(".docx"):
    Path(args.output).write_bytes(workspace.wordReport(args.trialCode, args.locale))
    print(f"Wrote report to {args.output}")
    return 0
  report = workspace.buildReport(args.trialCode, locale=args.locale)
  if args.output:
    Path(args.output).write_text(report, encoding="utf-8", newline="\n")
    print(f"Wrote report to {args.output}")
  else:
    print(report)
  return 0


def _commandExport(args) -> int:
  if not (args.jsonPath or args.csvPath or args.bundlePath or args.analysisPath or args.miappePath or args.workbookPath
          or args.datasetPath or args.fieldBookFolder):
    print("error: specify --json, --csv, --bundle, --analysis, --field-book, --miappe, --xlsx and/or --dataset", file=sys.stderr)
    return 2
  workspace = Workspace.open(args.database, Actor.operator("cli"))
  if args.jsonPath:
    workspace.exportDocument(args.trialCode, args.jsonPath)
    print(f"Wrote {args.jsonPath}")
  if args.csvPath:
    workspace.exportObservationsCsv(args.trialCode, args.csvPath)
    print(f"Wrote {args.csvPath}")
  if args.bundlePath:
    workspace.exportBundle(args.trialCode, args.bundlePath)
    print(f"Wrote {args.bundlePath}")
  if args.analysisPath:
    Path(args.analysisPath).write_bytes(workspace.analysisFiles(args.trialCode))
    print(f"Wrote {args.analysisPath}")
  if args.fieldBookFolder:
    folder = Path(args.fieldBookFolder)
    field, traits = folder / f"{args.trialCode}-field.csv", folder / f"{args.trialCode}-traits.trt"
    workspace.exportFieldBook(args.trialCode, str(field), str(traits))
    print(f"Wrote {field}")
    print(f"Wrote {traits}")
  if args.datasetPath:
    if not args.creators:
      print("error: a dataset is by someone: name them with --creator 'Family, Given; ORCID iD; affiliation'", file=sys.stderr)
      return 2
    trial = workspace.loadPackage(args.trialCode).trial
    facts = DatasetFacts(title=trial.title, description=args.description or trial.objective, creators=[Creator.fromLine(line) for line in args.creators],
                         licence=args.licence, keywords=[trial.crop], publishedOn=datetime.date.today())
    Path(args.datasetPath).write_bytes(workspace.dataset(args.trialCode, facts))
    print(f"Wrote {args.datasetPath}")
  if args.miappePath:
    Path(args.miappePath).write_bytes(workspace.miappe(args.trialCode))
    print(f"Wrote {args.miappePath}")
  if args.workbookPath:
    Path(args.workbookPath).write_bytes(workspace.trialWorkbook(args.trialCode))
    print(f"Wrote {args.workbookPath}")
  return 0


def _commandImportWeather(args) -> int:
  count = _importer(args).importWeather(args.trialCode, args.csv)
  print(f"Replaced the weather log of '{args.trialCode}' with {count} days")
  return 0


def _commandImportJson(args) -> int:
  workspace = Workspace.create(args.database, Actor.operator("cli"))
  trialCode = workspace.importDocument(args.jsonFile, args.place)
  count = len(workspace.loadObservations(trialCode))
  print(f"Imported trial '{trialCode}' with {count} observations")
  return 0


def _commandImportBundle(args) -> int:
  workspace = _importer(args, create=True)
  trialCode = workspace.importBundle(args.bundleFile, args.place)
  print(f"Imported trial '{trialCode}' with {len(workspace.loadObservations(trialCode))} observations and "
        f"{len(workspace.receivedFiles(trialCode))} received files")
  return 0


def _who(kind: str, name: str | None) -> str:
  return kind if name is None else f"{kind} {name}"


def _commandReceivedList(args) -> int:
  files = _operator(args.database).receivedFiles(args.trialCode)
  if not files:
    print("(no received files)")
  for file in files:
    print("\t".join([
      str(file.fileID), file.kind.value, file.fileName or "-", file.sheetName or "-", str(file.sizeBytes), file.sha256,
      _who(file.importedBy.kind.value, file.importedBy.name), _when(file.importedAt),
      json.dumps(file.produced, sort_keys=True), json.dumps(file.mapping, sort_keys=True),
    ]))
  return 0


def _commandReceivedDownload(args) -> int:
  file, content = _operator(args.database).receivedFile(args.trialCode, args.fileID)
  Path(args.output).write_bytes(content)
  print(f"Wrote {args.output} ({file.sizeBytes} bytes, SHA-256 {file.sha256})")
  return 0


def _commandClose(args) -> int:
  try:
    closedOn = datetime.date.fromisoformat(args.closedOn)
  except ValueError:
    raise RetentionError(f"'{args.closedOn}' is not a day; write it YYYY-MM-DD") from None
  try:
    _operator(args.database).closeTrial(args.trialCode, closedOn,
                                        frozenset({"samplesAwaited"}) if args.anyway else frozenset())
  except ConfirmationNeeded as needed:
    print(f"error: {needed}", file=sys.stderr)
    return 1
  print(f"Trial '{args.trialCode}' is closed on {closedOn.isoformat()}")
  return 0


def _commandReopen(args) -> int:
  _operator(args.database).reopenTrial(args.trialCode)
  print(f"Trial '{args.trialCode}' is open again")
  return 0


def _commandArchive(args) -> int:
  held = _operator(args.database).archiveTrial(args.trialCode, args.rawDataAt, args.report, args.alsoHeld)
  print(f"Trial '{args.trialCode}' is in the archive; its raw data is held at {held.rawDataAt}")
  return 0


def _commandUnarchive(args) -> int:
  _operator(args.database).takeOutOfArchive(args.trialCode, args.reason)
  print(f"Trial '{args.trialCode}' is out of the archive")
  return 0


def _commandArchiveIndex(args) -> int:
  entries = _operator(args.database).archiveIndex()
  if not entries:
    print("(the archive is empty)")
  for entry in entries:
    print(f"{entry.trialCode}	{entry.title}	{entry.studyDirector or '-'}	{entry.closedOn}	{_when(entry.archivedAt)}	"
          f"{entry.rawDataAt}	{entry.reportAt or '-'}	{entry.values} values	{entry.out} out")
  return 0


def _commandRetentionStatus(args) -> int:
  status = _operator(args.database).retentionStatus()
  for area in status.areas:
    print(f"{area.area.value}\t{area.count}\t{area.sizeBytes} bytes\t{area.rule}\t{area.source}")
    for below in area.setBelow:
      print(f"{area.area.value}\tset at {below.scope}\t{below.rule}")
  if not status.holds:
    print("(no holds)")
  for hold in status.holds:
    print(f"hold {hold.holdID}\t{hold.trialCode}\t{_who(hold.heldByKind, hold.heldByName)}\t{_when(hold.heldAt)}\t{hold.reason}")
  return 0


def _printPruning(report) -> None:
  for line in report.lines:
    print(f"{line.area.value}\t{line.scope}\t{line.count}\t{line.sizeBytes} bytes\t{line.rule}\t{line.source}")
    for file in line.detail.get("files", []):
      print(f"  file {file['fileID']}\t{file['fileName'] or '-'}\t{file['sizeBytes']} bytes\t{file['sha256']}")


def _commandRetentionPreview(args) -> int:
  report = _operator(args.database).previewPruning()
  if not report.lines:
    print("(nothing to prune)")
  _printPruning(report)
  return 0


def _commandRetentionPrune(args) -> int:
  report = _operator(args.database).prune()
  _printPruning(report)
  print(summaryOf(report))
  return 0


def _commandRetentionHold(args) -> int:
  hold = _operator(args.database).holdTrial(args.trialCode, args.reason)
  print(f"Trial '{hold.trialCode}' is under hold {hold.holdID}: {hold.reason}")
  return 0


def _commandRetentionRelease(args) -> int:
  _operator(args.database).releaseHold(args.trialCode, args.reason, args.hold)
  print(f"Released the hold on trial '{args.trialCode}'")
  return 0


def _commandVerify(args) -> int:
  workspace = Workspace.open(args.database, Actor.operator("cli"))
  check = workspace.verifyRoundTrip(args.trialCode)
  if check.matches:
    print(f"PASS reproducibility check for '{args.trialCode}'")
    print(f"  content hash: {check.storedHash}")
    return 0
  print(f"FAIL reproducibility check for '{args.trialCode}'", file=sys.stderr)
  print(f"  stored:     {check.storedHash}", file=sys.stderr)
  print(f"  round-trip: {check.roundTripHash}", file=sys.stderr)
  return 1


def _commandDelete(args) -> int:
  Workspace.open(args.database, Actor.operator("cli")).deleteTrial(args.trialCode, args.despiteRule)
  print(f"Deleted trial '{args.trialCode}'")
  return 0


def _commandServe(args) -> int:
  # The service lives behind the optional 'service' extra (Flask). Import it here, not
  # at module load, so every other command works without Flask installed and 'serve'
  # gives a clear install hint instead of an opaque ImportError at startup.
  try:
    from openfurrow.service import ServiceError, createApp, runService, serviceUrl
  except ImportError as error:
    print(
      f"error: the HTTP service requires Flask, which is not installed ({error}). "
      f"Install it with: pip install 'openfurrow[service]'",
      file=sys.stderr,
    )
    return 1

  config = _configFor(args)
  if args.host or args.port is not None:
    service = config.service.model_copy(update={
      key: value for key, value in (("host", args.host), ("port", args.port))
      if value is not None
    })
    config = config.model_copy(update={"service": service})

  try:
    application = createApp(args.database, config)
    print(f"Serving OpenFurrow on {serviceUrl(config)} (Ctrl-C to stop)")
    runService(application, config)
  except ServiceError as error:
    print(f"error: {error}", file=sys.stderr)
    return 1
  except KeyboardInterrupt:
    pass
  return 0


def _serviceSuffixHint(suffix: str | None) -> str:
  return f" --suffix {suffix}" if suffix else ""


def _commandServiceInstall(args) -> int:
  from openfurrow.osService import manage
  service = (defaultConfig() if args.configFile is None else loadConfig(args.configFile)).service
  deployment = manage.install(args.database, args.host or service.host, service.port if args.port is None else args.port,
                              args.suffix, args.environmentFile, args.logs, args.configFile)
  print(f"Installed {deployment.name(Role.web)} and {deployment.name(Role.scheduler)}; they start with the machine")
  print(f"Web server: http://{deployment.host}:{deployment.port}")
  print(f"Logs: {deployment.logsFolder}")
  print("Only administrators and the two services can open the store now: run openfurrow commands on it from an elevated shell")
  print(f"Start them now with: openfurrow service start{_serviceSuffixHint(deployment.suffix)}")
  return 0


def _commandServiceUninstall(args) -> int:
  from openfurrow.osService import manage
  removed = manage.uninstall(args.suffix)
  print(f"Uninstalled {' and '.join(removed)}; the store, its logs and the environment file are left as they are")
  return 0


def _commandServiceStart(args) -> int:
  from openfurrow.osService import manage
  deployment = manage.start(args.suffix)
  print(f"Started {deployment.name(Role.web)} on http://{deployment.host}:{deployment.port} and "
        f"{deployment.name(Role.scheduler)}")
  return 0


def _commandServiceStop(args) -> int:
  from openfurrow.osService import manage
  deployment = manage.stop(args.suffix)
  print(f"Stopped {deployment.name(Role.scheduler)} and {deployment.name(Role.web)}")
  return 0


def _commandServiceStatus(args) -> int:
  from openfurrow.osService import manage
  status = manage.status(args.suffix)
  for role, state in status.states.items():
    name = serviceName(role, args.suffix)
    if state is ServiceState.notInstalled:
      print(f"{name}\t{state.value}")
    elif role is Role.web:
      print(f"{name}\tinstalled\t{state.value}\thttp://{status.deployment.host}:{status.deployment.port}")
    else:
      print(f"{name}\tinstalled\t{state.value}")
  if status.states[Role.scheduler] is not ServiceState.notInstalled:
    for line in _schedulerLines(_operator(status.deployment.storeLocation()).schedulers()):
      print(line)
  return 0


if __name__ == "__main__":
  sys.exit(main())
