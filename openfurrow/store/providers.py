# SPDX-License-Identifier: Apache-2.0
"""Identity providers in the store."""

from __future__ import annotations

import datetime
import hashlib
import hmac
import json
import secrets
from dataclasses import dataclass

from carnelian.saml import SAMLRefused
from sqlalchemy import delete, func, select
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from openfurrow.identity.model import Account, IdentityError, normalizedUserName
from openfurrow.identity.providers import GroupPolicy, NewAccounts, ProvidedIdentity, Provider, ProviderKind
from openfurrow.store.database import (AccountGroupRow, AccountRow, AuthTokenRow, DiscoveredInstitutionRow,
                                       ExternalIdentityRow, GroupMemberRow, IdentityProviderRow, PendingSignInRow,
                                       ProviderSessionRow, ProvisionedResourceRow, ReplayClaimRow, RoleAssignmentRow)
from openfurrow.store.hierarchy import writtenScope
from openfurrow.store.identity import accountOf, _hashed as _tokenHash, accountRow, now
from openfurrow.store.tasks import deleteTasksKeptFor, tasksKeptFor

pendingMinutes = 10


def _hashed(value: str) -> str:
  return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _provider(row: IdentityProviderRow) -> Provider:
  return Provider.of(row.providerName, row.kind, json.loads(row.settingsJSON), row.enabled)


def providerRow(session: Session, name: str) -> IdentityProviderRow:
  row = session.get(IdentityProviderRow, name)
  if row is None:
    raise IdentityError(f"no identity provider '{name}'")
  return row


def provider(session: Session, name: str) -> Provider:
  return _provider(providerRow(session, name))


def addProvider(session: Session, configured: Provider) -> None:
  if session.get(IdentityProviderRow, configured.name) is not None:
    raise IdentityError(f"identity provider '{configured.name}' already exists")
  session.add(IdentityProviderRow(providerName=configured.name, kind=configured.kind.value,
                                  settingsJSON=configured.settings.model_dump_json(), enabled=configured.enabled,
                                  tokenHash=None))
  session.flush()


def listProviders(session: Session) -> list[Provider]:
  rows = session.execute(select(IdentityProviderRow).order_by(IdentityProviderRow.providerName)).scalars().all()
  return [_provider(row) for row in rows]


def setProviderEnabled(session: Session, name: str, enabled: bool) -> None:
  providerRow(session, name).enabled = enabled
  session.flush()


identitySettings: dict[ProviderKind, tuple[str, ...]] = {
  ProviderKind.openIDConnect: ("issuer",),
  ProviderKind.samlFederation: ("subjectAttribute",),
  ProviderKind.ldap: ("userAttribute",),
}


def _count(session: Session, row, *conditions) -> int:
  return session.execute(select(func.count()).select_from(row).where(*conditions)).scalar_one()


def changeSettings(session: Session, changed: Provider) -> Provider:
  """Replace a provider's settings with ones of its kind, already checked as a new provider's are."""
  row = providerRow(session, changed.name)
  before = _provider(row)
  name = before.name
  links = _count(session, ExternalIdentityRow, ExternalIdentityRow.providerName == name)
  for setting in identitySettings.get(before.kind, ()):
    if getattr(changed.settings, setting) != getattr(before.settings, setting) and links:
      raise IdentityError(
        f"'{setting}' of provider '{name}' is not changed while identities are linked to it ({links}): each link "
        f"is the provider's own name for a person under that setting, and would name somebody else. Unlink them "
        f"first, or add the other provider beside this one")
  if changed.settings.groups is not before.settings.groups:
    mirrored = _count(session, AccountGroupRow, AccountGroupRow.providerName == name)
    if changed.settings.groups is GroupPolicy.ignore and mirrored:
      raise IdentityError(
        f"'groups' of provider '{name}' is not changed to ignore while it mirrors groups here ({mirrored}): "
        f"their members could never be changed again. Remove the provider, which takes its groups with it, and add "
        f"it again")
    provisioned = _count(session, ProvisionedResourceRow, ProvisionedResourceRow.providerName == name,
                         ProvisionedResourceRow.resourceType == "Group")
    if changed.settings.groups is GroupPolicy.mirror and provisioned:
      raise IdentityError(
        f"'groups' of provider '{name}' is not changed to mirror while it has provisioned groups that are no "
        f"groups here ({provisioned}). Remove the provider and add it again, so that it provisions them as groups")
  row.settingsJSON = changed.settings.model_dump_json()
  session.flush()
  return before


@dataclass(frozen=True)
class MirroredGroup:
  name: str
  members: int
  roles: list[dict[str, str]]


@dataclass(frozen=True)
class ProviderHoldings:
  """What a provider keeps here, and so what goes with it when it is removed."""

  linkedIdentities: int
  mirroredGroups: list[MirroredGroup]
  provisionedUsers: int
  provisionedGroups: int
  sessions: int
  pendingSignIns: int
  discoveredInstitutions: int
  tasks: list[str]


def holdingsOf(session: Session, name: str) -> ProviderHoldings:
  providerRow(session, name)
  groups = []
  for group in session.execute(select(AccountGroupRow).where(AccountGroupRow.providerName == name)
                               .order_by(AccountGroupRow.name)).scalars().all():
    given = session.execute(select(RoleAssignmentRow.roleCode, RoleAssignmentRow.scope)
                            .where(RoleAssignmentRow.groupID == group.groupID)
                            .order_by(RoleAssignmentRow.assignmentID)).all()
    groups.append(MirroredGroup(
      name=group.name, members=_count(session, GroupMemberRow, GroupMemberRow.groupID == group.groupID),
      roles=[{"roleCode": roleCode, "scope": writtenScope(session, scope)} for roleCode, scope in given]))

  def provisioned(resourceType: str) -> int:
    return _count(session, ProvisionedResourceRow, ProvisionedResourceRow.providerName == name,
                  ProvisionedResourceRow.resourceType == resourceType)

  return ProviderHoldings(
    linkedIdentities=_count(session, ExternalIdentityRow, ExternalIdentityRow.providerName == name),
    mirroredGroups=groups, provisionedUsers=provisioned("User"), provisionedGroups=provisioned("Group"),
    sessions=_count(session, ProviderSessionRow, ProviderSessionRow.providerName == name),
    pendingSignIns=_count(session, PendingSignInRow, PendingSignInRow.providerName == name),
    discoveredInstitutions=_count(session, DiscoveredInstitutionRow, DiscoveredInstitutionRow.providerName == name),
    tasks=tasksKeptFor(session, name),
  )


def removeProvider(session: Session, name: str) -> ProviderHoldings:
  """Remove a provider and everything it keeps here; what went."""
  gone = holdingsOf(session, name)
  session.execute(delete(AuthTokenRow).where(AuthTokenRow.tokenHash.in_(
    select(ProviderSessionRow.tokenHash).where(ProviderSessionRow.providerName == name))))
  deleteTasksKeptFor(session, name)
  session.delete(providerRow(session, name))
  session.flush()
  session.expire_all()
  return gone


def issueProvisioningToken(session: Session, name: str) -> str:
  row = providerRow(session, name)
  if row.kind != ProviderKind.scim.value:
    raise IdentityError(f"'{name}' is a {row.kind} provider; only a SCIM provider takes a provisioning token")
  token = secrets.token_urlsafe(32)
  row.tokenHash = _hashed(token)
  session.flush()
  return token


def provisioningTokenMatches(session: Session, name: str, token: str) -> bool:
  row = providerRow(session, name)
  return row.tokenHash is not None and hmac.compare_digest(row.tokenHash, _hashed(token))


def startPending(session: Session, name: str, state: dict) -> str:
  """Keep a sign-in's state until the provider answers; the key returned goes to the browser's cookie."""
  session.execute(PendingSignInRow.__table__.delete().where(PendingSignInRow.expiresAt < now()))
  key = secrets.token_urlsafe(32)
  session.add(PendingSignInRow(keyHash=_hashed(key), providerName=name, stateJSON=json.dumps(state),
                               expiresAt=now() + datetime.timedelta(minutes=pendingMinutes)))
  session.flush()
  return key


def takePending(session: Session, key: str) -> tuple[str, dict]:
  """The provider and state of a waiting sign-in, which is then gone: an answer is used once."""
  row = session.get(PendingSignInRow, _hashed(key))
  if row is None:
    raise IdentityError("this sign-in is not waiting for an answer; start again")
  session.delete(row)
  session.flush()
  if row.expiresAt < now():
    raise IdentityError("the sign-in took too long; start again")
  return row.providerName, json.loads(row.stateJSON)


@dataclass(frozen=True)
class ProviderSession:
  providerName: str
  subject: str
  sessionID: str | None
  detail: dict


def recordProviderSession(session: Session, token: str, providerName: str, identity: ProvidedIdentity) -> None:
  session.add(ProviderSessionRow(tokenHash=_tokenHash(token), providerName=providerName, subject=identity.subject,
                                 sessionID=identity.sessionID, detailJSON=json.dumps(identity.signOutDetail)))
  session.flush()


def providerSessionOf(session: Session, token: str) -> ProviderSession | None:
  row = session.get(ProviderSessionRow, _tokenHash(token))
  if row is None:
    return None
  return ProviderSession(row.providerName, row.subject, row.sessionID, json.loads(row.detailJSON))


def endProviderSessions(session: Session, providerName: str, subject: str | None = None,
                        sessionIDs: tuple[str, ...] | None = None, detail: dict[str, str] | None = None) -> int:
  """End the sessions here that came from a provider's sessions."""
  if subject is None and not sessionIDs and not detail:
    raise IdentityError("ending a provider's sessions needs a subject, session IDs or sign-out detail")
  query = select(ProviderSessionRow.tokenHash, ProviderSessionRow.detailJSON).where(
    ProviderSessionRow.providerName == providerName)
  if subject is not None:
    query = query.where(ProviderSessionRow.subject == subject)
  if sessionIDs:
    query = query.where(ProviderSessionRow.sessionID.in_(sessionIDs))
  hashes = [tokenHash for tokenHash, detailJSON in session.execute(query).all()
            if not detail or all(json.loads(detailJSON).get(key) == value for key, value in detail.items())]
  if hashes:
    session.execute(delete(AuthTokenRow).where(AuthTokenRow.tokenHash.in_(hashes)))
    session.flush()
  return len(hashes)


def _stored(instant: float) -> datetime.datetime:
  return datetime.datetime.fromtimestamp(instant, datetime.UTC).replace(tzinfo=None)


def claimOnce(engine: Engine, scope: str, identifier: str, until: float, at: float) -> bool:
  """Claim an identifier in its scope until `until` (seconds since the epoch)."""
  with Session(engine) as session:
    session.execute(delete(ReplayClaimRow).where(ReplayClaimRow.expiresAt <= _stored(at)))
    session.add(ReplayClaimRow(scope=scope, identifier=identifier, expiresAt=_stored(until)))
    try:
      session.commit()
    except IntegrityError:
      session.rollback()
      return False
  return True


class StoredReplays:
  """Carnelian's ReplayStore over the store."""

  def __init__(self, engine: Engine) -> None:
    self._engine = engine

  def admit(self, issuer: str, assertionID: str, until: float, now: float) -> None:
    if not claimOnce(self._engine, json.dumps(["saml", issuer]), assertionID, until, now):
      raise SAMLRefused(f"message {assertionID!r} from {issuer} was already used")


def completeSignIn(session: Session, configured: Provider, identity: ProvidedIdentity) -> Account:
  """The account a provider's identity belongs to, linked or made as the provider's settings say."""
  link = session.get(ExternalIdentityRow, (configured.name, identity.subject))
  if link is not None:
    account = session.get(AccountRow, link.accountID)
  else:
    account = _newLink(session, configured, identity)
  if not account.active:
    raise IdentityError("this account is deactivated")
  if configured.settings.groups is GroupPolicy.mirror:
    mirrorMembership(session, configured.name, account.accountID, identity.groups)
  return accountOf(account)


def _newLink(session: Session, configured: Provider, identity: ProvidedIdentity) -> AccountRow:
  policy = configured.settings.newAccounts
  if policy is NewAccounts.refuse:
    raise IdentityError(f"no account here is linked to this {configured.name} identity; ask an administrator")
  if not identity.userName:
    raise IdentityError(f"{configured.name} sent no user name, so no account can be found or made")
  userName = normalizedUserName(identity.userName)
  existing = session.execute(select(AccountRow).where(AccountRow.userName == userName)).scalar_one_or_none()
  if policy is NewAccounts.linkByUserName:
    if existing is None:
      raise IdentityError(f"no account '{userName}' here to link this {configured.name} identity to")
    account = existing
  else:
    if existing is not None:
      raise IdentityError(f"an account '{userName}' exists but is not linked to {configured.name}; "
                          "an administrator can link it")
    account = AccountRow(userName=userName, displayName=(identity.displayName or userName).strip(), email=identity.email,
                         locale=None, active=True, passwordHash=None, createdAt=now())
    session.add(account)
    session.flush()
  linked = session.execute(select(ExternalIdentityRow).where(
    ExternalIdentityRow.providerName == configured.name, ExternalIdentityRow.accountID == account.accountID)).first()
  if linked is not None:
    raise IdentityError(f"account '{userName}' is already linked to another {configured.name} identity")
  session.add(ExternalIdentityRow(providerName=configured.name, subject=identity.subject, accountID=account.accountID))
  session.flush()
  return account


def linkIdentity(session: Session, name: str, subject: str, userName: str) -> None:
  providerRow(session, name)
  account = accountRow(session, userName)
  if session.get(ExternalIdentityRow, (name, subject)) is not None:
    raise IdentityError(f"that {name} identity is already linked")
  session.add(ExternalIdentityRow(providerName=name, subject=subject, accountID=account.accountID))
  session.flush()


def unlinkIdentity(session: Session, name: str, subject: str) -> tuple[str, int]:
  """Take away the link from a provider's identity to its account."""
  providerRow(session, name)
  link = session.get(ExternalIdentityRow, (name, subject))
  if link is None:
    raise IdentityError(f"no {name} identity '{subject}' is linked to an account here")
  userName = session.get(AccountRow, link.accountID).userName
  session.delete(link)
  session.flush()
  return userName, endProviderSessions(session, name, subject=subject)


@dataclass(frozen=True)
class LinkedIdentity:
  """A provider's identity an account is linked to: the provider, and its own subject for the person."""

  providerName: str
  subject: str


def identitiesOf(session: Session, userName: str) -> list[LinkedIdentity]:
  account = accountRow(session, userName)
  rows = session.execute(select(ExternalIdentityRow).where(ExternalIdentityRow.accountID == account.accountID)
                         .order_by(ExternalIdentityRow.providerName, ExternalIdentityRow.subject)).scalars().all()
  return [LinkedIdentity(row.providerName, row.subject) for row in rows]


def mirroredGroupName(providerName: str, groupName: str) -> str:
  return f"{providerName}/{groupName.strip().strip('/')}"


def mirroredGroup(session: Session, providerName: str, groupName: str) -> AccountGroupRow:
  name = mirroredGroupName(providerName, groupName)
  row = session.execute(select(AccountGroupRow).where(AccountGroupRow.name == name)).scalar_one_or_none()
  if row is None:
    row = AccountGroupRow(name=name, providerName=providerName)
    session.add(row)
    session.flush()
  elif row.providerName != providerName:
    raise IdentityError(f"group '{name}' exists and is not {providerName}'s")
  return row


def mirrorMembership(session: Session, providerName: str, accountID: int, groupNames: tuple[str, ...]) -> None:
  """The account is in exactly the provider's groups it named, and no other group of that provider."""
  wanted = {mirroredGroup(session, providerName, name).groupID for name in groupNames}
  owned = session.execute(select(AccountGroupRow.groupID).where(AccountGroupRow.providerName == providerName)).scalars().all()
  for groupID in owned:
    member = session.get(GroupMemberRow, (groupID, accountID))
    if groupID in wanted and member is None:
      session.add(GroupMemberRow(groupID=groupID, accountID=accountID))
    elif groupID not in wanted and member is not None:
      session.delete(member)
  session.flush()
