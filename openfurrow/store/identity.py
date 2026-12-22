# SPDX-License-Identifier: Apache-2.0
"""Accounts, groups, roles, assignments and tokens in the store."""

from __future__ import annotations

import datetime
import hashlib
import json
import secrets

from sqlalchemy import delete, or_, select
from sqlalchemy.orm import Session

from openfurrow.identity.model import (
  APIToken,
  Account,
  Actor,
  ActorKind,
  Group,
  IdentityError,
  Permission,
  RoleAssignment,
  RoleDefinition,
  builtInRoles,
  normalizedUserName,
)
from openfurrow.identity.passwords import hashPassword, passwordMatches
from openfurrow.store.database import (
  AccountGroupRow,
  AccountRow,
  AuthTokenRow,
  CustomRoleRow,
  GroupMemberRow,
  RoleAssignmentRow,
  WorkloadRuleRow,
)
from openfurrow.store.hierarchy import scopeChain, storedScope, writtenScope

wrongSignIn = "the user name or the password is wrong"


def now() -> datetime.datetime:
  return datetime.datetime.now(datetime.UTC).replace(tzinfo=None)


def accountOf(row: AccountRow) -> Account:
  return Account(accountID=row.accountID, userName=row.userName, displayName=row.displayName, email=row.email,
                 locale=row.locale, active=row.active)


def accountRow(session: Session, userName: str) -> AccountRow:
  row = session.execute(select(AccountRow).where(AccountRow.userName == normalizedUserName(userName))).scalar_one_or_none()
  if row is None:
    raise IdentityError(f"no account '{userName}'")
  return row


def createAccount(session: Session, userName: str, displayName: str, email: str | None, password: str | None) -> Account:
  name = normalizedUserName(userName)
  if not displayName.strip():
    raise IdentityError("an account needs a display name")
  if session.execute(select(AccountRow).where(AccountRow.userName == name)).scalar_one_or_none() is not None:
    raise IdentityError(f"account '{name}' already exists")
  row = AccountRow(userName=name, displayName=displayName.strip(), email=email, locale=None, active=True,
                   passwordHash=None if password is None else hashPassword(password), createdAt=now())
  session.add(row)
  session.flush()
  return accountOf(row)


def listAccounts(session: Session) -> list[Account]:
  return [accountOf(row) for row in session.execute(select(AccountRow).order_by(AccountRow.userName)).scalars().all()]


def setPassword(session: Session, userName: str, password: str) -> None:
  accountRow(session, userName).passwordHash = hashPassword(password)
  session.flush()


def requirePassword(session: Session, userName: str, current: str | None) -> None:
  """Refuse unless `current` is the account's password; an account without one has nothing to give."""
  held = accountRow(session, userName).passwordHash
  if held is not None and not passwordMatches(current or "", held):
    raise IdentityError("the present password is wrong")


def endTokens(session: Session, userName: str, keepSession: str | None, revokeTokens: bool) -> int:
  """End an account's sessions but the one kept, and its API tokens if asked."""
  row = AuthTokenRow.__table__
  ending = row.delete().where(row.c.accountID == accountRow(session, userName).accountID)
  if keepSession is not None:
    ending = ending.where(row.c.tokenHash != _hashed(keepSession))
  if not revokeTokens:
    ending = ending.where(row.c.kind == "session")
  return session.execute(ending).rowcount


def setActive(session: Session, userName: str, active: bool) -> None:
  row = accountRow(session, userName)
  row.active = active
  if not active:
    session.execute(AuthTokenRow.__table__.delete().where(AuthTokenRow.accountID == row.accountID))
  session.flush()


def setDetails(session: Session, userName: str, displayName: str, email: str | None) -> tuple[Account, Account]:
  """Change an account's display name and e-mail; the account as it was and as it is."""
  row = accountRow(session, userName)
  if not displayName.strip():
    raise IdentityError("an account needs a display name")
  before = accountOf(row)
  row.displayName, row.email = displayName.strip(), (email or "").strip() or None
  session.flush()
  return before, accountOf(row)


def setLocale(session: Session, userName: str, locale: str | None) -> None:
  accountRow(session, userName).locale = locale
  session.flush()


def signIn(session: Session, userName: str, password: str) -> Account:
  """The account a user name and password belong to; one message for every refusal, so names are not revealed."""
  try:
    row = accountRow(session, userName)
  except IdentityError:
    raise IdentityError(wrongSignIn) from None
  if row.passwordHash is None or not row.active or not passwordMatches(password, row.passwordHash):
    raise IdentityError(wrongSignIn)
  return accountOf(row)


def createGroup(session: Session, name: str) -> Group:
  if not name.strip():
    raise IdentityError("a group needs a name")
  if session.execute(select(AccountGroupRow).where(AccountGroupRow.name == name.strip())).scalar_one_or_none():
    raise IdentityError(f"group '{name}' already exists")
  row = AccountGroupRow(name=name.strip())
  session.add(row)
  session.flush()
  return Group(groupID=row.groupID, name=row.name, members=[])


def groupRow(session: Session, name: str) -> AccountGroupRow:
  row = session.execute(select(AccountGroupRow).where(AccountGroupRow.name == name)).scalar_one_or_none()
  if row is None:
    raise IdentityError(f"no group '{name}'")
  return row


def setMembership(session: Session, groupName: str, userName: str, member: bool) -> None:
  group, account = groupRow(session, groupName), accountRow(session, userName)
  if group.providerName is not None:
    raise IdentityError(f"group '{groupName}' is mirrored from {group.providerName}, which alone sets its members")
  existing = session.get(GroupMemberRow, (group.groupID, account.accountID))
  if member and existing is None:
    session.add(GroupMemberRow(groupID=group.groupID, accountID=account.accountID))
  elif not member and existing is not None:
    session.delete(existing)
  session.flush()


def listGroups(session: Session) -> list[Group]:
  groups = []
  for row in session.execute(select(AccountGroupRow).order_by(AccountGroupRow.name)).scalars().all():
    members = session.execute(
      select(AccountRow.userName).join(GroupMemberRow, GroupMemberRow.accountID == AccountRow.accountID)
      .where(GroupMemberRow.groupID == row.groupID).order_by(AccountRow.userName)
    ).scalars().all()
    groups.append(Group(groupID=row.groupID, name=row.name, members=list(members), providerName=row.providerName))
  return groups


def deleteGroup(session: Session, name: str) -> list[tuple[str, str]]:
  """Delete a group, its memberships and the roles given to it."""
  group = groupRow(session, name)
  if group.providerName is not None:
    raise IdentityError(f"group '{name}' is mirrored from {group.providerName}, which alone removes it")
  rows = session.execute(select(RoleAssignmentRow).where(RoleAssignmentRow.groupID == group.groupID)
                         .order_by(RoleAssignmentRow.assignmentID)).scalars().all()
  given = [(row.roleCode, writtenScope(session, row.scope)) for row in rows]
  session.delete(group)
  session.flush()
  return given


def defineRole(session: Session, role: RoleDefinition) -> None:
  if role.roleCode in builtInRoles:
    raise IdentityError(f"'{role.roleCode}' is a built-in role")
  if not role.name:
    raise IdentityError(f"role '{role.roleCode}' needs a name")
  if not role.permissions:
    raise IdentityError(f"role '{role.roleCode}' needs a permission: a role that holds none gives nothing")
  text = json.dumps(sorted(permission.value for permission in role.permissions))
  row = session.get(CustomRoleRow, role.roleCode)
  if row is None:
    session.add(CustomRoleRow(roleCode=role.roleCode, name=role.name, permissionsJSON=text))
  else:
    row.name, row.permissionsJSON = role.name, text
  session.flush()


def roles(session: Session) -> dict[str, RoleDefinition]:
  defined = dict(builtInRoles)
  for row in session.execute(select(CustomRoleRow)).scalars().all():
    defined[row.roleCode] = RoleDefinition(
      roleCode=row.roleCode, name=row.name, permissions=frozenset(Permission(p) for p in json.loads(row.permissionsJSON)),
    )
  return defined


def deleteRole(session: Session, roleCode: str) -> None:
  row = session.get(CustomRoleRow, roleCode)
  if row is None:
    raise IdentityError(f"no custom role '{roleCode}'")
  if session.execute(select(RoleAssignmentRow).where(RoleAssignmentRow.roleCode == roleCode)).first():
    raise IdentityError(f"role '{roleCode}' is still given to someone")
  session.delete(row)
  session.flush()


def assignRole(session: Session, assignment: RoleAssignment, given: bool = True) -> None:
  if assignment.roleCode not in roles(session):
    raise IdentityError(f"no role '{assignment.roleCode}'")
  holders = [assignment.userName, assignment.groupName, assignment.ruleName]
  if sum(holder is not None for holder in holders) != 1:
    raise IdentityError("a role is given to exactly one of an account, a group or a workload rule")
  accountID = None if assignment.userName is None else accountRow(session, assignment.userName).accountID
  groupID = None if assignment.groupName is None else groupRow(session, assignment.groupName).groupID
  if assignment.ruleName is not None and session.get(WorkloadRuleRow, assignment.ruleName) is None:
    raise IdentityError(f"no workload rule '{assignment.ruleName}'")
  stored = storedScope(session, assignment.scope)
  holder = (RoleAssignmentRow.accountID == accountID if accountID is not None
            else RoleAssignmentRow.groupID == groupID if groupID is not None
            else RoleAssignmentRow.ruleName == assignment.ruleName)
  existing = session.execute(select(RoleAssignmentRow).where(
    RoleAssignmentRow.roleCode == assignment.roleCode, RoleAssignmentRow.scope == stored, holder)).scalar_one_or_none()
  if given and existing is None:
    session.add(RoleAssignmentRow(roleCode=assignment.roleCode, scope=stored, accountID=accountID, groupID=groupID,
                                  ruleName=assignment.ruleName))
  elif not given:
    if existing is None:
      raise IdentityError(f"role '{assignment.roleCode}' is not given there")
    session.delete(existing)
  session.flush()


def _assignment(session: Session, row: RoleAssignmentRow) -> RoleAssignment:
  return RoleAssignment(
    roleCode=row.roleCode, scope=writtenScope(session, row.scope),
    userName=None if row.accountID is None else session.get(AccountRow, row.accountID).userName,
    groupName=None if row.groupID is None else session.get(AccountGroupRow, row.groupID).name,
    ruleName=row.ruleName,
  )


def listAssignments(session: Session) -> list[RoleAssignment]:
  rows = session.execute(select(RoleAssignmentRow).order_by(RoleAssignmentRow.assignmentID)).scalars().all()
  return [_assignment(session, row) for row in rows]


def assignmentsOfRule(session: Session, ruleName: str) -> list[RoleAssignment]:
  rows = session.execute(select(RoleAssignmentRow).where(RoleAssignmentRow.ruleName == ruleName)
                         .order_by(RoleAssignmentRow.assignmentID)).scalars().all()
  return [_assignment(session, row) for row in rows]


def accountsHolding(session: Session, permission: Permission) -> list[str]:
  """The active accounts that hold a permission at the server."""
  carrying = [code for code, role in roles(session).items() if permission in role.permissions]
  given = (RoleAssignmentRow.scope == "server", RoleAssignmentRow.roleCode.in_(carrying))
  themselves = select(RoleAssignmentRow.accountID).where(*given, RoleAssignmentRow.accountID.is_not(None))
  throughAGroup = (select(GroupMemberRow.accountID)
                   .join(RoleAssignmentRow, RoleAssignmentRow.groupID == GroupMemberRow.groupID).where(*given))
  return list(session.execute(
    select(AccountRow.userName).where(AccountRow.active.is_(True), or_(AccountRow.accountID.in_(themselves),
                                                                       AccountRow.accountID.in_(throughAGroup)))
    .order_by(AccountRow.userName)).scalars().all())


def _heldBy(session: Session, actor: Actor):
  """The condition that picks an actor's role assignments."""
  if actor.kind is ActorKind.workload:
    rule = session.get(WorkloadRuleRow, actor.ruleName)
    return RoleAssignmentRow.ruleName == rule.ruleName if rule is not None and rule.enabled else None
  account = session.get(AccountRow, actor.accountID)
  if account is None or not account.active:
    return None
  groupIDs = session.execute(select(GroupMemberRow.groupID).where(GroupMemberRow.accountID == account.accountID)).scalars().all()
  return or_(RoleAssignmentRow.accountID == account.accountID, RoleAssignmentRow.groupID.in_(groupIDs))


def permissionsAt(session: Session, actor: Actor, scope: str) -> frozenset[Permission]:
  """What an actor may do at a scope: every permission for everyone, the operator and the scheduler."""
  if actor.holdsEverything:
    return frozenset(Permission)
  held = _heldBy(session, actor)
  if held is None:
    return frozenset()
  stored = [entry for entry, _ in scopeChain(session, scope)]
  codes = session.execute(select(RoleAssignmentRow.roleCode).where(RoleAssignmentRow.scope.in_(stored), held)).scalars().all()
  defined = roles(session)
  return frozenset(permission for code in codes for permission in defined[code].permissions)


def scopesGranting(session: Session, actor: Actor, permission: Permission) -> list[str]:
  """The written scopes where a role given to the actor carries a permission, the server first."""
  if actor.holdsEverything:
    return ["server"]
  held = _heldBy(session, actor)
  if held is None:
    return []
  defined = roles(session)
  rows = session.execute(select(RoleAssignmentRow.roleCode, RoleAssignmentRow.scope).where(held)).all()
  scopes = {writtenScope(session, scope) for code, scope in rows if permission in defined[code].permissions}
  return sorted(scopes, key=lambda scope: (scope != "server", scope))


def scopesWithAssignments(session: Session, actor: Actor) -> list[str]:
  """The written scopes where an account holds a role itself or through a group."""
  held = _heldBy(session, actor)
  if held is None:
    return []
  scopes = session.execute(select(RoleAssignmentRow.scope).where(held)).scalars().all()
  return sorted({writtenScope(session, scope) for scope in scopes})


def _hashed(token: str) -> str:
  return hashlib.sha256(token.encode("ascii")).hexdigest()


def issueToken(session: Session, userName: str, kind: str, lifetime: datetime.timedelta | None, name: str | None) -> str:
  """A new session, API token or authorization code for an account; only its hash is kept."""
  if kind not in ("session", "api", "code"):
    raise IdentityError(f"a token is a session, an api token or a code, not '{kind}'")
  account = accountRow(session, userName)
  if not account.active:
    raise IdentityError(f"account '{userName}' is not active")
  if kind == "api":
    if name is None or not name.strip():
      raise IdentityError("an API token needs a name, which tells it from the account's others")
    name = name.strip()
    if _apiToken(session, account.accountID, name) is not None:
      raise IdentityError(f"account '{account.userName}' has an API token named '{name}' already; revoke that one "
                          "or choose another name")
  token = secrets.token_urlsafe(32)
  issued = now()
  session.add(AuthTokenRow(tokenHash=_hashed(token), accountID=account.accountID, kind=kind, name=name, createdAt=issued,
                           expiresAt=None if lifetime is None else issued + lifetime))
  session.flush()
  return token


def actorForToken(session: Session, token: str, kind: str, surface: str) -> Actor:
  """Who a session or API token stands for."""
  row = session.get(AuthTokenRow, _hashed(token)) if token.isascii() else None
  if row is None or row.kind != kind:
    raise IdentityError("the token is not valid")
  if row.expiresAt is not None and row.expiresAt <= now():
    raise IdentityError("the token has expired")
  account = session.get(AccountRow, row.accountID)
  if not account.active:
    raise IdentityError("the token's account is not active")
  return Actor(kind=ActorKind.account, accountID=account.accountID, userName=account.userName, surface=surface)


def takeCode(session: Session, code: str) -> tuple[str, str]:
  """The account an authorization code is for and the challenge it was asked for with; the code is gone, whatever comes of it."""
  tokenHash = _hashed(code) if code.isascii() else ""
  row = session.get(AuthTokenRow, tokenHash)
  if row is None or row.kind != "code":
    raise IdentityError("the code is not valid")
  accountID, challenge, expiresAt = row.accountID, row.name, row.expiresAt
  session.expunge(row)
  if session.execute(delete(AuthTokenRow).where(AuthTokenRow.tokenHash == tokenHash)).rowcount != 1:
    raise IdentityError("the code was used already")
  account = session.get(AccountRow, accountID)
  if expiresAt <= now() or not account.active:
    raise IdentityError("the code is no longer good")
  return account.userName, challenge


def _apiToken(session: Session, accountID: int, name: str) -> AuthTokenRow | None:
  return session.execute(select(AuthTokenRow).where(AuthTokenRow.accountID == accountID, AuthTokenRow.kind == "api",
                                                    AuthTokenRow.name == name)).scalar_one_or_none()


def listAPITokens(session: Session, userName: str) -> list[APIToken]:
  """An account's API tokens by name, expired ones too until retention lets them go."""
  account = accountRow(session, userName)
  rows = session.execute(select(AuthTokenRow).where(AuthTokenRow.accountID == account.accountID, AuthTokenRow.kind == "api")
                         .order_by(AuthTokenRow.name)).scalars().all()
  return [APIToken(name=row.name, createdAt=row.createdAt.replace(tzinfo=datetime.UTC),
                   expiresAt=None if row.expiresAt is None else row.expiresAt.replace(tzinfo=datetime.UTC))
          for row in rows]


def revokeAPIToken(session: Session, userName: str, name: str) -> None:
  """End one of an account's API tokens, named as it was when it was issued."""
  account = accountRow(session, userName)
  row = _apiToken(session, account.accountID, name)
  if row is None:
    raise IdentityError(f"account '{account.userName}' has no API token named '{name}'")
  session.delete(row)
  session.flush()


def revokeToken(session: Session, token: str) -> None:
  row = session.get(AuthTokenRow, _hashed(token))
  if row is not None:
    session.delete(row)
    session.flush()
