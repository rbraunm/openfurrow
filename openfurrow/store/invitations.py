# SPDX-License-Identifier: Apache-2.0
"""Links that give a role on one trial: only a link's hash is kept, and who came in by it."""

from __future__ import annotations

import datetime
import hashlib
import secrets

from pydantic import AwareDatetime, BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from openfurrow.identity.model import Actor, IdentityError, RoleAssignment
from openfurrow.store.database import AccountRow, InvitationRow, InvitationUseRow, NotFoundError
from openfurrow.store.identity import assignRole, createAccount, issueToken, setActive
from openfurrow.store.tasks import aware, stored


class InvitationUse(BaseModel):
  model_config = ConfigDict(extra="forbid")

  userName: str
  displayName: str
  usedAt: AwareDatetime
  guest: bool


class Invitation(BaseModel):
  """A link as its trial's managers see it."""

  model_config = ConfigDict(extra="forbid")

  invitationID: int
  trialCode: str
  roleCode: str
  note: str
  guests: bool
  usesAllowed: int
  createdByName: str | None
  createdAt: AwareDatetime
  expiresAt: AwareDatetime
  withdrawnAt: AwareDatetime | None
  uses: list[InvitationUse]

  def isOpenAt(self, moment: datetime.datetime) -> bool:
    return self.withdrawnAt is None and moment < self.expiresAt and len(self.uses) < self.usesAllowed


def _hashed(token: str) -> str:
  return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _invitation(session: Session, row: InvitationRow) -> Invitation:
  uses = session.execute(select(InvitationUseRow, AccountRow).join(AccountRow, AccountRow.accountID == InvitationUseRow.accountID)
                         .where(InvitationUseRow.invitationID == row.invitationID).order_by(InvitationUseRow.usedAt)).all()
  return Invitation(
    invitationID=row.invitationID, trialCode=row.trialCode, roleCode=row.roleCode, note=row.note, guests=row.guests, usesAllowed=row.usesAllowed,
    createdByName=row.createdByName, createdAt=aware(row.createdAt), expiresAt=aware(row.expiresAt), withdrawnAt=aware(row.withdrawnAt),
    uses=[InvitationUse(userName=account.userName, displayName=account.displayName, usedAt=aware(use.usedAt), guest=use.guest) for use, account in uses])


def createInvitation(session: Session, trialCode: str, roleCode: str, note: str, guests: bool, usesAllowed: int, actor: Actor,
                     at: datetime.datetime, expiresAt: datetime.datetime) -> tuple[Invitation, str]:
  """The invitation, and the token its link carries, which is shown this once."""
  token = secrets.token_urlsafe(32)
  row = InvitationRow(tokenHash=_hashed(token), trialCode=trialCode, roleCode=roleCode, note=note, guests=guests, usesAllowed=usesAllowed,
                      createdByKind=actor.kind.value, createdByName=actor.name, createdAt=stored(at), expiresAt=stored(expiresAt), withdrawnAt=None)
  session.add(row)
  session.flush()
  return _invitation(session, row), token


def listInvitations(session: Session, trialCode: str) -> list[Invitation]:
  """A trial's invitations, the latest first."""
  return [_invitation(session, row) for row in session.execute(
    select(InvitationRow).where(InvitationRow.trialCode == trialCode).order_by(InvitationRow.invitationID.desc())).scalars().all()]


def invitationByToken(session: Session, token: str) -> Invitation | None:
  row = session.execute(select(InvitationRow).where(InvitationRow.tokenHash == _hashed(token))).scalar_one_or_none()
  return None if row is None else _invitation(session, row)


def useInvitation(session: Session, invitation: Invitation, userName: str, guest: bool, at: datetime.datetime) -> None:
  """Give the role to an account and note that it came by this invitation; once for one account."""
  if any(use.userName == userName for use in invitation.uses):
    return
  account = session.execute(select(AccountRow).where(AccountRow.userName == userName)).scalar_one()
  assignRole(session, RoleAssignment(roleCode=invitation.roleCode, scope=f"trial:{invitation.trialCode}", userName=userName))
  session.add(InvitationUseRow(invitationID=invitation.invitationID, accountID=account.accountID, usedAt=stored(at), guest=guest))
  session.flush()


def guestSession(session: Session, displayName: str, invitation: Invitation, at: datetime.datetime) -> tuple[str, str]:
  """An account without a password for someone who gave a name, signed in until the invitation ends: its user name and the session's token."""
  userName = f"guest-{secrets.token_hex(4)}"
  createAccount(session, userName, displayName, None, None)
  return userName, issueToken(session, userName, "session", invitation.expiresAt - at, None)


def withdrawInvitation(session: Session, trialCode: str, invitationID: int, at: datetime.datetime) -> Invitation:
  """Close a link and take back what it gave: the role from accounts that came by it, and guests' sign-in altogether."""
  row = session.get(InvitationRow, invitationID)
  if row is None or row.trialCode != trialCode:
    raise NotFoundError(f"trial '{trialCode}' has no invitation {invitationID}")
  if row.withdrawnAt is not None:
    raise IdentityError(f"invitation {invitationID} is withdrawn already")
  held = _invitation(session, row)
  for use in held.uses:
    try:
      assignRole(session, RoleAssignment(roleCode=held.roleCode, scope=f"trial:{trialCode}", userName=use.userName), given=False)
    except IdentityError:
      # The role was taken back by hand meanwhile.
      pass
    if use.guest:
      setActive(session, use.userName, False)
  row.withdrawnAt = stored(at)
  session.flush()
  return _invitation(session, row)
