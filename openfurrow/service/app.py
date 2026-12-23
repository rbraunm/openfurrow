# SPDX-License-Identifier: Apache-2.0
"""The HTTP API: one Flask app, thin controllers over the core facade."""

from __future__ import annotations

import datetime
import json
import tempfile
from pathlib import Path

from flask import Flask, Response, request
from pydantic import BaseModel, ValidationError
from werkzeug.exceptions import RequestEntityTooLarge

from openfurrow.analysis import DoseResponse, Environments, QuantalLink, SpatialMethod, ReplicationQuestion
from openfurrow.store.trialSearch import asked as searchFields
from openfurrow.analysisRuns import RunError
from openfurrow.config import ImportProfile, OpenFurrowConfig, defaultConfig
from openfurrow.i18n import MessageError, availableLocales, sourceLocale
from openfurrow.retention import RetentionError
from openfurrow.interop.brapi import BrAPIError
from openfurrow.interop.wordDocument import contentType as wordContentType
from openfurrow.schema import TrialPackage
from openfurrow.schema.inspection import Inspection
from openfurrow.schema.valueRecord import HeldValue
from openfurrow.identity.model import Actor, Permission, SignInMode
from openfurrow.service.brapiRoutes import brapiPrefix, registerBrAPIRoutes
from openfurrow.service.givenValues import GivenValues
from openfurrow.service.openapi import registerOpenAPI
from openfurrow.service.deviationRoutes import registerDeviationRoutes
from openfurrow.service.lifecycleRoutes import registerLifecycleRoutes
from openfurrow.service.sampleRoutes import registerSampleRoutes
from openfurrow.service.registryRoutes import registerRegistryRoutes
from openfurrow.service.providerRoutes import installProvisioning
from openfurrow.service.responsibilityPages import recordReadings, registerResponsibilityRoutes
from openfurrow.service.runner import ServiceError, serviceUrl
from openfurrow.service.signIn import RequestWorkspace, installSignIn
from openfurrow.service.site import Site, installHeaders
from openfurrow.service.web import createWebBlueprint
from openfurrow.store import NotFoundError, TrialExistsError
from openfurrow.store.hierarchy import ScopeError
from openfurrow.settings import SettingError
from openfurrow.workspace import (
  IdentityError,
  NotPermitted,
  AnalysisError,
  DeviationError,
  ConfirmationNeeded,
  EditRefused,
  PlotNoteError,
  SampleError,
  ReasonNeeded,
  ValueConflict,
  ExchangeError,
  ObservationImportError,
  StoreError,
  TaskError,
  Workspace,
)

_jsonType = "application/json"


def createApp(databasePath: str, config: OpenFurrowConfig | None = None) -> Flask:
  """Build the Flask app over the trial database at `databasePath`."""
  application = Flask(__name__, static_folder=None)
  settings = config or defaultConfig()
  application.config["MAX_CONTENT_LENGTH"] = settings.service.maxUploadBytes
  base = Workspace.open(databasePath, Actor.operator("service"), maximumFileBytes=settings.service.maxUploadBytes)
  workspace = RequestWorkspace()
  site = Site(settings.service)
  requireSignInOnANetwork(base, settings)
  installSignIn(application, base, site)
  installHeaders(application, site)
  installProvisioning(application, base)

  _registerErrorHandlers(application)
  _registerRoutes(application, workspace, settings)
  registerDeviationRoutes(application, workspace, _json)
  registerSampleRoutes(application, workspace, _json)
  registerLifecycleRoutes(application, workspace, _json)
  registerResponsibilityRoutes(application, workspace, _json)
  registerBrAPIRoutes(application, workspace)
  recordReadings(application, workspace)
  registerOpenAPI(application)
  application.register_blueprint(createWebBlueprint(workspace, settings))
  return application


def requireSignInOnANetwork(workspace: Workspace, config: OpenFurrowConfig) -> None:
  """Refuse to serve a store without sign-in where other machines reach it, unless the config says so."""
  if workspace.signInMode() is SignInMode.open and Site(config.service).reachable and not config.service.openToNetwork:
    raise ServiceError(
      f"the store has no sign-in, and {serviceUrl(config)} is an address other machines can reach: everyone there could change "
      "everything. Switch on sign-in by accounts (openfurrow setting set <store> server identity.signInMode accounts), serve on "
      "127.0.0.1, or say openToNetwork: true under service in the config file")


def _json(payload: object, status: int = 200) -> Response:
  body = json.dumps(_serializable(payload), indent=2, sort_keys=False)
  return Response(body, status=status, mimetype=_jsonType)


def _serializable(payload: object) -> object:
  if isinstance(payload, BaseModel):
    return payload.model_dump(mode="json")
  if isinstance(payload, datetime.date):
    return payload.isoformat()
  if isinstance(payload, list):
    return [_serializable(item) for item in payload]
  if isinstance(payload, dict):
    return {key: _serializable(value) for key, value in payload.items()}
  return payload


def _error(message: str, status: int) -> Response:
  if request.path.startswith(f"{brapiPrefix}/"):
    return Response(message, status=status, mimetype="text/plain")
  return Response(json.dumps({"error": message}), status=status, mimetype=_jsonType)


def _registerErrorHandlers(application: Flask) -> None:
  @application.errorhandler(NotFoundError)
  def notFound(error: NotFoundError) -> Response:
    return _error(str(error), 404)

  @application.errorhandler(NotPermitted)
  def notPermitted(error: NotPermitted) -> Response:
    return _error(str(error), 403)

  @application.errorhandler(IdentityError)
  def identityFailure(error: IdentityError) -> Response:
    return _error(str(error), 400)

  @application.errorhandler(TaskError)
  def taskFailure(error: TaskError) -> Response:
    return _error(str(error), 400)

  @application.errorhandler(RetentionError)
  def retentionFailure(error: RetentionError) -> Response:
    return _error(str(error), 400)

  @application.errorhandler(ValueConflict)
  def valuesChangedMeanwhile(error: ValueConflict) -> Response:
    return _json({"error": str(error), "conflicts": error.conflicts}, 409)

  @application.errorhandler(ReasonNeeded)
  def reasonNeeded(error: ReasonNeeded) -> Response:
    return _error(str(error), 400)

  @application.errorhandler(ConfirmationNeeded)
  def confirmationNeeded(error: ConfirmationNeeded) -> Response:
    return _json({"error": str(error), "confirm": [one.token for one in error.consequences]}, 409)

  @application.errorhandler(EditRefused)
  def editFailure(error: EditRefused) -> Response:
    return _error(str(error), 409)

  @application.errorhandler(ScopeError)
  def scopeFailure(error: ScopeError) -> Response:
    return _error(str(error), 400)

  @application.errorhandler(SettingError)
  def settingFailure(error: SettingError) -> Response:
    return _error(str(error), 400)

  @application.errorhandler(TrialExistsError)
  def conflict(error: TrialExistsError) -> Response:
    return _error(str(error), 409)

  @application.errorhandler(StoreError)
  def storeFailure(error: StoreError) -> Response:
    return _error(str(error), 400)

  @application.errorhandler(ValidationError)
  def invalidPackage(error: ValidationError) -> Response:
    return _error(f"invalid trial package: {error}", 400)

  @application.errorhandler(BrAPIError)
  def brapiFailure(error: BrAPIError) -> Response:
    return _error(str(error), 400)

  @application.errorhandler(ObservationImportError)
  def importFailure(error: ObservationImportError) -> Response:
    return _error(str(error), 400)

  @application.errorhandler(RunError)
  def runFailure(error: RunError) -> Response:
    return _error(str(error), 400)

  @application.errorhandler(AnalysisError)
  def analysisFailure(error: AnalysisError) -> Response:
    return _error(str(error), 400)

  @application.errorhandler(ExchangeError)
  def exchangeFailure(error: ExchangeError) -> Response:
    return _error(str(error), 400)

  @application.errorhandler(DeviationError)
  def deviationFailure(error: DeviationError) -> Response:
    return _error(str(error), 400)

  @application.errorhandler(PlotNoteError)
  def plotNoteFailure(error: PlotNoteError) -> Response:
    return _error(str(error), 400)

  @application.errorhandler(SampleError)
  def sampleFailure(error: SampleError) -> Response:
    return _error(str(error), 400)

  @application.errorhandler(MessageError)
  def localeFailure(error: MessageError) -> Response:
    return _error(str(error), 400)

  @application.errorhandler(RequestEntityTooLarge)
  def tooLarge(error: RequestEntityTooLarge) -> Response:
    return _error("request body too large", 413)


def _registerRoutes(application: Flask, workspace: Workspace, config: OpenFurrowConfig) -> None:
  @application.get("/health")
  def health() -> Response:
    instance = application.config.get("openfurrowInstance")
    return _json({"status": "ok", "locales": availableLocales()} | ({} if instance is None else {"instance": instance}))

  @application.get("/ready")
  def ready() -> Response:
    """Whether this process can serve now, for a load balancer or a monitor; names what fails and nothing else."""
    failing = workspace.notReady()
    return _json({"ready": not failing, "failing": failing}, 503 if failing else 200)

  @application.get("/api/v1/health")
  def installationHealth() -> Response:
    tls = config.service.tls
    return _json(workspace.health(tls.certificateFile if tls.enabled else None))

  @application.get("/api/v1/trials/<trialCode>/analyses")
  def listAnalysisRuns(trialCode: str) -> Response:
    return _json(workspace.analysisRuns(trialCode))

  @application.post("/api/v1/trials/<trialCode>/analyses")
  def keepAnalysis(trialCode: str) -> Response:
    return _json(workspace.keepAnalysis(trialCode, request.args.get("note", "")), 201)

  @application.get("/api/v1/trials/<trialCode>/analyses/<int:number>")
  def getAnalysisRun(trialCode: str, number: int) -> Response:
    return _json(workspace.analysisRun(trialCode, number))

  @application.get("/api/v1/trials/<trialCode>/analyses/<int:number>/report")
  def getKeptReport(trialCode: str, number: int) -> Response:
    return Response(workspace.keptReport(trialCode, number), status=200, mimetype="text/markdown; charset=utf-8")

  @application.get("/api/v1/trials/<trialCode>/analyses/<int:number>/reproduction")
  def reproduceAnalysis(trialCode: str, number: int) -> Response:
    return _json(workspace.reproduceAnalysis(trialCode, number))

  @application.get("/api/v1/trials")
  def listTrials() -> Response:
    trials = [
      {"trialCode": trialCode, "title": title}
      for trialCode, title in workspace.listTrials()
    ]
    return _json(trials)

  @application.post("/api/v1/trials")
  def addTrial() -> Response:
    package = TrialPackage.model_validate(_body())
    workspace.addPackage(package, request.args.get("place"))
    trialCode = package.trial.trialCode
    return _json({"trialCode": trialCode, "contentHash": workspace.contentHashFor(trialCode)}, 201)

  @application.get("/api/v1/trials/<trialCode>")
  def getTrial(trialCode: str) -> Response:
    package = workspace.loadPackage(trialCode)
    return _json({
      "package": package,
      "observationCount": workspace.valueCount(trialCode),
      "contentHash": workspace.contentHashFor(trialCode),
    })

  @application.delete("/api/v1/trials/<trialCode>")
  def deleteTrial(trialCode: str) -> Response:
    workspace.deleteTrial(trialCode, request.args.get("despiteRule"))
    return _json({"trialCode": trialCode, "deleted": True})

  @application.get("/api/v1/trials/<trialCode>/layout")
  def getLayout(trialCode: str) -> Response:
    if not workspace.showsAllocation(trialCode):
      raise NotPermitted(workspace.actor.label, Permission.seeAllocation, f"trial:{trialCode}")
    return _json(workspace.layoutFor(trialCode))

  @application.get("/api/v1/trials/<trialCode>/observations")
  def getObservations(trialCode: str) -> Response:
    return _json(workspace.loadObservations(trialCode))

  @application.post("/api/v1/trials/<trialCode>/observations")
  def importObservations(trialCode: str) -> Response:
    """Import a CSV body, or with `fileName` a file of that name."""
    profile = config.importProfile
    supplied = request.args.get("profile")
    if supplied:
      try:
        profile = ImportProfile.model_validate_json(supplied)
      except ValidationError as error:
        raise ObservationImportError(f"the import profile is not one: {error.errors()[0]['msg']}") from error
    result = workspace.importObservationFile(trialCode, request.args.get("fileName"), _requestBody(), profile)
    return _json({
      "trialCode": trialCode,
      "imported": len(result.observations),
      "warnings": [warning.message for warning in result.warnings],
      "contentHash": workspace.contentHashFor(trialCode),
    }, 201)

  @application.patch("/api/v1/trials/<trialCode>/values/<assessmentCode>")
  def recordValues(trialCode: str, assessmentCode: str) -> Response:
    """Record values of one assessment; each may say what it was opened as, and a value of null takes the plot's out."""
    try:
      given = GivenValues.model_validate_json(_requestBody())
    except ValidationError as error:
      problem = error.errors()[0]
      raise ObservationImportError(f"{'.'.join(str(part) for part in problem['loc']) or 'body'}: {problem['msg']}") from error
    changed = workspace.recordValues(
      trialCode, assessmentCode, [one.observation(assessmentCode) for one in given.values], given.reason,
      {one.key: HeldValue(value=one.opened) for one in given.values if "opened" in one.model_fields_set},
      {one.key: one.circumstance for one in given.values if one.circumstance.stated})
    return _json({"trialCode": trialCode, "changed": changed, "contentHash": workspace.contentHashFor(trialCode)})

  @application.get("/api/v1/trials/<trialCode>/values/<assessmentCode>/history")
  def valueHistory(trialCode: str, assessmentCode: str) -> Response:
    return _json(workspace.valueHistory(trialCode, assessmentCode, request.args.get("plot", type=int)))

  @application.post("/api/v1/trials/<trialCode>/observations/fieldbook")
  def importFieldBook(trialCode: str) -> Response:
    """Import a Field Book database (long) export, posted as CSV."""
    result = workspace.importFieldBookFile(trialCode, request.args.get("fileName"), _requestBody())
    return _json({
      "trialCode": trialCode,
      "imported": len(result.observations),
      "contentHash": workspace.contentHashFor(trialCode),
    }, 201)

  @application.get("/api/v1/trials/<trialCode>/quality")
  def quality(trialCode: str) -> Response:
    return _json(workspace.quality(trialCode))

  @application.post("/api/v1/trials/<trialCode>/sign-offs/<assessmentCode>")
  def signOff(trialCode: str, assessmentCode: str) -> Response:
    workspace.signOff(trialCode, assessmentCode, request.args.get("note", ""))
    return _json(next(one for one in workspace.quality(trialCode) if one.assessmentCode == assessmentCode), 201)

  @application.get("/api/v1/trials/<trialCode>/received")
  def listReceivedFiles(trialCode: str) -> Response:
    return _json(workspace.receivedFiles(trialCode))

  @application.get("/api/v1/trials/<trialCode>/received/<int:fileID>")
  def getReceivedFile(trialCode: str, fileID: int) -> Response:
    _, content = workspace.receivedFile(trialCode, fileID)
    return Response(content, status=200, mimetype="application/octet-stream")

  @application.get("/api/v1/retention")
  def retentionStatus() -> Response:
    """Every storage area's count and size, its rule and where that was set, and the holds."""
    return _json(workspace.retentionStatus())

  @application.get("/api/v1/retention/preview")
  def previewPruning() -> Response:
    """Exactly what a pruning now would remove; nothing is changed."""
    return _json(workspace.previewPruning())

  @application.post("/api/v1/retention/prune")
  def prune() -> Response:
    """Remove what the retention rules let go; the answer is what went, as the audit log also records it."""
    return _json(workspace.prune())

  @application.get("/api/v1/trials/<trialCode>/analysis/<assessmentCode>")
  def analyze(trialCode: str, assessmentCode: str) -> Response:
    return _json(workspace.analyze(trialCode, assessmentCode))

  @application.get("/api/v1/trials/<trialCode>/means/<assessmentCode>")
  def separateMeans(trialCode: str, assessmentCode: str) -> Response:
    return _json(workspace.separateMeans(trialCode, assessmentCode))

  @application.get("/api/v1/trials/<trialCode>/check/<assessmentCode>")
  def compareWithControl(trialCode: str, assessmentCode: str) -> Response:
    return _json(workspace.compareWithControl(trialCode, assessmentCode))

  @application.get("/api/v1/trials/<trialCode>/factorial/<assessmentCode>")
  def analyzeFactorial(trialCode: str, assessmentCode: str) -> Response:
    return _json(workspace.analyzeFactorial(trialCode, assessmentCode))

  @application.get("/api/v1/trials/<trialCode>/factors/<assessmentCode>/<factor>")
  def separateFactorMeans(trialCode: str, assessmentCode: str, factor: str) -> Response:
    return _json(workspace.separateFactorMeans(trialCode, assessmentCode, factor))

  @application.get("/api/v1/trials/<trialCode>/contrasts/<assessmentCode>")
  def estimateContrasts(trialCode: str, assessmentCode: str) -> Response:
    return _json(workspace.estimateContrasts(trialCode, assessmentCode))

  @application.get("/api/v1/trials/<trialCode>/random-blocks/<assessmentCode>")
  def analyzeRandomBlocks(trialCode: str, assessmentCode: str) -> Response:
    return _json(workspace.analyzeRandomBlocks(trialCode, assessmentCode))

  @application.get("/api/v1/trials/<trialCode>/ranks/<assessmentCode>")
  def analyzeRanks(trialCode: str, assessmentCode: str) -> Response:
    return _json(workspace.analyzeRanks(trialCode, assessmentCode))

  @application.get("/api/v1/trials/<trialCode>/values/<assessmentCode>/summary")
  def summarizeValues(trialCode: str, assessmentCode: str) -> Response:
    return _json(workspace.summarizeValues(trialCode, assessmentCode))

  @application.get("/api/v1/qualifications")
  def qualifications() -> Response:
    return _json(workspace.qualifications())

  @application.post("/api/v1/qualifications")
  def qualifyInstallation() -> Response:
    tls = config.service.tls
    return _json(workspace.qualifyInstallation(tls.certificateFile if tls.enabled else None), 201)

  @application.get("/api/v1/master-schedule")
  def masterSchedule() -> Response:
    return _json(workspace.masterSchedule())

  @application.get("/api/v1/trials/<trialCode>/inspections")
  def trialInspections(trialCode: str) -> Response:
    return _json(workspace.inspections(trialCode))

  @application.post("/api/v1/trials/<trialCode>/inspections")
  def recordInspection(trialCode: str) -> Response:
    asked = Inspection.model_validate(json.loads(request.get_data()) | {"trialCode": trialCode})
    return _json(workspace.recordInspection(asked), 201)

  @application.get("/api/v1/batches")
  def batches() -> Response:
    return _json(workspace.batches(request.args.get("product")))

  @application.get("/api/v1/batch-movements")
  def batchMovements() -> Response:
    return _json(workspace.batchMovements(request.args.get("product"), request.args.get("batch"), request.args.get("trial")))

  @application.get("/api/v1/mix-analyses")
  def mixAnalyses() -> Response:
    return _json(workspace.mixAnalyses(request.args.get("product"), request.args.get("batch"), request.args.get("trial")))

  @application.get("/api/v1/archive")
  def archiveIndex() -> Response:
    return _json(workspace.archiveIndex())

  @application.get("/api/v1/trials/<trialCode>/archive")
  def trialInArchive(trialCode: str) -> Response:
    return _json({"trialCode": trialCode, "archived": workspace.archiveOf(trialCode),
                  "removals": workspace.archiveRemovals(trialCode)})

  @application.get("/api/v1/instruments")
  def instruments() -> Response:
    return _json(workspace.instruments())

  @application.get("/api/v1/service-records")
  def serviceRecords() -> Response:
    return _json(workspace.serviceRecords(request.args.get("instrument")))

  @application.get("/api/v1/trials/<trialCode>/count-model/<assessmentCode>")
  def analyzeGeneralized(trialCode: str, assessmentCode: str) -> Response:
    return _json(workspace.analyzeGeneralized(trialCode, assessmentCode))

  @application.get("/api/v1/trials/<trialCode>/dose-response/<assessmentCode>")
  def analyzeDoseResponse(trialCode: str, assessmentCode: str) -> Response:
    asked = request.args.get("model")
    if asked is not None and asked not in (DoseResponse.fourParameters.value, DoseResponse.threeParameters.value):
      raise AnalysisError("model is 'fourParameters' or 'threeParameters'")
    return _json(workspace.analyzeDoseResponse(trialCode, assessmentCode, None if asked is None else DoseResponse(asked)))

  @application.get("/api/v1/trials/<trialCode>/quantal/<assessmentCode>")
  def analyzeQuantal(trialCode: str, assessmentCode: str) -> Response:
    asked = request.args.get("link")
    if asked is not None and asked not in (QuantalLink.probit.value, QuantalLink.logit.value):
      raise AnalysisError("link is 'probit' or 'logit'")
    return _json(workspace.analyzeQuantal(trialCode, assessmentCode, None if asked is None else QuantalLink(asked)))

  @application.get("/api/v1/trials/<trialCode>/spatial/<assessmentCode>")
  def analyzeSpatially(trialCode: str, assessmentCode: str) -> Response:
    asked = request.args.get("method")
    if asked is not None and asked not in (SpatialMethod.nearestNeighbour.value, SpatialMethod.rowAndColumnTrend.value):
      raise AnalysisError("method is 'nearestNeighbour' or 'rowAndColumnTrend'")
    return _json(workspace.analyzeSpatially(trialCode, assessmentCode, None if asked is None else SpatialMethod(asked)))

  @application.get("/api/v1/trials/<trialCode>/field-error/<assessmentCode>")
  def analyzeFieldError(trialCode: str, assessmentCode: str) -> Response:
    return _json(workspace.analyzeFieldError(trialCode, assessmentCode))

  @application.get("/api/v1/trials/<trialCode>/correlations")
  def analyzeCorrelations(trialCode: str) -> Response:
    return _json(workspace.analyzeCorrelations(trialCode))

  @application.get("/api/v1/trials/<trialCode>/over-time/<ratingCode>")
  def analyzeOverTime(trialCode: str, ratingCode: str) -> Response:
    return _json(workspace.analyzeOverTime(trialCode, ratingCode))

  @application.get("/api/v1/trials/<trialCode>/assumptions/<assessmentCode>")
  def assessAssumptions(trialCode: str, assessmentCode: str) -> Response:
    return _json(workspace.assessAssumptions(trialCode, assessmentCode))

  @application.get("/api/v1/replications")
  def planReplications() -> Response:
    """How many replications find a difference; everything is asked in the query."""
    try:
      question = ReplicationQuestion.model_validate({"significanceLevel": workspace.significanceLevel()} | {name: request.args[name] for name in ReplicationQuestion.model_fields if name in request.args})
    except ValidationError as error:
      raise AnalysisError("; ".join(f"{'.'.join(map(str, problem['loc']))}: {problem['msg']}" for problem in error.errors())) from error
    return _json(workspace.planReplications(question))

  @application.get("/api/v1/trials/find")
  def findTrials() -> Response:
    """The trials that answer what is asked: the product, the treatment, the site, the season, the crop, the protocol, the rating or the target."""
    return _json(workspace.findTrials({name: request.args.get(name, "") for name in searchFields}))

  @application.get("/api/v1/across-trials")
  def analyzeAcrossTrials() -> Response:
    """One assessment of the trials named, each as `trial`, analysed together; `environments` is random or fixed."""
    try:
      environments = Environments(request.args.get("environments", Environments.random.value))
    except ValueError as error:
      raise AnalysisError("environments is 'random' or 'fixed'") from error
    return _json(workspace.analyzeAcrossTrials(request.args.getlist("trial"), request.args.get("assessment", ""), environments))

  @application.get("/api/v1/across-trials/stability")
  def stabilityAcrossTrials() -> Response:
    """How each treatment of the trials named answers the environment; `environments` is random or fixed."""
    try:
      environments = Environments(request.args.get("environments", Environments.random.value))
    except ValueError as error:
      raise AnalysisError("environments is 'random' or 'fixed'") from error
    return _json(workspace.stabilityAcrossTrials(request.args.getlist("trial"), request.args.get("assessment", ""), environments))

  @application.get("/api/v1/trials/<trialCode>/report")
  def report(trialCode: str) -> Response:
    """The Markdown report."""
    markdown = workspace.buildReport(trialCode, locale=request.args.get("locale", sourceLocale))
    return Response(markdown, status=200, mimetype="text/markdown; charset=utf-8")

  @application.get("/api/v1/trials/<trialCode>/report.docx")
  def wordReport(trialCode: str) -> Response:
    """The report as a Word file."""
    return Response(workspace.wordReport(trialCode, request.args.get("locale", sourceLocale)), status=200, mimetype=wordContentType)

  @application.get("/api/v1/trials/<trialCode>/hash")
  def contentHash(trialCode: str) -> Response:
    return _json({"trialCode": trialCode, "contentHash": workspace.contentHashFor(trialCode)})

  @application.get("/api/v1/trials/<trialCode>/verify")
  def verify(trialCode: str) -> Response:
    check = workspace.verifyRoundTrip(trialCode)
    return _json(check, 200 if check.matches else 409)

  @application.get("/api/v1/trials/<trialCode>/document")
  def exportDocument(trialCode: str) -> Response:
    with tempfile.TemporaryDirectory() as directory:
      path = str(Path(directory) / "trial.json")
      workspace.exportDocument(trialCode, path)
      body = Path(path).read_text(encoding="utf-8")
    return Response(body, status=200, mimetype=_jsonType)

  @application.get("/api/v1/trials/<trialCode>/bundle")
  def exportBundle(trialCode: str) -> Response:
    return Response(workspace.bundleFor(trialCode), status=200, mimetype="application/zip")

  @application.get("/api/v1/trials/<trialCode>/miappe")
  def miappe(trialCode: str) -> Response:
    return Response(workspace.miappe(trialCode), status=200, mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

  @application.get("/api/v1/trials/<trialCode>/analysis-files")
  def analysisFiles(trialCode: str) -> Response:
    return Response(workspace.analysisFiles(trialCode), status=200, mimetype="application/zip")

  @application.get("/api/v1/trials/<trialCode>/field-book")
  def fieldBookFiles(trialCode: str) -> Response:
    return Response(workspace.fieldBookFiles(trialCode), status=200, mimetype="application/zip")

  registerRegistryRoutes(application, workspace, _json)

  @application.post("/api/v1/bundles")
  def importBundle() -> Response:
    trialCode = workspace.addBundle(request.get_data(), request.args.get("place"))
    return _json({"trialCode": trialCode, "contentHash": workspace.contentHashFor(trialCode),
                  "receivedFiles": len(workspace.receivedFiles(trialCode))}, 201)

  @application.post("/api/v1/documents")
  def importDocument() -> Response:
    with tempfile.TemporaryDirectory() as directory:
      path = Path(directory) / "trial.json"
      path.write_bytes(request.get_data())
      trialCode = workspace.importDocument(str(path), request.args.get("place"))
    return _json({"trialCode": trialCode, "contentHash": workspace.contentHashFor(trialCode)}, 201)


def _body() -> dict:
  """The request's JSON body; fails loud rather than silently treating it as empty."""
  data = request.get_data()
  if not data:
    raise StoreError("request body is empty; expected a JSON trial package")
  try:
    return json.loads(data)
  except json.JSONDecodeError as error:
    raise StoreError(f"request body is not valid JSON: {error}") from error


def _requestBody() -> bytes:
  data = request.get_data()
  if not data:
    raise ObservationImportError("request body is empty; expected CSV observation data")
  return data
