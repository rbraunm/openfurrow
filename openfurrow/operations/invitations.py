# SPDX-License-Identifier: Apache-2.0
"""The facade's operations on invitations: links that give a role on one trial."""

from __future__ import annotations

import datetime

from openfurrow.identity.model import Actor, ActorKind, IdentityError, Permission
from openfurrow.store import invitations as kept
from openfurrow.store.identity import roles
from openfurrow.store.repository import loadPackage, sessionScope
from openfurrow.store.settingValues import effectiveSettings

longestDays = 366
mostUses = 200
notOpen = "this invitation is not open any more: it has ended, was withdrawn, or was used as often as it may be"


class InvitationOperations:
  def _guestsAllowed(self, session) -> bool:
    return {setting.key: setting.value for setting in effectiveSettings(session, "server")}["identity.inviteGuests"]

  def invite(self, trialCode: str, roleCode: str, days: int, uses: int = 1, guests: bool = False, note: str = "") -> tuple[kept.Invitation, str]:
    """An invitation to a trial and its token. It takes manageTrials there, and gives nothing the inviter does not hold."""
    scope = f"trial:{trialCode}"
    if not 1 <= days <= longestDays or not 1 <= uses <= mostUses:
      raise IdentityError(f"an invitation is open 1 to {longestDays} days for 1 to {mostUses} people")
    with self._acting(Permission.manageTrials, scope) as session:
      role = roles(session).get(roleCode)
      if role is None:
        raise IdentityError(f"no role '{roleCode}'")
      beyond = sorted(permission.value for permission in role.permissions - self.permissionsAt(scope))
      if beyond:
        raise IdentityError(f"the role '{roleCode}' carries what you do not hold on this trial: {', '.join(beyond)}")
      if guests and not self._guestsAllowed(session):
        raise IdentityError("this server takes no guests (setting identity.inviteGuests); whoever is invited signs in")
      if guests and not role.permissions <= {Permission.view, Permission.enterValues}:
        raise IdentityError("someone without an account may look at a trial and enter values, no more; choose such a role")
      loadPackage(session, trialCode)
      now = self._clock()
      made, token = kept.createInvitation(session, trialCode, roleCode, note.strip(), guests, uses, self.actor, now, now + datetime.timedelta(days=days))
      self._audit(session, "invitation.create", scope, {
        "invitation": made.invitationID, "role": roleCode, "uses": uses, "guests": guests, "expiresAt": made.expiresAt.isoformat(), "note": made.note})
      return made, token

  def invitations(self, trialCode: str) -> list[kept.Invitation]:
    with self._acting(Permission.manageTrials, f"trial:{trialCode}") as session:
      return kept.listInvitations(session, trialCode)

  def withdrawInvitation(self, trialCode: str, invitationID: int) -> kept.Invitation:
    """Close an invitation and take back what it gave."""
    scope = f"trial:{trialCode}"
    with self._acting(Permission.manageTrials, scope) as session:
      gone = kept.withdrawInvitation(session, trialCode, invitationID, self._clock())
      self._audit(session, "invitation.withdraw", scope, {"invitation": invitationID, "takenBackFrom": [use.userName for use in gone.uses]})
      return gone

  def invitationFor(self, token: str) -> tuple[kept.Invitation, str]:
    """What a link leads to, with the trial's title; whoever holds the link may ask."""
    with sessionScope(self._engine) as session:
      found = kept.invitationByToken(session, token)
      if found is None or not (found.isOpenAt(self._clock()) or any(use.userName == self.actor.name for use in found.uses)):
        raise IdentityError(notOpen)
      return found, loadPackage(session, found.trialCode).trial.title

  def acceptInvitation(self, token: str) -> str:
    """Take the role an invitation gives, for the account signed in; the trial it leads to."""
    if self.actor.kind is not ActorKind.account:
      raise IdentityError("sign in first, or give a name where the invitation takes guests")
    found, _ = self.invitationFor(token)
    with sessionScope(self._engine) as session:
      kept.useInvitation(session, found, self.actor.name, False, self._clock())
      self._audit(session, "invitation.use", f"trial:{found.trialCode}", {"invitation": found.invitationID, "role": found.roleCode})
    return found.trialCode

  def acceptAsGuest(self, token: str, displayName: str, surface: str) -> tuple[str, str]:
    """Come in under a name, without an account of one's own: the trial, and a session that ends with the invitation."""
    if not displayName.strip():
      raise IdentityError("give the name your values are to be recorded under")
    found, _ = self.invitationFor(token)
    now = self._clock()
    with sessionScope(self._engine) as session:
      if not found.guests or not self._guestsAllowed(session) or not found.isOpenAt(now):
        raise IdentityError("this invitation asks you to sign in")
      userName, sessionToken = kept.guestSession(session, displayName.strip()[:100], found, now)
      kept.useInvitation(session, found, userName, True, now)
      self._recordAs(session, Actor(kind=ActorKind.everyone, surface=surface), "invitation.use", f"trial:{found.trialCode}", {
        "invitation": found.invitationID, "role": found.roleCode, "guest": userName, "displayName": displayName.strip()[:100]})
    return found.trialCode, sessionToken
