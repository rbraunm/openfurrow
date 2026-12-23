# SPDX-License-Identifier: Apache-2.0
"""Settings: the choices a deployment makes, by scope."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from functools import partial
from typing import Annotated, Any
from zoneinfo import ZoneInfo

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from openfurrow.analysis.correlations import CorrelationTables
from openfurrow.analysis.doseResponse import DoseResponse
from openfurrow.analysis.quantal import QuantalLink
from openfurrow.analysis.spatial import SpatialMethod
from openfurrow.analysis.stability import StabilityAnalysis
from openfurrow.analysis.generalized import CountModel
from openfurrow.analysis.meanSeparation import MeanComparison
from openfurrow.analysis.missingPlots import MissingPlotPolicy
from openfurrow.analysis.homogeneity import EqualVarianceTest
from openfurrow.analysis.randomBlocks import BlockEffects
from openfurrow.analysis.ranks import RankTests
from openfurrow.editing import (
  EditArea,
  EditRule,
  checkedRule as checkedEditRule,
  defaultRuleOf as defaultEditRuleOf,
  settingKey as editSettingKey,
)
from openfurrow.identity.model import normalizedUserName, PasswordSignIn, Permission, SignInMode
from openfurrow.reports.paper import PaperSize
from openfurrow.reports.sections import checkedLetterhead, checkedSections, sections
from openfurrow.schema.treatment import TreatmentRole
from openfurrow.schema.valueRecord import ChangeReason
from openfurrow.retention import RetentionPolicy, StorageArea, checkedRule, defaultRuleOf, policiesOf, settingKey


class SettingError(ValueError):
  """A setting that does not exist, a value it does not take, or a scope it may not be set at."""


class SettingScope(str, Enum):
  """Where a setting's value may be set."""

  server = "server"
  place = "place"
  trial = "trial"


@dataclass(frozen=True)
class SettingDefinition:
  key: str
  adapter: TypeAdapter
  default: Any
  scopes: frozenset[SettingScope]
  permission: Permission = Permission.changeSettings


everyScope = frozenset(SettingScope)
serverOnly = frozenset({SettingScope.server})


def _timeZone(name: str) -> str:
  """An IANA time zone name, as the scheduler reads schedules in."""
  try:
    ZoneInfo(name)
  except (ValueError, KeyError) as error:
    raise ValueError(f"'{name}' is not an IANA time zone name such as UTC or Africa/Nairobi ({error})") from None
  return name


def _checkRole(role: TreatmentRole) -> TreatmentRole:
  """The role carried by the treatment Dunnett's test compares against; what it compares are the test treatments."""
  if role is TreatmentRole.test:
    raise ValueError("the check is a control or a reference treatment, not a test treatment")
  return role


def _audience(name: str) -> str:
  """The audience every workload token must name: the server's own name for itself, usually its address."""
  if not 1 <= len(name) <= 255 or not name.isascii() or not name.isprintable() or " " in name:
    raise ValueError("an audience is 1 to 255 printable ASCII characters without spaces, such as the server's address")
  return name


def _retention(area: StorageArea) -> SettingDefinition:
  """An area's retention rule, set down to the trial where a trial's closing can end it."""
  scopes = everyScope if RetentionPolicy.keepUntilClosed in policiesOf[area] else serverOnly
  return SettingDefinition(
    settingKey(area), TypeAdapter(Annotated[str, AfterValidator(partial(checkedRule, area))]),
    checkedRule(area, defaultRuleOf[area]), scopes, Permission.manageRetention,
  )


def _editing(area: EditArea) -> SettingDefinition:
  """Until when an area of a trial's record may be edited."""
  return SettingDefinition(
    editSettingKey(area), TypeAdapter(Annotated[EditRule, AfterValidator(partial(checkedEditRule, area))]),
    defaultEditRuleOf[area], everyScope,
  )


definitions: dict[str, SettingDefinition] = {
  definition.key: definition for definition in (
    SettingDefinition(
      "analysis.significanceLevel", TypeAdapter(Annotated[float, Field(gt=0.0, lt=1.0)]), 0.05, everyScope,
    ),
    SettingDefinition("analysis.meanComparison", TypeAdapter(MeanComparison), MeanComparison.protectedLSD, everyScope),
    SettingDefinition(
      "analysis.dunnettCheck", TypeAdapter(Annotated[TreatmentRole, AfterValidator(_checkRole)]),
      TreatmentRole.untreatedControl, everyScope,
    ),
    SettingDefinition("analysis.missingPlots", TypeAdapter(MissingPlotPolicy), MissingPlotPolicy.refuse, everyScope),
    SettingDefinition("analysis.blocks", TypeAdapter(BlockEffects), BlockEffects.fixed, everyScope),
    SettingDefinition("analysis.equalVariance", TypeAdapter(EqualVarianceTest), EqualVarianceTest.levene, everyScope),
    SettingDefinition("analysis.rankTests", TypeAdapter(RankTests), RankTests.ordinal, everyScope),
    SettingDefinition("analysis.correlations", TypeAdapter(CorrelationTables), CorrelationTables.none, everyScope),
    SettingDefinition("analysis.doseResponse", TypeAdapter(DoseResponse), DoseResponse.none, everyScope),
    SettingDefinition("analysis.countModels", TypeAdapter(CountModel), CountModel.none, everyScope),
    SettingDefinition("analysis.quantalCurve", TypeAdapter(QuantalLink), QuantalLink.none, everyScope),
    SettingDefinition("analysis.stability", TypeAdapter(StabilityAnalysis), StabilityAnalysis.stability, everyScope),
    SettingDefinition("analysis.spatial", TypeAdapter(SpatialMethod), SpatialMethod.none, everyScope),
    SettingDefinition("report.sections", TypeAdapter(Annotated[str, AfterValidator(checkedSections)]), ", ".join(sections), everyScope),
    SettingDefinition("report.otherUnits", TypeAdapter(bool), False, everyScope),
    SettingDefinition("report.boxPlots", TypeAdapter(bool), False, everyScope),
    SettingDefinition("report.meanIntervals", TypeAdapter(bool), False, everyScope),
    SettingDefinition("report.letterhead", TypeAdapter(Annotated[str, AfterValidator(checkedLetterhead)] | None), None, everyScope),
    SettingDefinition("report.paperSize", TypeAdapter(PaperSize), PaperSize.letter, everyScope),
    SettingDefinition("identity.signInMode", TypeAdapter(SignInMode), SignInMode.open, frozenset({SettingScope.server})),
    SettingDefinition("identity.passwordSignIn", TypeAdapter(PasswordSignIn), PasswordSignIn.everyone, serverOnly),
    SettingDefinition("identity.emergencyAccount", TypeAdapter(Annotated[str, AfterValidator(normalizedUserName)] | None), None, serverOnly),
    SettingDefinition(
      "identity.sessionHours", TypeAdapter(Annotated[int, Field(ge=1, le=720)]), 12, frozenset({SettingScope.server}),
    ),
    SettingDefinition("identity.longestTokenDays", TypeAdapter(Annotated[int, Field(ge=1, le=3650)]), 365, serverOnly),
    SettingDefinition("identity.inviteGuests", TypeAdapter(bool), False, serverOnly),
    SettingDefinition(
      "identity.workloadAudience", TypeAdapter(Annotated[str, AfterValidator(_audience)] | None), None, serverOnly,
    ),
    SettingDefinition("tasks.timeZone", TypeAdapter(Annotated[str, AfterValidator(_timeZone)]), "UTC", serverOnly),
    SettingDefinition(
      "tasks.maximumConcurrentRuns", TypeAdapter(Annotated[int, Field(ge=1, le=64)]), 2, serverOnly,
    ),
    SettingDefinition("audit.addresses", TypeAdapter(bool), False, serverOnly),
    SettingDefinition("audit.addressDays", TypeAdapter(Annotated[int, Field(ge=1, le=3650)]), 90, serverOnly),
    SettingDefinition("audit.reads", TypeAdapter(bool), False, everyScope),
    SettingDefinition("editing.changeReason", TypeAdapter(ChangeReason), ChangeReason.optional, everyScope),
    SettingDefinition("records.underGLP", TypeAdapter(bool), False, everyScope),
    *(_retention(area) for area in StorageArea),
    *(_editing(area) for area in EditArea),
  )
}


def definitionFor(key: str) -> SettingDefinition:
  try:
    return definitions[key]
  except KeyError:
    raise SettingError(f"no setting '{key}'; the settings are {sorted(definitions)}") from None


def checkedValue(key: str, value: Any, scope: SettingScope) -> Any:
  """The value as the setting's type, refused when it is not one or the scope is not allowed."""
  definition = definitionFor(key)
  if scope not in definition.scopes:
    raise SettingError(f"setting '{key}' is not set at the {scope.value} level")
  if value is None:
    raise SettingError(f"setting '{key}' is not set to nothing; clear it instead")
  try:
    return definition.adapter.validate_python(value)
  except ValidationError as error:
    raise SettingError(f"setting '{key}' does not take {value!r}: {error.errors()[0]['msg']}") from None


def allowedValues(key: str) -> list[str] | None:
  """The values a setting takes when it takes one of a fixed list."""
  return definitionFor(key).adapter.json_schema().get("enum")


def takesNumber(key: str) -> bool:
  return definitionFor(key).adapter.json_schema().get("type") in ("number", "integer")


def jsonValue(key: str, value: Any) -> Any:
  return definitionFor(key).adapter.dump_python(value, mode="json")


class EffectiveSetting(BaseModel):
  """A setting's value where it is read, and where that value was set."""

  model_config = ConfigDict(extra="forbid")

  key: str
  value: Any
  source: str = Field(description="'default', 'server', 'place:<path>' or 'trial:<code>'.")
