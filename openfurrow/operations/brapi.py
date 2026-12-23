# SPDX-License-Identifier: Apache-2.0
"""The facade's trials for programs that speak BrAPI, and the observations such a program sends."""

from __future__ import annotations

import functools
from collections.abc import Mapping, Sequence
from typing import Any

from openfurrow.config.profile import ImportProfile
from openfurrow.importers.observations import parseValue
from openfurrow.interop import brapi
from openfurrow.interop.brapi import Asked, BrAPIError, Candidate, ObservationGiven, Study
from openfurrow.schema.observation import Observation
from openfurrow.schema.trialPackage import TrialPackage
from openfurrow.store.database import NotFoundError

recordNames = {"programs": "programDbId", "trials": "trialDbId", "seasons": "seasonDbId", "locations": "locationDbId", "germplasm": "germplasmDbId", "studies": "studyDbId", "variables": "observationVariableDbId",
               "observationunits": "observationUnitDbId", "observations": "observationDbId"}
_narrowing = ("commonCropName", "programDbId", "programName", "trialDbId", "trialName", "studyDbId", "studyName", "locationDbId", "locationName", "seasonDbId")


class BrAPIOperations:
  def _brapiStudies(self) -> list[Study]:
    entries = self.trialList()
    if not entries:
      return []
    names = {place.path: place.name for place in self.places()}
    titles = {one.protocolCode: one.title for one in self.protocols()}

    def study(entry) -> Study:
      steps = [] if entry.place is None else entry.place.split("/")
      program = " / ".join(names["/".join(steps[:depth])] for depth in range(1, len(steps) + 1)) or "OpenFurrow"
      return Study(entry, program, program if entry.protocolCode is None else " ".join(filter(None, (entry.protocolCode, titles.get(entry.protocolCode)))))

    return [study(entry) for entry in entries]

  def _brapiStudiesFor(self, asked: Asked) -> list[Study]:
    """The studies whose units, variables or observations can be among those asked for."""
    found = [one for one in self._brapiStudies() if all(set(asked.filters[name]) & set(one.facets[name]) for name in _narrowing if name in asked.filters)]
    for name, partsOf in (("observationUnitDbId", brapi.unitOf), ("observationDbId", brapi.observationOf)):
      if name in asked.filters:
        codes = {parts[0] for parts in map(partsOf, asked.filters[name]) if parts is not None}
        found = [one for one in found if one.entry.trialCode in codes]
    return found

  def brapiRecords(self, kind: str, asked: Asked) -> list[Candidate]:
    """Every record of a kind that matches what is asked, in its order; the caller builds those it sends."""
    if kind in ("programs", "trials", "seasons"):
      return asked.matching(getattr(brapi, kind)(self._brapiStudies()))
    found: list[Candidate] = []
    studies = self._brapiStudiesFor(asked)
    packageOf = lambda one: functools.cache(lambda: self.loadPackage(one.entry.trialCode))
    if kind == "locations":
      found = [brapi.location(one, packageOf(one)) for one in studies]
    elif kind == "studies":
      found = [brapi.studyRecord(one, packageOf(one)) for one in studies]
    elif kind == "germplasm":
      found = [record for one in studies for record in brapi.germplasm(one, self.loadPackage(one.entry.trialCode))]
    elif kind == "variables":
      found = brapi.variables([(one, self.loadPackage(one.entry.trialCode)) for one in studies])
    else:
      for one in studies:
        # Not the whole trial: whoever rates a trial run blind collects its plots and reads its values without its allocation.
        code = one.entry.trialCode
        package, layout = self.loadPackage(code), self.layoutFor(code)
        if kind == "observationunits":
          found += brapi.units(one, package, layout, self.deviations(code), self.showsAllocation(code))
        else:
          found += brapi.observations(one, package, layout, self.loadObservations(code), self.valueHistory(code))
    return asked.matching(found)

  def _brapiStudyFor(self, trialCode: str) -> Study:
    """The one study of a trial, for a record that names where it belongs."""
    found = next((one for one in self._brapiStudies() if one.entry.trialCode == trialCode), None)
    if found is None:
      raise NotFoundError(f"trial '{trialCode}' not found")
    return found

  def brapiRecord(self, kind: str, dbID: str) -> dict[str, Any]:
    found = self.brapiRecords(kind, Asked(filters={recordNames[kind]: [dbID]}))
    if not found:
      raise NotFoundError(f"there is no {recordNames[kind]} '{dbID}'")
    return found[0].build()

  def brapiLevels(self, asked: Asked) -> list[dict[str, Any]]:
    """The levels units are observed at in the studies asked for."""
    return brapi.levelRecords([self.loadPackage(one.entry.trialCode) for one in self._brapiStudiesFor(asked)])

  def brapiCrops(self) -> list[str]:
    return sorted({one.crop for one in self.trialList()})

  def brapiAddObservations(self, given: Sequence[ObservationGiven]) -> list[dict[str, Any]]:
    """Add the observations a program sends, trial by trial; one that is already there as given is answered like a new one."""
    def placed(one: ObservationGiven, number: int) -> tuple[str, int, int | None]:
      if one.observationUnitDbId is None or one.observationVariableDbId is None:
        raise BrAPIError(f"observation {number}: a new observation names its observationUnitDbId and its observationVariableDbId")
      place = brapi.unitOf(one.observationUnitDbId)
      if place is None:
        raise BrAPIError(f"observation {number}: there is no observationUnitDbId '{one.observationUnitDbId}'")
      return place

    read = self._brapiValues([(one, placed(one, number), None) for number, one in enumerate(given, start=1)])
    for trialCode, own in read.items():
      self.recordNewValues(trialCode, [observation for _, observation in own], {
        (observation.plotNumber, observation.assessmentCode, observation.subsample): one.circumstance for one, observation in own if one.circumstance is not None})
    return self._brapiAnswers(given, read)

  def brapiChangeObservations(self, given: Mapping[str, ObservationGiven]) -> list[dict[str, Any]]:
    """Put a value in the place of each observation named, trial by trial."""
    def placed(dbID: str, one: ObservationGiven) -> tuple[tuple[str, int, int | None], str]:
      parts = brapi.observationOf(dbID)
      if parts is None:
        raise NotFoundError(f"there is no observationDbId '{dbID}'")
      if one.observationDbId not in (None, dbID) or one.observationUnitDbId not in (None, brapi.unitDbID(*parts[:3])):
        raise BrAPIError(f"observation '{dbID}' is of another unit than the one it is given with")
      return parts[:3], parts[3]

    read = self._brapiValues([(one, *placed(dbID, one)) for dbID, one in given.items()])
    for trialCode, own in read.items():
      byAssessment = {}
      for one, observation in own:
        observations, reasons, circumstances = byAssessment.setdefault(observation.assessmentCode, ([], [], {}))
        observations.append(observation)
        reasons += [] if one.reason is None or one.reason in reasons else [one.reason]
        if one.circumstance is not None:
          circumstances[observation.plotNumber, observation.subsample] = one.circumstance
      self.recordValuesTogether(trialCode, {code: (observations, "; ".join(reasons) or None, circumstances, {}) for code, (observations, reasons, circumstances) in byAssessment.items()})
    return self._brapiAnswers(list(given.values()), read)

  def _brapiValues(self, given: Sequence[tuple[ObservationGiven, tuple[str, int, int | None], str | None]]) -> dict[str, list[tuple[ObservationGiven, Observation]]]:
    """The values of each trial, read by the rules of an import."""
    read: dict[str, list[tuple[ObservationGiven, Observation]]] = {}
    variables: dict[str, tuple[TrialPackage, dict[str, str]]] = {}
    for number, (one, (trialCode, plotNumber, subsample), assessmentCode) in enumerate(given, start=1):
      if trialCode not in variables:
        package = self.loadPackage(trialCode)
        variables[trialCode] = package, {brapi.variable(package, held)["observationVariableDbId"]: held.assessmentCode for held in package.recordedAssessments}
      package, codes = variables[trialCode]
      if one.studyDbId not in (None, brapi.identifier(trialCode)):
        raise BrAPIError(f"observation {number}: its unit is not of study '{one.studyDbId}'")
      if one.observationVariableDbId is not None and one.observationVariableDbId not in codes:
        raise BrAPIError(f"observation {number}: trial '{trialCode}' has no observationVariableDbId '{one.observationVariableDbId}'; if what is rated was changed, "
                         "import the trial's variables again")
      code = assessmentCode if one.observationVariableDbId is None else codes[one.observationVariableDbId]
      if assessmentCode not in (None, code) or code not in codes.values():
        raise BrAPIError(f"observation {number}: it is of assessment '{assessmentCode}', not of the variable it is given with")
      value, _ = parseValue(one.text, code, package.ratingFor(code), ImportProfile(), number, plotNumber)
      read.setdefault(trialCode, []).append((one, Observation(plotNumber=plotNumber, assessmentCode=code, subsample=subsample, value=value)))
    return read

  def _brapiAnswers(self, given: Sequence[ObservationGiven], read: dict[str, list[tuple[ObservationGiven, Observation]]]) -> list[dict[str, Any]]:
    """The observations as they are now, in the order given, each with the references it was sent with."""
    answers = {}
    for trialCode, own in read.items():
      wanted = {brapi.observationDbID(trialCode, observation): one for one, observation in own}
      found = {record["observationDbId"]: record for record in (one.build() for one in self.brapiRecords("observations", Asked(filters={"observationDbId": list(wanted)})))}
      for one, observation in own:
        dbID = brapi.observationDbID(trialCode, observation)
        record = found.get(dbID) or {"observationDbId": dbID, "observationUnitDbId": brapi.unitDbID(trialCode, observation.plotNumber, observation.subsample),
                                     "observationVariableDbId": one.observationVariableDbId, "observationVariableName": observation.assessmentCode,
                                     "studyDbId": brapi.identifier(trialCode), "value": brapi.missingValue}
        answers[id(one)] = record | ({} if one.externalReferences is None else {"externalReferences": one.externalReferences})
    return [answers[id(one)] for one in given]
