# SPDX-License-Identifier: Apache-2.0
"""The commands that keep a store whole: `backup`, `restore`, `upgrade`, `status`; and `analysis`, for analyses that are kept."""

from __future__ import annotations

import datetime
import subprocess
import sys
from pathlib import Path

from openfurrow.analysis import Environments
from openfurrow.config import defaultConfig, loadConfig
from openfurrow.health import Level, checkText, worst
from openfurrow.i18n import sourceLocale, translatorFor
from openfurrow.identity import Actor
from openfurrow.store.backup import makeBackup, restoreBackup
from openfurrow.store.database import StoreError, displayLocation, storeVersion
from openfurrow.store.upgrade import upgradeStore, versionOf
from openfurrow.tasks.backupTask import folderFor
from openfurrow.workspace import AnalysisError, Workspace

rTolerance = 1.0e-6
exitCodes = {Level.ok: 0, Level.warning: 1, Level.failed: 2}


def addKeepingCommands(sub) -> None:
  backup = sub.add_parser("backup", help="copy the store while it is in use, check the copy, and write its SHA-256 beside it",
                          epilog="A task of the kind 'backup' does the same on a schedule and keeps the newest few.")
  backup.add_argument("database")
  backup.add_argument("--folder", help="where to write it; 'backups' beside a SQLite store unless given")
  backup.set_defaults(handler=_commandBackup)

  restore = sub.add_parser("restore", help="put a backup's store at a new place, after checking it")
  restore.add_argument("backup", help="a file 'openfurrow backup' wrote")
  restore.add_argument("database", help="a file that does not exist yet, or an empty PostgreSQL database")
  restore.set_defaults(handler=_commandRestore)

  upgrade = sub.add_parser("upgrade", help="bring a store an earlier OpenFurrow wrote to this version, after backing it up")
  upgrade.add_argument("database")
  upgrade.add_argument("--folder", help="where to write the backup; 'backups' beside a SQLite store unless given")
  upgrade.set_defaults(handler=_commandUpgrade)

  status = sub.add_parser("status", help="how the installation is: store, scheduler, tasks, backups, disk, certificate",
                          epilog="Exit code 0 when all is well, 1 on a warning, 2 when something has failed.")
  status.add_argument("database")
  status.add_argument("--config", help="the config file it is served with, for its certificate")
  status.set_defaults(handler=_commandStatus)

  qualify = sub.add_parser("qualify", help="qualify the installation: what is installed, whether it is whole, and whether it computes what it says",
                           epilog="The result is kept in the store as the facility's record of it. Exit code 0 when all is well, 1 on a warning, "
                                  "2 when something has failed.")
  qualify.add_argument("database")
  qualify.add_argument("--config", help="the config file it is served with, for its certificate")
  qualify.add_argument("--report", metavar="FILE", help="write the qualification to a Markdown file")
  qualify.add_argument("--locale", default=sourceLocale, help="the language of the report")
  qualify.set_defaults(handler=_commandQualify)

  validate = sub.add_parser("validate", help="compute published analyses and compare every figure with the printed one",
                            epilog="Exit code 0 when every figure agrees, 1 when one does not. Needs no store.")
  validate.add_argument("--report", metavar="FILE", help="write the comparison to a Markdown file")
  validate.add_argument("--with-r", dest="withR", action="store_true", help="also compute each analysis in R, which must be installed")
  validate.set_defaults(handler=_commandValidate)

  across = sub.add_parser("across-trials", help="analyse one assessment of several trials together",
                          epilog="The treatments every trial has are compared on the treatment-by-environment mean square, or with --fixed on the "
                                 "pooled error.")
  across.add_argument("database")
  across.add_argument("assessmentCode")
  across.add_argument("trialCodes", nargs="*", metavar="trialCode",
                      help="the trials to analyse together; leave them out and name a protocol instead")
  across.add_argument("--protocol", help="analyse every trial made from this protocol that holds the assessment")
  across.add_argument("--fixed", action="store_true", help="the sites and years stand for themselves, not for others like them")
  across.add_argument("--output", help="write the report to this file instead of stdout")
  across.add_argument("--locale", default=sourceLocale)
  across.set_defaults(handler=_commandAcrossTrials)

  analysis = sub.add_parser("analysis", help="analyses that are kept: their inputs, settings, software, results and report")
  commands = analysis.add_subparsers(dest="analysisCommand", required=True)
  keep = commands.add_parser("keep", help="keep the trial's analysis as it comes out now, under the next number")
  keep.add_argument("database")
  keep.add_argument("trialCode")
  keep.add_argument("--note", default="", help="what it is kept for")
  keep.set_defaults(handler=_commandKeep)
  listing = commands.add_parser("list", help="a trial's kept analyses, the latest first")
  listing.add_argument("database")
  listing.add_argument("trialCode")
  listing.set_defaults(handler=_commandList)
  report = commands.add_parser("report", help="write a kept analysis's report, exactly as it was kept")
  report.add_argument("database")
  report.add_argument("trialCode")
  report.add_argument("number", type=int)
  report.add_argument("output")
  report.set_defaults(handler=_commandReport)
  reproduce = commands.add_parser("reproduce", help="compute a kept analysis again from what was kept, and compare",
                                  epilog="Exit code 0 when every figure comes out the same, 1 when one differs.")
  reproduce.add_argument("database")
  reproduce.add_argument("trialCode")
  reproduce.add_argument("number", type=int)
  reproduce.set_defaults(handler=_commandReproduce)
  publish = commands.add_parser("publish", help="mark a kept analysis as the published one")
  publish.add_argument("database")
  publish.add_argument("trialCode")
  publish.add_argument("number", type=int)
  publish.add_argument("--not", dest="unpublish", action="store_true", help="take the mark away")
  publish.set_defaults(handler=_commandPublish)


def _operator(database: str) -> Workspace:
  return Workspace.open(database, Actor.operator("cli"))


def _now() -> datetime.datetime:
  return datetime.datetime.now(datetime.UTC)


def _commandBackup(args) -> int:
  held = versionOf(args.database)
  if held != storeVersion:
    raise StoreError(f"'{displayLocation(args.database)}' is of store version {held}, and this build is of {storeVersion}; "
                     f"'openfurrow upgrade' backs it up first")
  made = makeBackup(args.database, folderFor(args.database, args.folder), _now())
  print(f"Wrote {made.path}\t{made.sizeBytes} bytes\tSHA-256 {made.sha256}")
  return 0


def _commandRestore(args) -> int:
  version = restoreBackup(Path(args.backup), args.database)
  print(f"Restored '{displayLocation(args.database)}' at store version {version}")
  if version != storeVersion:
    print(f"This build reads version {storeVersion}: run 'openfurrow upgrade' on it")
  return 0


def _commandUpgrade(args) -> int:
  held = versionOf(args.database)
  if held == storeVersion:
    print(f"'{displayLocation(args.database)}' is of store version {storeVersion} already")
    return 0
  made = makeBackup(args.database, folderFor(args.database, args.folder), _now(), held)
  print(f"Backed up to {made.path}")
  before, after = upgradeStore(args.database)
  print(f"Upgraded '{displayLocation(args.database)}' from store version {before} to {after}")
  return 0


def _commandStatus(args) -> int:
  translator = translatorFor(sourceLocale)
  tls = (loadConfig(args.config) if args.config else defaultConfig()).service.tls
  try:
    checks = _operator(args.database).health(tls.certificateFile if tls.enabled else None)
  except StoreError as error:
    print(f"store\tfailed\t{error}")
    return exitCodes[Level.failed]
  for check in checks:
    print(f"{check.name}\t{check.level.value}\t{checkText(check, translator)}")
  return exitCodes[worst(checks)]


def _commandQualify(args) -> int:
  from openfurrow.qualification import checkText as qualificationText, qualificationMarkdown

  translator = translatorFor(args.locale)
  tls = (loadConfig(args.config) if args.config else defaultConfig()).service.tls
  report = _operator(args.database).qualifyInstallation(tls.certificateFile if tls.enabled else None)
  for check in report.checks:
    print(f"{check.name}\t{check.level.value}\t{qualificationText(check, translator)}")
  print(f"{report.softwareVersion}\t{report.filesDigest}\t{report.verdict.value}")
  if args.report:
    Path(args.report).write_text(qualificationMarkdown(report, translator), encoding="utf-8", newline="\n")
    print(f"Wrote {args.report}")
  return exitCodes[report.verdict]


def _commandValidate(args) -> int:
  from openfurrow.analysisRuns import environment
  from openfurrow.validation import compareWithR, findRscript, runCases
  from openfurrow.validation.report import validationReport

  outcomes = runCases()
  for outcome in outcomes:
    agreeing = sum(one.agrees for one in outcome.figures)
    print(f"{'PASS' if outcome.agrees else 'FAIL'}\t{agreeing} of {len(outcome.figures)}\t{outcome.case.title}")
    for one in outcome.figures:
      if not one.agrees:
        print(f"  {one.figure.name}: printed {one.figure.printed}, computed {one.computed!r}")
  agreed = all(outcome.agrees for outcome in outcomes)
  compared, rVersion = None, None
  if args.withR:
    rscript = findRscript()
    if rscript is None:
      raise AnalysisError("R was not found: put Rscript on the PATH, or name it in the environment variable OPENFURROW_RSCRIPT")
    rVersion = subprocess.run([rscript, "-e", "cat(R.version.string)"], capture_output=True, text=True, check=True).stdout
    settings = {"analysis.significanceLevel": 0.05, "analysis.meanComparison": "protectedLSD", "analysis.missingPlots": "leastSquares"}
    compared = {outcome.case.title: compareWithR(outcome.case.document(), settings, rscript) for outcome in outcomes if outcome.case.document}
    for title, figures in compared.items():
      largest = max(one.relativeDifference for one in figures)
      agreed = agreed and largest <= rTolerance
      print(f"{'PASS' if largest <= rTolerance else 'FAIL'}\t{len(figures)} in R\tlargest relative difference {largest:.1e}\t{title}")
  if args.report:
    Path(args.report).write_text(validationReport(outcomes, environment(), compared, rVersion), encoding="utf-8", newline="\n")
    print(f"Wrote {args.report}")
  return 0 if agreed else 1


def _commandAcrossTrials(args) -> int:
  environments = Environments.fixed if args.fixed else Environments.random
  workspace = _operator(args.database)
  codes = args.trialCodes
  if bool(codes) == bool(args.protocol):
    print("error: name the trials to analyse together, or one protocol with --protocol, not both", file=sys.stderr)
    return 2
  if args.protocol:
    codes = [one.trialCode for one in workspace.protocolProgress(args.protocol)
             if args.assessmentCode in {found.assessmentCode for found in workspace.loadPackage(one.trialCode).assessments}]
    if not codes:
      print(f"error: no trial of protocol '{args.protocol}' has an assessment '{args.assessmentCode}'", file=sys.stderr)
      return 1
    print(f"Trials of '{args.protocol}' with '{args.assessmentCode}': {', '.join(codes)}", file=sys.stderr)
  report = workspace.reportAcrossTrials(codes, args.assessmentCode, environments, args.locale).markdown
  if args.output is None:
    print(report, end="")
  else:
    Path(args.output).write_text(report, encoding="utf-8", newline="\n")
    print(f"Wrote {args.output}")
  return 0


def _line(run) -> str:
  who = run.actorName or run.actorKind
  return (f"{run.number}\t{run.keptAt.isoformat(timespec='seconds')}\t{who}\tOpenFurrow {run.softwareVersion}\t{run.runHash}"
          f"{'\tpublished' if run.published else ''}{f'\t{run.note}' if run.note else ''}")


def _commandKeep(args) -> int:
  print(_line(_operator(args.database).keepAnalysis(args.trialCode, args.note)))
  return 0


def _commandList(args) -> int:
  runs = _operator(args.database).analysisRuns(args.trialCode)
  print("\n".join(_line(run) for run in runs) if runs else "(no analysis is kept)")
  return 0


def _commandReport(args) -> int:
  Path(args.output).write_text(_operator(args.database).keptReport(args.trialCode, args.number), encoding="utf-8", newline="\n")
  print(f"Wrote {args.output}")
  return 0


def _commandReproduce(args) -> int:
  check = _operator(args.database).reproduceAnalysis(args.trialCode, args.number)
  print(f"{'PASS' if check.matches else 'FAIL'} analysis {check.number}: kept with OpenFurrow {check.keptWith}, computed again with "
        f"{check.computedWith}{'' if check.matches else f', {len(check.differences)} figure(s) differ'}")
  for difference in check.differences:
    print(f"  {difference}")
  return 0 if check.matches else 1


def _commandPublish(args) -> int:
  print(_line(_operator(args.database).publishAnalysis(args.trialCode, args.number, not args.unpublish)))
  return 0
