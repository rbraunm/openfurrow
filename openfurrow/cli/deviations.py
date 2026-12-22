# SPDX-License-Identifier: Apache-2.0
"""The `deviation` commands: what happened to a plot that the plan did not foresee. openfurrow deviation list <database> <trialCode> openfurrow deviation record <database> <trialCode> --kind ... --noticed-on ... --noticed-by ... --description ."""

from __future__ import annotations

import argparse

from openfurrow.identity import Actor
from openfurrow.schema import AnalysisConsequence, Deviation, DeviationExtent, DeviationKind
from openfurrow.schema.deviation import factsFrom, withdrawalFrom
from openfurrow.workspace import DeviationError, NotFoundError, Workspace


def addDeviationCommands(sub) -> None:
  """Add `deviation` and its commands to the command line's parser."""
  parser = sub.add_parser(
    "deviation", help="what happened to a plot that the plan did not foresee: list, record, change, withdraw",
    epilog="A deviation never changes a recorded value. One that excludes values takes them out of the analyses "
           "it names; they stay in the record, and the plots are analysed as missing (setting analysis.missingPlots).",
  )
  commands = parser.add_subparsers(dest="deviationCommand", required=True)

  listing = commands.add_parser("list", help="every deviation of a trial, the withdrawn ones among them")
  listing.add_argument("database")
  listing.add_argument("trialCode")
  listing.set_defaults(handler=_commandList)

  record = commands.add_parser("record", help="record a deviation; it takes the trial's next number")
  record.add_argument("database")
  record.add_argument("trialCode")
  _addFacts(record, required=True)
  record.set_defaults(handler=_commandRecord)

  change = commands.add_parser("change", help="state a deviation in force anew; each option replaces what it names")
  change.add_argument("database")
  change.add_argument("trialCode")
  change.add_argument("number", type=int)
  _addFacts(change, required=False)
  change.add_argument("--no-application", dest="noApplication", action="store_true", help="it concerns no application")
  change.add_argument("--no-assessment", dest="noAssessment", action="store_true", help="it concerns no assessment")
  change.add_argument("--no-applied-treatment", dest="noAppliedTreatment", action="store_true",
                      help="it names no treatment the plots received")
  change.add_argument("--no-exclusion", dest="noExclusion", action="store_true",
                      help="it has no consequence for the analysis: every value is analysed as recorded")
  change.set_defaults(handler=_commandChange)

  withdraw = commands.add_parser("withdraw", help="withdraw a deviation recorded in error; it stays in the record")
  withdraw.add_argument("database")
  withdraw.add_argument("trialCode")
  withdraw.add_argument("number", type=int)
  withdraw.add_argument("--on", dest="withdrawnOn", required=True, help="the day, YYYY-MM-DD")
  withdraw.add_argument("--by", dest="withdrawnBy", required=True, help="who withdraws it")
  withdraw.add_argument("--reason", required=True)
  withdraw.set_defaults(handler=_commandWithdraw)


def _addFacts(parser: argparse.ArgumentParser, required: bool) -> None:
  parser.add_argument("--kind", required=required, choices=[kind.value for kind in DeviationKind])
  parser.add_argument("--noticed-on", dest="noticedOn", required=required, help="the day it was noticed, YYYY-MM-DD")
  parser.add_argument("--noticed-by", dest="noticedBy", required=required, help="who noticed it")
  parser.add_argument("--description", required=required, help="what happened")
  extent = parser.add_mutually_exclusive_group(required=required)
  extent.add_argument("--whole-trial", dest="wholeTrial", action="store_true", help="it concerns the whole trial")
  extent.add_argument("--blocks", help="the blocks it concerns, e.g. 2 or 1,3")
  extent.add_argument("--plots", help="the plots or check plots it concerns, e.g. 204,205")
  parser.add_argument("--application", help="the application it concerns")
  parser.add_argument("--assessment", help="the assessment it concerns")
  parser.add_argument("--applied-treatment", dest="appliedTreatment",
                      help="a misapplied treatment: the trial's treatment the plots actually received")
  exclusion = parser.add_mutually_exclusive_group()
  exclusion.add_argument("--exclude-from", dest="excludeFrom",
                         help="exclude the plots' values from every assessment dated on this day or later, YYYY-MM-DD")
  exclusion.add_argument("--exclude-assessments", dest="excludeAssessments",
                         help="exclude the plots' values from these assessments, e.g. SEV2,YIELD")


def _numbers(text: str, option: str) -> list[int]:
  words = [word.strip() for word in text.split(",")]
  if not all(word.isascii() and word.isdigit() for word in words):
    raise DeviationError(f"{option} takes numbers separated by commas, got '{text}'")
  return [int(word) for word in words]


def _statedBy(args) -> dict:
  """The facts the options given state; an option not given states nothing."""
  stated: dict = {}
  for fact, value in (
    ("kind", args.kind), ("noticedOn", args.noticedOn), ("noticedBy", args.noticedBy), ("description", args.description),
    ("applicationCode", args.application), ("assessmentCode", args.assessment),
    ("appliedTreatmentCode", args.appliedTreatment),
  ):
    if value is not None:
      stated[fact] = value
  if args.wholeTrial:
    stated |= {"extent": DeviationExtent.trial.value, "blocks": [], "plotNumbers": []}
  elif args.blocks is not None:
    stated |= {"extent": DeviationExtent.blocks.value, "blocks": _numbers(args.blocks, "--blocks"), "plotNumbers": []}
  elif args.plots is not None:
    stated |= {"extent": DeviationExtent.plots.value, "blocks": [], "plotNumbers": _numbers(args.plots, "--plots")}
  excluded = AnalysisConsequence.valuesExcluded.value
  if args.excludeFrom is not None:
    stated |= {"consequence": excluded, "excludedFrom": args.excludeFrom, "excludedAssessmentCodes": []}
  elif args.excludeAssessments is not None:
    stated |= {"consequence": excluded, "excludedFrom": None,
               "excludedAssessmentCodes": [code.strip() for code in args.excludeAssessments.split(",")]}
  return stated


_noConsequence = {"consequence": AnalysisConsequence.none.value, "excludedFrom": None, "excludedAssessmentCodes": []}


def _line(deviation: Deviation) -> str:
  if deviation.extent is DeviationExtent.blocks:
    concerns = "blocks " + ",".join(str(block) for block in deviation.blocks)
  elif deviation.extent is DeviationExtent.plots:
    concerns = "plots " + ",".join(str(number) for number in deviation.plotNumbers)
  else:
    concerns = "whole trial"
  for label, code in (("application", deviation.applicationCode), ("assessment", deviation.assessmentCode),
                      ("applied", deviation.appliedTreatmentCode)):
    if code is not None:
      concerns += f"; {label} {code}"
  if deviation.consequence is AnalysisConsequence.none:
    consequence = "no consequence: values analysed as recorded"
  elif deviation.excludedFrom is not None:
    consequence = f"values excluded from every assessment from {deviation.excludedFrom.isoformat()}"
  else:
    consequence = "values excluded from " + ",".join(deviation.excludedAssessmentCodes)
  status = "in force" if deviation.inForce else (
    f"withdrawn {deviation.withdrawal.withdrawnOn.isoformat()} by {deviation.withdrawal.withdrawnBy}: "
    f"{deviation.withdrawal.reason}"
  )
  return "\t".join([
    str(deviation.number), deviation.kind.value, deviation.noticedOn.isoformat(), deviation.noticedBy, concerns,
    consequence, status, deviation.description,
  ])


def deviationLines(workspace: Workspace, trialCode: str) -> list[str]:
  """One line for each deviation of a trial, as `deviation list` prints them."""
  return [_line(deviation) for deviation in workspace.deviations(trialCode)]


def _workspace(args) -> Workspace:
  return Workspace.open(args.database, Actor.operator("cli"))


def _commandList(args) -> int:
  lines = deviationLines(_workspace(args), args.trialCode)
  if not lines:
    print("(no deviations)")
  for line in lines:
    print(line)
  return 0


def _commandRecord(args) -> int:
  workspace = _workspace(args)
  deviation = workspace.recordDeviation(args.trialCode, factsFrom(_noConsequence | _statedBy(args)))
  print(f"Recorded deviation {deviation.number} of '{args.trialCode}'")
  print(_line(deviation))
  print(f"Content hash: {workspace.contentHashFor(args.trialCode)}")
  return 0


def _commandChange(args) -> int:
  workspace = _workspace(args)
  current = next((found for found in workspace.deviations(args.trialCode) if found.number == args.number), None)
  if current is None:
    raise NotFoundError(f"trial '{args.trialCode}' has no deviation {args.number}")
  stated = current.facts().model_dump(mode="json") | _statedBy(args)
  for cleared, fact in ((args.noApplication, "applicationCode"), (args.noAssessment, "assessmentCode"),
                        (args.noAppliedTreatment, "appliedTreatmentCode")):
    if cleared:
      stated[fact] = None
  if args.noExclusion:
    if args.excludeFrom is not None or args.excludeAssessments is not None:
      raise DeviationError("--no-exclusion goes with neither --exclude-from nor --exclude-assessments")
    stated |= _noConsequence
  deviation = workspace.changeDeviation(args.trialCode, args.number, factsFrom(stated))
  print(f"Changed deviation {deviation.number} of '{args.trialCode}'")
  print(_line(deviation))
  print(f"Content hash: {workspace.contentHashFor(args.trialCode)}")
  return 0


def _commandWithdraw(args) -> int:
  workspace = _workspace(args)
  deviation = workspace.withdrawDeviation(args.trialCode, args.number, withdrawalFrom({
    "withdrawnOn": args.withdrawnOn, "withdrawnBy": args.withdrawnBy, "reason": args.reason,
  }))
  print(f"Withdrew deviation {deviation.number} of '{args.trialCode}'; it stays in the record and excludes nothing")
  print(f"Content hash: {workspace.contentHashFor(args.trialCode)}")
  return 0
