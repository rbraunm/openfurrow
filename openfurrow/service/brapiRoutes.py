# SPDX-License-Identifier: Apache-2.0
"""A BrAPI 2.1 server below /brapi/v2: programs, trials, studies, locations, germplasm, variables, units and observations to read, observations to write."""

from __future__ import annotations

import datetime
import json
from collections.abc import Mapping
from typing import Any

from flask import Flask, Response, current_app, request
from pydantic import ValidationError

from openfurrow.interop.brapi import Asked, BrAPIError, ObservationGiven, brapiVersion, partsOf
from openfurrow.interop.brapi import brapiPrefix
from openfurrow.operations.brapi import recordNames
from openfurrow.version import softwareVersion
from openfurrow.workspace import Workspace

brapiKinds = tuple(recordNames)
mostAPage = 10000
mostObservations = 10000
_levelNames = {"observationUnitLevelRelationshipName": "levelName", "observationUnitLevelRelationshipOrder": "levelOrder", "observationUnitLevelRelationshipCode": "levelCode"}
_place = {"commonCropName", "programDbId", "programName", "trialDbId", "trialName", "studyDbId", "studyName", "locationDbId", "locationName"}
_units = {"observationUnitDbId", "observationUnitLevelName", "observationUnitLevelOrder", "observationUnitLevelCode"}
# What each kind of record can be asked by, and what BrAPI knows that no record here has, so that nothing is found by it.
_filters = {
  "programs": {"commonCropName", "programDbId", "programName", "programType"},
  "trials": _place | {"active"},
  "studies": _place | {"studyCode", "studyType", "active", "seasonDbId", "observationVariableDbId"},
  "seasons": {"seasonDbId", "season", "seasonName", "year"},
  "locations": {"commonCropName", "programDbId", "programName", "locationDbId", "locationName"},
  "germplasm": (_place - {"locationDbId", "locationName"}) | {"germplasmDbId", "germplasmName", "germplasmPUI"},
  "variables": (_place - {"locationDbId", "locationName"}) | {"observationVariableDbId", "observationVariableName", "traitDbId", "traitName", "methodDbId", "methodName", "scaleDbId", "scaleName"},
  "observationunits": _place | _units | {"seasonDbId", "observationUnitName", "germplasmDbId", "germplasmName"},
  "observations": _place | _units | {"seasonDbId", "observationDbId", "observationVariableDbId", "observationVariableName"},
  "observationlevels": {"studyDbId", "programDbId", "trialDbId"},
  "images": {"imageDbId", "imageName", "observationUnitDbId", "observationDbId", "studyDbId", "mimeType"},
}
_reference = {"externalReferenceId", "externalReferenceID", "externalReferenceSource"}
_unrecorded = {
  "programs": _reference | {"abbreviation", "leadPersonDbId", "leadPersonName", "objective"},
  "trials": _reference | {"contactDbId", "trialPUI"},
  "studies": _reference | {"germplasmDbId", "germplasmName", "studyPUI", "observationVariablePUI"},
  "locations": _reference | {"abbreviation", "countryCode", "countryName", "instituteName", "parentLocationDbId", "parentLocationName"},
  "germplasm": _reference | {"accessionNumber", "collection", "binomialName", "genus", "species", "synonym", "parentDbId", "progenyDbId", "familyCode", "instituteCode"},
  "variables": _reference | {"observationVariablePUI", "ontologyDbId", "methodPUI", "scalePUI", "traitPUI", "traitClass", "traitEntityPUI", "traitAttributePUI"},
  "observationunits": _reference | {"observationUnitLevelRelationshipDbId"},
  "observations": _reference | {"germplasmDbId", "germplasmName", "observationUnitLevelRelationshipDbId", "observationVariablePUI"},
  "images": _reference | {"descriptiveOntologyTerm", "imageLocation"},
}
searchable = tuple(kind for kind in brapiKinds if kind != "seasons")


def _instant(text: str, name: str) -> datetime.datetime:
  try:
    found = datetime.datetime.fromisoformat(text)
  except ValueError as error:
    raise BrAPIError(f"{name} '{text}' is not a date and time after ISO 8601") from error
  return found if found.tzinfo is not None else found.replace(tzinfo=datetime.UTC)


def _wholeNumber(value: Any, name: str, least: int, most: int) -> int:
  text = str(value)
  if not text.isdigit() or not least <= int(text) <= most:
    raise BrAPIError(f"{name} is a whole number from {least} to {most}, not '{text}'")
  return int(text)


def _askedOf(kind: str, stated: Mapping[str, list[str]]) -> tuple[Asked, list[str]]:
  """What names and values ask for, and the names among them that nothing here can be found by; a name BrAPI does not have is refused."""
  asked, unrecorded, relation = Asked(), [], {}
  for name, values in stated.items():
    if name == "page":
      asked.page = _wholeNumber(values[-1], name, 0, 2**31)
    elif name == "pageSize":
      asked.pageSize = _wholeNumber(values[-1], name, 1, mostAPage)
    elif name in _filters[kind]:
      asked.filters[name] = [value.lower() for value in values] if name == "active" else values
    elif name in _unrecorded.get(kind, ()):
      unrecorded.append(name)
    elif name in _levelNames and kind in ("observationunits", "observations"):
      relation[_levelNames[name]] = values[-1]
    elif name == "observationTimeStampRangeStart" and kind == "observations":
      asked.since = _instant(values[-1], name)
    elif name == "observationTimeStampRangeEnd" and kind == "observations":
      asked.until = _instant(values[-1], name)
    elif name == "sortBy" and kind in ("studies", "trials"):
      if values[-1] not in _filters[kind]:
        raise BrAPIError(f"{kind} are not sorted by '{values[-1]}' here; they are by {', '.join(sorted(_filters[kind]))}")
      asked.sortBy = values[-1]
    elif name == "sortOrder" and kind in ("studies", "trials"):
      if values[-1].lower() not in ("asc", "desc"):
        raise BrAPIError(f"sortOrder is asc or desc, not '{values[-1]}'")
      asked.descending = values[-1].lower() == "desc"
    elif name == "includeObservations" and kind == "observationunits" and values[-1].lower() == "false":
      continue
    else:
      raise BrAPIError(f"{kind} cannot be asked for by '{name}' here")
  if relation:
    asked.levels.append(relation)
  return asked, unrecorded


def _searchOf(kind: str, body: Any) -> tuple[Asked, list[str]]:
  """The same of a search's body, where a name stands in the plural with a list of values."""
  if not isinstance(body, dict):
    raise BrAPIError("a search is a JSON object")
  stated, levels = {}, []
  for name, value in body.items():
    if value is None or value == []:
      continue
    if name == "observationLevels" and kind in ("observationunits", "observations"):
      for level in value:
        for key, asked in (("levelName", "observationUnitLevelName"), ("levelOrder", "observationUnitLevelOrder"), ("levelCode", "observationUnitLevelCode")):
          if level.get(key) is not None:
            stated.setdefault(asked, []).append(str(level[key]))
    elif name == "observationLevelRelationships" and kind in ("observationunits", "observations"):
      levels = [{key: str(level[key]) for key in ("levelName", "levelOrder", "levelCode") if level.get(key) is not None} for level in value]
    elif isinstance(value, list):
      stated[name if name in _filters[kind] | _unrecorded.get(kind, set()) else name.removesuffix("s")] = [str(one) for one in value]
    else:
      stated[name] = [str(value).lower() if isinstance(value, bool) else str(value)]
  asked, unrecorded = _askedOf(kind, stated)
  asked.levels += levels
  return asked, unrecorded


def _answer(result: Any, pagination: dict[str, int] | None = None, warnings: list[str] = []) -> Response:
  pages = pagination or {"currentPage": 0, "pageSize": 0, "totalCount": 0, "totalPages": 0}
  body = {"metadata": {"datafiles": [], "status": [{"messageType": "WARNING", "message": one} for one in warnings], "pagination": pages}, "result": result}
  return Response(json.dumps(body, ensure_ascii=False), mimetype="application/json")


def _paged(records: list[Any], asked: Asked, warnings: list[str] = []) -> Response:
  """One page of the records, each built only now if it is one that can be."""
  shown = records[asked.page * asked.pageSize:(asked.page + 1) * asked.pageSize]
  return _answer({"data": [one.build() if hasattr(one, "build") else one for one in shown]}, {
    "currentPage": asked.page, "pageSize": asked.pageSize, "totalCount": len(records), "totalPages": -(-len(records) // asked.pageSize)}, warnings)


def _body() -> Any:
  try:
    return json.loads(request.get_data())
  except (UnicodeDecodeError, json.JSONDecodeError) as error:
    raise BrAPIError(f"the request's body is not JSON: {error}") from error


def _given(stated: Any) -> ObservationGiven:
  try:
    return ObservationGiven.model_validate(stated)
  except ValidationError as error:
    problem = error.errors()[0]
    raise BrAPIError(f"an observation's {'.'.join(map(str, problem['loc'])) or 'body'}: {problem['msg']}") from error


def registerBrAPIRoutes(application: Flask, workspace: Workspace) -> None:
  def listed(kind: str, found: tuple[Asked, list[str]]) -> Response:
    asked, unrecorded = found
    records = [] if unrecorded else workspace.brapiRecords(kind, asked)
    if kind == "observations":
      for studyDbId in sorted({one.facets["studyDbId"][0] for one in records}):
        workspace.recordReading(partsOf(studyDbId)[0], "values", False)
    return _paged(records, asked, [f"OpenFurrow records no {name}, so nothing is found by it" for name in unrecorded])

  def stated() -> dict[str, list[str]]:
    return {name: values for name, values in request.args.lists() if any(values)}

  @application.get(f"{brapiPrefix}/serverinfo", endpoint="brapiServerInfo")
  def serverInfo() -> Response:
    """What this server answers; anyone may ask. Field Book 7.3 ends when the organization's name is not there at all."""
    calls = {one: ["GET"] for one in ("serverinfo", "observationlevels", "commoncropnames", "studytypes")}
    for kind, name in recordNames.items():
      calls |= {kind: ["GET"], f"{kind}/{{{name}}}": ["GET"]}
    calls |= {f"search/{kind}": ["POST"] for kind in searchable} | {"observations": ["GET", "POST", "PUT"], "observations/{observationDbId}": ["GET", "PUT"],
                                                                   "images": ["GET", "POST"], "images/{imageDbId}": ["GET", "PUT"], "images/{imageDbId}/imagecontent": ["GET", "PUT"]}
    return _answer({
      "serverName": "OpenFurrow", "serverDescription": f"OpenFurrow {softwareVersion}, a record of agricultural trials", "organizationName": "", "documentationURL": "https://brapi.org/specification",
      "calls": [{"service": service, "methods": methods, "versions": [brapiVersion], "contentTypes": ["application/json"], "dataTypes": ["application/json"]}
                for service, methods in sorted(calls.items())]})

  @application.get(f"{brapiPrefix}/<any({', '.join(brapiKinds)}):kind>", endpoint="brapiRecords")
  def records(kind: str) -> Response:
    return listed(kind, _askedOf(kind, stated()))

  @application.get(f"{brapiPrefix}/<any({', '.join(brapiKinds)}):kind>/<dbID>", endpoint="brapiRecord")
  def record(kind: str, dbID: str) -> Response:
    return _answer(workspace.brapiRecord(kind, dbID))

  @application.post(f"{brapiPrefix}/search/<any({', '.join(searchable)}):kind>", endpoint="brapiSearch")
  def search(kind: str) -> Response:
    return listed(kind, _searchOf(kind, _body()))

  @application.get(f"{brapiPrefix}/observationlevels", endpoint="brapiLevels")
  def levels() -> Response:
    asked, _ = _askedOf("observationlevels", stated())
    return _paged(workspace.brapiLevels(asked), asked)

  @application.get(f"{brapiPrefix}/commoncropnames", endpoint="brapiCrops")
  def crops() -> Response:
    asked, _ = _askedOf("observationlevels", stated())
    return _paged(workspace.brapiCrops(), asked)

  @application.get(f"{brapiPrefix}/studytypes", endpoint="brapiStudyTypes")
  def studyTypes() -> Response:
    asked, _ = _askedOf("observationlevels", stated())
    return _paged(["Phenotyping"], asked)

  def withOrigin(record: dict) -> dict:
    """A picture's address as a client reaches it, which is where this request came in."""
    if record.get("imageURL"):
      record["imageURL"] = current_app.extensions["openfurrowSite"].origin(request) + record["imageURL"]
    return record

  @application.get(f"{brapiPrefix}/images", endpoint="brapiImages")
  def images() -> Response:
    """The pictures of the trials one may see; `observationUnitDbId` or `studyDbId` narrows them."""
    asked, unrecorded = _askedOf("images", stated())
    found = [] if unrecorded else [withOrigin(one) for one in workspace.brapiImages()]
    for name, values in asked.filters.items():
      if name == "observationDbId":
        found = [one for one in found if set(one.get("observationDbIds") or []) & set(values)]
      else:
        found = [one for one in found if str(one.get(name) or "") in values]
    return _paged(found, asked, [f"OpenFurrow records no {name} of a picture, so nothing is found by it" for name in unrecorded])

  @application.get(f"{brapiPrefix}/images/<dbID>", endpoint="brapiImage")
  def image(dbID: str) -> Response:
    trialCode, imageID = workspace._imageNamed(dbID)
    return _answer(withOrigin(workspace.brapiImageRecord(trialCode, imageID)))

  @application.get(f"{brapiPrefix}/images/<dbID>/imagecontent", endpoint="brapiImageContent")
  def imageContent(dbID: str) -> Response:
    content, mediaType = workspace.brapiImageContent(dbID)
    return Response(content, mimetype=mediaType, headers={"X-Content-Type-Options": "nosniff", "Content-Disposition": "attachment"})

  @application.post(f"{brapiPrefix}/images", endpoint="brapiAddImages")
  def addImages() -> Response:
    body = _body()
    if not isinstance(body, list) or not body or len(body) > mostObservations:
      raise BrAPIError(f"new images are a JSON list of 1 to {mostObservations}")
    written = [withOrigin(one) for one in workspace.brapiAddImages(body)]
    return _paged(written, Asked(pageSize=len(written)))

  @application.put(f"{brapiPrefix}/images/<dbID>", endpoint="brapiChangeImage")
  def changeImage(dbID: str) -> Response:
    body = _body()
    if not isinstance(body, dict):
      raise BrAPIError("a changed image is a JSON object")
    return _answer(withOrigin(workspace.brapiChangeImage(dbID, body)))

  @application.put(f"{brapiPrefix}/images/<dbID>/imagecontent", endpoint="brapiImageUpload")
  def imageUpload(dbID: str) -> Response:
    content = request.get_data()
    if not content or len(content) > workspace.maximumFileBytes:
      raise BrAPIError(f"a picture is 1 to {workspace.maximumFileBytes} bytes")
    return _answer(withOrigin(workspace.brapiSetImageContent(dbID, content)))

  @application.post(f"{brapiPrefix}/observations", endpoint="brapiAddObservations")
  def addObservations() -> Response:
    body = _body()
    if not isinstance(body, list) or len(body) > mostObservations:
      raise BrAPIError(f"new observations are a JSON list of at most {mostObservations}")
    written = workspace.brapiAddObservations([_given(one) for one in body])
    return _paged(written, Asked(pageSize=max(1, len(written))))

  @application.put(f"{brapiPrefix}/observations", endpoint="brapiChangeObservations")
  def changeObservations() -> Response:
    body = _body()
    if not isinstance(body, dict) or len(body) > mostObservations:
      raise BrAPIError(f"changed observations are a JSON object of at most {mostObservations}, each under its observationDbId")
    written = workspace.brapiChangeObservations({dbID: _given(one) for dbID, one in body.items()})
    return _paged(written, Asked(pageSize=max(1, len(written))))

  @application.put(f"{brapiPrefix}/observations/<dbID>", endpoint="brapiChangeObservation")
  def changeObservation(dbID: str) -> Response:
    return _answer(workspace.brapiChangeObservations({dbID: _given(_body())})[0])
