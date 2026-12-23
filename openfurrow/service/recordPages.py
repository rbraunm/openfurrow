# SPDX-License-Identifier: Apache-2.0
"""The pages that edit a stored trial's record, part by part."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from flask import Blueprint, Response, render_template, request
from pydantic import ValidationError

from openfurrow.editing import EditArea, EditRule, Phrase, permissionOf, settingKey, sourcePhrase
from openfurrow.identity.model import Permission
from openfurrow.importers.entry import writeEntry
from openfurrow.schema import TrialPackage
from openfurrow.schema.wordList import ListedField
from openfurrow.service.modelForm import (
  FieldGroup,
  FieldKind,
  FormProblem,
  Reading,
  enumerationOf,
  fields,
  formItems,
  modelsIn,
  postedForm,
  shapeOf,
  startingText,
  rowsHeld,
  storedText,
  under,
  valuesFrom,
)
from openfurrow.service.recordWords import choiceKey, helpKey, labelKey
from openfurrow.workspace import ConfirmationNeeded, EditRefused, NotFoundError, Workspace

recordRowLimit = 200
moreRows = 3
weatherRows = 4
recordModels = modelsIn(TrialPackage)


@dataclass(frozen=True)
class RecordPart:
  """One page of the record: the parts of the package it shows."""

  name: str
  areas: tuple[EditArea, ...]
  paths: tuple[str, ...]
  without: tuple[str, ...] = ()
  tables: frozenset[str] = frozenset()
  blankRows: dict[str, int] = field(default_factory=dict)


_conditions = (EditArea.siteAndConditions,)
parts: dict[str, RecordPart] = {
  part.name: part for part in (
    RecordPart("details", _conditions, ("trial",), ("trial.trialCode", "trial.protocol")),
    RecordPart("site", _conditions, ("siteDetails", "design.plotDimensions")),
    RecordPart("targets", _conditions, ("targets",), tables=frozenset({"targets"})),
    RecordPart("planting", _conditions, ("planting",)),
    RecordPart("soil", _conditions, ("soil",)),
    RecordPart("weather", _conditions, ("weather",), tables=frozenset({"weather"})),
    RecordPart("design", (EditArea.design,), ("design",), ("design.plotDimensions",)),
    RecordPart("treatments", (EditArea.treatments, EditArea.design), ("treatments", "factors"),
               ("treatments.lines", "treatments.factorLevels"), frozenset({"factors.levels"}), {"factors.levels": 2}),
    RecordPart("products", (EditArea.treatments,), ("treatments.lines",),
               tables=frozenset({"treatments.lines.activeSubstances"})),
    RecordPart("applications", (EditArea.applications,), ("applications",)),
    RecordPart("ratings", (EditArea.assessments,), ("ratings",)),
    RecordPart("assessments", (EditArea.assessments,), ("assessments",)),
    RecordPart("contrasts", (EditArea.contrasts,), ("contrasts",), tables=frozenset({"contrasts.terms"}), blankRows={"contrasts.terms": 2}),
  )
}

_problemKinds = {
  "missing": "needsValue", "string_too_short": "needsValue", "float_parsing": "notNumber", "finite_number": "notNumber",
  "int_parsing": "notWhole", "int_from_float": "notWhole", "enum": "notChoice",
}
_limits = {"greater_than": ("above", "gt"), "greater_than_equal": ("atLeast", "ge"), "less_than": ("below", "lt"),
           "less_than_equal": ("atMost", "le")}


class FormOutOfDate(ValueError):
  """A form whose rows are no longer the stored ones: the record was changed after the page was opened."""


def problemText(found: dict, translator) -> str:
  """One thing the schema found wrong."""
  kind, context = found["type"], found.get("ctx", {})
  if kind in _problemKinds:
    return translator.text(f"web.record.problem.{_problemKinds[kind]}")
  if kind in _limits:
    name, bound = _limits[kind]
    return translator.text(f"web.record.problem.{name}", limit=writeEntry(float(context[bound]), translator.decimalSeparator))
  if kind == "too_short":
    return translator.text("web.record.problem.tooFew", minimum=translator.integer(context["min_length"]))
  if kind == "string_pattern_mismatch":
    return translator.text("web.record.problem.pattern", pattern=context["pattern"])
  return translator.text("web.record.problem.rule", reason=str(context["error"]) if "error" in context else found["msg"])


ownerShapes = {"trial": "trial", "target": "targets", "application": "applications"}


def listedShapes(lists: dict[ListedField, list[str]]) -> dict[str, tuple[str, ...]]:
  """The words a listed field may hold, by the path the form posts it under."""
  shapes = {}
  for field, words in lists.items():
    owner, _, name = field.value.partition(".")
    shapes[f"{ownerShapes[owner]}.{name}"] = tuple(words)
  return shapes


def references(package: TrialPackage, instruments: tuple[str, ...] = (),
               lists: dict[ListedField, list[str]] | None = None) -> dict[str, tuple[str, ...]]:
  """The codes a field that names another part may take, and the words a listed field may hold, by the field's path."""
  applications = tuple(application.applicationCode for application in package.applications)
  factors = tuple(factor.factorCode for factor in package.factors)
  return {
    "ratings.targetCode": tuple(target.targetCode for target in package.targets),
    "assessments.ratingCode": tuple(rating.ratingCode for rating in package.ratings),
    "assessments.timedFromApplicationCode": applications,
    **{f"assessments.{path}": tuple(assessment.assessmentCode for assessment in package.assessments) for path in (
      "efficacy.baselineAssessmentCode", "calculation.yieldFromPlot.weightAssessmentCode", "calculation.yieldFromPlot.moistureAssessmentCode",
      "outOf.assessmentCode")},
    **{f"{part}.instrumentCode": instruments for part in ("assessments", "applications")},
    "treatments.lines.applicationCodes": applications,
    "applications.actualDoses.treatmentCode": tuple(treatment.treatmentCode for treatment in package.treatments if treatment.lines),
    "applications.actualDoses.product": tuple(dict.fromkeys(line.product for treatment in package.treatments for line in treatment.lines)),
    "contrasts.terms.treatmentCode": tuple(treatment.treatmentCode for treatment in package.treatments),
    "design.mainPlotFactor": factors,
    "design.subPlotFactor": factors,
    **listedShapes(lists or {}),
  }


def laidOver(stored: dict, values: dict) -> dict:
  """Stored data with what a form holds laid over it: a group field by field, anything else whole."""
  result = dict(stored)
  for key, value in values.items():
    both = isinstance(value, dict) and isinstance(stored.get(key), dict)
    result[key] = laidOver(stored[key], value) if both else value
  return result


class PartForm:
  """A part's form: its fields for the stored record or as posted, and what was typed read into package data."""

  template = "recordPart.html"

  def __init__(self, part: RecordPart, package: TrialPackage, translator, instruments: tuple[str, ...] = (),
               lists: dict[ListedField, list[str]] | None = None) -> None:
    self.part = part
    self.package = package
    self.data = package.model_dump(mode="json")
    self.separator = translator.decimalSeparator
    self.chosen = under(*part.paths, without=part.without)
    self.choices = references(package, instruments, lists)

  def _choicesOf(self, shape: str) -> tuple[str, ...]:
    return self.choices.get(shape, ())

  def rowsOf(self, name: str) -> int:
    held = rowsHeld(self.data, name)
    return held + 1 if held else self.part.blankRows.get(shapeOf(name), 1)

  def stored(self, query) -> tuple[list, dict[str, str]]:
    items = formItems(TrialPackage, rowsOf=self.rowsOf, chosen=self.chosen, choicesOf=self._choicesOf)
    return items, storedText(items, self.data, self.separator)

  def posted(self, form) -> tuple[list, dict[str, str]]:
    return postedForm(TrialPackage, form, chosen=self.chosen, choicesOf=self._choicesOf, rowLimit=recordRowLimit,
                      moreRows=moreRows, startingRows=lambda name: self.part.blankRows.get(shapeOf(name), 1))

  def read(self, items, typed: dict[str, str]) -> tuple[Reading, dict]:
    reading = valuesFrom(items, typed, self.separator)
    return reading, laidOver(self.data, reading.values)

  def context(self, items, typed: dict[str, str], translator) -> dict:
    return {}


def _formRow(reading: Reading, place: tuple) -> int:
  return int(reading.names[place].rsplit(".", 1)[1])


class TreatmentsForm(PartForm):
  """The treatments with their roles and their level of each factor, and the factors."""

  template = "recordTreatments.html"

  def _own(self, items, read: Callable[[str], str]) -> dict[str, str]:
    treatments, factors = (next(item for item in items if item.setting == setting) for setting in ("treatments", "factors"))
    names = [f"treatments.{row}.was" for row in range(len(treatments.rows))]
    names += [f"treatments.{row}.level.{column}" for row in range(len(treatments.rows)) for column in range(len(factors.rows))]
    return {name: read(name) for name in names}

  def stored(self, query) -> tuple[list, dict[str, str]]:
    items, typed = super().stored(query)
    held = self.data["treatments"]
    factorCodes = [factor["factorCode"] for factor in self.data["factors"]]

    def read(name: str) -> str:
      _, row, what, *column = name.split(".")
      if int(row) >= len(held):
        return ""
      if what == "was":
        return held[int(row)]["treatmentCode"]
      return held[int(row)]["factorLevels"].get(factorCodes[int(column[0])], "") if int(column[0]) < len(factorCodes) else ""

    return items, typed | self._own(items, read)

  def posted(self, form) -> tuple[list, dict[str, str]]:
    items, typed = super().posted(form)
    return items, typed | self._own(items, lambda name: form.get(name, ""))

  def read(self, items, typed: dict[str, str]) -> tuple[Reading, dict]:
    reading = valuesFrom(items, typed, self.separator)
    linesOf = {treatment["treatmentCode"]: treatment["lines"] for treatment in self.data["treatments"]}
    factorRows = [(_formRow(reading, ("factors", number)), factor.get("factorCode"))
                  for number, factor in enumerate(reading.values["factors"])]
    treatmentRows = [_formRow(reading, ("treatments", number)) for number in range(len(reading.values["treatments"]))]
    factorGroup = next(item for item in items if item.setting == "factors")
    for column in range(len(factorGroup.rows)):
      named = any(typed[f"treatments.{row}.level.{column}"].strip() for row in treatmentRows)
      removed = typed.get(f"factors.{column}.remove") == "yes"
      if named and not removed and column not in [row for row, _ in factorRows]:
        reading.problems.append(FormProblem(f"factors.{column}", "levelWithoutFactor"))
    for treatment, row in zip(reading.values["treatments"], treatmentRows):
      was = typed[f"treatments.{row}.was"]
      if was and was not in linesOf:
        raise FormOutOfDate(was)
      treatment["lines"] = linesOf.get(was, [])
      levels = {code: typed[f"treatments.{row}.level.{column}"].strip() for column, code in factorRows}
      treatment["factorLevels"] = {code: level for code, level in levels.items() if code and level}
    return reading, laidOver(self.data, reading.values)

  def context(self, items, typed: dict[str, str], translator) -> dict:
    return {group.setting: group for group in items}


class ProductsForm(PartForm):
  """Every treatment's product lines; the treatments themselves are the stored ones, row for row."""

  template = "recordProducts.html"

  def rowsOf(self, name: str) -> int:
    return len(self.data["treatments"]) if name == "treatments" else super().rowsOf(name)

  def _was(self, items, read: Callable[[int], str]) -> dict[str, str]:
    return {f"treatments.{row}.was": read(row) for row in range(len(items[0].rows))}

  def stored(self, query) -> tuple[list, dict[str, str]]:
    items, typed = super().stored(query)
    return items, typed | self._was(items, lambda row: self.data["treatments"][row]["treatmentCode"])

  def posted(self, form) -> tuple[list, dict[str, str]]:
    items, typed = super().posted(form)
    return items, typed | self._was(items, lambda row: form.get(f"treatments.{row}.was", ""))

  def read(self, items, typed: dict[str, str]) -> tuple[Reading, dict]:
    held = self.data["treatments"]
    if [typed[f"treatments.{row}.was"] for row in range(len(items[0].rows))] != [treatment["treatmentCode"] for treatment in held]:
      raise FormOutOfDate("treatments")
    reading = Reading({}, [])
    treatments = []
    for number, row in enumerate(items[0].rows):
      read = valuesFrom(row, typed, self.separator, ("treatments", number))
      reading.problems.extend(read.problems)
      reading.names.update(read.names)
      treatments.append(held[number] | read.values)
    return reading, self.data | {"treatments": treatments}

  def context(self, items, typed: dict[str, str], translator) -> dict:
    return {"treatmentRows": list(zip(self.package.treatments, items[0].rows))}


class WeatherForm(PartForm):
  """Days added to the log or given again."""

  template = "recordWeather.html"

  def rowsOf(self, name: str) -> int:
    return weatherRows

  def stored(self, query) -> tuple[list, dict[str, str]]:
    items = formItems(TrialPackage, rowsOf=self.rowsOf, chosen=self.chosen)
    typed = startingText(items, self.separator)
    again = [record for record in self.data["weather"] if record["date"] == query.get("day")]
    if again:
      typed |= storedText(items, {"weather": again}, self.separator)
    return items, typed

  def posted(self, form) -> tuple[list, dict[str, str]]:
    items, typed = super().posted(form)
    return items, typed | {f"removeDay.{day}": "yes" for day in form.getlist("removeDay")}

  def read(self, items, typed: dict[str, str]) -> tuple[Reading, dict]:
    reading = valuesFrom(items, typed, self.separator)
    given = reading.values["weather"]
    dates = {record.get("date") for record in given}
    kept = [record for record in self.data["weather"]
            if record["date"] not in dates and typed.get(f"removeDay.{record['date']}") != "yes"]
    log = kept + given
    order = list(range(len(log)))
    if not reading.problems:
      order.sort(key=lambda number: log[number]["date"])
    places = {number - len(kept): place for place, number in enumerate(order) if number >= len(kept)}
    names = {}
    for place, name in reading.names.items():
      names[("weather", places[place[1]], *place[2:]) if len(place) > 1 else place] = name
    return Reading(reading.values, reading.problems, names), self.data | {"weather": [log[number] for number in order]}

  def context(self, items, typed: dict[str, str], translator) -> dict:
    def quantity(held) -> str:
      return "" if held is None else f"{writeEntry(held.value, translator.decimalSeparator)} {held.unit}"

    return {"log": self.package.weather, "quantity": quantity,
            "removed": {name.removeprefix("removeDay.") for name in typed if name.startswith("removeDay.")}}


_formOf = {"treatments": TreatmentsForm, "products": ProductsForm, "weather": WeatherForm}


def _recorded(package: TrialPackage) -> dict[str, int | bool]:
  """What each part holds: how many rows, or whether it is recorded at all."""
  return {
    "details": True,
    "site": package.siteDetails is not None or package.design.plotDimensions is not None,
    "targets": len(package.targets),
    "planting": package.planting is not None,
    "soil": package.soil is not None,
    "weather": len(package.weather),
    "design": True,
    "treatments": len(package.treatments),
    "products": sum(len(treatment.lines) for treatment in package.treatments),
    "applications": len(package.applications),
    "ratings": len(package.ratings),
    "assessments": len(package.assessments),
    "contrasts": len(package.contrasts),
  }


def registerRecordPages(blueprint: Blueprint, workspace: Workspace, translatorOf: Callable, contextOf: Callable) -> None:
  """Add the record's pages to the web interface's blueprint."""

  def ruleText(area: EditArea, rule: EditRule, source: str, translator) -> str:
    return Phrase("web.record.editRule", {
      "setting": settingKey(area), "area": Phrase(f"editing.area.{area.value}"), "rule": Phrase(f"editing.rule.{rule.value}"),
      "source": sourcePhrase(source)}).said(translator)

  @blueprint.app_context_processor
  def recordSection() -> dict:
    def recordRows(package: TrialPackage, translator) -> dict:
      editing = workspace.editing(package.trial.trialCode)
      recorded = _recorded(package)
      return {
        "parts": [{"name": part.name, "recorded": recorded[part.name],
                   "rules": [translator.text(f"editing.rule.{editing.areas[area].rule.value}") for area in part.areas]}
                  for part in parts.values()],
        "rules": [ruleText(area, state.rule, state.source, translator) for area, state in editing.areas.items()],
        "mayChangeRules": Permission.changeSettings in workspace.permissionsAt(f"trial:{package.trial.trialCode}"),
      }

    return {"recordRows": recordRows}

  @blueprint.errorhandler(EditRefused)
  def editRefused(error: EditRefused) -> Response:
    translator = translatorOf()
    body = render_template("editRefused.html", refusal=error.phrase.said(translator),
                           trialCode=(request.view_args or {}).get("trialCode"), **contextOf(translator))
    return Response(body, status=409)

  @blueprint.route("/trials/<trialCode>/record/<part>", methods=["GET", "POST"])
  def recordPart(trialCode: str, part: str) -> Response:
    """One part of the record: its form for what is stored, with more rows, or saved."""
    translator = translatorOf()
    package = workspace.loadPackage(trialCode)
    if part not in parts:
      raise NotFoundError(translator.text("web.record.noSuchPart", part=part))
    instruments = tuple(one.instrumentCode for one in workspace.instruments())
    form = _formOf.get(part, PartForm)(parts[part], package, translator, instruments, workspace.wordLists())
    problemsOf: dict[str, list[str]] = {}
    general: list[tuple[str, str]] = []
    consequences: list[tuple[str, str]] = []
    refusal = outcome = None
    status, stale = 200, False
    if request.method == "GET":
      items, typed = form.stored(request.args)
    else:
      items, typed = form.posted(request.form)
    if request.method == "POST" and "more" not in request.form:
      try:
        reading, data = form.read(items, typed)
        for problem in reading.problems:
          problemsOf.setdefault(problem.name, []).append(translator.text(f"web.record.problem.{problem.reason}"))
        try:
          after = TrialPackage.model_validate(data)
          if not problemsOf:
            outcome = workspace.editPackage(trialCode, after, frozenset(request.form.getlist("confirm")),
                                            expecting=request.form.get("recordMark") or None)
        except ValidationError as error:
          for found in error.errors():
            name = reading.fieldOf(tuple(found["loc"]))
            said = problemText(found, translator)
            if name is None:
              general.append((".".join(str(step) for step in found["loc"]), said))
            elif name not in {problem.name for problem in reading.problems}:
              problemsOf.setdefault(name, []).append(said)
      except FormOutOfDate:
        refusal = translator.text("web.record.outOfDate")
      except ConfirmationNeeded as needed:
        consequences = [(consequence.token, consequence.phrase.said(translator)) for consequence in needed.consequences]
      except EditRefused as refused:
        refusal = refused.phrase.said(translator)
        status = 409
        # The record moved under this page: show what is stored now, so that saving again cannot put back what the
        # page was holding and undo somebody else's words.
        stale = refused.phrase.key == "web.record.outOfDate"
      if problemsOf or general or (refusal and status == 200):
        status = 400
      if outcome is not None or stale:
        package = workspace.loadPackage(trialCode)
        form = type(form)(parts[part], package, translator, instruments)
        items, typed = form.stored({})

    editing = workspace.editing(trialCode)
    areas = {area: editing.areas[area] for area in parts[part].areas}
    locks = [state.lock.said(translator) for state in areas.values() if state.lock is not None]
    permitted = any(state.permitted for state in areas.values())
    takesValues = EditArea.assessments in areas and areas[EditArea.assessments].rule is EditRule.untilFirstValue
    context = {
      "package": package, "part": parts[part], "items": items, "typed": typed, "problemsOf": problemsOf,
      "recordMark": workspace.recordMarkFor(trialCode),
      "general": general, "consequences": consequences, "refusal": refusal, "outcome": outcome,
      "readOnly": not permitted or len(locks) == len(areas), "locks": locks, "permitted": permitted,
      "permissions": [translator.text(f"web.administration.permission.{name}")
                      for name in sorted({permissionOf[area].value for area in areas})],
      "ruleLines": [ruleText(area, state.rule, state.source, translator) for area, state in areas.items()],
      "holdingValues": sorted(editing.state.valueCounts.items()) if takesValues else [],
      "mayChangeRules": Permission.changeSettings in workspace.permissionsAt(f"trial:{trialCode}"),
      "confirmed": set(request.form.getlist("confirm")),
      "labelOf": lambda item: translator.text(labelKey(item.model, item.setting)),
      "choiceLabel": lambda item, choice: (
        translator.text(choiceKey(enumerationOf(recordModels[item.model], item.setting), choice))
        if item.kind is FieldKind.choice else choice),
      "picks": lambda item: _picks(item, typed[item.name]),
      "helpOf": lambda item: translator.text(helpKey(item.model, item.setting)) if helpKey(item.model, item.setting) else None,
      "suggestions": {"treatments.lines.product": [product.name for product in workspace.products()]} if part == "products" else {},
      "shapeOf": shapeOf, "isGroup": lambda item: isinstance(item, FieldGroup),
      "isFilled": lambda group: any(typed.get(item.name, "").strip() for item in fields(group.rows[0])) or any(name.startswith(group.name) for name in problemsOf),
    } | form.context(items, typed, translator)
    return Response(render_template(form.template, **context, **contextOf(translator)), status=status)


def _picks(item, text: str) -> list[tuple[str, bool]]:
  """The choices of a field that takes several, those taken first and in the order they were taken."""
  taken = [line for line in text.splitlines() if line]
  return [(choice, True) for choice in taken] + [(choice, False) for choice in item.choices if choice not in taken]
