# SPDX-License-Identifier: Apache-2.0
"""Every operation that may change what is recorded writes to the audit log, or is named here with the reason."""

import ast
import pathlib

from openfurrow.identity.model import Permission

# The permissions that let an actor change something, as against reading it.
changing = frozenset({
  Permission.manageTrials, Permission.enterValues, Permission.editRecord, Permission.editDesign,
  Permission.manageRegistry, Permission.manageAccess, Permission.manageRetention, Permission.manageArchive,
  Permission.manageTasks, Permission.keepAnalyses, Permission.approveStudy, Permission.inspectQuality,
  Permission.changeSettings,
})
# Operations that take one of those permissions and write nothing of their own to the audit log.
# Each is either a reading that only a manager may make, or a write recorded somewhere else, as said.
allowed = {
  "accounts": "lists the accounts",
  "editing": "says what may be edited and until when",
  "assignmentsWithin": "lists who holds what where",
  "brapiSetImageContent": "keeps the bytes as an attachment, which records attachment.add",
  "groups": "lists the groups",
  "health": "reads how the installation is",
  "invitations": "lists the invitations of a trial",
  "keepRunFile": "keeps a file of a task's run, which the run itself records",
  "linkedIdentities": "lists what a provider holds for an account",
  "previewPruning": "says what a pruning would remove and changes nothing",
  "providerHoldings": "reads what a provider holds",
  "providers": "lists the identity providers",
  "qualification": "reads one qualification report",
  "qualifications": "lists the qualification reports",
  "recordLaboratoryResults": "writes values, which record value.record and their revisions",
  "retentionStatus": "reads what is held and what the rules let go",
  "runFile": "reads a file of a task's run",
  "schedulers": "lists the schedulers that have checked in",
  "task": "reads one scheduled task",
  "taskKinds": "lists the kinds of task",
  "taskRuns": "lists a task's runs",
  "tasks": "lists the scheduled tasks",
  "workloadRule": "reads one workload rule",
  "workloadRules": "lists the workload rules",
}
records = ("_audit", "_recordAs", "_writeRevisions", "_recordValuesIn")


def operations():
  """Every public operation of the facade that takes a changing permission, and whether it records anything."""
  found = {}
  for path in [*pathlib.Path("openfurrow").glob("*.py"), *pathlib.Path("openfurrow/operations").glob("*.py")]:
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
      if not isinstance(node, ast.FunctionDef) or node.name.startswith("_"):
        continue
      body = ast.dump(node)
      asksForOne = any(f"attr='{permission.value}'" in body for permission in changing)
      # editPackage and the value writers work out which permission they need, so the name is not in the call.
      worksItOut = "_requireEditable" in body or "_editPermissionOf" in body
      if asksForOne or worksItOut:
        found[node.name] = any(name in body for name in records)
  return found


def testEveryChangeIsRecordedOrSaidWhyNot():
  silent = {name for name, records in operations().items() if not records}
  assert silent == set(allowed), (
    "an operation that may change something records nothing: " + ", ".join(sorted(silent - set(allowed)))
    + ("; and these are named but now record: " + ", ".join(sorted(set(allowed) - silent)) if set(allowed) - silent else "")
  )


def testTheProbeSeesTheOperationsItIsMeantTo():
  """The parse is worth nothing if it finds nothing; these must be among what it reads, and all of them record."""
  found = operations()
  watched = ("addPackage", "closeTrial", "keepAnalysis", "takeSample", "editPackage", "recordInspection", "importObservationFile", "addAttachment")
  assert set(watched) <= set(found)
  assert all(found[name] for name in watched)
