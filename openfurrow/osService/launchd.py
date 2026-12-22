# SPDX-License-Identifier: Apache-2.0
"""OpenFurrow's services under launchd: two system daemons, their property lists in /Library/LaunchDaemons."""

from __future__ import annotations

import os
import plistlib
import re
import subprocess
import time
from pathlib import Path

from openfurrow.osService.deployment import (
  Deployment, DeploymentError, Role, ServiceState, deploymentOf, hostModule, serviceCode, serviceName,
)
from openfurrow.osService.posixAccount import accountComment, elevationHint, give, groupNote, isElevated, run, takeBack

__all__ = ["check", "elevationHint", "failedStartsAgain", "install", "installed", "isElevated", "start", "state",
           "stop", "uninstall"]

failedStartsAgain = False

daemonFolder = Path("/Library/LaunchDaemons")
exitSeconds = 60
firstAccountNumber, lastAccountNumber = 300, 499
bootoutInProgress = 36


def account(suffix: str | None) -> str:
  return "_openfurrow" + (f"-{suffix}" if suffix else "")


def daemonPath(name: str) -> Path:
  return daemonFolder / f"{name}.plist"


def propertyList(deployment: Deployment, role: Role) -> bytes:
  name = deployment.name(role)
  user = account(deployment.suffix)
  earlyOutput = str(deployment.logsFolder / f"{name}.launchd.log")
  return plistlib.dumps({
    "Label": name,
    "ProgramArguments": [str(deployment.python), "-P", "-m", hostModule,
                         *deployment.hostArguments(role, readsEnvironmentFile=True)],
    "UserName": user,
    "GroupName": user,
    "RunAtLoad": True,
    "KeepAlive": {"SuccessfulExit": False},
    "ExitTimeOut": exitSeconds,
    "StandardOutPath": earlyOutput,
    "StandardErrorPath": earlyOutput,
  })


def deploymentOfPropertyList(data: bytes) -> tuple[Role, Deployment]:
  """The role and the deployment a property list written by `propertyList` says."""
  command = plistlib.loads(data).get("ProgramArguments", [])
  if command[1:4] != ["-P", "-m", hostModule]:
    raise DeploymentError("the daemon is not one OpenFurrow installed: it does not run OpenFurrow's service process")
  return deploymentOf(command[0], command[4:])


def check(deployment: Deployment) -> None:
  serviceCode(deployment.python)


def _listed(name: str) -> subprocess.CompletedProcess:
  return subprocess.run(["launchctl", "print", f"system/{name}"], capture_output=True, text=True)


def stateIn(listing: str) -> ServiceState:
  """The state launchctl print shows of a loaded daemon: running, or stopped while it waits to be started."""
  return ServiceState.running if re.search(r"^\s*state = running$", listing, re.MULTILINE) else ServiceState.stopped


def state(name: str) -> ServiceState:
  if not daemonPath(name).exists():
    return ServiceState.notInstalled
  listing = _listed(name)
  return stateIn(listing.stdout) if listing.returncode == 0 else ServiceState.stopped


def installed(role: Role, suffix: str | None) -> Deployment | None:
  path = daemonPath(serviceName(role, suffix))
  return deploymentOfPropertyList(path.read_bytes())[1] if path.exists() else None


def install(deployment: Deployment) -> None:
  userID, groupID = _makeAccount(account(deployment.suffix))
  serviceCode(deployment.python, user=userID, group=groupID, extra_groups=[])
  give(deployment, userID, groupID)
  if deployment.environmentFile is not None:
    os.chown(deployment.environmentFile, 0, groupID)
    os.chmod(deployment.environmentFile, 0o640)
  for role in Role:
    path = daemonPath(deployment.name(role))
    path.write_bytes(propertyList(deployment, role))
    os.chown(path, 0, 0)
    path.chmod(0o644)


def uninstall(deployment: Deployment) -> None:
  """Remove the property lists of the daemons, which are stopped, and the account the install made."""
  for role in Role:
    daemonPath(deployment.name(role)).unlink(missing_ok=True)
  _removeAccount(deployment)


def start(name: str) -> None:
  if _listed(name).returncode == 0:
    run(["launchctl", "kickstart", f"system/{name}"])
  else:
    run(["launchctl", "bootstrap", "system", str(daemonPath(name))])


def _processIn(listing: str) -> int | None:
  found = re.search(r"^\s*pid = (\d+)$", listing, re.MULTILINE)
  return None if found is None else int(found.group(1))


def _awaitEnd(processID: int) -> None:
  """Wait until a process has ended: launchd stops listing a daemon before its process is gone."""
  deadline = time.monotonic() + exitSeconds
  while time.monotonic() < deadline:
    try:
      os.kill(processID, 0)
    except ProcessLookupError:
      return
    time.sleep(0.1)


def stop(name: str) -> None:
  listing = _listed(name)
  if listing.returncode != 0:
    return
  processID = _processIn(listing.stdout)
  # While the daemon is still ending launchctl answers "operation now in progress"; the daemon is unloaded
  # once launchd no longer lists it, which the caller waits for.
  unloading = subprocess.run(["launchctl", "bootout", f"system/{name}"], capture_output=True, text=True)
  if unloading.returncode not in (0, bootoutInProgress):
    raise DeploymentError(f"launchctl bootout system/{name} failed with exit code {unloading.returncode}: "
                          f"{unloading.stderr.strip()}")
  if processID is not None:
    _awaitEnd(processID)


def numbersIn(listing: str) -> dict[str, int]:
  """The records and their numbers that dscl . -list shows, one "name number" a line."""
  return {name: int(number) for name, number in (line.rsplit(None, 1) for line in listing.splitlines() if line.strip())}


def _numbers(kind: str, key: str) -> dict[str, int]:
  return numbersIn(run(["dscl", ".", "-list", f"/{kind}", key]))


def accountExists(suffix: str | None) -> bool:
  return account(suffix) in _numbers("Users", "UniqueID")


def accountCommands(user: str, users: dict[str, int], groups: dict[str, int]) -> tuple[list[list[str]], int, int]:
  """The commands that make the account, with a group of its name unless there is one."""
  taken = {*users.values(), *groups.values()}
  free = [number for number in range(lastAccountNumber, firstAccountNumber - 1, -1) if number not in taken]
  if not free:
    raise DeploymentError(f"no account number between {firstAccountNumber} and {lastAccountNumber} is free for the "
                          f"service account {user}")
  makesGroup = user not in groups
  groupID = free[0] if makesGroup else groups[user]
  group = [[f"/Groups/{user}"], [f"/Groups/{user}", "PrimaryGroupID", str(groupID)], [f"/Groups/{user}", "Password", "*"]]
  settings = (("UniqueID", str(free[0])), ("PrimaryGroupID", str(groupID)), ("UserShell", "/usr/bin/false"),
              ("NFSHomeDirectory", "/var/empty"), ("Password", "*"), ("IsHidden", "1"),
              ("RealName", accountComment + (groupNote if makesGroup else "")))
  records = [*(group if makesGroup else []), [f"/Users/{user}"], *[[f"/Users/{user}", key, value] for key, value in settings]]
  return [["dscl", ".", "-create", *record] for record in records], free[0], groupID


def _makeAccount(user: str) -> tuple[int, int]:
  """The account's user and group numbers; the account is made when it does not exist."""
  users = _numbers("Users", "UniqueID")
  if user in users:
    return users[user], int(run(["dscl", ".", "-read", f"/Users/{user}", "PrimaryGroupID"]).split()[1])
  commands, userID, groupID = accountCommands(user, users, _numbers("Groups", "PrimaryGroupID"))
  for command in commands:
    run(command)
  return userID, groupID


def _removeAccount(deployment: Deployment) -> None:
  """Remove the account when the install made it, which its name in full says; one made by anyone else stays."""
  user = account(deployment.suffix)
  users = _numbers("Users", "UniqueID")
  if user not in users:
    return
  comment = " ".join(run(["dscl", ".", "-read", f"/Users/{user}", "RealName"]).split()[1:])
  if not comment.startswith(accountComment):
    return
  takeBack(deployment, users[user])
  run(["dscl", ".", "-delete", f"/Users/{user}"])
  if comment.endswith(groupNote) and user in _numbers("Groups", "PrimaryGroupID"):
    run(["dscl", ".", "-delete", f"/Groups/{user}"])
