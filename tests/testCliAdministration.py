# SPDX-License-Identifier: Apache-2.0
"""The command line does what the administration pages do."""

import datetime
import io
import json

import pytest

import taskKindsForTests  # noqa: F401
from openfurrow import Workspace
from openfurrow.cli.main import main
from openfurrow.identity import Actor, ActorKind, Permission, RoleAssignment, RoleDefinition
from openfurrow.retention import retentionTaskName

from storeHelpers import standardPath, standardStudy

password = "correct horse battery"
scimBase = "https://openfurrow.example.org/scim/campus/v2"


@pytest.fixture
def database(newStore):
  location = newStore("cli")
  operator = Workspace.create(location)
  standardStudy(operator)
  for userName in ("ana", "ben"):
    operator.createAccount(userName, userName.title(), None, password)
  operator.assignRole(RoleAssignment(roleCode="administrator", scope="server", userName="ana"))
  return location


@pytest.fixture
def run(capsys, monkeypatch):
  def command(*arguments, standardInput=""):
    monkeypatch.setattr("sys.stdin", io.StringIO(standardInput))
    code = main(list(arguments))
    captured = capsys.readouterr()
    return code, captured.out, captured.err

  return command


def done(result) -> str:
  code, output, error = result
  assert code == 0, error
  return output


def refused(result) -> str:
  code, output, error = result
  assert code == 1 and output == "", (code, output)
  return error


def testTasksAreAddedOfAKindAndDeleted(database, run):
  kinds = {line.split("\t")[0]: line.split("\t")[1:] for line in done(run("task", "kinds", database)).splitlines()}
  assert kinds["testEcho"] == ["*/10 * * * *", "60 seconds", "message"]
  assert kinds["retentionPrune"] == ["15 3 * * *", "1800 seconds", "-"]
  assert kinds["federationRefresh"][2] == "provider"

  added = done(run("task", "add", database, "echo", "testEcho", "message=hello"))
  assert added.startswith("Added task 'echo' of kind testEcho: */10 * * * * (UTC), time limit 60 seconds, next run 20")
  operator = Workspace.open(database)
  assert operator.task("echo").parameters == {"message": "hello"}
  assert done(run("task", "add", database, "nap", "testSleep", "seconds=1.5")) != ""
  assert operator.task("nap").parameters == {"seconds": 1.5}
  assert "task 'echo' already exists" in refused(run("task", "add", database, "echo", "testEcho", "message=again"))
  assert "a testEcho task does not take {'words': 'hello'}" in refused(run("task", "add", database, "other", "testEcho", "words=hello"))
  assert "'message' is not a parameter: write each once, as PARAMETER=VALUE" in refused(
    run("task", "add", database, "other", "testEcho", "message"))
  assert "no task kind 'nothing'" in refused(run("task", "add", database, "other", "nothing"))

  runID = operator.runTaskNow("nap")
  assert "task 'nap' has a run requested or running" in refused(run("task", "delete", database, "nap"))
  assert f"task '{retentionTaskName}' is kept for the store's own retention" in refused(run("task", "delete", database, retentionTaskName))
  assert "task 'missing' not found" in refused(run("task", "delete", database, "missing"))
  assert done(run("task", "delete", database, "echo")) == "Deleted task 'echo' and its runs\n"
  assert [task.name for task in operator.tasks()] == ["nap", retentionTaskName] and operator.taskRuns("nap")[0].runID == runID
  events = [(event.actorKind, event.surface, event.action, event.detail["task"]) for event in operator.auditEvents()
            if event.action.startswith("task.") and event.detail["task"] == "echo"]
  assert events == [("operator", "cli", "task.delete", "echo"), ("operator", "cli", "task.create", "echo")]


def testAGroupAndARoleAreDeleted(database, run):
  operator = Workspace.open(database)
  operator.createGroup("team")
  operator.setMembership("team", "ben", True)
  operator.assignRole(RoleAssignment(roleCode="analyst", scope=f"place:{standardPath}", groupName="team"))
  operator.defineRole(RoleDefinition(roleCode="fieldLead", name="Field lead", permissions=[Permission.view]))
  operator.assignRole(RoleAssignment(roleCode="fieldLead", scope="server", userName="ben"))

  assert "role 'fieldLead' is still given to someone" in refused(run("role", "delete", database, "fieldLead"))
  assert "no custom role 'administrator'" in refused(run("role", "delete", database, "administrator"))
  done(run("role", "unassign", database, "fieldLead", "server", "--user", "ben"))
  assert done(run("role", "delete", database, "fieldLead")) == "Deleted role 'fieldLead'\n"
  assert "fieldLead" not in operator.roles()

  assert "no group 'nobody'" in refused(run("group", "delete", database, "nobody"))
  assert done(run("group", "delete", database, "team")) == "Deleted group 'team' and the roles given to it\n"
  assert operator.groups() == [] and [given.groupName for given in operator.assignments()] == [None]
  assert done(run("group", "list", database)) == ""


def testTheRolesGivenAreListedWithinAScope(database, run):
  operator = Workspace.open(database)
  operator.addPlace("station", "second", "Second")
  operator.assignRole(RoleAssignment(roleCode="analyst", scope=f"place:{standardPath}", userName="ben"))
  operator.assignRole(RoleAssignment(roleCode="viewer", scope="place:station/second", userName="ben"))
  everything = done(run("role", "assignments", database)).splitlines()
  assert everything == ["administrator\tserver\tuser ana", f"analyst\tplace:{standardPath}\tuser ben",
                        "viewer\tplace:station/second\tuser ben"]
  assert done(run("role", "assignments", database, "--scope", "place:station/trials")).splitlines() == [everything[1]]
  assert done(run("role", "assignments", database, "--scope", "place:station")).splitlines() == everything[1:]
  assert "no place 'nowhere'" in refused(run("role", "assignments", database, "--scope", "place:nowhere"))


def testAnAccountIsShownInFullAndItsDetailsLanguageAndTokensAreChanged(database, run):
  operator = Workspace.open(database)
  operator.createGroup("team")
  operator.setMembership("team", "ben", True)
  operator.assignRole(RoleAssignment(roleCode="analyst", scope=f"place:{standardPath}", groupName="team"))
  operator.assignRole(RoleAssignment(roleCode="viewer", scope="server", userName="ben"))
  account = next(account for account in operator.accounts() if account.userName == "ben")
  ben = operator.actingAs(Actor(kind=ActorKind.account, accountID=account.accountID, userName="ben", surface="web"))
  ben.issueAPIToken("pipeline", 30)
  ben.issueAPIToken("notebook", None)

  assert done(run("account", "set", database, "Ben", "--display-name", "Ben Okafor", "--email", "ben@example.org")) == (
    "Account 'ben': Ben Okafor, e-mail ben@example.org\n")
  assert done(run("account", "set", database, "ben", "--no-email")) == "Account 'ben': Ben Okafor, e-mail -\n"
  assert done(run("account", "set", database, "ben", "--email", "b@example.org")) == "Account 'ben': Ben Okafor, e-mail b@example.org\n"
  assert "name what to change" in refused(run("account", "set", database, "ben"))
  assert "an account needs a display name" in refused(run("account", "set", database, "ben", "--display-name", " "))
  assert "no account 'nobody'" in refused(run("account", "set", database, "nobody", "--no-email"))

  assert done(run("account", "language", database, "ben", "fr")) == "The pages of 'ben' are in fr\n"
  assert "'xx' is not one of the locales" in refused(run("account", "language", database, "ben", "xx"))
  shown = done(run("account", "show", database, "BEN")).splitlines()
  assert shown[:6] == ["Account: ben (Ben Okafor), active", "E-mail: b@example.org", "Language: fr", "Group: team",
                       f"Role: analyst at place:{standardPath} through group team", "Role: viewer at server"]
  assert [line.split("\t")[0] for line in shown[6:]] == ["API token: notebook", "API token: pipeline"]
  assert shown[6].split("\t")[2].startswith("expires 20") and shown[7].split("\t")[2].startswith("expires 20")
  assert done(run("account", "language", database, "ben")) == "'ben' has no preferred language\n"
  assert "no account 'nobody'" in refused(run("account", "show", database, "nobody"))

  listed = done(run("token", "list", database, "ben")).splitlines()
  assert listed == shown[6:] and all(line.split("\t")[1].startswith("made 20") for line in listed)
  assert done(run("token", "revoke", database, "ben", "pipeline")) == "Revoked the API token 'pipeline' of 'ben'\n"
  assert "account 'ben' has no API token named 'pipeline'" in refused(run("token", "revoke", database, "ben", "pipeline"))
  assert [token.name for token in operator.apiTokens("ben")] == ["notebook"]
  assert done(run("token", "list", database, "ana")) == "(no API tokens)\n"
  events = [(event.actorKind, event.surface, event.action) for event in operator.auditEvents()
            if event.action in ("account.details", "account.locale", "token.revoke")]
  assert events == [("operator", "cli", "token.revoke"), ("operator", "cli", "account.locale"),
                    ("operator", "cli", "account.locale"), ("operator", "cli", "account.details"),
                    ("operator", "cli", "account.details"), ("operator", "cli", "account.details")]


def testAProviderIsShownChangedUnlinkedAndRemoved(database, run, tmp_path):
  settings = {"issuer": "https://idp.example.org", "clientID": "openfurrow", "clientSecretVariable": "OPENFURROW_TEST_SECRET",
              "returnURL": "https://openfurrow.example.org/signin/with/idp/return", "groups": "mirror"}
  file = tmp_path / "idp.json"
  file.write_text(json.dumps(settings), encoding="utf-8")
  done(run("provider", "add", database, "idp", "openIDConnect", str(file)))
  done(run("provider", "link", database, "idp", "sub-1", "ben"))
  operator = Workspace.open(database)

  written = json.loads(done(run("provider", "settings", database, "idp")))
  assert written == operator.providers()[0].settings.model_dump(mode="json") and written["clientID"] == "openfurrow"
  file.write_text(json.dumps(written | {"clientID": "openfurrow-2"}), encoding="utf-8")
  assert done(run("provider", "set", database, "idp", str(file))) == "Changed the settings of openIDConnect provider 'idp'\n"
  assert operator.providers()[0].settings.clientID == "openfurrow-2"
  assert "provider 'idp' has these settings already" in refused(run("provider", "set", database, "idp", str(file)))
  file.write_text(json.dumps(written | {"issuer": "https://other.example.org"}), encoding="utf-8")
  assert "'issuer' of provider 'idp' is not changed while identities are linked to it (1)" in refused(
    run("provider", "set", database, "idp", str(file)))
  file.write_text(json.dumps(written | {"issuer": "http://idp.example.org"}), encoding="utf-8")
  assert "must be an https address" in refused(run("provider", "set", database, "idp", str(file)))

  shown = done(run("provider", "show", database, "idp")).splitlines()
  assert shown == ["Provider: idp (openIDConnect), enabled", "Linked identities: 1", "Provisioned: 0 users, 0 groups",
                   "Sessions: 0", "Sign-ins waiting: 0", "Institutions in its discovery list: 0"]
  assert "no identity provider 'nobody'" in refused(run("provider", "show", database, "nobody"))
  assert "'idp' is not a provider to sign in with here" in refused(run("provider", "metadata", database, "idp"))

  assert "no idp identity 'sub-2' is linked" in refused(run("provider", "unlink", database, "idp", "sub-2"))
  assert done(run("provider", "unlink", database, "idp", "sub-1")) == "Unlinked idp identity 'sub-1'\n"
  assert operator.linkedIdentities("ben") == []
  done(run("provider", "link", database, "idp", "sub-1", "ben"))
  removed = done(run("provider", "remove", database, "idp")).splitlines()
  assert removed == ["Removed provider 'idp'; with it went:"] + shown[1:]
  assert operator.providers() == [] and operator.linkedIdentities("ben") == []
  assert "no identity provider 'idp'" in refused(run("provider", "remove", database, "idp"))

  saml = tmp_path / "saml.json"
  saml.write_text(json.dumps({"metadataURL": "https://idp.example.org/metadata", "entityID": "https://openfurrow.example.org/saml",
                              "returnURL": "https://openfurrow.example.org/signin/with/campus/return"}), encoding="utf-8")
  done(run("provider", "add", database, "campus", "saml", str(saml)))
  metadata = done(run("provider", "metadata", database, "campus"))
  assert 'entityID="https://openfurrow.example.org/saml"' in metadata
  assert 'Location="https://openfurrow.example.org/signin/with/campus/return"' in metadata
  assert metadata.encode("utf-8").strip() == operator.samlMetadata("campus").strip()


def testTheAuditLogIsNarrowedAsItsPageNarrowsIt(database, run):
  operator = Workspace.open(database)
  operator.createGroup("team")

  def actions(*options):
    return [line.split("\t")[3] for line in done(run("audit", database, *options)).splitlines()]

  everything = actions("--limit", "100")
  assert everything[:2] == ["group.create", "role.assign"] and everything.count("account.create") == 2
  assert actions("--action", "account.") == ["account.create", "account.create"]
  assert actions("--action", "role.assign") == ["role.assign"]
  assert actions("--actor", "operator", "--limit", "100") == everything and actions("--actor", "ana") == []
  today = datetime.datetime.now(datetime.UTC).date()
  tomorrow, yesterday = today + datetime.timedelta(days=1), today - datetime.timedelta(days=1)
  assert actions("--since", yesterday.isoformat(), "--until", tomorrow.isoformat(), "--limit", "100") == everything
  assert actions("--until", (yesterday - datetime.timedelta(days=1)).isoformat()) == []
  assert actions("--since", (tomorrow + datetime.timedelta(days=1)).isoformat()) == []
  newest = operator.auditEvents(limit=1)[0].eventID
  assert actions("--before", str(newest), "--limit", "100") == everything[1:]
  assert actions("--scope", "place:station", "--action", "place.") == ["place.add", "place.add", "place.add"]
  assert "--since 'yesterday' is not a day; write it YYYY-MM-DD" in refused(run("audit", database, "--since", "yesterday"))
