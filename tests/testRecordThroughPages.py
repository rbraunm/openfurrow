# SPDX-License-Identifier: Apache-2.0
"""A trial set up and filled in entirely on the pages is the trial its file describes."""

import json
import re
from html.parser import HTMLParser
from pathlib import Path

import pytest

from openfurrow import TrialPackage, Workspace
from openfurrow.i18n import loadCatalog
from openfurrow.service import createApp
from openfurrow.service.recordPages import parts
from recordHelpers import RecordPages, text
from storeHelpers import standardPath, standardStudy

trialFile = Path(__file__).parent / "fixtures" / "factorialEfficacyTrial.json"
trialCode = "PAGES-1"


@pytest.fixture
def stores(newStore):
  location = newStore("pages")
  standardStudy(Workspace.create(location))
  fromFile = Workspace.create(newStore("file"))
  fromFile.addPackage(TrialPackage.model_validate(json.loads(trialFile.read_text(encoding="utf-8"))), standardStudy(fromFile))
  return Workspace.open(location), createApp(location).test_client(), fromFile


def setUp(client) -> None:
  response = client.post("/trials/form", data={
    "trialCode": trialCode, "title": "Fungicide by nitrogen on winter wheat", "crop": "Winter wheat", "season": "2025",
    "site": "North Field", "objective": "Septoria control at two nitrogen levels", "investigator": "A. Researcher",
    "organization": "Research Station", "place": standardPath, "treatmentsRows": "6", "assessmentsRows": "3",
    "replications": "3", "designType": "rcbd", "layoutSource": "generate", "seed": "77", "create": "yes",
    "treatments-0-code": "F0N1", "treatments-0-name": "No fungicide, 120 N", "treatments-0-role": "otherControl",
    "treatments-1-code": "F0N2", "treatments-1-name": "No fungicide, 180 N", "treatments-1-role": "otherControl",
    "treatments-2-code": "F1N1", "treatments-2-name": "Program, 120 N", "treatments-2-role": "test",
    "treatments-3-code": "F1N2", "treatments-3-name": "Program, 180 N", "treatments-3-role": "test",
    "assessments-0-code": "SEV", "assessments-0-name": "Septoria severity", "assessments-0-dataType": "numeric",
    "assessments-0-unit": "%", "assessments-0-minValue": "0", "assessments-0-maxValue": "100",
    "assessments-1-code": "YIELD", "assessments-1-name": "Grain yield", "assessments-1-dataType": "numeric",
    "assessments-1-unit": "kg/ha", "assessments-1-minValue": "0",
    "assessments-2-code": "LODGE", "assessments-2-name": "Lodging", "assessments-2-dataType": "ordinal",
    "assessments-2-categories": "none, slight, severe",
  })
  assert response.status_code == 302, text(response)


def fillIn(pages: RecordPages) -> None:
  pages.save("site", {
    "siteDetails.address": "Station Road", "siteDetails.latitude": "52.1234", "siteDetails.longitude": "-0.5678",
    "siteDetails.elevation.value": "85", "siteDetails.elevation.unit": "m", "siteDetails.setting": "field",
    "siteDetails.exposure": "Open", "siteDetails.slope": "2 %",
    "design.plotDimensions.grossLength.value": "10", "design.plotDimensions.grossLength.unit": "m",
    "design.plotDimensions.grossWidth.value": "2", "design.plotDimensions.grossWidth.unit": "m",
    "design.plotDimensions.netLength.value": "8", "design.plotDimensions.netLength.unit": "m",
    "design.plotDimensions.netWidth.value": "1.5", "design.plotDimensions.netWidth.unit": "m",
    "design.plotDimensions.alleyWidth.value": "0.5", "design.plotDimensions.alleyWidth.unit": "m",
  })
  pages.save("targets", {
    "targets.0.targetCode": "SEPT", "targets.0.name": "Septoria leaf blotch", "targets.0.kind": "disease",
    "targets.0.scientificName": "Zymoseptoria tritici", "targets.0.eppoCode": "SEPTTR",
  })
  pages.save("planting", {
    "planting.cultivar": "Skyfall", "planting.cropEPPOCode": "TRZAW", "planting.sowingDate": "2024-10-02",
    "planting.seedingRate.value": "350", "planting.seedingRate.unit": "seeds/m2",
    "planting.rowSpacing.value": "12.5", "planting.rowSpacing.unit": "cm", "planting.emergenceDate": "2024-10-14",
    "planting.precedingCrop": "Oilseed rape", "planting.tillage": "Plough",
  })
  pages.save("soil", {
    "soil.soilType": "Luvisol", "soil.texture": "silty clay loam", "soil.pH": "6.8", "soil.pHMethod": "water 1:2.5",
    "soil.organicMatter": "2.4",
  })
  pages.save("weather", {
    "weather.0.date": "2025-05-20", "weather.0.rainfall.value": "4.2", "weather.0.rainfall.unit": "mm",
    "weather.0.notes": "Showers after noon",
    "weather.1.date": "2025-05-19", "weather.1.rainfall.value": "0", "weather.1.rainfall.unit": "mm",
    "weather.1.minimumTemperature.value": "6.5", "weather.1.minimumTemperature.unit": "C",
    "weather.1.maximumTemperature.value": "18", "weather.1.maximumTemperature.unit": "C",
  })
  pages.save("applications", {
    "applications.0.applicationCode": "A", "applications.0.timing": "BBCH 31", "applications.0.date": "2025-04-28",
    "applications.0.time": "09:30", "applications.0.method": "Broadcast spray", "applications.0.placement": "Foliar",
    "applications.0.equipment": "Plot sprayer", "applications.0.nozzle": "XR 11002",
    "applications.0.pressure.value": "250", "applications.0.pressure.unit": "kPa",
    "applications.0.sprayQuality": "medium", "applications.0.travelSpeed.value": "6",
    "applications.0.travelSpeed.unit": "km/h", "applications.0.sprayVolume.value": "200",
    "applications.0.sprayVolume.unit": "L/ha", "applications.0.cropStage": "BBCH 31",
    "applications.0.targetStage": "First lesions", "applications.0.airTemperature.value": "14.5",
    "applications.0.airTemperature.unit": "C", "applications.0.relativeHumidity": "64.5",
    "applications.0.windSpeed.value": "2.1", "applications.0.windSpeed.unit": "m/s",
    "applications.0.cloudCover": "30", "applications.0.soilMoisture": "moist", "applications.0.notes": "Dew on the crop",
  })
  pages.save("applications", {"applications.1.applicationCode": "B", "applications.1.timing": "BBCH 39"})

  twoFactors = pages.more("treatments", "factors")
  pages.save("treatments", {
    "factors.0.factorCode": "F", "factors.0.name": "Fungicide",
    "factors.0.levels.0.levelCode": "F0", "factors.0.levels.0.name": "None",
    "factors.0.levels.1.levelCode": "F1", "factors.0.levels.1.name": "Program",
    "factors.1.factorCode": "N", "factors.1.name": "Nitrogen",
    "factors.1.levels.0.levelCode": "N1", "factors.1.levels.0.name": "120 kg N/ha",
    "factors.1.levels.1.levelCode": "N2", "factors.1.levels.1.name": "180 kg N/ha",
    "treatments.0.level.0": "F0", "treatments.0.level.1": "N1", "treatments.1.level.0": "F0", "treatments.1.level.1": "N2",
    "treatments.2.level.0": "F1", "treatments.2.level.1": "N1", "treatments.3.level.0": "F1", "treatments.3.level.1": "N2",
  }, twoFactors)

  twoLines = pages.more("products", "treatments.2.lines")
  twoSubstances = pages.more("products", "treatments.2.lines.0.activeSubstances", twoLines)
  pages.save("products", {
    "treatments.2.lines.0.product": "Fungicide X", "treatments.2.lines.0.kind": "fungicide",
    "treatments.2.lines.0.formulationType": "SC",
    "treatments.2.lines.0.activeSubstances.0.name": "azoxystrobin",
    "treatments.2.lines.0.activeSubstances.0.concentration.value": "200",
    "treatments.2.lines.0.activeSubstances.0.concentration.unit": "g/L",
    "treatments.2.lines.0.activeSubstances.1.name": "difenoconazole",
    "treatments.2.lines.0.activeSubstances.1.concentration.value": "125",
    "treatments.2.lines.0.activeSubstances.1.concentration.unit": "g/L",
    "treatments.2.lines.0.rate.value": "1", "treatments.2.lines.0.rate.unit": "L/ha",
    "treatments.2.lines.0.rateBasis": "formulatedProduct", "treatments.2.lines.0.applicationCodes": ["A", "B"],
    "treatments.2.lines.1.product": "Adjuvant A", "treatments.2.lines.1.kind": "adjuvant",
    "treatments.2.lines.1.rate.value": "0.5", "treatments.2.lines.1.rate.unit": "L/ha",
    "treatments.2.lines.1.rateBasis": "formulatedProduct", "treatments.2.lines.1.applicationCodes": ["A"],
    "treatments.3.lines.0.product": "Fungicide X", "treatments.3.lines.0.kind": "fungicide",
    "treatments.3.lines.0.rate.value": "0.2", "treatments.3.lines.0.rate.unit": "kg/ha",
    "treatments.3.lines.0.rateBasis": "activeSubstance", "treatments.3.lines.0.applicationCodes": ["B"],
  }, twoSubstances)

  design = {"design.checkArrangement": "imbricated", "design.firstBlockInTreatmentOrder": "yes"}
  asked = pages.send("design", design)
  assert asked.status_code == 200 and "Saved." not in text(asked)
  assert re.search(r"The layout is drawn again: \d+ plots change, are added or are removed, and the trial then has 24\.", text(asked))
  pages.save("design", design | {"confirm": "layoutRedrawn"})

  pages.save("ratings", {
    "ratings.0.ratingType": "disease severity", "ratings.0.partRated": "flag leaf", "ratings.0.method": "Visual estimate",
    "ratings.0.targetCode": "SEPT", "ratings.0.measurementKind": "proportion", "ratings.0.transform": "sqrt",
    "ratings.0.transformOffset": "0.5",
  })
  pages.save("assessments", {
    "assessments.0.assessmentCode": "SEV0", "assessments.0.timing": "Before A", "assessments.0.date": "2025-04-27",
    "assessments.0.subsamples.count": "3", "assessments.0.subsamples.rule": "mean",
    "assessments.1.timing": "Harvest",
  })
  pages.save("assessments", {
    "assessments.3.assessmentCode": "SEV14", "assessments.3.ratingCode": "SEV", "assessments.3.timing": "14 DA-A",
    "assessments.3.date": "2025-05-12", "assessments.3.cropStage": "BBCH 37", "assessments.3.targetStage": "Pycnidia",
    "assessments.3.timedFromApplicationCode": "A", "assessments.3.assessedBy": "Field team",
    "assessments.3.sampleSize.value": "10", "assessments.3.sampleSize.unit": "leaves", "assessments.3.notes": "Windy",
    "assessments.3.efficacy.method": "hendersonTilton", "assessments.3.efficacy.baselineAssessmentCode": "SEV0",
  })


def exported(workspace: Workspace, directory: Path, name: str) -> bytes:
  path = directory / f"{name}.json"
  workspace.exportDocument(trialCode, str(path))
  return path.read_bytes()


def testATrialBuiltOnThePagesIsTheTrialItsFileDescribes(stores, tmp_path, newStore):
  workspace, client, fromFile = stores
  setUp(client)
  fillIn(RecordPages(client, trialCode))
  assert workspace.loadPackage(trialCode) == fromFile.loadPackage(trialCode)
  built = exported(workspace, tmp_path, "built")
  assert built == exported(fromFile, tmp_path, "file")
  assert workspace.contentHashFor(trialCode) == fromFile.contentHashFor(trialCode)

  again = Workspace.create(newStore("again"))
  again.importDocument(str(tmp_path / "built.json"), standardStudy(again))
  assert exported(again, tmp_path, "again") == built
  assert again.contentHashFor(trialCode) == workspace.contentHashFor(trialCode)
  assert workspace.verifyRoundTrip(trialCode).matches


def testAnEditShowsTheHashBeforeAndAfterAndTheTrialPageTheNewOne(stores):
  workspace, client, _ = stores
  setUp(client)
  before = workspace.contentHashFor(trialCode)
  assert f'<span class="code hash-value">{before}</span>' in text(client.get(f"/trials/{trialCode}"))
  saved = RecordPages(client, trialCode).save("soil", {"soil.pH": "6.8"})
  after = workspace.contentHashFor(trialCode)
  assert before != after
  assert re.search(rf"Content hash before</span> <span[^>]*>{before}</span>", saved)
  assert re.search(rf"Content hash after</span> <span[^>]*>{after}</span>", saved)
  assert f'<span class="code hash-value">{after}</span>' in text(client.get(f"/trials/{trialCode}"))
  unchanged = text(RecordPages(client, trialCode).send("soil", {"soil.pH": "6.8"}))
  assert "Nothing was changed" in unchanged and after in unchanged
  assert workspace.contentHashFor(trialCode) == after


def testAFormNobodyTouchedChangesNothing(stores):
  workspace, client, fromFile = stores
  workspace.addPackage(fromFile.loadPackage(trialCode), standardPath)
  before = workspace.contentHashFor(trialCode)
  for locale in ("", "?locale=fr"):
    pages = RecordPages(client, trialCode, locale)
    for part in parts:
      response = pages.send(part, {})
      assert response.status_code == 200, (part, text(response))
      assert before in text(response) and workspace.contentHashFor(trialCode) == before, part
  assert "record.edit" not in [event.action for event in workspace.auditEvents()]


class _Structure(HTMLParser):
  """What a page must have for a person who cannot see it."""

  def __init__(self) -> None:
    super().__init__()
    self.labelled: set[str] = set()
    self.controls: list[dict] = []
    self.unscoped = 0
    self.firstHeadings = 0
    self.fetched: list[str] = []
    self.scripts = 0
    self.root: dict = {}

  def handle_starttag(self, tag, attributes):
    given = dict(attributes)
    if tag == "html":
      self.root = given
    elif tag == "label" and "for" in given:
      self.labelled.add(given["for"])
    elif tag in ("input", "select", "textarea") and given.get("type") not in ("hidden", "submit"):
      self.controls.append(given)
    elif tag == "th" and "scope" not in given:
      self.unscoped += 1
    elif tag == "h1":
      self.firstHeadings += 1
    elif tag == "script":
      self.scripts += 1
    for name in ("src", "href", "action"):
      if given.get(name, "").startswith(("http:", "https:", "//")):
        self.fetched.append(given[name])


def structureOf(page: str) -> _Structure:
  found = _Structure()
  found.feed(page)
  return found


def testEveryRecordPageIsNamedForAssistiveTechnologyMirrorsInArabicAndFetchesNothing(stores):
  workspace, client, fromFile = stores
  workspace.addPackage(fromFile.loadPackage(trialCode), standardPath)
  english = RecordPages(client, trialCode, "?locale=en-US")
  arabic = RecordPages(client, trialCode, "?locale=ar")
  for part in parts:
    page = english.show(part)
    found = structureOf(page)
    unnamed = [control.get("name") for control in found.controls
               if control.get("id") not in found.labelled and not control.get("aria-label")]
    assert unnamed == [], (part, unnamed)
    assert (found.unscoped, found.firstHeadings, found.fetched, found.scripts) == (0, 1, [], 1), part
    mirrored = structureOf(arabic.show(part))
    assert (mirrored.root["dir"], mirrored.root["lang"]) == ("rtl", "ar"), part
    assert len(mirrored.controls) == len(found.controls), part
  assert structureOf(english.show("soil")).root["dir"] == "ltr"
  soil = arabic.show("soil")
  assert loadCatalog("ar").text("report.soil.soilType") in soil and "Soil type" not in soil
  record = text(client.get(f"/trials/{trialCode}?locale=ar"))
  assert "سجل التجربة" in record and 'dir="rtl"' in record
  stylesheet = text(client.get("/static/openfurrow.css"))
  assert ".record-form .form-grid { grid-template-columns: repeat(auto-fill, minmax(min(100%, 13rem), 1fr)); }" in stylesheet
  assert '<meta name="viewport" content="width=device-width, initial-scale=1">' in soil


def testANumberIsTypedInTheReadersDecimalMark(stores):
  workspace, client, _ = stores
  setUp(client)
  french = RecordPages(client, trialCode, "?locale=fr")
  assert "Enregistré." in text(french.send("soil", {"soil.pH": "6,8", "soil.organicMatter": "2,4"}))
  soil = workspace.loadPackage(trialCode).soil
  assert (soil.pH, soil.organicMatter) == (6.8, 2.4)
  assert 'name="soil.pH" value="6,8"' in french.show("soil")
  assert 'name="soil.pH" value="6.8"' in RecordPages(client, trialCode, "?locale=en-US").show("soil")
