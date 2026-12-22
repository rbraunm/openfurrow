# SPDX-License-Identifier: Apache-2.0
"""A form for a pydantic model: one field for each field of the model."""

from __future__ import annotations

import datetime
import json
import types
import typing
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum

from pydantic import BaseModel
from werkzeug.exceptions import BadRequest

maximumRows = 50


class FieldKind(str, Enum):
  text = "text"
  longText = "longText"
  integer = "integer"
  number = "number"
  flag = "flag"
  choice = "choice"
  lines = "lines"
  date = "date"
  time = "time"
  json = "json"


@dataclass(frozen=True)
class FormField:
  """One field: `name` is what the form posts (its path in the model), `setting` its own name in `model`."""

  name: str
  setting: str
  kind: FieldKind
  optional: bool
  choices: tuple[str, ...]
  default: str
  model: str


@dataclass(frozen=True)
class FieldGroup:
  """A model inside the model: one row of its fields, or for a list of them as many rows as were asked for."""

  name: str
  setting: str
  optional: bool
  repeated: bool
  rows: tuple[tuple, ...]
  model: str
  rowModel: str


@dataclass(frozen=True)
class FormProblem:
  """A field whose text cannot be handed to the model at all."""

  name: str
  reason: str


@dataclass(frozen=True)
class Reading:
  """What was typed, as data for the model to validate; the fields that cannot be handed to it."""

  values: dict
  problems: list[FormProblem]
  names: dict[tuple, str] = field(default_factory=dict)

  def fieldOf(self, location: tuple) -> str | None:
    """The name on the form of what a validation error is about: its field, or the row or group around it."""
    for length in range(len(location), 0, -1):
      if location[:length] in self.names:
        return self.names[location[:length]]
    return None


def shapeOf(name: str) -> str:
  """A field's path without its row numbers."""
  return ".".join(part for part in name.split(".") if not part.isdigit())


def under(*paths: str, without: tuple[str, ...] = ()) -> Callable[[str], bool]:
  """Whether a field lies on, in or above one of `paths` and not on or in one of `without`."""
  def inside(shape: str, path: str) -> bool:
    return shape == path or shape.startswith(path + ".")

  def chosen(shape: str) -> bool:
    return (any(inside(shape, path) or path.startswith(shape + ".") for path in paths)
            and not any(inside(shape, path) for path in without))

  return chosen


def _plain(annotation) -> tuple[object, bool]:
  """A field's type without None and without what it is annotated with, and whether None was allowed."""
  optional = False
  if typing.get_origin(annotation) in (typing.Union, types.UnionType):
    members = [member for member in typing.get_args(annotation) if member is not type(None)]
    if len(members) == 1 and len(members) < len(typing.get_args(annotation)):
      annotation, optional = members[0], True
  if typing.get_origin(annotation) is typing.Annotated:
    annotation = typing.get_args(annotation)[0]
  return annotation, optional


def _isModel(annotation) -> bool:
  return isinstance(annotation, type) and issubclass(annotation, BaseModel)


def _listOf(annotation):
  return typing.get_args(annotation)[0] if typing.get_origin(annotation) is list else None


def modelsIn(model: type[BaseModel]) -> dict[str, type[BaseModel]]:
  """A model and every model its fields hold, by name: the models a form of it has fields of."""
  found = {model.__name__: model}
  for declared in model.model_fields.values():
    plain, _ = _plain(declared.annotation)
    inner = plain if _isModel(plain) else _listOf(plain)
    if _isModel(inner) and inner.__name__ not in found:
      found |= modelsIn(inner)
  return found


def enumerationOf(model: type[BaseModel], setting: str) -> type[Enum]:
  """The enumeration a choice field takes one of."""
  return _plain(model.model_fields[setting].annotation)[0]


def _kind(plain, setting: str, longText: frozenset[str]) -> FieldKind:
  if plain is bool:
    return FieldKind.flag
  if plain is int:
    return FieldKind.integer
  if plain is float:
    return FieldKind.number
  if plain is str:
    return FieldKind.longText if setting in longText else FieldKind.text
  if plain is datetime.date:
    return FieldKind.date
  if plain is datetime.time:
    return FieldKind.time
  if isinstance(plain, type) and issubclass(plain, Enum):
    return FieldKind.choice
  if _listOf(plain) is str:
    return FieldKind.lines
  return FieldKind.json


def _text(kind: FieldKind, value) -> str:
  """A value, or its form in a model's JSON, as its field shows it; a number with a point."""
  if value is None:
    return ""
  if kind is FieldKind.flag:
    return "yes" if value else ""
  if kind is FieldKind.choice:
    return value.value if isinstance(value, Enum) else str(value)
  if kind is FieldKind.lines:
    return "\n".join(value)
  if kind is FieldKind.json:
    return json.dumps(value)
  if kind is FieldKind.number:
    return str(int(value)) if float(value).is_integer() else repr(float(value))
  if kind is FieldKind.time:
    written = value if isinstance(value, str) else value.isoformat()
    return written.removesuffix(":00") if len(written) == 8 else written
  if kind is FieldKind.date and not isinstance(value, str):
    return value.isoformat()
  return str(value)


def formItems(model: type[BaseModel], longText: frozenset[str] = frozenset(),
              rowsOf: Callable[[str], int] = lambda name: 1, prefix: str = "",
              chosen: Callable[[str], bool] = lambda shape: True,
              choicesOf: Callable[[str], tuple[str, ...]] = lambda shape: ()) -> list[FormField | FieldGroup]:
  """The fields of a form for `model`, in the model's order."""
  items: list[FormField | FieldGroup] = []
  for setting, declared in model.model_fields.items():
    name = f"{prefix}{setting}"
    if not chosen(shapeOf(name)):
      continue
    plain, optional = _plain(declared.annotation)
    owner = model.__name__
    if _isModel(plain):
      row = tuple(formItems(plain, longText, rowsOf, f"{name}.", chosen, choicesOf))
      items.append(FieldGroup(name, setting, optional, False, (row,), owner, plain.__name__))
    elif _isModel(_listOf(plain)):
      of = _listOf(plain)
      rows = tuple(tuple(formItems(of, longText, rowsOf, f"{name}.{row}.", chosen, choicesOf)) for row in range(rowsOf(name)))
      items.append(FieldGroup(name, setting, optional, True, rows, owner, of.__name__))
    else:
      kind = _kind(plain, setting, longText)
      choices = tuple(member.value for member in plain) if kind is FieldKind.choice else tuple(choicesOf(shapeOf(name)))
      default = None if declared.is_required() else declared.get_default(call_default_factory=True, validated_data={})
      items.append(FormField(name, setting, kind, optional, choices, _text(kind, default), owner))
  return items


def fields(items) -> list[FormField]:
  found: list[FormField] = []
  for item in items:
    if isinstance(item, FieldGroup):
      for row in item.rows:
        found += fields(row)
    else:
      found.append(item)
  return found


def _shown(item: FormField, text: str, decimalSeparator: str) -> str:
  return text.replace(".", decimalSeparator) if item.kind is FieldKind.number else text


def startingText(items, decimalSeparator: str) -> dict[str, str]:
  """What each field shows before anything is typed: its default, a number in the reader's decimal mark."""
  return {item.name: _shown(item, item.default, decimalSeparator) for item in fields(items)}


def storedText(items, data: dict, decimalSeparator: str) -> dict[str, str]:
  """What each field shows for data a model holds, given as the model's JSON."""
  shown: dict[str, str] = {}
  for item in items:
    held = data.get(item.setting)
    if isinstance(item, FieldGroup):
      for number, row in enumerate(item.rows):
        of = held if not item.repeated else (held[number] if held is not None and number < len(held) else None)
        shown |= startingText(row, decimalSeparator) if of is None else storedText(row, of, decimalSeparator)
    elif item.setting in data:
      shown[item.name] = _shown(item, _text(item.kind, held), decimalSeparator)
    else:
      shown[item.name] = _shown(item, item.default, decimalSeparator)
  return shown


def rowsHeld(data: dict, name: str) -> int:
  """How many rows the list at a field's path holds in a model's data; none where the path is not there."""
  held = data
  for step in name.split("."):
    if step.isdigit():
      held = held[int(step)] if isinstance(held, list) and int(step) < len(held) else None
    else:
      held = held.get(step) if isinstance(held, dict) else None
  return len(held) if isinstance(held, list) else 0


def removalOf(group: FieldGroup, row: int) -> str:
  """The name of the tick that takes one row of a list out."""
  return f"{group.name}.{row}.remove"


def postedForm(model: type[BaseModel], form, longText: frozenset[str] = frozenset(), prefix: str = "",
               chosen: Callable[[str], bool] = lambda shape: True,
               choicesOf: Callable[[str], tuple[str, ...]] = lambda shape: (),
               rowLimit: int = maximumRows, moreRows: int = 1,
               startingRows: Callable[[str], int] = lambda name: 1) -> tuple[list, dict[str, str]]:
  """The form as it was posted: its fields, with the rows it had and more where its button was pressed."""
  added: list[str] = []

  def rowsOf(name: str) -> int:
    rows = form.get(f"{name}.rows", type=int)
    if rows is None and any(name.startswith(row) for row in added):
      return startingRows(name)
    if rows is None or not 1 <= rows <= rowLimit:
      raise BadRequest(f"the form's count of {name} rows is not a number from 1 to {rowLimit}")
    if form.get("more") != name:
      return rows
    grown = min(rowLimit, rows + moreRows)
    added.extend(f"{name}.{row}." for row in range(rows, grown))
    return grown

  items = formItems(model, longText, rowsOf, prefix, chosen, choicesOf)
  typed = {item.name: "\n".join(form.getlist(item.name)) if item.kind is FieldKind.lines else form.get(item.name, "")
           for item in fields(items)}
  return items, typed | _removals(items, form)


def _removals(items, form) -> dict[str, str]:
  ticked: dict[str, str] = {}
  for item in items:
    if isinstance(item, FieldGroup):
      for number, row in enumerate(item.rows):
        if item.repeated and form.get(removalOf(item, number)) == "yes":
          ticked[removalOf(item, number)] = "yes"
        ticked |= _removals(row, form)
  return ticked


def _untouched(row, typed: dict[str, str], decimalSeparator: str) -> bool:
  """Whether a row shows exactly what it does before anything is typed."""
  return all(typed[item.name].strip() == _shown(item, item.default, decimalSeparator) for item in fields(row))


def valuesFrom(items, typed: dict[str, str], decimalSeparator: str, base: tuple = ()) -> Reading:
  """What was typed, as data for the model to validate, and the fields that cannot be handed to it."""
  reading = Reading({}, [])
  for item in items:
    place = (*base, item.setting)
    reading.names[place] = item.name
    if isinstance(item, FieldGroup):
      rows = []
      for number, row in enumerate(item.rows):
        if (item.optional or item.repeated) and _untouched(row, typed, decimalSeparator):
          continue
        if item.repeated and typed.get(removalOf(item, number)) == "yes":
          continue
        rowPlace = (*place, len(rows)) if item.repeated else place
        if item.repeated:
          reading.names[rowPlace] = f"{item.name}.{number}"
        read = valuesFrom(row, typed, decimalSeparator, rowPlace)
        rows.append(read.values)
        reading.problems.extend(read.problems)
        reading.names.update(read.names)
      if item.repeated:
        reading.values[item.setting] = rows
      elif rows:
        reading.values[item.setting] = rows[0]
      else:
        reading.values[item.setting] = None
      continue
    text = typed[item.name].strip()
    if item.kind is FieldKind.flag:
      reading.values[item.setting] = text == "yes"
    elif item.kind is FieldKind.lines:
      lines = [line.strip() for line in text.splitlines() if line.strip()]
      reading.values[item.setting] = None if item.optional and not lines else lines
    elif not text:
      if item.optional:
        reading.values[item.setting] = None
      else:
        reading.problems.append(FormProblem(item.name, "needsValue"))
    elif item.kind is FieldKind.number:
      reading.values[item.setting] = text.replace(decimalSeparator, ".")
    elif item.kind is FieldKind.json:
      try:
        reading.values[item.setting] = json.loads(text)
      except json.JSONDecodeError:
        reading.problems.append(FormProblem(item.name, "notJSON"))
    elif item.kind in (FieldKind.date, FieldKind.time):
      try:
        (datetime.date if item.kind is FieldKind.date else datetime.time).fromisoformat(text)
      except ValueError:
        reading.problems.append(FormProblem(item.name, "notDate" if item.kind is FieldKind.date else "notTime"))
      reading.values[item.setting] = text
    elif item.kind is FieldKind.longText:
      # A browser posts a text area's lines ended with CR LF; a certificate's own line ending is LF.
      reading.values[item.setting] = "\n".join(text.splitlines()) + "\n"
    else:
      reading.values[item.setting] = text
  return reading
