# SPDX-License-Identifier: Apache-2.0
"""Protocols and products in the store. A protocol's versions are only ever added to."""

from __future__ import annotations

import datetime
import json

from pydantic import AwareDatetime, BaseModel, ConfigDict
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from openfurrow.identity.model import Actor
from openfurrow.schema.product import Product
from openfurrow.schema.protocol import Protocol
from openfurrow.schema.wordList import ListedField
from openfurrow.store.database import NotFoundError, ProductRow, ProtocolRow, StoreError, TrialRow, WordListRow
from openfurrow.store.tasks import aware, stored


class ProtocolVersion(BaseModel):
  """A protocol's version as the store holds it."""

  model_config = ConfigDict(extra="forbid")

  version: int
  protocol: Protocol
  note: str
  fromTrialCode: str | None = None
  addedByKind: str
  addedByName: str | None
  addedAt: AwareDatetime


class ProtocolSummary(BaseModel):
  """A protocol in a list: its latest version and how many trials were made from any."""

  model_config = ConfigDict(extra="forbid")

  protocolCode: str
  title: str
  crop: str
  latestVersion: int
  trialCount: int


def _version(row: ProtocolRow) -> ProtocolVersion:
  return ProtocolVersion(version=row.version, protocol=Protocol.model_validate_json(row.protocolJSON), note=row.note, addedByKind=row.addedByKind,
                         addedByName=row.addedByName, addedAt=aware(row.addedAt), fromTrialCode=row.fromTrialCode)


def addProtocolVersion(session: Session, protocol: Protocol, note: str, actor: Actor, at: datetime.datetime,
                       fromTrialCode: str | None = None) -> ProtocolVersion:
  """The protocol as its next version; refused when the latest version says the same."""
  latest = session.execute(select(ProtocolRow).where(ProtocolRow.protocolCode == protocol.protocolCode)
                           .order_by(ProtocolRow.version.desc()).limit(1)).scalar_one_or_none()
  if latest is not None and Protocol.model_validate_json(latest.protocolJSON) == protocol:
    raise StoreError(f"protocol '{protocol.protocolCode}' already says this, as version {latest.version}")
  row = ProtocolRow(
    protocolCode=protocol.protocolCode, version=1 if latest is None else latest.version + 1, title=protocol.title, crop=protocol.crop,
    protocolJSON=protocol.model_dump_json(), note=note.strip(), addedByKind=actor.kind.value, addedByName=actor.name,
    addedAt=stored(at), fromTrialCode=fromTrialCode)
  session.add(row)
  session.flush()
  return _version(row)


def protocolVersions(session: Session, protocolCode: str) -> list[ProtocolVersion]:
  """Every version of a protocol, the latest first."""
  rows = session.execute(select(ProtocolRow).where(ProtocolRow.protocolCode == protocolCode).order_by(ProtocolRow.version.desc())).scalars().all()
  if not rows:
    raise NotFoundError(f"there is no protocol '{protocolCode}'")
  return [_version(row) for row in rows]


def protocolVersion(session: Session, protocolCode: str, version: int) -> ProtocolVersion:
  row = session.get(ProtocolRow, (protocolCode, version))
  if row is None:
    raise NotFoundError(f"protocol '{protocolCode}' has no version {version}")
  return _version(row)


def listProtocols(session: Session) -> list[ProtocolSummary]:
  counts = dict(session.execute(select(TrialRow.protocolCode, func.count()).where(TrialRow.protocolCode.is_not(None))
                                .group_by(TrialRow.protocolCode)).all())
  latest: dict[str, ProtocolRow] = {}
  for row in session.execute(select(ProtocolRow).order_by(ProtocolRow.protocolCode, ProtocolRow.version)).scalars().all():
    latest[row.protocolCode] = row
  return [ProtocolSummary(protocolCode=code, title=row.title, crop=row.crop, latestVersion=row.version, trialCount=counts.get(code, 0))
          for code, row in latest.items()]


def _nameKey(name: str) -> str:
  return " ".join(name.split()).casefold()


def saveProduct(session: Session, product: Product, actor: Actor, at: datetime.datetime, was: str | None = None) -> Product | None:
  """Add a product, or with `was` put it in the place of the one of that name; the product it replaced."""
  key = _nameKey(product.name)
  before = None
  if was is not None:
    row = session.get(ProductRow, _nameKey(was))
    if row is None:
      raise NotFoundError(f"the catalog has no product '{was}'")
    before = Product.model_validate_json(row.productJSON)
    session.delete(row)
    session.flush()
  if session.get(ProductRow, key) is not None:
    raise StoreError(f"the catalog has a product '{product.name}' already")
  session.add(ProductRow(nameKey=key, name=product.name, productJSON=product.model_dump_json(), changedByKind=actor.kind.value,
                         changedByName=actor.name, changedAt=stored(at)))
  session.flush()
  return before


def listProducts(session: Session) -> list[Product]:
  return [Product.model_validate_json(text) for text in session.execute(select(ProductRow.productJSON).order_by(ProductRow.nameKey)).scalars().all()]


def productNamed(session: Session, name: str) -> Product:
  row = session.get(ProductRow, _nameKey(name))
  if row is None:
    raise NotFoundError(f"the catalog has no product '{name}'")
  return Product.model_validate_json(row.productJSON)


def deleteProduct(session: Session, name: str) -> Product:
  product = productNamed(session, name)
  session.delete(session.get(ProductRow, _nameKey(name)))
  session.flush()
  return product


def productsAsJSON(products: list[Product]) -> str:
  return json.dumps([product.model_dump(mode="json", exclude_defaults=True) for product in products], indent=2, ensure_ascii=False) + "\n"


def setWordList(session: Session, field: ListedField, words: list[str], actor: Actor, at: datetime.datetime) -> int:
  """Make `words` the words that field may hold, in place of whatever it held before; how many there now are."""
  session.execute(delete(WordListRow).where(WordListRow.field == field.value))
  for word in words:
    session.add(WordListRow(field=field.value, word=word, setByKind=actor.kind.value, setByName=actor.name, setAt=stored(at)))
  session.flush()
  return len(words)


def wordLists(session: Session) -> dict[ListedField, list[str]]:
  """Every field that has a list, with its words; a field without one is not in it."""
  held: dict[ListedField, list[str]] = {}
  for field, word in session.execute(select(WordListRow.field, WordListRow.word).order_by(WordListRow.field, WordListRow.word)).all():
    held.setdefault(ListedField(field), []).append(word)
  return held
