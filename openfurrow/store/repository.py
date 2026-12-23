# SPDX-License-Identifier: Apache-2.0
"""Reading and writing trials to the canonical store."""

from __future__ import annotations

import json
import threading
import uuid
from collections import OrderedDict
from collections.abc import Callable, Sequence
from contextlib import contextmanager
from typing import Any, Iterator

from sqlalchemy import delete, event, func, inspect, select, tuple_, update
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, selectinload

from openfurrow.store.database import (
  ApplicationRow,
  AssessmentRow,
  CheckPlotRow,
  FactorLevelRow,
  FactorRow,
  RatingRow,
  ObservationRow,
  SettingValueRow,
  RoleAssignmentRow,
  PlotRow,
  PlantingRow,
  PlotDimensionsRow,
  SiteRow,
  SoilRow,
  TrialNotFoundError,
  StoreError,
  ContrastRow,
  TargetRow,
  TreatmentLineRow,
  TreatmentRow,
  TrialRow,
  WeatherRow,
  changeRows,
  insertRows,
)
from openfurrow.store.deviations import loadDeviations
from openfurrow.schema.ontology import Ontology, OntologyTerm
from openfurrow.store.plotNotes import loadPlotNotes
from openfurrow.store.samples import loadSamples, loadSubmissions
from openfurrow.schema.application import Application, SoilMoisture
from openfurrow.schema.assessment import (
  AssessmentDataType,
  Assessment,
  Efficacy,
  EfficacyMethod,
  Subsamples,
  SubsampleRule,
  UntreatedCheck,
  MeasurementKind,
  Rating,
  Transform,
  Whole,
)
from openfurrow.schema.calculation import Calculation
from openfurrow.schema.contrast import Contrast
from openfurrow.schema.document import TrialDocument, canonicalBytes, canonicalText
from openfurrow.schema.factor import Factor, FactorLevel
from openfurrow.schema.layout import CheckPlot, PlotAssignment, TrialLayout
from openfurrow.schema.observation import Observation
from openfurrow.schema.quantity import Quantity
from openfurrow.schema.site import PlotDimensions, Setting, SiteDetails
from openfurrow.schema.target import Target, TargetKind
from openfurrow.schema.trialConditions import Planting, Soil, WeatherRecord
from openfurrow.schema.treatment import (
  ActiveSubstance,
  ProductKind,
  RateBasis,
  Treatment,
  TreatmentLine,
  TreatmentRole,
)
from openfurrow.schema.trialPackage import (
  CheckArrangement,
  DesignSpecification,
  DesignType,
  FieldMap,
  Knowledge,
  ProtocolReference,
  RandomizationMethod,
  TrialMetadata,
  TrialPackage,
  Walking,
)


class TrialExistsError(StoreError):
  """The trial (or observation) being written is already present."""


@contextmanager
def sessionScope(engine: Engine) -> Iterator[Session]:
  """A transactional session: commit on success, roll back on error, always close."""
  session = Session(engine)
  try:
    yield session
    session.commit()
  except Exception:
    session.rollback()
    raise
  finally:
    session.close()


def savePackage(
  session: Session, package: TrialPackage, layout: list[PlotAssignment], checkPlots: list[CheckPlot],
  placePath: str | None,
) -> None:
  """Persist a trial package with its layout and check plots, in its place."""
  trialCode = package.trial.trialCode
  if session.get(TrialRow, trialCode) is not None:
    raise TrialExistsError(f"trial '{trialCode}' already exists; delete it first to replace it")
  from openfurrow.store.hierarchy import trialPlaceID

  trial = TrialRow(trialCode=trialCode, placeID=trialPlaceID(session, placePath), **_trialColumns(package))
  _fillPackage(trial, package)
  trial.recordMark = uuid.uuid4().hex
  session.add(trial)
  session.flush()
  _fillLayout(session, trial, layout, checkPlots)


def _trialColumns(package: TrialPackage) -> dict:
  """What the trial's own row holds of a package: its metadata and its design."""
  return {
    "title": package.trial.title,
    "crop": package.trial.crop,
    "season": package.trial.season,
    "site": package.trial.site,
    "objective": package.trial.objective,
    "investigator": package.trial.investigator,
    "organization": package.trial.organization,
    "year": package.trial.year,
    "assessmentKnowledge": package.trial.assessmentKnowledge.value,
    "protocolCode": None if package.trial.protocol is None else package.trial.protocol.protocolCode,
    "protocolVersion": None if package.trial.protocol is None else package.trial.protocol.version,
    "schemaVersion": package.schemaVersion,
    "designType": package.design.designType.value,
    "incompleteBlocks": package.design.incompleteBlocks,
    "rowsInReplicate": package.design.rowsInReplicate,
    "replicatedEntries": package.design.replicatedEntries,
    "replications": package.design.replications,
    "randomizationMethod": package.design.randomizationMethod.value,
    "randomizationSeed": package.design.randomizationSeed,
    "firstBlockInTreatmentOrder": package.design.firstBlockInTreatmentOrder,
    "checkArrangement": package.design.checkArrangement.value,
    "mainPlotFactor": package.design.mainPlotFactor,
    "subPlotFactor": package.design.subPlotFactor,
    "plotsAcross": None if package.design.fieldMap is None else package.design.fieldMap.plotsAcross,
    "walking": None if package.design.fieldMap is None else package.design.fieldMap.walking.value,
  }


def _listText(held: list) -> str | None:
  """A list of a record's parts as JSON, or nothing for an empty one."""
  return json.dumps([one.model_dump(mode="json") for one in held]) if held else None


def _fillLayout(session: Session, trial: TrialRow, layout: list[PlotAssignment], checkPlots: list[CheckPlot]) -> None:
  """The plots of a trial as rows; a layout of thousands costs more as objects of the session than the rows are worth."""
  trialCode = trial.trialCode
  insertRows(session, CheckPlotRow, [{
    "trialCode": trialCode, "plotNumber": check.plotNumber, "block": check.block,
    "pairedPlots": json.dumps(check.pairedPlots), "fieldRow": check.row, "fieldColumn": check.column,
  } for check in checkPlots])
  insertRows(session, PlotRow, [{
    "trialCode": trialCode, "plotNumber": plot.plotNumber, "block": plot.block, "positionInBlock": plot.positionInBlock,
    "mainPlot": plot.mainPlot, "incompleteBlock": plot.incompleteBlock, "treatmentCode": plot.treatmentCode,
    "fieldRow": plot.row, "fieldColumn": plot.column,
  } for plot in layout])
  session.expire(trial, ["plots", "checkPlots"])


def _fillPackage(trial: TrialRow, package: TrialPackage) -> None:
  """The rows a package's parts are kept in, beside the trial's own row."""
  trialCode = trial.trialCode
  for ordinal, treatment in enumerate(package.treatments):
    trial.treatments.append(TreatmentRow(
      trialCode=trialCode,
      treatmentCode=treatment.treatmentCode,
      ordinal=ordinal,
      name=treatment.name,
      role=treatment.role.value if treatment.role is not None else None,
      factorLevels=json.dumps(treatment.factorLevels),
    ))
    for lineOrdinal, line in enumerate(treatment.lines):
      trial.treatmentLines.append(TreatmentLineRow(
        trialCode=trialCode,
        treatmentCode=treatment.treatmentCode,
        ordinal=lineOrdinal,
        product=line.product,
        kind=line.kind.value if line.kind is not None else None,
        formulationType=line.formulationType,
        activeSubstances=json.dumps([substance.model_dump(mode="json") for substance in line.activeSubstances]),
        rateValue=line.rate.value,
        rateUnit=line.rate.unit,
        rateBasis=line.rateBasis.value,
        applicationCodes=json.dumps(line.applicationCodes),
      ))
  for ordinal, application in enumerate(package.applications):
    pressureValue, pressureUnit = _valueAndUnit(application.pressure)
    travelSpeedValue, travelSpeedUnit = _valueAndUnit(application.travelSpeed)
    sprayVolumeValue, sprayVolumeUnit = _valueAndUnit(application.sprayVolume)
    airTemperatureValue, airTemperatureUnit = _valueAndUnit(application.airTemperature)
    windSpeedValue, windSpeedUnit = _valueAndUnit(application.windSpeed)
    trial.applications.append(ApplicationRow(
      trialCode=trialCode,
      applicationCode=application.applicationCode,
      ordinal=ordinal,
      timing=application.timing,
      date=application.date,
      time=application.time,
      method=application.method,
      placement=application.placement,
      equipment=application.equipment,
      nozzle=application.nozzle,
      pressureValue=pressureValue,
      pressureUnit=pressureUnit,
      sprayQuality=application.sprayQuality,
      travelSpeedValue=travelSpeedValue,
      travelSpeedUnit=travelSpeedUnit,
      sprayVolumeValue=sprayVolumeValue,
      sprayVolumeUnit=sprayVolumeUnit,
      cropStage=application.cropStage,
      targetStage=application.targetStage,
      airTemperatureValue=airTemperatureValue,
      airTemperatureUnit=airTemperatureUnit,
      relativeHumidity=application.relativeHumidity,
      windSpeedValue=windSpeedValue,
      windSpeedUnit=windSpeedUnit,
      cloudCover=application.cloudCover,
      soilMoisture=application.soilMoisture.value if application.soilMoisture is not None else None,
      actualDoses=_listText(application.actualDoses),
      mix=_listText(application.mix),
      instrumentCode=application.instrumentCode,
      notes=application.notes,
    ))
  if package.siteDetails is not None:
    site = package.siteDetails
    trial.siteDetails = SiteRow(
      trialCode=trialCode,
      address=site.address,
      country=site.country,
      latitude=site.latitude,
      longitude=site.longitude,
      elevationValue=None if site.elevation is None else site.elevation.value,
      elevationUnit=None if site.elevation is None else site.elevation.unit,
      setting=None if site.setting is None else site.setting.value,
      exposure=site.exposure,
      slope=site.slope,
    )
  if package.design.plotDimensions is not None:
    dimensions = package.design.plotDimensions
    trial.plotDimensions = PlotDimensionsRow(
      trialCode=trialCode,
      grossLengthValue=None if dimensions.grossLength is None else dimensions.grossLength.value,
      grossLengthUnit=None if dimensions.grossLength is None else dimensions.grossLength.unit,
      grossWidthValue=None if dimensions.grossWidth is None else dimensions.grossWidth.value,
      grossWidthUnit=None if dimensions.grossWidth is None else dimensions.grossWidth.unit,
      netLengthValue=None if dimensions.netLength is None else dimensions.netLength.value,
      netLengthUnit=None if dimensions.netLength is None else dimensions.netLength.unit,
      netWidthValue=None if dimensions.netWidth is None else dimensions.netWidth.value,
      netWidthUnit=None if dimensions.netWidth is None else dimensions.netWidth.unit,
      alleyWidthValue=None if dimensions.alleyWidth is None else dimensions.alleyWidth.value,
      alleyWidthUnit=None if dimensions.alleyWidth is None else dimensions.alleyWidth.unit,
      notes=dimensions.notes,
    )
  if package.planting is not None:
    planting = package.planting
    trial.planting = PlantingRow(
      trialCode=trialCode,
      cultivar=planting.cultivar,
      cropEPPOCode=planting.cropEPPOCode,
      sowingDate=planting.sowingDate,
      seedingRateValue=None if planting.seedingRate is None else planting.seedingRate.value,
      seedingRateUnit=None if planting.seedingRate is None else planting.seedingRate.unit,
      plantDensityValue=None if planting.plantDensity is None else planting.plantDensity.value,
      plantDensityUnit=None if planting.plantDensity is None else planting.plantDensity.unit,
      rowSpacingValue=None if planting.rowSpacing is None else planting.rowSpacing.value,
      rowSpacingUnit=None if planting.rowSpacing is None else planting.rowSpacing.unit,
      inRowSpacingValue=None if planting.inRowSpacing is None else planting.inRowSpacing.value,
      inRowSpacingUnit=None if planting.inRowSpacing is None else planting.inRowSpacing.unit,
      sowingDepthValue=None if planting.sowingDepth is None else planting.sowingDepth.value,
      sowingDepthUnit=None if planting.sowingDepth is None else planting.sowingDepth.unit,
      emergenceDate=planting.emergenceDate,
      precedingCrop=planting.precedingCrop,
      tillage=planting.tillage,
      trainingSystem=planting.trainingSystem,
      rootstock=planting.rootstock,
      plantedYear=planting.plantedYear,
      notes=planting.notes,
    )
  if package.soil is not None:
    soil = package.soil
    trial.soil = SoilRow(
      trialCode=trialCode,
      soilType=soil.soilType,
      texture=soil.texture,
      pH=soil.pH,
      pHMethod=soil.pHMethod,
      organicMatter=soil.organicMatter,
      seedbedQuality=soil.seedbedQuality,
      fertilizerRegime=soil.fertilizerRegime,
      layers=_listText(soil.layers),
      notes=soil.notes,
    )
  trial.weather.extend(_weatherRows(trialCode, package.weather))
  for ordinal, factor in enumerate(package.factors):
    trial.factors.append(FactorRow(
      trialCode=trialCode, factorCode=factor.factorCode, ordinal=ordinal, name=factor.name,
    ))
    for levelOrdinal, level in enumerate(factor.levels):
      trial.factorLevels.append(FactorLevelRow(
        trialCode=trialCode, factorCode=factor.factorCode, levelCode=level.levelCode,
        ordinal=levelOrdinal, name=level.name,
      ))
  for ordinal, target in enumerate(package.targets):
    trial.targets.append(TargetRow(
      trialCode=trialCode,
      targetCode=target.targetCode,
      ordinal=ordinal,
      name=target.name,
      kind=target.kind.value,
      scientificName=target.scientificName,
      eppoCode=target.eppoCode,
    ))
  for ordinal, contrast in enumerate(package.contrasts):
    trial.contrasts.append(ContrastRow(
      trialCode=trialCode, contrastCode=contrast.contrastCode, ordinal=ordinal, name=contrast.name,
      terms=json.dumps([term.model_dump(mode="json") for term in contrast.terms]),
    ))
  for ordinal, rating in enumerate(package.ratings):
    trial.ratings.append(RatingRow(
      trialCode=trialCode,
      ratingCode=rating.ratingCode,
      ordinal=ordinal,
      name=rating.name,
      ratingType=rating.ratingType,
      partRated=rating.partRated,
      method=rating.method,
      targetCode=rating.targetCode,
      dataType=rating.dataType.value,
      unit=rating.unit,
      minValue=rating.minValue,
      maxValue=rating.maxValue,
      scoreMeanings=json.dumps(rating.scoreMeanings) if rating.scoreMeanings is not None else None,
      allowedValues=json.dumps(rating.allowedValues) if rating.allowedValues is not None else None,
      measurementKind=rating.measurementKind.value,
      termOntology=None if rating.term is None else rating.term.ontology.value,
      termIdentifier=None if rating.term is None else rating.term.identifier,
      termLabel=None if rating.term is None else rating.term.label,
      termRelease=None if rating.term is None else rating.term.release,
      transform=rating.transform.value,
      transformOffset=rating.transformOffset,
    ))
  for ordinal, assessment in enumerate(package.assessments):
    sampleSizeValue, sampleSizeUnit = _valueAndUnit(assessment.sampleSize)
    trial.assessments.append(AssessmentRow(
      trialCode=trialCode,
      assessmentCode=assessment.assessmentCode,
      ordinal=ordinal,
      ratingCode=assessment.ratingCode,
      timing=assessment.timing,
      date=assessment.date,
      cropStage=assessment.cropStage,
      targetStage=assessment.targetStage,
      timedFromApplicationCode=assessment.timedFromApplicationCode,
      assessedBy=assessment.assessedBy,
      sampleSizeValue=sampleSizeValue,
      sampleSizeUnit=sampleSizeUnit,
      notes=assessment.notes,
      efficacyMethod=None if assessment.efficacy is None else assessment.efficacy.method.value,
      efficacyBaselineAssessmentCode=None if assessment.efficacy is None else assessment.efficacy.baselineAssessmentCode,
      untreatedCheck=assessment.untreatedCheck.value,
      analysed=assessment.analysed,
      subsampleCount=None if assessment.subsamples is None else assessment.subsamples.count,
      subsampleRule=None if assessment.subsamples is None else assessment.subsamples.rule.value,
      instrumentCode=assessment.instrumentCode,
      calculation=None if assessment.calculation is None else assessment.calculation.model_dump_json(exclude_none=True),
      outOfNumber=None if assessment.outOf is None else assessment.outOf.number,
      outOfAssessmentCode=None if assessment.outOf is None else assessment.outOf.assessmentCode,
    ))


_packageLists = ("treatments", "treatmentLines", "applications", "weather", "factors", "factorLevels", "targets",
                 "ratings", "assessments", "contrasts")
_packageBlocks = ("siteDetails", "plotDimensions", "planting", "soil")


def replacePackage(session: Session, package: TrialPackage) -> None:
  """Replace a stored trial's package with another of the same trial; its plots, values, place and files stay."""
  trial = session.get(TrialRow, package.trial.trialCode)
  if trial is None:
    raise TrialNotFoundError(f"trial '{package.trial.trialCode}' not found")
  for name in _packageLists:
    getattr(trial, name).clear()
  for name in _packageBlocks:
    setattr(trial, name, None)
  session.flush()
  for column, value in _trialColumns(package).items():
    setattr(trial, column, value)
  _fillPackage(trial, package)
  trial.recordMark = uuid.uuid4().hex
  session.flush()


def replaceLayout(session: Session, trialCode: str, layout: list[PlotAssignment], checkPlots: list[CheckPlot]) -> None:
  """Replace a stored trial's plots and check plots."""
  trial = session.get(TrialRow, trialCode)
  if trial is None:
    raise TrialNotFoundError(f"trial '{trialCode}' not found")
  for table in (PlotRow, CheckPlotRow):
    session.execute(delete(table).where(table.trialCode == trialCode))
  session.expire(trial, ["plots", "checkPlots"])
  _fillLayout(session, trial, layout, checkPlots)
  trial.recordMark = uuid.uuid4().hex
  session.flush()


class _Remembered:
  """The packages and layouts read last, by the mark their trial's record had then. What is given out is shared: change a copy, never the thing itself."""

  def __init__(self, most: int) -> None:
    self._most, self._held, self._lock = most, OrderedDict(), threading.Lock()

  def get(self, kind: str, mark: str | None, read: Callable[[], Any]) -> Any:
    if mark is None:
      return read()
    with self._lock:
      if (kind, mark) in self._held:
        self._held.move_to_end((kind, mark))
        return self._held[(kind, mark)]
    found = read()
    with self._lock:
      self._held[(kind, mark)] = found
      while len(self._held) > self._most:
        self._held.popitem(last=False)
    return found

  def held(self, kind: str, mark: str | None) -> Any:
    """What is in memory for this mark, or None; nothing is read and nothing is kept."""
    if mark is None:
      return None
    with self._lock:
      return self._held.get((kind, mark))

  def forget(self) -> None:
    with self._lock:
      self._held.clear()


_remembered = _Remembered(300)


def recordMarkOf(session: Session, trialCode: str) -> str:
  """The mark a trial's record has now, drawn afresh whenever the package or the layout is written.

  A trial stored before the mark was kept has none until it is next written, and answers with nothing at all rather
  than with a mark nobody can match.
  """
  found = session.execute(select(TrialRow.recordMark).where(TrialRow.trialCode == trialCode)).one_or_none()
  if found is None:
    raise TrialNotFoundError(f"trial '{trialCode}' not found")
  return found[0] or ""


def takeWriteLock(session: Session, trialCode: str) -> None:
  """Make this transaction the writer of a trial before it reads what it is about to add to.

  Two people recording a note or a deviation at the same moment would both read the trial's notes, both see the same
  next number, and one would lose its write. Writing to the trial's own row first, before anything is read, takes the
  lock: SQLite's on the store, PostgreSQL's on that row, and in both the second writer waits for the first instead of
  reading beside it. The row is written as it stands, so nothing about the trial changes and no cache of it is stale.

  It must be the transaction's first write, and SQLite must still be left to open its transaction on the first write
  rather than on the first read: a transaction that begins by reading and then asks to write is refused at once, with
  no wait, because SQLite will not let two readers both think they may become the writer.
  """
  session.execute(update(TrialRow).where(TrialRow.trialCode == trialCode).values(recordMark=TrialRow.recordMark))


def readAgain() -> None:
  """Take every trial's record from the store the next time, not from memory: before checking it, or once rows were changed by hand."""
  _remembered.forget()


def _trialRow(session: Session, trialCode: str) -> TrialRow:
  trial = session.get(TrialRow, trialCode)
  if trial is None:
    raise TrialNotFoundError(f"trial '{trialCode}' not found")
  return trial


def loadPackage(session: Session, trialCode: str) -> TrialPackage:
  """A trial's package."""
  trial = _trialRow(session, trialCode)
  return _remembered.get("package", trial.recordMark, lambda: _packageOf(trial))


# SQLite takes at most 999 values in one IN, and a query of that many is slower to compile than it is worth.
_atATime = 200
_packageParts = ("siteDetails", "plotDimensions", "planting", "soil", "weather", "factors", "factorLevels", "targets", "treatments",
                 "treatmentLines", "applications", "ratings", "assessments", "contrasts", "checkPlots", "plots")


def loadPackages(session: Session, trialCodes: Sequence[str]) -> dict[str, TrialPackage]:
  """The packages of many trials, read in one query for each part rather than fifteen for each trial, and none at all for one already read."""
  wanted = [code for code in trialCodes if code]
  if not wanted:
    return {}
  marks: dict[str, int] = {}
  for chunk in range(0, len(wanted), _atATime):
    marks |= dict(session.execute(
      select(TrialRow.trialCode, TrialRow.recordMark).where(TrialRow.trialCode.in_(wanted[chunk:chunk + _atATime]))
    ).all())
  for code in wanted:
    if code not in marks:
      raise TrialNotFoundError(f"trial '{code}' not found")
  found: dict[str, TrialPackage] = {}
  asking = []
  for code in wanted:
    held = _remembered.held("package", marks[code])
    if held is None:
      asking.append(code)
    else:
      found[code] = held
  for chunk in range(0, len(asking), _atATime):
    rows = session.execute(
      select(TrialRow).where(TrialRow.trialCode.in_(asking[chunk:chunk + _atATime]))
      .options(*[selectinload(getattr(TrialRow, part)) for part in _packageParts])
    ).scalars().all()
    for trial in rows:
      found[trial.trialCode] = _remembered.get("package", trial.recordMark, lambda trial=trial: _packageOf(trial))
  return {code: found[code] for code in wanted}


def _packageOf(trial: TrialRow) -> TrialPackage:

  linesByTreatment: dict[str, list[TreatmentLine]] = {}
  for row in sorted(trial.treatmentLines, key=lambda row: (row.treatmentCode, row.ordinal)):
    linesByTreatment.setdefault(row.treatmentCode, []).append(_lineFrom(row))
  orphaned = sorted(set(linesByTreatment) - {row.treatmentCode for row in trial.treatments})
  if orphaned:
    raise StoreError(
      f"trial '{trial.trialCode}' holds product lines for treatment(s) {orphaned} it does not have"
    )
  treatments = [
    Treatment(
      treatmentCode=row.treatmentCode,
      name=row.name,
      role=TreatmentRole(row.role) if row.role is not None else None,
      factorLevels=json.loads(row.factorLevels),
      lines=linesByTreatment.get(row.treatmentCode, []),
    )
    for row in sorted(trial.treatments, key=lambda row: row.ordinal)
  ]
  applications = [
    _applicationFrom(row) for row in sorted(trial.applications, key=lambda row: row.ordinal)
  ]
  assessments = [
    Assessment(
      assessmentCode=row.assessmentCode,
      ratingCode=row.ratingCode,
      timing=row.timing,
      date=row.date,
      cropStage=row.cropStage,
      targetStage=row.targetStage,
      timedFromApplicationCode=row.timedFromApplicationCode,
      assessedBy=row.assessedBy,
      sampleSize=_quantity(row.sampleSizeValue, row.sampleSizeUnit),
      notes=row.notes,
      efficacy=None if row.efficacyMethod is None else Efficacy(
        method=EfficacyMethod(row.efficacyMethod), baselineAssessmentCode=row.efficacyBaselineAssessmentCode,
      ),
      untreatedCheck=UntreatedCheck(row.untreatedCheck),
      analysed=row.analysed,
      subsamples=None if row.subsampleCount is None else Subsamples(
        count=row.subsampleCount, rule=SubsampleRule(row.subsampleRule),
      ),
      calculation=None if row.calculation is None else Calculation.model_validate_json(row.calculation),
      outOf=None if row.outOfNumber is None and row.outOfAssessmentCode is None else Whole(number=row.outOfNumber, assessmentCode=row.outOfAssessmentCode),
      instrumentCode=row.instrumentCode,
    )
    for row in sorted(trial.assessments, key=lambda row: row.ordinal)
  ]
  siteDetails = None
  if trial.siteDetails is not None:
    row = trial.siteDetails
    siteDetails = SiteDetails(
      address=row.address,
      country=row.country,
      latitude=row.latitude,
      longitude=row.longitude,
      elevation=_quantity(row.elevationValue, row.elevationUnit),
      setting=None if row.setting is None else Setting(row.setting),
      exposure=row.exposure,
      slope=row.slope,
    )
  plotDimensions = None
  if trial.plotDimensions is not None:
    row = trial.plotDimensions
    plotDimensions = PlotDimensions(
      grossLength=_quantity(row.grossLengthValue, row.grossLengthUnit),
      grossWidth=_quantity(row.grossWidthValue, row.grossWidthUnit),
      netLength=_quantity(row.netLengthValue, row.netLengthUnit),
      netWidth=_quantity(row.netWidthValue, row.netWidthUnit),
      alleyWidth=_quantity(row.alleyWidthValue, row.alleyWidthUnit),
      notes=row.notes,
    )
  planting = None
  if trial.planting is not None:
    row = trial.planting
    planting = Planting(
      cultivar=row.cultivar,
      cropEPPOCode=row.cropEPPOCode,
      sowingDate=row.sowingDate,
      seedingRate=_quantity(row.seedingRateValue, row.seedingRateUnit),
      plantDensity=_quantity(row.plantDensityValue, row.plantDensityUnit),
      rowSpacing=_quantity(row.rowSpacingValue, row.rowSpacingUnit),
      inRowSpacing=_quantity(row.inRowSpacingValue, row.inRowSpacingUnit),
      sowingDepth=_quantity(row.sowingDepthValue, row.sowingDepthUnit),
      emergenceDate=row.emergenceDate,
      precedingCrop=row.precedingCrop,
      tillage=row.tillage,
      trainingSystem=row.trainingSystem,
      rootstock=row.rootstock,
      plantedYear=row.plantedYear,
      notes=row.notes,
    )
  soil = None
  if trial.soil is not None:
    row = trial.soil
    soil = Soil(
      soilType=row.soilType,
      texture=row.texture,
      pH=row.pH,
      pHMethod=row.pHMethod,
      organicMatter=row.organicMatter,
      seedbedQuality=row.seedbedQuality,
      fertilizerRegime=row.fertilizerRegime,
      layers=json.loads(row.layers) if row.layers is not None else [],
      notes=row.notes,
    )
  weather = [
    WeatherRecord(
      date=row.date,
      rainfall=_quantity(row.rainfallValue, row.rainfallUnit),
      irrigation=_quantity(row.irrigationValue, row.irrigationUnit),
      minimumTemperature=_quantity(row.minimumTemperatureValue, row.minimumTemperatureUnit),
      maximumTemperature=_quantity(row.maximumTemperatureValue, row.maximumTemperatureUnit),
      notes=row.notes,
    )
    for row in sorted(trial.weather, key=lambda row: row.date)
  ]
  levelsByFactor: dict[str, list[FactorLevel]] = {}
  for row in sorted(trial.factorLevels, key=lambda row: (row.factorCode, row.ordinal)):
    levelsByFactor.setdefault(row.factorCode, []).append(FactorLevel(levelCode=row.levelCode, name=row.name))
  factors = [
    Factor(factorCode=row.factorCode, name=row.name, levels=levelsByFactor[row.factorCode])
    for row in sorted(trial.factors, key=lambda row: row.ordinal)
  ]
  targets = [
    Target(
      targetCode=row.targetCode,
      name=row.name,
      kind=TargetKind(row.kind),
      scientificName=row.scientificName,
      eppoCode=row.eppoCode,
    )
    for row in sorted(trial.targets, key=lambda row: row.ordinal)
  ]
  ratings = [
    Rating(
      ratingCode=row.ratingCode,
      name=row.name,
      ratingType=row.ratingType,
      partRated=row.partRated,
      method=row.method,
      targetCode=row.targetCode,
      dataType=AssessmentDataType(row.dataType),
      unit=row.unit,
      minValue=row.minValue,
      maxValue=row.maxValue,
      scoreMeanings=json.loads(row.scoreMeanings) if row.scoreMeanings is not None else None,
      allowedValues=json.loads(row.allowedValues) if row.allowedValues is not None else None,
      measurementKind=MeasurementKind(row.measurementKind),
      term=None if row.termIdentifier is None else OntologyTerm(
        ontology=Ontology(row.termOntology), identifier=row.termIdentifier, label=row.termLabel, release=row.termRelease),
      transform=Transform(row.transform),
      transformOffset=row.transformOffset,
    )
    for row in sorted(trial.ratings, key=lambda row: row.ordinal)
  ]
  contrasts = [Contrast(contrastCode=row.contrastCode, name=row.name, terms=json.loads(row.terms))
               for row in sorted(trial.contrasts, key=lambda row: row.ordinal)]
  return TrialPackage(
    schemaVersion=trial.schemaVersion,
    trial=TrialMetadata(
      trialCode=trial.trialCode,
      title=trial.title,
      crop=trial.crop,
      season=trial.season,
      site=trial.site,
      objective=trial.objective,
      investigator=trial.investigator,
      organization=trial.organization,
      year=trial.year,
      assessmentKnowledge=Knowledge(trial.assessmentKnowledge),
      protocol=None if trial.protocolCode is None else ProtocolReference(protocolCode=trial.protocolCode, version=trial.protocolVersion),
    ),
    siteDetails=siteDetails,
    targets=targets,
    contrasts=contrasts,
    factors=factors,
    planting=planting,
    soil=soil,
    weather=weather,
    design=DesignSpecification(
      designType=DesignType(trial.designType),
      incompleteBlocks=trial.incompleteBlocks,
      rowsInReplicate=trial.rowsInReplicate,
      replicatedEntries=trial.replicatedEntries,
      replications=trial.replications,
      randomizationMethod=RandomizationMethod(trial.randomizationMethod),
      randomizationSeed=trial.randomizationSeed,
      firstBlockInTreatmentOrder=trial.firstBlockInTreatmentOrder,
      checkArrangement=CheckArrangement(trial.checkArrangement),
      mainPlotFactor=trial.mainPlotFactor,
      subPlotFactor=trial.subPlotFactor,
      plotDimensions=plotDimensions,
      fieldMap=None if trial.plotsAcross is None else FieldMap(plotsAcross=trial.plotsAcross, walking=Walking(trial.walking)),
    ),
    treatments=treatments,
    applications=applications,
    ratings=ratings,
    assessments=assessments,
  )


def loadLayout(session: Session, trialCode: str) -> list[PlotAssignment]:
  """Load a trial's plots, ordered by plot number."""
  return list(_remembered.get("plots", _trialRow(session, trialCode).recordMark, lambda: _plotsOf(session, trialCode)))


def _plotsOf(session: Session, trialCode: str) -> list[PlotAssignment]:
  rows = session.execute(
    select(PlotRow).where(PlotRow.trialCode == trialCode).order_by(PlotRow.plotNumber)
  ).scalars().all()
  return [
    PlotAssignment(
      plotNumber=row.plotNumber,
      block=row.block,
      positionInBlock=row.positionInBlock,
      mainPlot=row.mainPlot,
      incompleteBlock=row.incompleteBlock,
      treatmentCode=row.treatmentCode,
      row=row.fieldRow,
      column=row.fieldColumn,
    )
    for row in rows
  ]


def loadCheckPlots(session: Session, trialCode: str) -> list[CheckPlot]:
  """The stored check plots of a trial, by plot number."""
  trial = _trialRow(session, trialCode)
  return list(_remembered.get("checkPlots", trial.recordMark, lambda: [
    CheckPlot(plotNumber=row.plotNumber, block=row.block, pairedPlots=json.loads(row.pairedPlots), row=row.fieldRow, column=row.fieldColumn)
    for row in sorted(trial.checkPlots, key=lambda row: row.plotNumber)]))


def _observationRows(session: Session, trialCode: str, observations: list[Observation],
                     removed: list[tuple[int, str, int | None]] = []) -> dict[tuple[int, str, int], Observation]:
  """The values a trial holds of the assessments named, by plot, assessment and subsample, read in one query for each assessment."""
  assessments = {one.assessmentCode for one in observations} | {assessmentCode for _, assessmentCode, _ in removed}
  if not assessments:
    return {}
  rows = session.execute(select(
    ObservationRow.plotNumber, ObservationRow.assessmentCode, ObservationRow.subsample, ObservationRow.numericValue,
    ObservationRow.textValue, ObservationRow.outOfRangeConfirmed, ObservationRow.notAvailable,
  ).where(ObservationRow.trialCode == trialCode, ObservationRow.assessmentCode.in_(sorted(assessments)))).all()
  return {(row.plotNumber, row.assessmentCode, row.subsample): Observation(
    plotNumber=row.plotNumber, assessmentCode=row.assessmentCode, value=_joinValue(row.numericValue, row.textValue),
    subsample=row.subsample or None, outOfRangeConfirmed=row.outOfRangeConfirmed, notAvailable=row.notAvailable) for row in rows}


def saveObservations(session: Session, trialCode: str, observations: list[Observation]) -> None:
  """Persist observations for an existing trial."""
  if session.get(TrialRow, trialCode) is None:
    raise TrialNotFoundError(f"trial '{trialCode}' not found; save the package first")
  held = _observationRows(session, trialCode, observations)
  for observation in observations:
    if (observation.plotNumber, observation.assessmentCode, observation.subsample or 0) in held:
      raise TrialExistsError(
        f"observation already exists for plot {observation.plotNumber}, "
        f"assessment '{observation.assessmentCode}' subsample {observation.subsample} in trial '{trialCode}'"
      )
  insertRows(session, ObservationRow, [_observationValues(trialCode, observation) for observation in observations])
  if observations and session.info.get(_byItsValues) != trialCode:
    # Rows written this way are not in the session, which is what tells it a trial is to be weighed again.
    session.info.setdefault(_toWeigh, set()).add(trialCode)
  session.flush()


def _observationValues(trialCode: str, observation: Observation) -> dict:
  numericValue, textValue = _splitValue(observation.value)
  return {
    "trialCode": trialCode, "plotNumber": observation.plotNumber, "assessmentCode": observation.assessmentCode,
    "subsample": observation.subsample or 0, "numericValue": numericValue, "textValue": textValue,
    "outOfRangeConfirmed": observation.outOfRangeConfirmed, "notAvailable": observation.notAvailable,
  }


def valueCounts(session: Session, trialCode: str) -> dict[str, int]:
  """How many values each assessment of a trial holds; one without any is not in it."""
  counted = select(ObservationRow.assessmentCode, func.count()).where(ObservationRow.trialCode == trialCode).group_by(ObservationRow.assessmentCode)
  return {code: count for code, count in session.execute(counted.order_by(ObservationRow.assessmentCode))}


def loadObservations(session: Session, trialCode: str, assessmentCode: str | None = None, plotNumbers: set[int] | None = None) -> list[Observation]:
  """Load observations for a trial, or for one assessment of it, or for some plots of that, ordered by plot then assessment."""
  if session.get(TrialRow, trialCode) is None:
    raise TrialNotFoundError(f"trial '{trialCode}' not found")
  chosen = select(
    ObservationRow.plotNumber, ObservationRow.assessmentCode, ObservationRow.subsample, ObservationRow.numericValue, ObservationRow.textValue,
    ObservationRow.outOfRangeConfirmed, ObservationRow.notAvailable,
  ).where(ObservationRow.trialCode == trialCode)
  if assessmentCode is not None:
    chosen = chosen.where(ObservationRow.assessmentCode == assessmentCode)
  if plotNumbers is not None:
    chosen = chosen.where(ObservationRow.plotNumber.in_(plotNumbers))
  rows = session.execute(chosen.order_by(ObservationRow.plotNumber, ObservationRow.assessmentCode, ObservationRow.subsample)).all()
  return [
    Observation(
      plotNumber=row.plotNumber,
      assessmentCode=row.assessmentCode,
      value=_joinValue(row.numericValue, row.textValue),
      subsample=row.subsample or None,
      outOfRangeConfirmed=row.outOfRangeConfirmed,
      notAvailable=row.notAvailable,
    )
    for row in rows
  ]


def changeObservations(
  session: Session, trialCode: str, observations: list[Observation], removed: list[tuple[int, str, int | None]],
) -> None:
  """Write each value given over the one its plot has, and take out each one removed."""
  # What a trial weighs changes by the values that change: weighing the whole trial for each value of a rater would hold everyone up.
  held = session.scalar(select(func.count()).select_from(ObservationRow).where(ObservationRow.trialCode == trialCode))
  stored = _observationRows(session, trialCode, observations, removed)
  gone, change = 0, 0
  session.info[_byItsValues] = trialCode
  try:
    leaving = []
    for plotNumber, assessmentCode, subsample in removed:
      was = stored.get((plotNumber, assessmentCode, subsample or 0))
      if was is not None:
        gone += 1
        change -= _bytesOf(was)
        leaving.append((trialCode, plotNumber, assessmentCode, subsample or 0))
    added, written = [], []
    for observation in observations:
      was = stored.get((observation.plotNumber, observation.assessmentCode, observation.subsample or 0))
      if was is None:
        added.append(_observationValues(trialCode, observation))
        continue
      gone += 1
      change -= _bytesOf(was)
      written.append(_observationValues(trialCode, observation))
    _removeObservations(session, leaving)
    insertRows(session, ObservationRow, added)
    changeRows(session, ObservationRow, ("trialCode", "plotNumber", "assessmentCode", "subsample"), written)
    session.flush()
    trial = session.get(TrialRow, trialCode)
    if trial is not None:
      session.expire(trial, ["observations"])
  finally:
    session.info.pop(_byItsValues, None)
  after = held - gone + len(observations)
  change += sum(_bytesOf(one) for one in observations) + max(after - 1, 0) - max(held - 1, 0)
  changes = session.info.setdefault(_sizeChanges, {})
  changes[trialCode] = changes.get(trialCode, 0) + change


def _removeObservations(session: Session, keys: list[tuple[str, int, str, int]]) -> None:
  """Take out the values the keys name, in as few statements as the database allows."""
  held = (ObservationRow.trialCode, ObservationRow.plotNumber, ObservationRow.assessmentCode, ObservationRow.subsample)
  for start in range(0, len(keys), _atATime):
    session.execute(delete(ObservationRow).where(tuple_(*held).in_(keys[start:start + _atATime])))


def _bytesOf(observation: Observation) -> int:
  return len(canonicalText(observation.model_dump(mode="json")))


def _weatherRows(trialCode: str, weather: list[WeatherRecord]) -> list[WeatherRow]:
  return [
    WeatherRow(
      trialCode=trialCode,
      date=record.date,
      rainfallValue=None if record.rainfall is None else record.rainfall.value,
      rainfallUnit=None if record.rainfall is None else record.rainfall.unit,
      irrigationValue=None if record.irrigation is None else record.irrigation.value,
      irrigationUnit=None if record.irrigation is None else record.irrigation.unit,
      minimumTemperatureValue=None if record.minimumTemperature is None else record.minimumTemperature.value,
      minimumTemperatureUnit=None if record.minimumTemperature is None else record.minimumTemperature.unit,
      maximumTemperatureValue=None if record.maximumTemperature is None else record.maximumTemperature.value,
      maximumTemperatureUnit=None if record.maximumTemperature is None else record.maximumTemperature.unit,
      notes=record.notes,
    )
    for record in weather
  ]


def replaceWeather(session: Session, trialCode: str, weather: list[WeatherRecord]) -> None:
  """Replace a stored trial's weather log; the schema version is the one the trial carries."""
  trial = session.get(TrialRow, trialCode)
  if trial is None:
    raise TrialNotFoundError(f"trial '{trialCode}' not found")
  trial.weather.clear()
  session.flush()
  trial.weather.extend(_weatherRows(trialCode, weather))
  trial.recordMark = uuid.uuid4().hex
  session.flush()


def listTrials(session: Session) -> list[tuple[str, str]]:
  """Every trial in the store as (trialCode, title), ordered by code."""
  rows = session.execute(
    select(TrialRow.trialCode, TrialRow.title).order_by(TrialRow.trialCode)
  ).all()
  return [(row.trialCode, row.title) for row in rows]


def deleteTrial(session: Session, trialCode: str) -> None:
  """Delete a trial with its treatments, assessments, plots and observations."""
  trial = session.get(TrialRow, trialCode)
  if trial is None:
    raise TrialNotFoundError(f"trial '{trialCode}' not found")
  session.execute(SettingValueRow.__table__.delete().where(SettingValueRow.scope == f"trial:{trialCode}"))
  session.execute(RoleAssignmentRow.__table__.delete().where(RoleAssignmentRow.scope == f"trial:{trialCode}"))
  session.delete(trial)
  session.flush()


def storedDocument(session: Session, trialCode: str) -> TrialDocument:
  """A stored trial as its document, to weigh and to hash."""
  package = loadPackage(session, trialCode)
  layout = TrialLayout.forPackage(package, loadLayout(session, trialCode), loadCheckPlots(session, trialCode))
  return TrialDocument.model_construct(package=package, layout=layout.plots, checkPlots=layout.checkPlots,
                                       observations=loadObservations(session, trialCode),
                                       deviations=loadDeviations(session, trialCode),
                                       plotNotes=loadPlotNotes(session, trialCode),
                                       samples=loadSamples(session, trialCode),
                                       submissions=loadSubmissions(session, trialCode))


def weighedBytes(session: Session, trialCode: str) -> int:
  """The bytes of a stored trial's canonical document, weighed afresh."""
  return len(canonicalBytes(storedDocument(session, trialCode)))


documentRows: tuple[type, ...] = (TrialRow, *sorted(
  {relationship.mapper.class_ for relationship in inspect(TrialRow).relationships}, key=lambda row: row.__name__))
_toWeigh = "trialsToWeigh"
_byItsValues = "trialWhoseValuesChange"
_sizeChanges = "changesInSize"


def _changedOnlyInSize(row) -> bool:
  return isinstance(row, TrialRow) and {
    attribute.key for attribute in inspect(row).attrs if attribute.history.has_changes()} == {"documentBytes"}


@event.listens_for(Session, "before_flush")
def _noteChangedTrials(session: Session, flushContext, instances) -> None:
  changed = session.info.setdefault(_toWeigh, set())
  byItsValues = session.info.get(_byItsValues)
  for row in (*session.new, *session.deleted):
    if isinstance(row, documentRows) and not (isinstance(row, ObservationRow) and row.trialCode == byItsValues):
      changed.add(row.trialCode)
  for row in session.dirty:
    if isinstance(row, documentRows) and session.is_modified(row) and not _changedOnlyInSize(row):
      changed.add(row.trialCode)


@event.listens_for(Session, "before_commit")
def _weighChangedTrials(session: Session) -> None:
  session.flush()
  changed, changes = session.info.pop(_toWeigh, set()), session.info.pop(_sizeChanges, {})
  with session.no_autoflush:
    for trialCode, change in changes.items():
      trial = session.get(TrialRow, trialCode)
      if trialCode not in changed and trial is not None:
        trial.documentBytes = TrialRow.documentBytes + change
    for trialCode in sorted(changed):
      trial = session.get(TrialRow, trialCode)
      if trial is not None:
        trial.documentBytes = weighedBytes(session, trialCode)


@event.listens_for(Session, "after_soft_rollback")
def _forgetChangedTrials(session: Session, previousTransaction) -> None:
  session.info.pop(_toWeigh, None)
  session.info.pop(_sizeChanges, None)


def _valueAndUnit(quantity: Quantity | None) -> tuple[float | None, str | None]:
  if quantity is None:
    return None, None
  return quantity.value, quantity.unit


def _quantity(value: float | None, unit: str | None) -> Quantity | None:
  """The quantity two columns hold; half a quantity is a damaged row and is rejected."""
  if value is None and unit is None:
    return None
  return Quantity(value=value, unit=unit)


def _lineFrom(row: TreatmentLineRow) -> TreatmentLine:
  return TreatmentLine(
    product=row.product,
    kind=ProductKind(row.kind) if row.kind is not None else None,
    formulationType=row.formulationType,
    activeSubstances=[ActiveSubstance.model_validate(item) for item in json.loads(row.activeSubstances)],
    rate=Quantity(value=row.rateValue, unit=row.rateUnit),
    rateBasis=RateBasis(row.rateBasis),
    applicationCodes=json.loads(row.applicationCodes),
  )


def _applicationFrom(row: ApplicationRow) -> Application:
  return Application(
    applicationCode=row.applicationCode,
    timing=row.timing,
    date=row.date,
    time=row.time,
    method=row.method,
    placement=row.placement,
    equipment=row.equipment,
    nozzle=row.nozzle,
    pressure=_quantity(row.pressureValue, row.pressureUnit),
    sprayQuality=row.sprayQuality,
    travelSpeed=_quantity(row.travelSpeedValue, row.travelSpeedUnit),
    sprayVolume=_quantity(row.sprayVolumeValue, row.sprayVolumeUnit),
    cropStage=row.cropStage,
    targetStage=row.targetStage,
    airTemperature=_quantity(row.airTemperatureValue, row.airTemperatureUnit),
    relativeHumidity=row.relativeHumidity,
    windSpeed=_quantity(row.windSpeedValue, row.windSpeedUnit),
    cloudCover=row.cloudCover,
    soilMoisture=SoilMoisture(row.soilMoisture) if row.soilMoisture is not None else None,
    actualDoses=json.loads(row.actualDoses) if row.actualDoses is not None else [],
    mix=json.loads(row.mix) if row.mix is not None else [],
    instrumentCode=row.instrumentCode,
    notes=row.notes,
  )


def _splitValue(value: float | str | None) -> tuple[float | None, str | None]:
  if value is None:
    return None, None
  if isinstance(value, str):
    return None, value
  return float(value), None


def _joinValue(numericValue: float | None, textValue: str | None) -> float | str | None:
  if numericValue is not None:
    return numericValue
  if textValue is not None:
    return textValue
  return None
