# SPDX-License-Identifier: Apache-2.0
"""The facade's operations on who answers for a trial, and on the record of who read it."""

from __future__ import annotations

import datetime

from pydantic import BaseModel, ConfigDict
from sqlalchemy import select

from openfurrow.identity.model import Account, IdentityError, Permission, RoleAssignment
from openfurrow.store.database import AccountRow, AuditEventRow, TrialNotFoundError, TrialRow
from openfurrow.store.identity import accountOf, accountRow, assignRole, permissionsAt, roles
from openfurrow.store.repository import sessionScope
from openfurrow.store.settingValues import effectiveSettings
from openfurrow.store.tasks import stored


class HandedOver(BaseModel):
  """A trial with a new responsible person."""

  model_config = ConfigDict(extra="forbid")

  trialCode: str
  previous: str | None
  responsible: str


class ResponsibilityOperations:
  @staticmethod
  def _answeredFor(session, userName: str) -> list[str]:
    return list(session.execute(select(TrialRow.trialCode).where(TrialRow.responsibleID == accountRow(session, userName).accountID).order_by(TrialRow.trialCode)).scalars())

  def responsibleFor(self, trialCode: str) -> Account | None:
    """The person who answers for a trial, or None while nobody does."""
    with self._acting(Permission.view, f"trial:{trialCode}") as session:
      held = session.get(TrialRow, trialCode)
      if held is None:
        raise TrialNotFoundError(f"trial '{trialCode}' not found")
      return None if held.responsibleID is None else accountOf(session.get(AccountRow, held.responsibleID))

  def trialsAnsweredFor(self, userName: str) -> list[str]:
    """The trials a person answers for, of those the actor may view."""
    with sessionScope(self._engine) as session:
      return [code for code in self._answeredFor(session, userName) if Permission.view in permissionsAt(session, self.actor, f"trial:{code}")]

  def handOver(self, trialCode: str, userName: str, note: str = "", roleCode: str | None = None) -> HandedOver:
    """Name who answers for a trial from now on, and with `roleCode` give them that role there, which may carry nothing the actor does not hold."""
    [done] = self._handOver([trialCode], userName, note, roleCode)
    return done

  def handOverAll(self, fromUserName: str, userName: str, note: str = "", roleCode: str | None = None) -> list[HandedOver]:
    """Hand every trial one person answers for to another, all of them or none."""
    with sessionScope(self._engine) as session:
      codes = self._answeredFor(session, fromUserName)
    return self._handOver(codes, userName, note, roleCode)

  def _handOver(self, trialCodes: list[str], userName: str, note: str, roleCode: str | None) -> list[HandedOver]:
    handed = []
    with sessionScope(self._engine) as session:
      after = accountRow(session, userName)
      if not after.active:
        raise IdentityError(f"account '{after.userName}' is not active and cannot answer for a trial")
      role = None
      if roleCode is not None:
        role = roles(session).get(roleCode)
        if role is None:
          raise IdentityError(f"no role '{roleCode}'")
      for trialCode in trialCodes:
        scope = f"trial:{trialCode}"
        self._require(session, Permission.manageTrials, scope)
        trial = session.get(TrialRow, trialCode)
        if trial is None:
          raise TrialNotFoundError(f"trial '{trialCode}' not found")
        before = None if trial.responsibleID is None else session.get(AccountRow, trial.responsibleID).userName
        trial.responsibleID = after.accountID
        if role is not None:
          beyond = sorted(permission.value for permission in role.permissions - permissionsAt(session, self.actor, scope))
          if beyond:
            raise IdentityError(f"the role '{roleCode}' carries what you do not hold on trial '{trialCode}': {', '.join(beyond)}")
          assignRole(session, RoleAssignment(roleCode=roleCode, scope=scope, userName=after.userName))
        self._audit(session, "trial.handOver", scope, {"from": before, "to": after.userName, "role": roleCode, "note": note.strip()})
        handed.append(HandedOver(trialCode=trialCode, previous=before, responsible=after.userName))
    return handed

  def recordReading(self, trialCode: str, what: str, exported: bool) -> None:
    """Note in the audit log that the actor read or took out part of a trial, where the setting audit.reads asks for it: once a day for each part."""
    scope, action = f"trial:{trialCode}", "trial.export" if exported else "trial.read"
    with sessionScope(self._engine) as session:
      if not {setting.key: setting.value for setting in effectiveSettings(session, scope)}["audit.reads"]:
        return
      day = self._clock().replace(hour=0, minute=0, second=0, microsecond=0)
      told = session.execute(select(AuditEventRow.detailJSON).where(
        AuditEventRow.scope == scope, AuditEventRow.action == action, AuditEventRow.at >= stored(day), AuditEventRow.at < stored(day + datetime.timedelta(days=1)),
        AuditEventRow.actorKind == self.actor.kind.value, AuditEventRow.actorName.is_(None) if self.actor.name is None else AuditEventRow.actorName == self.actor.name,
        AuditEventRow.surface == self.actor.surface)).scalars().all()
      if not any(f'"what": "{what}"' in one for one in told):
        self._audit(session, action, scope, {"what": what})
