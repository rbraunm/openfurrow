# SPDX-License-Identifier: Apache-2.0
"""The API's own description: an OpenAPI 3.1 document made from its routes and the models it speaks in."""

from __future__ import annotations

import functools
import json
import re
from dataclasses import dataclass, field
from typing import Any, Union, get_args, get_origin

from flask import Flask, Response
from pydantic import BaseModel
from pydantic.json_schema import models_json_schema

from openfurrow.analysis import AnovaResult, Assumptions, ContrastResult, CorrelationResult, DoseResponseResult, DunnettResult, FactorSeparation, FactorialResult, GeneralizedResult, QuantalResult, SeparableResult, SpatialResult, StabilityResult, MeanSeparation, OverTimeResult, RandomBlocksResult, RankResult, ReplicationPlan, SplitPlotResult, ValueSummary
from openfurrow.analysis.acrossTrials import CombinedResult
from openfurrow.analysisRuns import AnalysisRun, RunCheck
from openfurrow.schema.batch import Batch, BatchMovement, MixAnalysis
from openfurrow.schema.inspection import Inspection
from openfurrow.qualification import QualificationReport
from openfurrow.operations.inspections import ScheduleEntry
from openfurrow.schema.instrument import Instrument, ServiceRecord
from openfurrow.store.archive import ArchiveRemoval, ArchivedTrial, IndexEntry
from openfurrow.store.trialSearch import TrialMatch, asked as searchFields
from openfurrow.attachments import Attachment
from openfurrow.health import Check
from openfurrow.interop.wordDocument import contentType as wordContentType
from openfurrow.operations.quality import AssessmentQuality
from openfurrow.received import ReceivedFile
from openfurrow.retention import PruneReport, RetentionStatus
from openfurrow.schema import Deviation, Observation, TrialDocument, TrialLayout, TrialPackage
from openfurrow.schema.deviation import DeviationFacts, Withdrawal
from openfurrow.schema.sample import Sample, Submission
from openfurrow.schema.plotNote import PlotNote, PlotNoteFacts
from openfurrow.schema.product import Product
from openfurrow.schema.protocol import Protocol
from openfurrow.schema.trialPackage import TrialMetadata
from openfurrow.schema.valueRecord import ValueRevision
from openfurrow.operations.responsibility import HandedOver
from openfurrow.service.givenValues import GivenValues
from openfurrow.service.lifecycleRoutes import Archiving, Closing, TakingOut
from openfurrow.service.responsibilityPages import HandOver
from openfurrow.store.registry import ProtocolSummary, ProtocolVersion
from openfurrow.version import softwareVersion
from openfurrow.workspace import RoundTripCheck

apiVersion = "v1"
prefix = f"/api/{apiVersion}"
_jsonType = "application/json"
_text = {"type": "string"}
_hash = {"type": "string", "description": "The trial's content hash (SHA-256)."}


@dataclass(frozen=True)
class Operation:
  """What one route does: its tag and summary, what it is asked with, and what it answers."""

  tag: str
  summary: str
  answers: Any = None
  status: int = 200
  takes: Any = None
  query: dict[str, tuple[Any, str]] = field(default_factory=dict)
  required: tuple[str, ...] = ()
  public: bool = False


def _facts(**properties: Any) -> dict:
  """An answer that is an object of the API's own."""
  return {"type": "object", "properties": properties, "required": list(properties)}


_added = _facts(trialCode=_text, contentHash=_hash)
_place = {"place": (str, "The place the trial goes in, a path such as station/fungicides/wheat.")}
_locale = {"locale": (str, "The report's language, such as en-US, es, fr or ar.")}
_file = "application/octet-stream"
_deviation = {"type": "object", "properties": {"trialCode": _text, "deviation": Deviation, "contentHash": _hash}, "required": ["trialCode", "deviation", "contentHash"]}
_submission = {"type": "object", "properties": {"trialCode": _text, "submission": Submission}, "required": ["trialCode", "submission"]}

operations: dict[str, Operation] = {
  "openAPIDocument": Operation("The API", "This document.", {"type": "object"}, public=True),
  "installationHealth": Operation("The installation", "How each part of the installation is: store, scheduler, tasks, backups, disk, certificate.", list[Check]),
  "retentionStatus": Operation("The installation", "Every storage area's count and size, its rule and where that was set, and the holds.", RetentionStatus),
  "previewPruning": Operation("The installation", "What a pruning now would remove; nothing is changed.", PruneReport),
  "prune": Operation("The installation", "Remove what the retention rules let go; the answer is what went, as the audit log also records it.", PruneReport),
  "listTrials": Operation("Trials", "The trials you may see.", {"type": "array", "items": _facts(trialCode=_text, title=_text)}),
  "addTrial": Operation("Trials", "Add a trial from its package; its layout is drawn from the package's seed.", _added, 201, TrialPackage, _place),
  "getTrial": Operation("Trials", "A trial's package, how many values it has, and its content hash.",
                        {"type": "object", "properties": {"package": TrialPackage, "observationCount": {"type": "integer"}, "contentHash": _hash},
                         "required": ["package", "observationCount", "contentHash"]}),
  "deleteTrial": Operation("Trials", "Delete a trial and all its data.", _facts(trialCode=_text, deleted={"type": "boolean"}),
                           query={"despiteRule": (str, "Why it is deleted although a retention rule keeps it.")}),
  "getLayout": Operation("Trials", "Which treatment is in which plot, and where the plots are.", TrialLayout),
  "contentHash": Operation("Trials", "The SHA-256 over what the trial says: design, layout, values, deviations.", _facts(trialCode=_text, contentHash=_hash)),
  "verify": Operation("Trials", "Write the trial out and read it back: the hashes agree, or the answer is 409.", RoundTripCheck),
  "exportDocument": Operation("Trials", "The whole trial as one JSON document.", TrialDocument),
  "importDocument": Operation("Trials", "Add a trial from its JSON document, with its layout and values as they are.", _added, 201, TrialDocument, _place),
  "exportBundle": Operation("Trials", "The trial with its files as received, its history and its kept analyses, as a zip archive.", "application/zip"),
  "importBundle": Operation("Trials", "Add a trial from a bundle.", _facts(trialCode=_text, contentHash=_hash, receivedFiles={"type": "integer"}), 201, "application/zip", _place),
  "getObservations": Operation("Values", "Every value of the trial.", list[Observation]),
  "importObservations": Operation(
    "Values", "Import values from a CSV file, or an Excel workbook when `fileName` says so.",
    _facts(trialCode=_text, imported={"type": "integer"}, warnings={"type": "array", "items": _text}, contentHash=_hash), 201, "text/csv",
    {"fileName": (str, "The file's name; its ending says what it is."), "profile": (str, "How its columns are read, as the JSON of an import profile.")}),
  "importFieldBook": Operation("Values", "Import a Field Book database export.", _facts(trialCode=_text, imported={"type": "integer"}, contentHash=_hash), 201, "text/csv",
                               {"fileName": (str, "The file's name.")}),
  "getResponsible": Operation("Trials", "Who answers for a trial.", _facts(trialCode=_text, responsible={"type": ["string", "null"]})),
  "handTrialOver": Operation("Trials", "Name who answers for a trial from now on, and give them a role there if one is named.", HandedOver, takes=HandOver),
  "recordValues": Operation("Values", "Record values of one assessment. Each may say what it was opened as, and is refused with 409 when another has changed it since; null takes a value out.",
                            _facts(trialCode=_text, changed={"type": "integer"}, contentHash=_hash), takes=GivenValues),
  "valueHistory": Operation("Values", "Every state the values of an assessment have had, with who recorded it, when and why.", list[ValueRevision], query={"plot": (int, "One plot only.")}),
  "quality": Operation("Values", "What is missing and why, values far from what the others lead one to expect, and who rated what.", list[AssessmentQuality]),
  "signOff": Operation("Values", "Say that an assessment's values, as they are now, were looked over and hold; a later change shows.", AssessmentQuality, 201,
                       query={"note": (str, "What was looked at.")}),
  "listReceivedFiles": Operation("Values", "The files imports have read, kept as they came.", list[ReceivedFile]),
  "getReceivedFile": Operation("Values", "One of those files, byte for byte.", _file),
  "analyze": Operation("Analysis", "The analysis of variance of an assessment, under the trial's settings.", Union[AnovaResult, SplitPlotResult]),
  "separateMeans": Operation("Analysis", "The treatment means with letters, and every pair compared.", MeanSeparation),
  "compareWithControl": Operation(
    "Analysis", "Every treatment against the check by Dunnett's two-sided test; the check is the treatment whose role "
    "the setting analysis.dunnettCheck names.", DunnettResult),
  "analyzeFactorial": Operation(
    "Analysis", "The analysis of a trial whose treatments are combinations of factors: each factor, every "
    "interaction, and the means of each combination.", FactorialResult),
  "separateFactorMeans": Operation(
    "Analysis", "One factor's means with their letters, on that factor's own error where the design has several.",
    FactorSeparation),
  "estimateContrasts": Operation("Analysis", "The contrasts the trial planned, each with its standard error, interval and test.", ContrastResult),
  "analyzeRanks": Operation("Analysis", "The treatments of an ordinal or numeric assessment compared by ranks: Friedman's test, or Kruskal and Wallis's.", RankResult),
  "planReplications": Operation("Analysis", "How many replications find a difference between two treatments, from the coefficient of variation to expect.", ReplicationPlan, query={
    "design": (str, "rcbd (complete blocks) or crd (completely randomized)."), "treatments": (int, "How many treatments."), "coefficientOfVariation": (float, "In percent of the mean."),
    "difference": (float, "The difference worth finding, in percent of the mean."), "significanceLevel": (float, "Default: the server's setting analysis.significanceLevel."),
    "power": (float, "The chance of finding it, 0.5 to 0.99; default 0.8.")}, required=("treatments", "coefficientOfVariation", "difference")),
  "summarizeValues": Operation("Analysis", "An assessment's value on every plot with its distance from the treatment's mean, and each treatment's quartiles.", ValueSummary),
  "qualifications": Operation("The installation", "The qualifications of this installation that are kept, the latest first.", list[QualificationReport]),
  "qualifyInstallation": Operation("The installation", "Qualify the installation now: what is installed, whether it is whole, and whether it computes what it says.",
                                   QualificationReport, 201),
  "masterSchedule": Operation("The record", "Every study indexed by its test substance, with its system, its nature, its days, its status and its director.", list[ScheduleEntry]),
  "trialInspections": Operation("The record", "The inspections the quality assurance unit made of a trial, the latest first.", list[Inspection]),
  "recordInspection": Operation("The record", "Record an inspection of a trial; refused for an account that may enter its values.", Inspection, 201, Inspection),
  "batches": Operation("The record", "The batches of the substances, by product and lot.", list[Batch], query={"product": (str, "One product's batches only.")}),
  "batchMovements": Operation("The record", "Where amounts of the batches went: received, given out, returned, disposed of, or held back as a reserve sample.", list[BatchMovement],
                              query={"product": (str, "One product only."), "batch": (str, "One lot of that product only."), "trial": (str, "What went to or was reserved for one trial.")}),
  "mixAnalyses": Operation("The record", "What mixtures made from the batches were found to be.", list[MixAnalysis],
                           query={"product": (str, "One product only."), "batch": (str, "One lot of that product only."), "trial": (str, "One trial's mixtures only.")}),
  "archiveIndex": Operation("The record", "The index of the archive: every archived trial, where it is held and what is held with it.", list[IndexEntry]),
  "trialInArchive": Operation("The record", "Where a trial is held in the archive, and what has been taken out of it.",
                              {"type": "object", "properties": {"trialCode": _text, "archived": {"anyOf": [ArchivedTrial, {"type": "null"}]}, "removals": {"type": "array", "items": ArchiveRemoval}},
                               "required": ["trialCode", "archived", "removals"]}),
  "closeTrial": Operation(
    "Trials", "Record the day the trial was closed, today or earlier. Where a laboratory has not reported on a "
    "consignment the answer is 409 and names what to confirm, as recordValues names a value changed under it.",
    _facts(trialCode=_text, closedOn={"type": ["string", "null"], "format": "date"}), takes=Closing),
  "reopenTrial": Operation("Trials", "Clear the trial's closed date; refused while it is in the archive.",
                           _facts(trialCode=_text, closedOn={"type": ["string", "null"], "format": "date"})),
  "archiveTrial": Operation("The record", "Put a closed trial in the archive, saying where what belongs to it is held.",
                            ArchivedTrial, 201, Archiving),
  "takeOutOfArchive": Operation("The record", "Take a trial out of the archive, saying why.", ArchivedTrial, takes=TakingOut),
  "instruments": Operation("The record", "The instruments of the store, by their codes.", list[Instrument]),
  "serviceRecords": Operation("The record", "The calibrations, maintenance, inspections and repairs of the instruments, the latest first.", list[ServiceRecord],
                              query={"instrument": (str, "One instrument's records only.")}),
  "analyzeGeneralized": Operation("Analysis", "A count by a generalized linear model: Poisson, negative binomial, or binomial for a count out of a whole.", GeneralizedResult),
  "analyzeDoseResponse": Operation("Analysis", "The log-logistic curve of an assessment over the rates of each product, with ED10, ED50 and ED90.", DoseResponseResult, query={
    "model": (str, "fourParameters or threeParameters (lower limit 0); default: the trial's setting, or four.")}),
  "analyzeQuantal": Operation("Analysis", "The probit or logit curve of a count out of a whole over the rates of each product, with the rates at which 10, 50 and 90 per cent respond.",
                              QuantalResult, query={"link": (str, "probit or logit; default: the trial's setting, or the probit.")}),
  "analyzeFieldError": Operation(
    "Analysis", "One assessment under an error correlated along the rows of the field and across them (AR1 by AR1), fitted by residual maximum likelihood: the two correlations, what they are worth against an uncorrelated error, and the treatment means under them.", SeparableResult),
  "analyzeSpatially": Operation(
    "Analysis", "One assessment adjusted for where its plots stood: the nearest-neighbour covariate of Papadakis, or a trend along and across the rows, with "
    "the analysis that follows and what the adjustment was worth.", SpatialResult, query={
      "method": (str, "nearestNeighbour or rowAndColumnTrend; default: the trial's setting, or the nearest neighbours.")}),
  "analyzeCorrelations": Operation("Analysis", "How every two numeric assessments go together: over plots, over treatment means, and beside treatments and blocks.", CorrelationResult),
  "analyzeRandomBlocks": Operation("Analysis", "The mixed model with blocks and whole plots random: variances by REML, tests, adjusted means.", RandomBlocksResult),
  "analyzeOverTime": Operation("Analysis", "A rating taken several times on the same plots, analysed over time.", OverTimeResult),
  "assessAssumptions": Operation("Analysis", "Tests of equal variance, additivity and normality.", Assumptions),
  "analyzeAcrossTrials": Operation("Analysis", "One assessment of several trials analysed together.", CombinedResult, query={
    "trial": (list[str], "A trial; given once for each."), "assessment": (str, "The assessment every one of them has."),
    "environments": (str, "`random` (the default) or `fixed`.")}, required=("trial", "assessment")),
  "stabilityAcrossTrials": Operation(
    "Analysis", "How each treatment answers the environment over several trials: the regressions, the interaction's components and the agreement between "
    "environments.", StabilityResult, query={
      "trial": (list[str], "A trial; given once for each."), "assessment": (str, "The assessment every one of them has."),
      "environments": (str, "`random` (the default) or `fixed`.")}, required=("trial", "assessment")),
  "report": Operation("Analysis", "The report as Markdown.", "text/markdown", query=_locale),
  "wordReport": Operation("Analysis", "The report as a Word file.", wordContentType, query=_locale),
  "fieldBookFiles": Operation(
    "Values", "The field-import CSV and the trait file to load into Field Book, in a zip archive. A trial run blind "
    "carries no treatment in them, whoever asks.", "application/zip"),
  "analysisFiles": Operation("Analysis", "The data with programs for R and SAS and an Excel workbook, as a zip archive.", "application/zip"),
  "miappe": Operation("Trials", "The trial after MIAPPE 1.2 as an Excel workbook, naming what the checklist asks for and the trial lacks.",
                      "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
  "listAnalysisRuns": Operation("Analysis", "The analyses that were kept, the latest first.", list[AnalysisRun]),
  "keepAnalysis": Operation("Analysis", "Keep the analysis as it comes out now: inputs, settings, versions, results and report.", AnalysisRun, 201, query={"note": (str, "What it is kept for.")}),
  "getAnalysisRun": Operation("Analysis", "One kept analysis.", AnalysisRun),
  "getKeptReport": Operation("Analysis", "The report as it was kept.", "text/markdown"),
  "reproduceAnalysis": Operation("Analysis", "Compute a kept analysis again and say whether every number is the same.", RunCheck),
  "findTrials": Operation("Trials", "The trials that answer a question about what was applied, where, when, to which crop, under which protocol, what was "
                          "rated or what was targeted; part of a word will do, and every part given must fit.", list[TrialMatch],
                          query={name: (str, f"Part of the {name}.") for name in searchFields}),
  "listDeviations": Operation("The record", "What happened that the plan did not foresee.", list[Deviation]),
  "recordDeviation": Operation("The record", "Record a deviation; it takes the next number.", _deviation, 201, DeviationFacts),
  "changeDeviation": Operation("The record", "Change what a deviation states.", _deviation, takes=DeviationFacts),
  "withdrawDeviation": Operation("The record", "Say that a deviation was recorded in error; it stays, withdrawn.", _deviation, takes=Withdrawal),
  "listPlotNotes": Operation("The record", "What people wrote at single plots; a note changes no value and excludes nothing.", list[PlotNote]),
  "recordPlotNote": Operation("The record", "Write a note about a plot; it takes the next number. Whoever may enter a value may write one.",
                              {"type": "object", "properties": {"trialCode": _text, "note": PlotNote}, "required": ["trialCode", "note"]}, 201, PlotNoteFacts),
  "listSamples": Operation("The record", "What was taken from a plot for a laboratory to determine.", list[Sample]),
  "takeSample": Operation("The record", "Record a sample taken from one plot, or a round of them as an array: all of them or none. Whoever may enter a value may take them.",
                          {"type": "object", "properties": {"trialCode": _text, "samples": {"type": "array", "items": Sample}}, "required": ["trialCode", "samples"]},
                          201, {"oneOf": [Sample, {"type": "array", "items": Sample}]}),
  "listSubmissions": Operation("The record", "The sets of samples sent to laboratories, and what came back.", list[Submission]),
  "changeSample": Operation(
    "The record", "State a sample anew: what it is of, the day, who took it, how much, how it is kept, what it "
    "determines and the note. One already sent to a laboratory is not changed.", Sample, takes=Sample),
  "submitSamples": Operation("The record", "Record that samples went to a laboratory; a sample is sent once.",
                             _submission, 201, Submission),
  "recordLaboratoryReceipt": Operation("The record", "Record the day a laboratory said it had the samples.", _submission,
                                       takes=_facts(receivedOn=_text)),
  "recordLaboratoryReport": Operation("The record", "Record the day a laboratory reported, and the reference of its report.", _submission,
                                      takes={"type": "object", "properties": {"reportedOn": _text, "reportReference": _text}, "required": ["reportedOn"]}),
  "recordLaboratoryResults": Operation("The record", "Write a laboratory's results onto the plots its samples came from; the submission must be recorded as reported.",
                                       _facts(trialCode=_text, submissionCode=_text, values={"type": "integer"}),
                                       takes={"type": "object", "properties": {
                                         "results": {"type": "object", "additionalProperties": {"type": "object"}}, "reason": _text}, "required": ["results"]}),
  "listAttachments": Operation("The record", "Photographs and documents kept with the trial.", list[Attachment]),
  "addAttachment": Operation("The record", "Keep the request's body as a file of the trial.", Attachment, 201, _file, {
    "fileName": (str, "Its name."), "caption": (str, "What it shows."), "takenOn": (str, "The day it is of, YYYY-MM-DD."), "plot": (int, "The plot it is of."),
    "assessment": (str, "The assessment it belongs to.")}),
  "getAttachment": Operation("The record", "One of those files.", _file),
  "removeAttachment": Operation("The record", "Remove a file from the trial.", _facts(attachment={"type": "integer"}, removed={"type": "boolean"}), query={"reason": (str, "Why.")}),
  "protocolDifferences": Operation("Protocols and products", "Where the trial's plan is not its protocol's any more; null for a trial without one.",
                                   _facts(differences={"type": ["array", "null"], "items": _text})),
  "listProtocols": Operation("Protocols and products", "The protocols, each with its latest version.", list[ProtocolSummary]),
  "addProtocol": Operation("Protocols and products", "Add a protocol, or the next version of one.", ProtocolVersion, 201, Protocol, {"note": (str, "What is new in it.")}),
  "getProtocol": Operation("Protocols and products", "Every version of a protocol.", list[ProtocolVersion]),
  "addTrialFromProtocol": Operation("Protocols and products", "Make a trial from a version of a protocol; the body is the trial's own facts.", _facts(trialCode=_text, seed={"type": "integer"},
                                    contentHash=_hash), 201, TrialMetadata, _place | {"seed": (int, "The seed its layout is drawn from; one is chosen when none is given.")}),
  "listProducts": Operation("Protocols and products", "The product catalog.", list[Product]),
  "saveProduct": Operation("Protocols and products", "Add a product, or change the one of this name.", list[Product], takes=Product),
  "deleteProduct": Operation("Protocols and products", "Take a product out of the catalog; the trials that used it keep it.", _facts(product=_text, deleted={"type": "boolean"})),
  "labelFindings": Operation("Protocols and products", "Where the trial's rates and numbers of applications go beyond the products' labels.", _facts(findings={"type": "array", "items": _text})),
}


def _modelsIn(given: Any) -> list[type[BaseModel]]:
  if isinstance(given, type) and issubclass(given, BaseModel):
    return [given]
  if isinstance(given, dict):
    return [model for value in given.values() for model in _modelsIn(value)]
  if isinstance(given, (list, tuple)):
    return [model for value in given for model in _modelsIn(value)]
  return [model for argument in get_args(given) for model in _modelsIn(argument)]


def _schemaOf(given: Any) -> Any:
  if isinstance(given, type) and issubclass(given, BaseModel):
    return {"$ref": f"#/components/schemas/{given.__name__}"}
  if isinstance(given, dict):
    return {key: _schemaOf(value) for key, value in given.items()}
  if isinstance(given, (list, tuple)):
    return [_schemaOf(value) for value in given]
  if get_origin(given) is list:
    return {"type": "array", "items": _schemaOf(get_args(given)[0])}
  if get_args(given):
    return {"anyOf": [_schemaOf(argument) for argument in get_args(given)]}
  if given in (str, int, float):
    return {"type": {str: "string", int: "integer", float: "number"}[given]}
  return given


def _content(given: Any) -> dict:
  """What a body is: a media type, or the schema of its JSON."""
  if isinstance(given, str):
    return {given: {"schema": {"type": "string"} if given.startswith("text/") else {"type": "string", "format": "binary"}}}
  return {_jsonType: {"schema": _schemaOf(given)}}


def openAPIOf(application: Flask) -> dict:
  """The OpenAPI document of the routes under the API's prefix; a route without an entry above is an error of this build."""
  paths: dict[str, dict] = {}
  error = {"description": "Why not, in words.", "content": {_jsonType: {"schema": _facts(error=_text)}}}
  for rule in sorted((rule for rule in application.url_map.iter_rules() if rule.rule.startswith(prefix)), key=lambda rule: rule.rule):
    operation = operations[rule.endpoint]
    path = re.sub(r"<(?:\w+:)?(\w+)>", r"{\1}", rule.rule.removeprefix(prefix))
    whole = set(re.findall(r"<int:(\w+)>", rule.rule))
    parameters = [{"name": name, "in": "path", "required": True, "schema": {"type": "integer" if name in whole else "string"}} for name in re.findall(r"{(\w+)}", path)]
    parameters += [{"name": name, "in": "query", "required": name in operation.required, "description": meaning, "schema": _schemaOf(kind)}
                   for name, (kind, meaning) in operation.query.items()]
    [method] = rule.methods - {"HEAD", "OPTIONS"}
    paths.setdefault(path, {})[method.lower()] = {
      "operationId": rule.endpoint, "tags": [operation.tag], "summary": operation.summary, **({"parameters": parameters} if parameters else {}),
      **({"requestBody": {"required": True, "content": _content(operation.takes)}} if operation.takes is not None else {}),
      "responses": {str(operation.status): {"description": "Done.", "content": _content(operation.answers)}, "default": error},
      **({"security": []} if operation.public else {})}
  models = list(dict.fromkeys(model for operation in operations.values() for model in _modelsIn((operation.answers, operation.takes))))
  _, schemas = models_json_schema([(model, "validation") for model in models], ref_template="#/components/schemas/{model}")
  return {
    "openapi": "3.1.0",
    "info": {"title": "OpenFurrow", "version": softwareVersion, "license": {"name": "Apache-2.0", "identifier": "Apache-2.0"},
             "description": "Trials, their values, analyses and records. The version in the path changes when a call is taken away or changes its meaning; more calls and more "
                            "fields come without a new one."},
    "servers": [{"url": prefix}],
    "security": [{"token": []}],
    "tags": [{"name": name} for name in dict.fromkeys(operation.tag for operation in operations.values())],
    "paths": paths,
    "components": {"schemas": schemas["$defs"], "securitySchemes": {"token": {
      "type": "http", "scheme": "bearer", "description": "An API token from the page of your account, or a trusted workload's own. None is needed on a server without sign-in."}}},
  }


def registerOpenAPI(application: Flask) -> None:
  """Serve the document at openapi.json under the prefix."""
  described = functools.cache(lambda: json.dumps(openAPIOf(application), indent=2) + "\n")

  @application.get(f"{prefix}/openapi.json", endpoint="openAPIDocument")
  def openAPIDocument() -> Response:
    return Response(described(), mimetype=_jsonType)
