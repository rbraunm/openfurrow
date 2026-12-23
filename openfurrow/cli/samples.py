# SPDX-License-Identifier: Apache-2.0
"""The `sample` commands: what was taken from a plot, the laboratory it went to, and the result that came back."""

from __future__ import annotations

import datetime

from openfurrow.identity import Actor
from openfurrow.schema.sample import SampleError, Sample, Submission, sampleFrom, submissionFrom, submissionOfSample
from openfurrow.workspace import Workspace


def addSampleCommands(sub) -> None:
  """Add `sample` and its commands to the command line's parser."""
  parser = sub.add_parser(
    "sample", help="samples taken from plots and the laboratories they went to: list, take, send, received, reported, results",
    epilog="One plot per sample, and a sample is sent once. A laboratory's result is written as a value of the plot "
           "its sample came from, so the submission must be recorded as reported before its results are read in.",
  )
  commands = parser.add_subparsers(dest="sampleCommand", required=True)

  listing = commands.add_parser("list", help="every sample of a trial and where it stands")
  listing.add_argument("database")
  listing.add_argument("trialCode")
  listing.set_defaults(handler=_commandList)

  take = commands.add_parser("take", help="record a sample taken from one plot")
  take.add_argument("database")
  take.add_argument("trialCode")
  take.add_argument("sampleCode", help="the code on the container")
  take.add_argument("--plot", type=int, required=True, help="the plot it came from")
  take.add_argument("--subsample", type=int, help="which subsample of the plot, where the assessments take them")
  take.add_argument("--material", required=True, help="what it is of, e.g. grain or soil 0-30 cm")
  take.add_argument("--on", dest="takenOn", required=True, help="the day it was taken, YYYY-MM-DD")
  take.add_argument("--by", dest="takenBy", required=True, help="who took it")
  take.add_argument("--amount", help="how much, e.g. '500 g'")
  take.add_argument("--storage", help="how it is kept, e.g. 'frozen at -20 C'")
  take.add_argument("--determines", required=True, help="the assessments the laboratory is to fill, e.g. PROT,OIL")
  take.add_argument("--note")
  take.set_defaults(handler=_commandTake)

  change = commands.add_parser("change", help="state a sample anew; one already sent to a laboratory is not changed")
  change.add_argument("database")
  change.add_argument("trialCode")
  change.add_argument("sampleCode", help="the code on the container")
  change.add_argument("--plot", type=int, required=True, help="the plot it came from")
  change.add_argument("--subsample", type=int, help="which subsample of the plot, where the assessments take them")
  change.add_argument("--material", required=True, help="what it is of, e.g. grain or soil 0-30 cm")
  change.add_argument("--on", dest="takenOn", required=True, help="the day it was taken, YYYY-MM-DD")
  change.add_argument("--by", dest="takenBy", required=True, help="who took it")
  change.add_argument("--amount", help="how much, e.g. '500 g'")
  change.add_argument("--storage", help="how it is kept, e.g. 'frozen at -20 C'")
  change.add_argument("--determines", required=True, help="the assessments the laboratory is to fill, e.g. PROT,OIL")
  change.add_argument("--note")
  change.set_defaults(handler=_commandChange)

  round_ = commands.add_parser("round", help="take one sample from every plot, or from the plots of one block")
  round_.add_argument("database")
  round_.add_argument("trialCode")
  round_.add_argument("prefix", help="what each code starts with; the plot's number follows, e.g. S- gives S-101")
  round_.add_argument("--block", type=int, help="only the plots of this block")
  round_.add_argument("--material", required=True, help="what they are of")
  round_.add_argument("--on", dest="takenOn", required=True, help="the day they were taken, YYYY-MM-DD")
  round_.add_argument("--by", dest="takenBy", required=True, help="who took them")
  round_.add_argument("--amount", help="how much of each, e.g. '500 g'")
  round_.add_argument("--storage", help="how they are kept")
  round_.add_argument("--determines", required=True, help="the assessments the laboratory is to fill, e.g. PROT,OIL")
  round_.set_defaults(handler=_commandRound)

  send = commands.add_parser("send", help="record that samples went to a laboratory")
  send.add_argument("database")
  send.add_argument("trialCode")
  send.add_argument("submissionCode", help="the code of the consignment")
  send.add_argument("--laboratory", required=True)
  send.add_argument("--on", dest="sentOn", required=True, help="the day it was sent, YYYY-MM-DD")
  send.add_argument("--by", dest="sentBy", required=True, help="who sent it")
  send.add_argument("--consignment", help="the carrier's tracking reference")
  send.add_argument("--samples", required=True, help="the samples in it, e.g. S-001,S-002")
  send.set_defaults(handler=_commandSend)

  received = commands.add_parser("received", help="record the day a laboratory said it had a consignment")
  received.add_argument("database")
  received.add_argument("trialCode")
  received.add_argument("submissionCode")
  received.add_argument("--on", dest="receivedOn", required=True, help="the day, YYYY-MM-DD")
  received.set_defaults(handler=_commandReceived)

  reported = commands.add_parser("reported", help="record the day a laboratory reported, and its report's reference")
  reported.add_argument("database")
  reported.add_argument("trialCode")
  reported.add_argument("submissionCode")
  reported.add_argument("--on", dest="reportedOn", required=True, help="the day, YYYY-MM-DD")
  reported.add_argument("--reference", help="the reference of its report")
  reported.set_defaults(handler=_commandReported)

  results = commands.add_parser("results", help="read a laboratory's result file onto the plots its samples came from")
  results.add_argument("database")
  results.add_argument("trialCode")
  results.add_argument("submissionCode")
  results.add_argument("file", help="the .csv or .xlsx file the laboratory returned")
  results.add_argument("--sheet", help="which sheet of a workbook")
  results.add_argument("--reason", help="why, where a value is replaced")
  results.set_defaults(handler=_commandResults)


def _quantity(text: str | None) -> dict | None:
  """A value and a unit as one option holds them, e.g. '500 g'."""
  if text is None:
    return None
  value, _, unit = text.strip().partition(" ")
  return {"value": value, "unit": unit.strip()}


def _codes(text: str) -> list[str]:
  return [code.strip() for code in text.split(",") if code.strip()]


def _line(sample: Sample, sent: Submission | None) -> str:
  plot = str(sample.plotNumber) if sample.subsample is None else f"{sample.plotNumber}/{sample.subsample}"
  if sent is None:
    where = "held here"
  elif sent.reportedOn is not None:
    where = f"{sent.submissionCode} to {sent.laboratory}, reported {sent.reportedOn.isoformat()}"
  elif sent.receivedOn is not None:
    where = f"{sent.submissionCode} to {sent.laboratory}, received {sent.receivedOn.isoformat()}"
  else:
    where = f"{sent.submissionCode} to {sent.laboratory}, sent {sent.sentOn.isoformat()}"
  return "\t".join([sample.sampleCode, plot, sample.material, sample.takenOn.isoformat(), sample.takenBy,
                    ",".join(sample.assessmentCodes), where])


def sampleLines(workspace: Workspace, trialCode: str) -> list[str]:
  """One line for each sample of a trial, as `sample list` prints them."""
  submissions = workspace.submissions(trialCode)
  return [_line(sample, submissionOfSample(sample.sampleCode, submissions))
          for sample in workspace.samples(trialCode)]


def _workspace(args) -> Workspace:
  return Workspace.open(args.database, Actor.operator("cli"))


def _commandList(args) -> int:
  lines = sampleLines(_workspace(args), args.trialCode)
  if not lines:
    print("(no samples)")
  for line in lines:
    print(line)
  return 0


def _commandTake(args) -> int:
  workspace = _workspace(args)
  taken = workspace.takeSample(args.trialCode, sampleFrom({
    "sampleCode": args.sampleCode, "plotNumber": args.plot, "subsample": args.subsample, "material": args.material,
    "takenOn": args.takenOn, "takenBy": args.takenBy, "amount": _quantity(args.amount), "storage": args.storage,
    "assessmentCodes": _codes(args.determines), "note": args.note,
  }))
  print(f"Took sample '{taken.sampleCode}' of '{args.trialCode}'")
  print(_line(taken, None))
  return 0


def _commandChange(args) -> int:
  workspace = _workspace(args)
  changed = workspace.changeSample(args.trialCode, sampleFrom({
    "sampleCode": args.sampleCode, "plotNumber": args.plot, "subsample": args.subsample, "material": args.material,
    "takenOn": args.takenOn, "takenBy": args.takenBy, "amount": _quantity(args.amount), "storage": args.storage,
    "assessmentCodes": _codes(args.determines), "note": args.note,
  }))
  print(f"Sample '{changed.sampleCode}' of '{args.trialCode}' now says:")
  print(_line(changed, None))
  return 0


def _commandRound(args) -> int:
  workspace = _workspace(args)
  plots = [plot.plotNumber for plot in workspace.layoutFor(args.trialCode).plots
           if args.block is None or plot.block == args.block]
  if not plots:
    raise SampleError(f"trial '{args.trialCode}' has no plots in block {args.block}")
  taken = workspace.takeSamples(args.trialCode, [sampleFrom({
    "sampleCode": f"{args.prefix}{number}", "plotNumber": number, "material": args.material, "takenOn": args.takenOn,
    "takenBy": args.takenBy, "amount": _quantity(args.amount), "storage": args.storage,
    "assessmentCodes": _codes(args.determines),
  }) for number in plots])
  print(f"Took {len(taken)} sample(s) of '{args.trialCode}', '{taken[0].sampleCode}' to '{taken[-1].sampleCode}'")
  return 0


def _commandSend(args) -> int:
  workspace = _workspace(args)
  sent = workspace.submitSamples(args.trialCode, submissionFrom({
    "submissionCode": args.submissionCode, "laboratory": args.laboratory, "sentOn": args.sentOn,
    "sentBy": args.sentBy, "consignment": args.consignment, "sampleCodes": _codes(args.samples),
  }))
  print(f"Sent {len(sent.sampleCodes)} sample(s) of '{args.trialCode}' to {sent.laboratory} as '{sent.submissionCode}'")
  return 0


def _commandReceived(args) -> int:
  held = _workspace(args).recordLaboratoryReceipt(args.trialCode, args.submissionCode, _theDay(args.receivedOn))
  print(f"{held.laboratory} had '{held.submissionCode}' on {held.receivedOn.isoformat()}")
  return 0


def _commandReported(args) -> int:
  reported = _workspace(args).recordLaboratoryReport(
    args.trialCode, args.submissionCode, _theDay(args.reportedOn), args.reference)
  print(f"{reported.laboratory} reported on '{reported.submissionCode}' on {reported.reportedOn.isoformat()}")
  if reported.reportReference is not None:
    print(f"Report reference: {reported.reportReference}")
  return 0


def _commandResults(args) -> int:
  workspace = _workspace(args)
  with open(args.file, "rb") as file:
    data = file.read()
  changed = workspace.importLaboratoryFile(
    args.trialCode, args.submissionCode, args.file, data, args.sheet, args.reason)
  print(f"Recorded {changed} value(s) of '{args.trialCode}' from '{args.file}'")
  print(f"Content hash: {workspace.contentHashFor(args.trialCode)}")
  return 0


def _theDay(text: str) -> datetime.date:
  """The day an option holds."""
  try:
    return datetime.date.fromisoformat(text)
  except ValueError as error:
    raise SampleError(f"'{text}' is no day, which is written as 2026-10-02") from error
