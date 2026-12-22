# SPDX-License-Identifier: Apache-2.0
"""`openfurrow setup`: a store ready for a group in one step."""

from __future__ import annotations

import getpass
import sys
from pathlib import Path

from openfurrow.identity import Actor, IdentityError, RoleAssignment
from openfurrow.store.database import displayLocation
from openfurrow.workspace import Workspace

backupTaskName = "backup"


def addSetupCommand(sub) -> None:
  setup = sub.add_parser("setup", help="make a store ready for a group: an administrator, sign-in by account, a backup every night",
                         epilog="The password is asked for, or read as one line of standard input. A store that has an administrator is left alone.")
  setup.add_argument("database")
  setup.add_argument("--administrator", required=True, metavar="USERNAME", help="the account that manages the rest on the Administration pages")
  setup.add_argument("--display-name", dest="displayName", help="the administrator's name as others see it (default: the user name)")
  setup.add_argument("--backups", metavar="FOLDER", help="where the nightly backup goes; 'backups' beside a SQLite store unless given")
  setup.set_defaults(handler=_commandSetup)


def addDesktopCommand(sub) -> None:
  desktop = sub.add_parser("desktop", help="open OpenFurrow for yourself: in the browser, on a store in your documents, until its pages are closed",
                           epilog="Makes the store the first time, copies it once a day, and upgrades it after a new version is installed.")
  desktop.add_argument("--store", help="another store than trials.db in the folder OpenFurrow of your documents")
  desktop.add_argument("--no-page", dest="showPage", action="store_false", help="do not open the browser")
  desktop.add_argument("--stop", action="store_true", help="stop the one that runs")
  desktop.set_defaults(handler=_commandDesktop)


def _commandDesktop(args) -> int:
  from openfurrow.desktop import defaultStore, openDesktop, stateFolder, stopDesktop
  if args.stop:
    print("Stopped" if stopDesktop(stateFolder()) else "It was not running")
    return 0
  store = Path(args.store).resolve() if args.store else defaultStore()
  print(f"OpenFurrow on {store}; Ctrl-C stops it")
  openDesktop(store, stateFolder(), args.showPage)
  return 0


def secretFromInput(prompt: str) -> str:
  """A secret typed unseen, or one line of standard input."""
  secret = getpass.getpass(prompt) if sys.stdin is not None and sys.stdin.isatty() else sys.stdin.readline().rstrip("\r\n")
  if not secret:
    raise IdentityError("nothing was given")
  return secret


def passwordFromInput() -> str:
  if sys.stdin is not None and sys.stdin.isatty():
    password = getpass.getpass("Password: ")
    if password != getpass.getpass("The same again: "):
      raise IdentityError("the two passwords differ")
  else:
    password = sys.stdin.readline().rstrip("\r\n")
  if not password:
    raise IdentityError("no password was given")
  return password


def _commandSetup(args) -> int:
  workspace = Workspace.create(args.database, Actor.operator("cli"))
  holders = {assignment.userName for assignment in workspace.assignments()
             if assignment.roleCode == "administrator" and assignment.scope == "server" and assignment.userName}
  if holders:
    raise IdentityError(f"'{displayLocation(args.database)}' has an administrator already: {', '.join(sorted(holders))}")
  workspace.createAccount(args.administrator, args.displayName or args.administrator, None, passwordFromInput())
  workspace.assignRole(RoleAssignment(roleCode="administrator", scope="server", userName=args.administrator))
  workspace.setSetting("server", "identity.signInMode", "accounts")
  if not any(task.kind == "backup" for task in workspace.tasks()):
    workspace.createTask(backupTaskName, "backup", {} if args.backups is None else {"folder": args.backups})
  print(f"'{displayLocation(args.database)}' is ready: '{args.administrator}' signs in and manages the rest under Administration.")
  print("A backup is made every night while the scheduler runs.")
  return 0
