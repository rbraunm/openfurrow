# SPDX-License-Identifier: Apache-2.0
"""The `note` commands: what a person saw at one plot, in their own words."""

from __future__ import annotations

from openfurrow.identity import Actor
from openfurrow.schema.plotNote import PlotNote, PlotNoteFacts
from openfurrow.workspace import Workspace


def addPlotNoteCommands(sub) -> None:
  """Add `note` and its commands to the command line's parser."""
  parser = sub.add_parser(
    "note", help="what a person saw at one plot: list, write",
    epilog="A note changes no value and excludes nothing. Where what it says matters to the analysis, record a deviation "
           "from it (`deviation record`). A note is never changed or removed; write another to correct one.",
  )
  commands = parser.add_subparsers(dest="noteCommand", required=True)

  listing = commands.add_parser("list", help="every note written about a plot of a trial")
  listing.add_argument("database")
  listing.add_argument("trialCode")
  listing.set_defaults(handler=_commandList)

  write = commands.add_parser("write", help="write a note about a plot; it takes the trial's next number")
  write.add_argument("database")
  write.add_argument("trialCode")
  write.add_argument("--plot", type=int, required=True, help="the plot or check plot it is about")
  write.add_argument("--text", required=True, help="what was seen")
  write.add_argument("--on", dest="writtenOn", required=True, help="the day it was written, YYYY-MM-DD")
  write.add_argument("--by", dest="writtenBy", required=True, help="who wrote it")
  write.add_argument("--assessment", help="the assessment it concerns, if one")
  write.set_defaults(handler=_commandWrite)


def plotNoteLines(workspace: Workspace, trialCode: str) -> list[str]:
  """One line for each note of a trial, as `note list` prints them."""
  return [_line(note) for note in workspace.plotNotes(trialCode)]


def _line(note: PlotNote) -> str:
  about = f" ({note.assessmentCode})" if note.assessmentCode else ""
  return f"{note.number}\tplot {note.plotNumber}{about}\t{note.writtenOn.isoformat()}\t{note.writtenBy}\t{note.text}"


def _workspace(args) -> Workspace:
  return Workspace.open(args.database, Actor.operator("cli"))


def _commandList(args) -> int:
  lines = plotNoteLines(_workspace(args), args.trialCode)
  if not lines:
    print("(no notes)")
  for line in lines:
    print(line)
  return 0


def _commandWrite(args) -> int:
  written = _workspace(args).recordPlotNote(args.trialCode, PlotNoteFacts(
    plotNumber=args.plot, assessmentCode=args.assessment, text=args.text,
    writtenOn=args.writtenOn, writtenBy=args.writtenBy))
  print(f"Wrote note {written.number} about plot {written.plotNumber} of '{args.trialCode}'")
  return 0
