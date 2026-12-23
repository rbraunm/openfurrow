# SPDX-License-Identifier: Apache-2.0
"""The variables of the crops' trait dictionaries in the store."""

from __future__ import annotations

import datetime
import json

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from openfurrow.identity.model import Actor
from openfurrow.schema.traitDictionary import ScaleClass, TraitVariable
from openfurrow.store.database import TraitVariableRow
from openfurrow.store.tasks import stored


def _variable(row: TraitVariableRow) -> TraitVariable:
  return TraitVariable(
    variableIdentifier=row.variableIdentifier, variableName=row.variableName, crop=row.crop, traitIdentifier=row.traitIdentifier, traitName=row.traitName,
    traitClass=row.traitClass, traitDescription=row.traitDescription or None, entity=row.entity, methodIdentifier=row.methodIdentifier,
    methodName=row.methodName, methodClass=row.methodClass, methodDescription=row.methodDescription or None, scaleIdentifier=row.scaleIdentifier,
    scaleName=row.scaleName, scaleClass=ScaleClass(row.scaleClass), decimalPlaces=row.decimalPlaces, lowerLimit=row.lowerLimit,
    upperLimit=row.upperLimit, categories=json.loads(row.categoriesText or "[]"))


def addVariables(session: Session, variables: list[TraitVariable], actor: Actor, at: datetime.datetime) -> int:
  """Keep a dictionary's variables; one already there is replaced, since a dictionary is republished as a whole."""
  for variable in variables:
    row = session.get(TraitVariableRow, variable.variableIdentifier) or TraitVariableRow(variableIdentifier=variable.variableIdentifier)
    row.variableName, row.crop = variable.variableName, variable.crop
    row.traitIdentifier, row.traitName, row.traitClass = variable.traitIdentifier, variable.traitName, variable.traitClass
    row.traitDescription, row.entity = variable.traitDescription or "", variable.entity
    row.methodIdentifier, row.methodName, row.methodClass = variable.methodIdentifier, variable.methodName, variable.methodClass
    row.methodDescription = variable.methodDescription or ""
    row.scaleIdentifier, row.scaleName, row.scaleClass = variable.scaleIdentifier, variable.scaleName, variable.scaleClass.value
    row.decimalPlaces, row.lowerLimit, row.upperLimit = variable.decimalPlaces, variable.lowerLimit, variable.upperLimit
    row.categoriesText = json.dumps(variable.categories)
    row.addedByKind, row.addedByName, row.addedAt = actor.kind.value, actor.name, stored(at)
    session.add(row)
  session.flush()
  return len(variables)


def traitVariables(session: Session, crop: str | None = None, words: str = "", most: int = 200) -> list[TraitVariable]:
  """The variables of one crop or of every one, those whose name, trait or method hold every word asked for."""
  query = select(TraitVariableRow).order_by(TraitVariableRow.crop, TraitVariableRow.variableIdentifier)
  if crop:
    query = query.where(func.lower(TraitVariableRow.crop) == crop.lower())
  for word in words.split():
    like = f"%{word.lower()}%"
    query = query.where(func.lower(TraitVariableRow.variableName).like(like) | func.lower(TraitVariableRow.traitName).like(like)
                        | func.lower(func.coalesce(TraitVariableRow.methodName, "")).like(like)
                        | func.lower(func.coalesce(TraitVariableRow.traitClass, "")).like(like))
  return [_variable(row) for row in session.execute(query.limit(most)).scalars()]


def traitCrops(session: Session) -> list[tuple[str, int]]:
  """Each crop a dictionary is held for, and how many variables it has."""
  query = select(TraitVariableRow.crop, func.count()).group_by(TraitVariableRow.crop).order_by(TraitVariableRow.crop)
  return [(crop, int(count)) for crop, count in session.execute(query)]


def traitVariable(session: Session, variableIdentifier: str) -> TraitVariable | None:
  row = session.get(TraitVariableRow, variableIdentifier)
  return None if row is None else _variable(row)
