# SPDX-License-Identifier: Apache-2.0
"""Editing a stored trial's record: what may change, until when, and what never may."""

from __future__ import annotations

import datetime
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from pydantic import ValidationError

from openfurrow.design import generateLayout
from openfurrow.i18n import sourceLocale, translatorFor
from openfurrow.identity.model import Permission
from openfurrow.schema import CheckPlot, Deviation, Observation, PlotAssignment, RandomizationMethod, TrialLayout, TrialPackage
from openfurrow.schema.deviation import DeviationError, checkDeviations


class EditArea(str, Enum):
  design = "design"
  treatments = "treatments"
  applications = "applications"
  assessments = "assessments"
  contrasts = "contrasts"
  siteAndConditions = "siteAndConditions"
  values = "values"
  samples = "samples"


class EditRule(str, Enum):
  always = "always"
  untilClosed = "untilClosed"
  untilFirstValue = "untilFirstValue"
  never = "never"


_everyRule = frozenset(EditRule)
_withoutFirstValue = frozenset({EditArea.values, EditArea.samples})
rulesOf: dict[EditArea, frozenset[EditRule]] = {
  area: _everyRule - {EditRule.untilFirstValue} if area in _withoutFirstValue else _everyRule for area in EditArea
}
defaultRuleOf: dict[EditArea, EditRule] = {
  EditArea.design: EditRule.untilFirstValue,
  EditArea.treatments: EditRule.untilClosed,
  EditArea.applications: EditRule.untilClosed,
  EditArea.assessments: EditRule.untilFirstValue,
  EditArea.contrasts: EditRule.untilFirstValue,
  EditArea.siteAndConditions: EditRule.untilClosed,
  EditArea.values: EditRule.untilClosed,
  # A laboratory reports after the field work ends; what a sample did states what somebody did and changes no value.
  EditArea.samples: EditRule.always,
}
permissionOf: dict[EditArea, Permission] = {
  EditArea.design: Permission.editDesign,
  EditArea.treatments: Permission.editRecord,
  EditArea.applications: Permission.editRecord,
  EditArea.assessments: Permission.editRecord,
  EditArea.contrasts: Permission.editRecord,
  EditArea.siteAndConditions: Permission.editRecord,
  EditArea.values: Permission.enterValues,
  EditArea.samples: Permission.enterValues,
}
packageAreas = tuple(area for area in EditArea if area not in _withoutFirstValue)


def settingKey(area: EditArea) -> str:
  return f"editing.{area.value}"


def checkedRule(area: EditArea, rule: EditRule) -> EditRule:
  """An edit rule as the area's setting keeps it, refused when the area does not take it."""
  if rule not in rulesOf[area]:
    taken = ", ".join(taken.value for taken in EditRule if taken in rulesOf[area])
    raise ValueError(f"{area.value} are not edited {rule.value}: the first value entered would lock them; they take {taken}")
  return rule


@dataclass(frozen=True)
class Phrase:
  """A message of the catalog and what fills it: text, a date, a list of codes, or another phrase."""

  key: str
  values: dict[str, Any] = field(default_factory=dict)

  def said(self, translator) -> str:
    def shown(value) -> str:
      if isinstance(value, Phrase):
        return value.said(translator)
      if isinstance(value, datetime.date):
        return translator.date(value)
      if isinstance(value, (list, tuple)):
        return ", ".join(str(item) for item in value)
      return str(value)

    return translator.text(self.key, **{name: shown(value) for name, value in self.values.items()})


class EditRefused(ValueError):
  """An edit of a stored trial that is not made; `phrase` says why in the reader's language."""

  def __init__(self, phrase: Phrase) -> None:
    super().__init__(phrase.said(translatorFor(sourceLocale)))
    self.phrase = phrase


@dataclass(frozen=True)
class Consequence:
  """Something an edit does beyond the part edited; `token` is what a confirmation of it names."""

  token: str
  phrase: Phrase


class ConfirmationNeeded(ValueError):
  """An edit that is made only once each of its consequences is confirmed by its token."""

  def __init__(self, consequences: list[Consequence]) -> None:
    source = translatorFor(sourceLocale)
    said = " ".join(consequence.phrase.said(source) for consequence in consequences)
    tokens = ", ".join(consequence.token for consequence in consequences)
    super().__init__(Phrase("editing.confirmationNeeded", {"consequences": said, "tokens": tokens}).said(source))
    self.consequences = consequences


@dataclass(frozen=True)
class TrialState:
  """What the edit rules look at: the trial's closed date, the day it was archived, and how many values each assessment holds."""

  closedOn: datetime.date | None
  valueCounts: dict[str, int]
  archivedOn: datetime.date | None = None

  @property
  def holdsValues(self) -> bool:
    return bool(self.valueCounts)

  @classmethod
  def of(cls, closedOn: datetime.date | None, observations: list[Observation],
         archivedOn: datetime.date | None = None) -> TrialState:
    counts: dict[str, int] = {}
    for observation in observations:
      counts[observation.assessmentCode] = counts.get(observation.assessmentCode, 0) + 1
    return cls(closedOn, counts, archivedOn)


def sourcePhrase(source: str) -> Phrase:
  """Where a setting's value was set, in the words the report uses."""
  kind, _, name = source.partition(":")
  return Phrase(f"report.settings.source.{kind}", {"name": name} if kind == "place" else {})


def lockOn(area: EditArea, rule: EditRule, source: str, state: TrialState,
           touchedAssessments: frozenset[str] | None = None) -> Phrase | None:
  """Why the area's rule holds an edit now, or None when it does not."""
  said = {"area": Phrase(f"editing.area.{area.value}"), "setting": settingKey(area),
          "rule": Phrase(f"editing.rule.{rule.value}"), "source": sourcePhrase(source)}
  if state.archivedOn is not None:
    return Phrase("editing.refused.archived", {"archivedOn": state.archivedOn})
  if rule is EditRule.always:
    return None
  if rule is EditRule.never:
    return Phrase("editing.refused.locked.never", said)
  if state.closedOn is not None:
    return Phrase("editing.refused.locked.closed", said | {"closedOn": state.closedOn})
  if rule is EditRule.untilClosed:
    return None
  if area is EditArea.assessments:
    held = sorted(code for code in touchedAssessments or () if state.valueCounts.get(code))
    return Phrase("editing.refused.locked.assessmentValues", said | {"assessments": held}) if held else None
  return Phrase("editing.refused.locked.values", said) if state.holdsValues else None


_keyedLists = {
  "targets": "targetCode", "factors": "factorCode", "treatments": "treatmentCode", "applications": "applicationCode",
  "ratings": "ratingCode", "assessments": "assessmentCode", "weather": "date", "contrasts": "contrastCode",
}
_blocks = ("trial", "siteDetails", "planting", "soil")
_ratingRules = ("unit", "minValue", "maxValue", "scoreMeanings", "allowedValues", "measurementKind", "transform", "transformOffset")
_assessmentRules = ("ratingCode", "efficacy", "untreatedCheck", "subsamples", "calculation", "outOf")


def _parts(package: TrialPackage) -> dict[str, Any]:
  """A package as the parts an edit is told by."""
  data = package.model_dump(mode="json")
  design = data.pop("design")
  data.pop("schemaVersion")
  return data | {"plotDimensions": design.pop("plotDimensions"), "design": design}


def _structure(package: TrialPackage) -> list:
  """What the layout and the analysis are drawn from in the treatments."""
  return [(treatment.treatmentCode, treatment.factorLevels) for treatment in package.treatments]


def _products(package: TrialPackage) -> list:
  return [(treatment.treatmentCode, treatment.name, treatment.role, treatment.lines) for treatment in package.treatments]


def areasChanged(before: TrialPackage, after: TrialPackage) -> list[EditArea]:
  """The areas of the record in which two packages of one trial differ."""
  was, now = _parts(before), _parts(after)
  differs = {
    EditArea.design: (was["design"], was["factors"], _structure(before)) != (now["design"], now["factors"], _structure(after)),
    EditArea.treatments: _products(before) != _products(after),
    EditArea.applications: was["applications"] != now["applications"],
    EditArea.assessments: (was["ratings"], was["assessments"]) != (now["ratings"], now["assessments"]),
    EditArea.contrasts: was["contrasts"] != now["contrasts"],
    EditArea.siteAndConditions: any(
      was[part] != now[part] for part in ("trial", "siteDetails", "plotDimensions", "targets", "planting", "soil", "weather")
    ),
  }
  return [area for area in packageAreas if differs[area]]


def _fieldChanges(was: dict, now: dict) -> dict:
  return {name: {"before": was.get(name), "after": now.get(name)}
          for name in sorted(set(was) | set(now)) if was.get(name) != now.get(name)}


def changesBetween(before: TrialPackage, after: TrialPackage) -> dict[str, Any]:
  """What an edit changed, part by part, each with its value before and after."""
  was, now = _parts(before), _parts(after)
  changes: dict[str, Any] = {}
  for part in (*_blocks, "plotDimensions", "design"):
    if was[part] == now[part]:
      continue
    if was[part] is None or now[part] is None:
      changes[part] = {"before": was[part], "after": now[part]}
    else:
      changes[part] = _fieldChanges(was[part], now[part])
  for part, key in _keyedLists.items():
    if was[part] == now[part]:
      continue
    old = {row[key]: row for row in was[part]}
    new = {row[key]: row for row in now[part]}
    kept = [code for code in old if code in new]
    told: dict[str, Any] = {}
    if set(new) - set(old):
      told["added"] = [row for code, row in new.items() if code not in old]
    if set(old) - set(new):
      told["removed"] = [row for code, row in old.items() if code not in new]
    changed = {code: _fieldChanges(old[code], new[code]) for code in kept if old[code] != new[code]}
    if changed:
      told["changed"] = changed
    if kept != [code for code in new if code in old]:
      told["order"] = {"before": list(old), "after": list(new)}
    changes[part] = told
  return changes


def _definition(package: TrialPackage, assessmentCode: str):
  for assessment in package.assessments:
    if assessment.assessmentCode == assessmentCode:
      return assessment, package.ratingFor(assessmentCode)
  return None


def touchedAssessments(before: TrialPackage, after: TrialPackage) -> frozenset[str]:
  """The assessments whose definition an edit changes: their own facts, or the rating they take."""
  codes = {assessment.assessmentCode for package in (before, after) for assessment in package.assessments}
  return frozenset(code for code in codes if _definition(before, code) != _definition(after, code))


@dataclass(frozen=True)
class EditPlan:
  """The layout a trial has after an edit, whether that is another one than before."""

  plots: list[PlotAssignment]
  checkPlots: list[CheckPlot]
  redrawn: bool
  consequences: list[Consequence]


def _ruleWords(error: ValueError) -> str:
  """The schema's own words for the first rule a validation found broken."""
  if isinstance(error, ValidationError):
    found = error.errors()[0]
    return str(found["ctx"]["error"]) if "error" in found.get("ctx", {}) else found["msg"]
  return str(error)


def planEdit(before: TrialPackage, after: TrialPackage, plots: list[PlotAssignment], checkPlots: list[CheckPlot],
             observations: list[Observation], deviations: list[Deviation]) -> EditPlan:
  """What replacing a stored trial's package does to its layout and to the reading of its values."""
  if after.trial.trialCode != before.trial.trialCode:
    raise EditRefused(Phrase("editing.refused.trialCode", {"before": before.trial.trialCode, "after": after.trial.trialCode}))
  state = TrialState.of(None, observations)
  consequences: list[Consequence] = []

  for code, count in sorted(state.valueCounts.items()):
    was, now = _definition(before, code), _definition(after, code)
    if now is None:
      raise EditRefused(Phrase("editing.refused.assessmentHoldsValues", {"assessment": code, "count": count}))
    if was[1].dataType is not now[1].dataType:
      raise EditRefused(Phrase("editing.refused.dataTypeUnderValues", {
        "assessment": code, "count": count, "before": was[1].dataType.value, "after": now[1].dataType.value}))
    read = [name for name in _assessmentRules if getattr(was[0], name) != getattr(now[0], name)]
    read += [f"{now[1].ratingCode}.{name}" for name in _ratingRules if getattr(was[1], name) != getattr(now[1], name)]
    if read:
      consequences.append(Consequence(f"valuesRead:{code}", Phrase(
        "editing.consequence.valuesRead", {"assessment": code, "count": count, "fields": read})))

  imported = RandomizationMethod.imported
  if (before.design.randomizationMethod is imported) != (after.design.randomizationMethod is imported):
    raise EditRefused(Phrase("editing.refused.layoutOrigin"))
  redrawn = False
  if after.design.randomizationMethod is imported:
    kept = {treatment.treatmentCode for treatment in after.treatments}
    for treatment in before.treatments:
      standing = sorted(plot.plotNumber for plot in plots if plot.treatmentCode == treatment.treatmentCode)
      if treatment.treatmentCode not in kept and standing:
        raise EditRefused(Phrase("editing.refused.asPlantedTreatment", {
          "treatment": treatment.treatmentCode, "plots": standing}))
    try:
      TrialLayout.forPackage(after, plots, checkPlots)
    except ValidationError as error:
      raise EditRefused(Phrase("editing.refused.asPlanted", {"reason": _ruleWords(error)})) from error
  else:
    try:
      drawn = generateLayout(after)
    except ValueError as error:
      raise EditRefused(Phrase("editing.refused.layoutNotDrawn", {"reason": _ruleWords(error)})) from error
    old = {plot.plotNumber: plot for plot in (*plots, *checkPlots)}
    new = {plot.plotNumber: plot for plot in (*drawn.plots, *drawn.checkPlots)}
    moved = sorted(number for number in set(old) | set(new) if old.get(number) != new.get(number))
    if moved:
      holding = sorted({observation.plotNumber for observation in observations} & set(moved))
      if holding:
        raise EditRefused(Phrase("editing.refused.plotsHoldValues", {"plots": holding}))
      placed = [deviation.number for deviation in deviations if deviation.plotNumbers or deviation.blocks]
      if placed:
        raise EditRefused(Phrase("editing.refused.redrawnUnderDeviations", {"deviations": placed}))
      redrawn = True
      plots, checkPlots = drawn.plots, drawn.checkPlots
      consequences.append(Consequence("layoutRedrawn", Phrase(
        "editing.consequence.layoutRedrawn", {"changed": len(moved), "plots": len(new)})))

  if state.holdsValues:
    roleBefore = {treatment.treatmentCode: treatment.role for treatment in before.treatments}
    recast = sorted(treatment.treatmentCode for treatment in after.treatments
                    if treatment.treatmentCode in roleBefore and roleBefore[treatment.treatmentCode] is not treatment.role)
    if recast:
      consequences.append(Consequence("roles", Phrase("editing.consequence.roles", {"treatments": recast})))
    if (before.factors, _structure(before)) != (after.factors, _structure(after)):
      consequences.append(Consequence("factors", Phrase("editing.consequence.factors")))
  try:
    checkDeviations(after, TrialLayout.forPackage(after, plots, checkPlots), deviations)
  except DeviationError as error:
    raise EditRefused(Phrase("editing.refused.deviations", {"reason": str(error)})) from error
  return EditPlan(plots, checkPlots, redrawn, consequences)


@dataclass(frozen=True)
class EditOutcome:
  """What an edit did: the areas it changed (none when the package was the stored one)."""

  areas: list[EditArea]
  hashBefore: str
  hashAfter: str
  layoutRedrawn: bool

  @property
  def changed(self) -> bool:
    return bool(self.areas)


@dataclass(frozen=True)
class AreaEditing:
  """One area of a trial's record as its pages show it."""

  rule: EditRule
  source: str
  permitted: bool
  lock: Phrase | None


@dataclass(frozen=True)
class Editing:
  areas: dict[EditArea, AreaEditing]
  state: TrialState
