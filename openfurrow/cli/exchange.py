# SPDX-License-Identifier: Apache-2.0
"""`openfurrow send` and `openfurrow fetch`: a trial from this store to a server's, or back, whole and checked by its content hash."""

from __future__ import annotations

import os

from openfurrow.cli.setup import secretFromInput
from openfurrow.identity import Actor
from openfurrow.store.database import StoreError
from openfurrow.transfer import Server, fetchTrial, mergeFrom, needsAToken, sendTrial, tokenVariable
from openfurrow.workspace import Workspace


def addExchangeCommands(sub) -> None:
  told = f"The server's API token is taken from {tokenVariable}, or asked for; make one on the page of your account there."
  send = sub.add_parser("send", help="send a trial of this store to a server, with its files, history and kept analyses", epilog=told)
  send.add_argument("database")
  send.add_argument("trialCode")
  send.add_argument("server", help="the server's address, such as https://trials.example.edu")
  send.add_argument("--place", help="the place it goes in there")
  send.set_defaults(handler=_commandSend)
  fetch = sub.add_parser("fetch", help="fetch a trial from a server into this store, with its files, history and kept analyses", epilog=told)
  fetch.add_argument("database")
  fetch.add_argument("trialCode")
  fetch.add_argument("server", help="the server's address, such as https://trials.example.edu")
  fetch.add_argument("--place", help="the place it goes in here")
  fetch.set_defaults(handler=_commandFetch)
  merge = sub.add_parser("merge", help="bring in the values of the same trial from a server's store: those this one lacks", epilog=told)
  merge.add_argument("database")
  merge.add_argument("trialCode")
  merge.add_argument("server", nargs="?", help="the server's address, such as https://trials.example.edu")
  merge.add_argument("--bundle", help="a bundle written by 'openfurrow export --bundle' instead of a server, for a store with no network")
  merge.set_defaults(handler=_commandMerge)


def _serverFor(address: str) -> Server:
  # A server without sign-in, which answers on this machine only, takes no token.
  if not needsAToken(address) and not os.environ.get(tokenVariable):
    return Server(address, None)
  return Server(address, os.environ.get(tokenVariable) or secretFromInput("Token: "))


def _commandSend(args) -> int:
  workspace = Workspace.open(args.database, Actor.operator("cli"))
  moved = sendTrial(workspace, args.trialCode, _serverFor(args.server), args.place)
  if moved.carried:
    print(f"Sent '{moved.trialCode}' to {moved.server}; its content hash there is the one here ({moved.contentHash[:12]})")
  else:
    print(f"{moved.server} has '{moved.trialCode}' as it is here already ({moved.contentHash[:12]})")
  return 0


def _commandMerge(args) -> int:
  workspace = Workspace.open(args.database, Actor.operator("cli"))
  if (args.server is None) == (args.bundle is None):
    raise StoreError("merge takes a server's address or --bundle, not both and not neither")
  if args.bundle is not None:
    with open(args.bundle, "rb") as handle:
      content, fromWhere = handle.read(), os.path.basename(args.bundle)
  else:
    server = _serverFor(args.server)
    content, fromWhere = server.bundleOf(args.trialCode), server.address
  report = mergeFrom(workspace, args.trialCode, content, fromWhere)
  print(f"Merged '{args.trialCode}' from {fromWhere}: {report.added} values added, {report.same} already the same, {len(report.disagreements)} disagreed about")
  for one in report.disagreements:
    print(f"  plot {one.plotNumber} {one.assessmentCode}{'' if one.subsample is None else f' subsample {one.subsample}'}: here {one.here!r}, there {one.there!r}")
  if report.deviationsAdded or report.deviationsSame:
    print(f"  deviations: {report.deviationsAdded} brought in, {report.deviationsSame} already the same")
  for one in report.deviationsDisagreed:
    print(f"  deviation {one.hereNumber} here, {one.thereNumber} there: withdrawn {'here' if one.withdrawnHere else 'there'} only; "
          f"neither was changed ({one.description})")
  print(f"Content hash here is now {workspace.contentHashFor(args.trialCode)[:12]}")
  return 0 if report.settled else 1


def _commandFetch(args) -> int:
  workspace = Workspace.create(args.database, Actor.operator("cli"))
  moved = fetchTrial(workspace, args.trialCode, _serverFor(args.server), args.place)
  if moved.carried:
    print(f"Fetched '{moved.trialCode}' from {moved.server}; its content hash here is the one there ({moved.contentHash[:12]})")
  else:
    print(f"This store has '{moved.trialCode}' as it is there already ({moved.contentHash[:12]})")
  return 0
