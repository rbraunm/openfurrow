# SPDX-License-Identifier: Apache-2.0
"""The form a pydantic model makes."""

import datetime
from enum import Enum

import pytest
from pydantic import BaseModel
from werkzeug.datastructures import MultiDict
from werkzeug.exceptions import BadRequest

from openfurrow.service.modelForm import (FieldKind, FormProblem, fields, formItems, maximumRows, modelsIn, postedForm,
                                          removalOf, startingText, storedText, under, valuesFrom)


class Colour(str, Enum):
  red = "red"
  green = "green"


class Pair(BaseModel):
  left: str
  right: str | None = None


class Everything(BaseModel):
  title: str
  note: str | None = "a note"
  count: int = 3
  ratio: float = 0.5
  enabled: bool = True
  colour: Colour = Colour.green
  lines: list[str] = []
  certificate: str | None = None
  pair: Pair | None = None
  pairs: list[Pair] = []
  extra: dict[str, int] | None = None


def testAFieldIsMadeForEachOfTheModelsOwnOfTheKindItsTypeCallsFor():
  items = formItems(Everything, frozenset({"certificate"}))
  found = {field.name: (field.kind, field.optional, field.default) for field in fields(items)}
  assert found == {
    "title": (FieldKind.text, False, ""),
    "note": (FieldKind.text, True, "a note"),
    "count": (FieldKind.integer, False, "3"),
    "ratio": (FieldKind.number, False, "0.5"),
    "enabled": (FieldKind.flag, False, "yes"),
    "colour": (FieldKind.choice, False, "green"),
    "lines": (FieldKind.lines, False, ""),
    "certificate": (FieldKind.longText, True, ""),
    "pair.left": (FieldKind.text, False, ""),
    "pair.right": (FieldKind.text, True, ""),
    "pairs.0.left": (FieldKind.text, False, ""),
    "pairs.0.right": (FieldKind.text, True, ""),
    "extra": (FieldKind.json, True, ""),
  }
  assert next(field for field in fields(items) if field.name == "colour").choices == ("red", "green")
  assert [(item.name, item.optional, item.repeated, len(item.rows)) for item in items if hasattr(item, "rows")] == [
    ("pair", True, False, 1), ("pairs", False, True, 1)]
  assert startingText(items, ",")["ratio"] == "0,5" and startingText(items, ".")["ratio"] == "0.5"


def testWhatWasTypedBecomesTheDataTheModelValidates():
  form = MultiDict({
    "title": "  A title ", "note": "", "count": "12", "ratio": "0,25", "colour": "red", "lines": "one\r\n\r\n two \r\n",
    "certificate": "-----BEGIN-----\r\nabc\r\n-----END-----\r\n", "pair.left": "", "pair.right": "",
    "pairs.rows": "3", "pairs.0.left": "a", "pairs.0.right": "", "pairs.1.left": "", "pairs.1.right": "",
    "pairs.2.left": "c", "pairs.2.right": "d", "extra": '{"depth": 2}',
  })
  items, typed = postedForm(Everything, form, frozenset({"certificate"}))
  assert typed["title"] == "  A title " and typed["enabled"] == ""
  reading = valuesFrom(items, typed, ",")
  assert reading.problems == []
  assert reading.values == {
    "title": "A title", "note": None, "count": "12", "ratio": "0.25", "enabled": False, "colour": "red",
    "lines": ["one", "two"], "certificate": "-----BEGIN-----\nabc\n-----END-----\n", "pair": None,
    "pairs": [{"left": "a", "right": None}, {"left": "c", "right": "d"}], "extra": {"depth": 2},
  }
  model = Everything.model_validate(reading.values)
  assert (model.count, model.ratio, model.colour, model.pairs[1].right) == (12, 0.25, Colour.red, "d")


def testAnEmptyFieldTheModelNeedsAndTextThatIsNotJSONAreProblemsByName():
  form = MultiDict({"title": "", "note": "kept", "count": "", "ratio": "1.5", "enabled": "yes", "colour": "green",
                    "lines": "", "certificate": "", "pair.left": "", "pair.right": "only the optional one",
                    "pairs.rows": "1", "pairs.0.left": "", "pairs.0.right": "", "extra": "{not json"})
  items, typed = postedForm(Everything, form)
  reading = valuesFrom(items, typed, ".")
  values = reading.values
  assert reading.problems == [FormProblem("title", "needsValue"), FormProblem("count", "needsValue"),
                      FormProblem("pair.left", "needsValue"), FormProblem("extra", "notJSON")]
  assert values["note"] == "kept" and values["enabled"] is True and values["pairs"] == [] and values["lines"] == []


def testARowIsAddedWhereItsButtonWasPressedAndARowCountOutOfRangeIsRefused():
  form = MultiDict({"title": "t", "pairs.rows": "2", "pairs.0.left": "a", "pairs.1.left": "b", "more": "pairs"})
  items, typed = postedForm(Everything, form)
  assert [field.name for field in fields(items) if field.name.startswith("pairs.")] == [
    "pairs.0.left", "pairs.0.right", "pairs.1.left", "pairs.1.right", "pairs.2.left", "pairs.2.right"]
  assert (typed["pairs.0.left"], typed["pairs.1.left"], typed["pairs.2.left"]) == ("a", "b", "")
  for count in ("0", str(maximumRows + 1), "many", None):
    bad = MultiDict({"title": "t"} | ({} if count is None else {"pairs.rows": count}))
    with pytest.raises(BadRequest):
      postedForm(Everything, bad)


class Amount(BaseModel):
  value: float
  unit: str


class Visit(BaseModel):
  day: datetime.date
  at: datetime.time | None = None
  colour: Colour | None = None
  scale: float = 0.0
  amount: Amount | None = None
  notes: list[Pair] = []


class Diary(BaseModel):
  owner: str
  visits: list[Visit] = []
  first: Visit | None = None


def testDatesTimesAndTheModelsBehindAFormAreTold():
  found = {field.name: (field.kind, field.optional, field.model) for field in fields(formItems(Visit))}
  assert found["day"] == (FieldKind.date, False, "Visit") and found["at"] == (FieldKind.time, True, "Visit")
  assert found["amount.value"] == (FieldKind.number, False, "Amount")
  groups = {item.name: (item.model, item.rowModel) for item in formItems(Diary) if hasattr(item, "rows")}
  assert groups == {"visits": ("Diary", "Visit"), "first": ("Diary", "Visit")}
  assert sorted(modelsIn(Diary)) == ["Amount", "Diary", "Pair", "Visit"]


def testAFormOfSomePartsShowsOnlyThoseAndOffersTheChoicesItIsGiven():
  chosen = under("visits", "first.amount", without=("visits.notes",))
  items = formItems(Diary, chosen=chosen, choicesOf=lambda shape: ("mm", "cm") if shape == "visits.amount.unit" else ())
  names = [field.name for field in fields(items)]
  assert names == ["visits.0.day", "visits.0.at", "visits.0.colour", "visits.0.scale", "visits.0.amount.value",
                   "visits.0.amount.unit", "first.amount.value", "first.amount.unit"]
  assert {field.name: field.choices for field in fields(items) if field.choices} == {
    "visits.0.colour": ("red", "green"), "visits.0.amount.unit": ("mm", "cm")}


def testStoredDataShowsAsItIsWrittenAndReadsBackTheSame():
  held = Diary(owner="Ann", visits=[
    Visit(day=datetime.date(2025, 5, 20), at=datetime.time(9, 30), colour=Colour.red, scale=1.5,
          amount=Amount(value=350, unit="mm"), notes=[Pair(left="a", right="b")]),
    Visit(day=datetime.date(2025, 5, 21), at=datetime.time(14, 5, 9)),
  ]).model_dump(mode="json")
  rows = {"visits": 3, "visits.0.notes": 2}
  items = formItems(Diary, rowsOf=lambda name: rows.get(name, 1))
  typed = storedText(items, held, ",")
  assert (typed["visits.0.day"], typed["visits.0.at"], typed["visits.1.at"]) == ("2025-05-20", "09:30", "14:05:09")
  assert (typed["visits.0.scale"], typed["visits.0.amount.value"], typed["visits.1.scale"]) == ("1,5", "350", "0")
  assert (typed["visits.0.colour"], typed["visits.1.colour"], typed["visits.2.day"], typed["visits.2.scale"]) == ("red", "", "", "0")
  reading = valuesFrom(items, typed, ",")
  assert reading.problems == []
  assert Diary.model_validate(reading.values).model_dump(mode="json") == held


def testARowLeftAsItStartsIsLeftOutAndATickedRowIsTakenOut():
  form = MultiDict({
    "owner": "Ann", "visits.rows": "3",
    "visits.0.day": "2025-05-20", "visits.0.scale": "0", "visits.0.notes.rows": "1",
    "visits.1.day": "", "visits.1.scale": "0", "visits.1.notes.rows": "1",
    "visits.2.day": "2025-05-22", "visits.2.scale": "2", "visits.2.notes.rows": "1", "first.notes.rows": "1",
    "first.scale": "0",
  })
  form.add(removalOf(formItems(Diary)[1], 0), "yes")
  items, typed = postedForm(Diary, form)
  reading = valuesFrom(items, typed, ".")
  assert reading.problems == []
  assert [visit["day"] for visit in reading.values["visits"]] == ["2025-05-22"] and reading.values["first"] is None
  assert reading.fieldOf(("visits", 0, "day")) == "visits.2.day" and reading.fieldOf(("visits", 0)) == "visits.2"
  assert reading.fieldOf(("visits", 0, "day", "more")) == "visits.2.day"
  assert reading.fieldOf(("visits", 0, "amount", "value")) == "visits.2.amount"
  assert reading.fieldOf(("nothing",)) is None


def testADateOrTimeThatIsNotOneIsAProblemByNameAndStillHandedOn():
  form = MultiDict({"owner": "Ann", "visits.rows": "1", "visits.0.day": "20/05/2025", "visits.0.at": "half past nine",
                    "visits.0.scale": "0", "visits.0.notes.rows": "1", "first.scale": "0", "first.notes.rows": "1"})
  items, typed = postedForm(Diary, form)
  reading = valuesFrom(items, typed, ".")
  assert reading.problems == [FormProblem("visits.0.day", "notDate"), FormProblem("visits.0.at", "notTime")]
  assert reading.values["visits"][0]["day"] == "20/05/2025"


def testMoreRowsAddsTheRowsAskedForAndTheirOwnListsStartWithOne():
  form = MultiDict({"owner": "Ann", "visits.rows": "1", "visits.0.day": "2025-05-20", "visits.0.notes.rows": "2",
                    "first.notes.rows": "1", "more": "visits"})
  items, _ = postedForm(Diary, form, moreRows=3, rowLimit=3)
  visits = items[1]
  assert len(visits.rows) == 3
  assert [len(row[-1].rows) for row in visits.rows] == [2, 1, 1]
