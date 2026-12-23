# SPDX-License-Identifier: Apache-2.0
"""The forms of the trial record: each creates, changes and removes its part."""

import datetime
import io

import pytest

from openfurrow import (
  AssessmentDataType,
  CheckArrangement,
  DesignType,
  ProductKind,
  RandomizationMethod,
  RateBasis,
  Setting,
  SubsampleRule,
  TargetKind,
  Transform,
  TreatmentRole,
  TrialPackage,
  UntreatedCheck,
  Workspace,
  schemaVersion,
)
from openfurrow.editing import EditArea, EditRule
from openfurrow.i18n import loadCatalog, sourceLocale
from openfurrow.service import createApp
from openfurrow.schema.batch import Batch, BatchMovement, MixAnalysis
from openfurrow.schema.inspection import Inspection
from openfurrow.schema.instrument import Instrument, ServiceRecord
from openfurrow.schema.product import Product
from openfurrow.service.modelForm import FieldGroup, FieldKind, enumerationOf, fields, formItems, modelsIn, shapeOf, under
from openfurrow.service.recordPages import parts, recordModels
from openfurrow.service.recordWords import choiceKey, helpKey, labelKey
from werkzeug.datastructures import MultiDict

from recordHelpers import RecordPages, filled, recordForm, text
from storeHelpers import standardStudy

trialCode = "ESV-2025-01"


@pytest.fixture
def setup(newStore, validPackageDict):
  location = newStore("record")
  workspace = Workspace.create(location)
  workspace.addPackage(TrialPackage.model_validate(validPackageDict), standardStudy(workspace))
  client = createApp(location).test_client()
  return workspace, client, RecordPages(client, trialCode)


def refused(pages: RecordPages, part: str, changes: dict, status: int = 400, page: str | None = None) -> str:
  response = pages.send(part, changes, page)
  assert response.status_code == status, text(response)
  assert "Saved." not in text(response)
  return text(response)


def beside(page: str, field: str) -> str:
  marker = f'<div class="field-problems" id="problems-{field}">'
  assert marker in page, f"nothing is said beside {field}"
  return page.split(marker, 1)[1].split("</div>", 1)[0]


def edits(workspace: Workspace) -> list[dict]:
  return [event.detail for event in workspace.auditEvents() if event.action == "record.edit"]


def testTrialDetailsAreChangedAndTheCodeIsNotOffered(setup):
  workspace, _, pages = setup
  assert 'name="trial.trialCode"' not in pages.show("details")
  pages.save("details", {"trial.title": "Fungicides on wheat, second year", "trial.investigator": ""})
  trial = workspace.loadPackage(trialCode).trial
  assert (trial.title, trial.investigator, trial.organization) == ("Fungicides on wheat, second year", None, "Research Station")
  assert edits(workspace)[0]["changes"] == {"trial": {
    "investigator": {"before": "Field Lead", "after": None},
    "title": {"before": "Fungicide efficacy on winter wheat", "after": "Fungicides on wheat, second year"}}}

  page = refused(pages, "details", {"trial.title": " ", "trial.crop": "Durum wheat"})
  assert "This is needed." in beside(page, "trial.title")
  assert 'name="trial.crop" value="Durum wheat"' in page and 'aria-invalid="true"' in page
  assert workspace.loadPackage(trialCode).trial.crop == "Wheat"


def testSiteAndPlotDimensionsAreCreatedChangedAndRemoved(setup):
  workspace, _, pages = setup
  page = refused(pages, "site", {"siteDetails.latitude": "52.1", "siteDetails.exposure": "Open"})
  assert "The record does not take this: a position needs both latitude and longitude" in beside(page, "siteDetails")
  assert 'name="siteDetails.exposure" value="Open"' in page
  page = refused(pages, "site", {"siteDetails.latitude": "north", "siteDetails.longitude": "190"})
  assert "This is not a number." in beside(page, "siteDetails.latitude")
  assert "This must be at most 180." in beside(page, "siteDetails.longitude")
  page = refused(pages, "site", {"siteDetails.elevation.value": "85"})
  assert "This is needed." in beside(page, "siteDetails.elevation.unit")
  page = refused(pages, "site", {
    "design.plotDimensions.grossLength.value": "10", "design.plotDimensions.grossLength.unit": "m",
    "design.plotDimensions.netLength.value": "12", "design.plotDimensions.netLength.unit": "m"})
  assert "netLength 12.0 m is larger than grossLength 10.0 m" in beside(page, "design.plotDimensions")
  assert workspace.loadPackage(trialCode).siteDetails is None

  pages.save("site", {
    "siteDetails.latitude": "52.1", "siteDetails.longitude": "-0.5", "siteDetails.setting": "glasshouse",
    "siteDetails.elevation.value": "85", "siteDetails.elevation.unit": "m",
    "design.plotDimensions.grossLength.value": "10", "design.plotDimensions.grossLength.unit": "m"})
  package = workspace.loadPackage(trialCode)
  assert (package.siteDetails.latitude, package.siteDetails.setting, package.siteDetails.elevation.value) == (52.1, Setting.glasshouse, 85.0)
  assert package.design.plotDimensions.grossLength.unit == "m" and package.design.replications == 4

  pages.save("site", {"siteDetails.elevation.value": "90", "design.plotDimensions.notes": "Discard rows"})
  package = workspace.loadPackage(trialCode)
  assert (package.siteDetails.elevation.value, package.design.plotDimensions.notes) == (90.0, "Discard rows")

  pages.save("site", {name: "" for name, _ in recordForm(pages.show("site"))})
  package = workspace.loadPackage(trialCode)
  assert package.siteDetails is None and package.design.plotDimensions is None
  assert edits(workspace)[0]["changes"]["siteDetails"]["after"] is None
  assert edits(workspace)[0]["areas"] == ["siteAndConditions"]


def testTargetsAreAddedChangedAndRemovedAndARatingsTargetIsKept(setup):
  workspace, _, pages = setup
  page = refused(pages, "targets", {"targets.0.targetCode": "SEPT", "targets.0.name": "Septoria", "targets.0.eppoCode": "sept"})
  assert "This is needed." in beside(page, "targets.0.kind")
  assert "This is not written as it must be (^[0-9A-Z]{5,6}$)." in beside(page, "targets.0.eppoCode")
  assert 'name="targets.0.name" value="Septoria"' in page

  pages.save("targets", {"targets.0.targetCode": "SEPT", "targets.0.name": "Septoria", "targets.0.kind": "disease",
                         "targets.0.eppoCode": "SEPTTR"})
  pages.save("targets", {"targets.1.targetCode": "RUST", "targets.1.name": "Yellow rust", "targets.1.kind": "disease"})
  page = refused(pages, "targets", {"targets.2.targetCode": "RUST", "targets.2.name": "Brown rust", "targets.2.kind": "disease"})
  assert "duplicate targetCode values: [&#39;RUST&#39;]" in beside(page, "targets")
  pages.save("targets", {"targets.0.name": "Septoria leaf blotch", "targets.0.scientificName": "Zymoseptoria tritici"})
  targets = workspace.loadPackage(trialCode).targets
  assert [(target.targetCode, target.name, target.kind) for target in targets] == [
    ("SEPT", "Septoria leaf blotch", TargetKind.disease), ("RUST", "Yellow rust", TargetKind.disease)]
  assert targets[0].scientificName == "Zymoseptoria tritici"

  pages.save("ratings", {"ratings.0.targetCode": "RUST"})
  page = refused(pages, "targets", {"targets.1.remove": "yes"})
  assert "rating &#39;YIELD&#39;: target &#39;RUST&#39; is not declared in the package" in page
  pages.save("targets", {"targets.0.remove": "yes"})
  assert [target.targetCode for target in workspace.loadPackage(trialCode).targets] == ["RUST"]
  assert edits(workspace)[0]["changes"]["targets"]["removed"][0]["targetCode"] == "SEPT"


def testPlantingAndSoilAreCreatedChangedAndRemoved(setup):
  workspace, _, pages = setup
  page = refused(pages, "planting", {"planting.sowingDate": "20/03/2025", "planting.cultivar": "Laureate"})
  assert "Write the date as YYYY-MM-DD." in beside(page, "planting.sowingDate")
  assert 'value="20/03/2025"' in page and 'value="Laureate"' in page
  page = refused(pages, "planting", {"planting.sowingDate": "2025-03-20", "planting.emergenceDate": "2025-03-01",
                                     "planting.plantedYear": "last year", "planting.seedingRate.value": "0",
                                     "planting.seedingRate.unit": "seeds/m2"})
  assert "This is not a whole number." in beside(page, "planting.plantedYear")
  assert "seedingRate must be greater than zero, got 0.0" in beside(page, "planting.seedingRate")
  page = refused(pages, "planting", {"planting.sowingDate": "2025-03-20", "planting.emergenceDate": "2025-03-01"})
  assert "emergenceDate 2025-03-01 is before sowingDate 2025-03-20" in beside(page, "planting")

  pages.save("planting", {"planting.cultivar": "Laureate", "planting.sowingDate": "2025-03-20",
                          "planting.seedingRate.value": "350", "planting.seedingRate.unit": "seeds/m2"})
  planting = workspace.loadPackage(trialCode).planting
  assert (planting.cultivar, planting.sowingDate, planting.seedingRate.value) == ("Laureate", datetime.date(2025, 3, 20), 350.0)
  pages.save("planting", {"planting.cultivar": "Planet", "planting.seedingRate.value": "", "planting.seedingRate.unit": ""})
  planting = workspace.loadPackage(trialCode).planting
  assert (planting.cultivar, planting.seedingRate) == ("Planet", None)
  pages.save("planting", {"planting.cultivar": "", "planting.sowingDate": ""})
  assert workspace.loadPackage(trialCode).planting is None

  page = refused(pages, "soil", {"soil.pHMethod": "CaCl2", "soil.organicMatter": "120"})
  assert "This must be at most 100." in beside(page, "soil.organicMatter")
  assert "pHMethod is given without a pH" in beside(refused(pages, "soil", {"soil.pHMethod": "CaCl2"}), "soil")
  pages.save("soil", {"soil.pH": "6.8", "soil.pHMethod": "CaCl2"})
  assert workspace.loadPackage(trialCode).soil.pH == 6.8
  pages.save("soil", {"soil.pH": "7.1"})
  assert workspace.loadPackage(trialCode).soil.pH == 7.1
  pages.save("soil", {"soil.pH": "", "soil.pHMethod": ""})
  assert workspace.loadPackage(trialCode).soil is None


def testWeatherDaysAreAddedGivenAgainAndRemovedBesideTheFileImport(setup):
  workspace, client, pages = setup
  pages.save("weather", {
    "weather.0.date": "2025-05-21", "weather.0.rainfall.value": "3", "weather.0.rainfall.unit": "mm",
    "weather.1.date": "2025-05-19", "weather.1.notes": "Ground frost"})
  assert [(day.date.isoformat(), day.notes) for day in workspace.loadPackage(trialCode).weather] == [
    ("2025-05-19", "Ground frost"), ("2025-05-21", None)]

  again = text(client.get(pages.address("weather") + "?day=2025-05-21"))
  assert 'name="weather.0.date" value="2025-05-21"' in again and 'name="weather.0.rainfall.value" value="3"' in again
  pages.save("weather", {"weather.0.rainfall.value": "4.5", "weather.1.date": "2025-05-20",
                         "weather.1.irrigation.value": "15", "weather.1.irrigation.unit": "mm"}, again)
  log = workspace.loadPackage(trialCode).weather
  assert [(day.date.isoformat(), day.rainfall and day.rainfall.value) for day in log] == [
    ("2025-05-19", None), ("2025-05-20", None), ("2025-05-21", 4.5)]
  assert edits(workspace)[0]["changes"]["weather"] == {
    "added": [{"date": "2025-05-20", "rainfall": None, "irrigation": {"value": 15.0, "unit": "mm"},
               "minimumTemperature": None, "maximumTemperature": None, "notes": None}],
    "changed": {"2025-05-21": {"rainfall": {"before": {"value": 3.0, "unit": "mm"}, "after": {"value": 4.5, "unit": "mm"}}}}}

  page = refused(pages, "weather", {"weather.0.date": "2025-05-25", "weather.0.notes": "Dry",
                                    "weather.1.date": "2025-05-25", "weather.1.notes": "Dry again"})
  assert "weather records must run one per day in date order; 2025-05-25 follows 2025-05-25" in page
  assert 'value="Dry again"' in page
  page = refused(pages, "weather", {
    "weather.0.date": "2025-05-22", "weather.0.minimumTemperature.value": "20", "weather.0.minimumTemperature.unit": "C",
    "weather.0.maximumTemperature.value": "10", "weather.0.maximumTemperature.unit": "C"})
  assert "weather record for 2025-05-22: minimum 20.0 is above maximum 10.0" in beside(page, "weather.0")
  assert "This is needed." in beside(refused(pages, "weather", {"weather.2.notes": "No date"}), "weather.2.date")

  pages.save("weather", {"removeDay": ["2025-05-19", "2025-05-21"]})
  assert [day.date.isoformat() for day in workspace.loadPackage(trialCode).weather] == ["2025-05-20"]

  upload = {"file": (io.BytesIO(b"date,rainfall [mm]\n2025-06-01,2\n2025-06-02,0\n"), "weather.csv")}
  assert client.post(f"/trials/{trialCode}/weather", data=upload, content_type="multipart/form-data").status_code == 200
  assert "The log holds 2 days" in pages.show("weather")


def testApplicationsAreAddedChangedAndRemovedAndALinesApplicationIsKept(setup):
  workspace, _, pages = setup
  page = refused(pages, "applications", {
    "applications.2.applicationCode": "GS59", "applications.2.time": "noon", "applications.2.relativeHumidity": "120",
    "applications.2.pressure.value": "0", "applications.2.pressure.unit": "kPa", "applications.2.windSpeed.value": "-1",
    "applications.2.windSpeed.unit": "m/s"})
  assert "Write the time as HH:MM." in beside(page, "applications.2.time")
  assert "This must be at most 100." in beside(page, "applications.2.relativeHumidity")
  assert "pressure must be greater than zero, got 0.0" in beside(page, "applications.2.pressure")
  assert "windSpeed must not be negative, got -1.0" in beside(page, "applications.2.windSpeed")
  assert [application.applicationCode for application in workspace.loadPackage(trialCode).applications] == ["GS31", "GS39"]

  pages.save("applications", {
    "applications.2.applicationCode": "GS59", "applications.2.timing": "BBCH 59", "applications.2.date": "2025-06-10",
    "applications.2.time": "09:30", "applications.2.pressure.value": "250", "applications.2.pressure.unit": "kPa",
    "applications.2.soilMoisture": "moist", "applications.0.method": "Broadcast spray"})
  first, _, added = workspace.loadPackage(trialCode).applications
  assert (first.method, added.applicationCode, added.time, added.pressure.value, added.soilMoisture.value) == (
    "Broadcast spray", "GS59", datetime.time(9, 30), 250.0, "moist")
  assert edits(workspace)[0]["areas"] == ["applications"]

  page = refused(pages, "applications", {"applications.1.remove": "yes"})
  assert ("treatment &#39;T3&#39;, product &#39;Fungicide B&#39;: application(s) [&#39;GS39&#39;] are not declared "
          "in the package") in page
  pages.save("applications", {"applications.2.remove": "yes", "applications.0.method": ""})
  applications = workspace.loadPackage(trialCode).applications
  assert [(application.applicationCode, application.method) for application in applications] == [("GS31", None), ("GS39", None)]


def testTreatmentsKeepTheirLinesAndFactorsMakeATwoFactorTrial(setup):
  workspace, _, pages = setup
  pages.save("treatments", {"treatments.1.name": "Program A, early", "treatments.2.role": "otherControl"})
  treatments = workspace.loadPackage(trialCode).treatments
  assert [(t.name, t.role) for t in treatments[1:]] == [("Program A, early", TreatmentRole.test), ("Program B", TreatmentRole.otherControl)]
  assert treatments[1].lines[0].product == "Fungicide A"
  assert edits(workspace)[0]["areas"] == ["treatments"]

  recoded = {"treatments.1.treatmentCode": "PA"}
  asked = pages.send("treatments", recoded)
  assert "The layout is drawn again" in text(asked) and workspace.loadPackage(trialCode).treatments[1].treatmentCode == "T2"
  pages.save("treatments", recoded | {"confirm": "layoutRedrawn"})
  package = workspace.loadPackage(trialCode)
  assert [(t.treatmentCode, len(t.lines)) for t in package.treatments] == [("T1", 0), ("PA", 1), ("T3", 1)]
  assert {plot.treatmentCode for plot in workspace.layoutFor(trialCode).plots} == {"T1", "PA", "T3"}
  assert edits(workspace)[0]["areas"] == ["design", "treatments"] and edits(workspace)[0]["layoutRedrawn"] is True

  page = refused(pages, "treatments", {"treatments.1.remove": "yes", "treatments.2.remove": "yes"})
  assert "At least 2 are needed." in beside(page, "treatments")

  wide = pages.more("treatments", "factors")
  levels = {
    "factors.0.factorCode": "P", "factors.0.name": "Product",
    "factors.0.levels.0.levelCode": "P0", "factors.0.levels.0.name": "None",
    "factors.0.levels.1.levelCode": "P1", "factors.0.levels.1.name": "Fungicide",
    "factors.1.factorCode": "T", "factors.1.name": "Timing",
    "factors.1.levels.0.levelCode": "E", "factors.1.levels.0.name": "Early",
    "factors.1.levels.1.levelCode": "L", "factors.1.levels.1.name": "Late",
    "treatments.0.level.0": "P0", "treatments.0.level.1": "E", "treatments.1.level.0": "P1", "treatments.1.level.1": "E",
    "treatments.2.level.0": "P1", "treatments.2.level.1": "L",
  }
  page = refused(pages, "treatments", levels, page=wide)
  assert "the treatments of a factorial trial are every combination of its factors once" in page
  assert "absent [(&#39;P0&#39;, &#39;L&#39;)]" in page and 'name="factors.1.name" value="Timing"' in page
  page = refused(pages, "treatments", levels | {"treatments.0.level.2": "X"}, page=wide)
  assert "A level is given for a factor that has no code." in beside(page, "factors.2")

  asked = pages.send("treatments", levels | {
    "treatments.3.treatmentCode": "T4", "treatments.3.name": "Untreated, late", "treatments.3.level.0": "P0",
    "treatments.3.level.1": "L"}, wide)
  assert "The layout is drawn again" in text(asked)
  pages.save("treatments", levels | {
    "treatments.3.treatmentCode": "T4", "treatments.3.name": "Untreated, late", "treatments.3.level.0": "P0",
    "treatments.3.level.1": "L", "confirm": "layoutRedrawn"}, wide)
  package = workspace.loadPackage(trialCode)
  assert [factor.factorCode for factor in package.factors] == ["P", "T"]
  assert [t.factorLevels for t in package.treatments] == [
    {"P": "P0", "T": "E"}, {"P": "P1", "T": "E"}, {"P": "P1", "T": "L"}, {"P": "P0", "T": "L"}]
  assert len(workspace.layoutFor(trialCode).plots) == 16
  shown = pages.show("treatments")
  assert 'name="treatments.3.level.1" value="L"' in shown and "Level of T" in shown


def testProductLinesAreAddedChangedAndRemoved(setup):
  workspace, _, pages = setup
  page = refused(pages, "products", {"treatments.1.lines.1.product": "Adjuvant A"})
  assert "This is needed." in beside(page, "treatments.1.lines.1.rate.value")
  assert "This is needed." in beside(page, "treatments.1.lines.1.rateBasis")
  assert "At least 1 are needed." in beside(page, "treatments.1.lines.1.applicationCodes")
  page = refused(pages, "products", {
    "treatments.0.lines.0.product": "Water", "treatments.0.lines.0.rate.value": "200", "treatments.0.lines.0.rate.unit": "L/ha",
    "treatments.0.lines.0.rateBasis": "formulatedProduct", "treatments.0.lines.0.applicationCodes": ["GS31"]})
  assert "treatment &#39;T1&#39;: an untreated control has no product lines" in page

  pages.save("products", {
    "treatments.1.lines.1.product": "Adjuvant A", "treatments.1.lines.1.kind": "adjuvant",
    "treatments.1.lines.1.rate.value": "0.5", "treatments.1.lines.1.rate.unit": "L/ha",
    "treatments.1.lines.1.rateBasis": "formulatedProduct", "treatments.1.lines.1.applicationCodes": ["GS39", "GS31"],
    "treatments.1.lines.1.activeSubstances.0.name": "methylated seed oil",
    "treatments.1.lines.1.activeSubstances.0.concentration.value": "70",
    "treatments.1.lines.1.activeSubstances.0.concentration.unit": "% w/w",
    "treatments.1.lines.0.rateBasis": "activeSubstance"})
  first, added = workspace.loadPackage(trialCode).treatments[1].lines
  assert (first.rateBasis, added.kind, added.rate.value, added.applicationCodes) == (
    RateBasis.activeSubstance, ProductKind.adjuvant, 0.5, ["GS39", "GS31"])
  assert added.activeSubstances[0].concentration.unit == "% w/w"
  pages.save("products", {"treatments.1.lines.1.formulationType": "EC"})
  assert workspace.loadPackage(trialCode).treatments[1].lines[1].applicationCodes == ["GS39", "GS31"]

  pages.save("products", {"treatments.1.lines.0.remove": "yes", "treatments.1.lines.1.activeSubstances.0.remove": "yes"})
  [kept] = workspace.loadPackage(trialCode).treatments[1].lines
  assert (kept.product, kept.formulationType, kept.activeSubstances) == ("Adjuvant A", "EC", [])
  assert workspace.loadPackage(trialCode).treatments[2].lines[0].product == "Fungicide B"
  assert edits(workspace)[0]["changes"]["treatments"]["changed"]["T2"]["lines"]["before"][0]["product"] == "Fungicide A"


def testADesignChangeDrawsTheLayoutAgainOnceConfirmed(setup):
  workspace, _, pages = setup
  before = workspace.layoutFor(trialCode)
  fewer = {"design.replications": "3", "design.checkArrangement": "paired"}
  asked = pages.send("design", fewer)
  assert asked.status_code == 200 and "Nothing was saved yet. Tick each of these to confirm it" in text(asked)
  assert 'name="confirm" value="layoutRedrawn"' in text(asked) and 'name="design.replications" value="3"' in text(asked)
  assert workspace.layoutFor(trialCode) == before and edits(workspace) == []

  saved = pages.save("design", fewer | {"confirm": "layoutRedrawn"})
  assert "The layout was drawn again." in saved
  layout = workspace.layoutFor(trialCode)
  assert (len(layout.plots), len(layout.checkPlots), layout.checkArrangement) == (9, 9, CheckArrangement.paired)
  assert edits(workspace)[0]["confirmed"] == ["layoutRedrawn"] and edits(workspace)[0]["areas"] == ["design"]
  assert edits(workspace)[0]["changes"]["design"]["replications"] == {"before": 4, "after": 3}
  assert workspace.verifyRoundTrip(trialCode).matches

  page = refused(pages, "design", {"design.replications": "1"})
  assert "This must be at least 2." in beside(page, "design.replications")
  page = refused(pages, "design", {"design.randomizationSeed": ""})
  assert "randomizationMethod &#39;sha256FisherYates1&#39; needs a randomizationSeed" in beside(page, "design")
  page = refused(pages, "design", {"design.designType": "splitPlot"})
  assert "a split-plot design names its mainPlotFactor and its subPlotFactor" in beside(page, "design")
  page = refused(pages, "design", {"design.randomizationMethod": "imported", "design.randomizationSeed": ""}, status=409)
  assert "A layout supplied as planted is not replaced by one drawn here" in page

  pages.save("design", {"design.randomizationMethod": "sha256SpatialBalance1", "design.checkArrangement": "none",
                        "confirm": "layoutRedrawn"})
  design = workspace.loadPackage(trialCode).design
  assert (design.randomizationMethod, design.checkArrangement) == (RandomizationMethod.sha256SpatialBalance1, CheckArrangement.none)
  assert workspace.layoutFor(trialCode).checkPlots == []


def testATwoFactorTrialBecomesASplitPlotOnTheDesignPage(newStore):
  location = newStore("factorial")
  workspace = Workspace.create(location)
  workspace.addPackage(TrialPackage.model_validate({
    "schemaVersion": schemaVersion,
    "trial": {"trialCode": "SPLIT-1", "title": "Nitrogen by variety", "crop": "Rice", "season": "1984", "site": "Field 3",
              "objective": "Nitrogen by variety"},
    "factors": [
      {"factorCode": "N", "name": "Nitrogen", "levels": [{"levelCode": "N0", "name": "0 kg N/ha"},
                                                         {"levelCode": "N90", "name": "90 kg N/ha"}]},
      {"factorCode": "V", "name": "Variety", "levels": [{"levelCode": "IR8", "name": "IR8"}, {"levelCode": "PETA", "name": "Peta"}]},
    ],
    "treatments": [{"treatmentCode": f"{nitrogen}-{variety}", "name": f"{nitrogen}, {variety}",
                    "factorLevels": {"N": nitrogen, "V": variety}}
                   for nitrogen in ("N0", "N90") for variety in ("IR8", "PETA")],
    "design": {"designType": "rcbd", "replications": 3, "randomizationMethod": "sha256FisherYates1", "randomizationSeed": 5},
    "ratings": [{"ratingCode": "Y", "name": "Grain yield", "dataType": "numeric", "unit": "kg/ha"}],
    "assessments": [{"assessmentCode": "Y", "ratingCode": "Y"}],
  }), standardStudy(workspace))
  pages = RecordPages(createApp(location).test_client(), "SPLIT-1")
  assert {plot.mainPlot for plot in workspace.layoutFor("SPLIT-1").plots} == {None}
  split = {"design.designType": "splitPlot", "design.mainPlotFactor": "N", "design.subPlotFactor": "V"}
  assert "The layout is drawn again" in text(pages.send("design", split))
  pages.save("design", split | {"confirm": "layoutRedrawn"})
  design = workspace.loadPackage("SPLIT-1").design
  assert (design.designType, design.mainPlotFactor, design.subPlotFactor) == (DesignType.splitPlot, "N", "V")
  assert {plot.mainPlot for plot in workspace.layoutFor("SPLIT-1").plots} == {1, 2}
  assert workspace.verifyRoundTrip("SPLIT-1").matches


def testRatingsAndAssessmentsAreAddedChangedAndRemoved(setup):
  workspace, _, pages = setup
  page = refused(pages, "ratings", {"ratings.2.ratingCode": "CT", "ratings.2.name": "Aphid count", "ratings.2.unit": "per plant",
                                    "ratings.2.dataType": "categorical", "ratings.2.minValue": "few"})
  assert "This is not a number." in beside(page, "ratings.2.minValue")
  page = refused(pages, "ratings", {"ratings.2.ratingCode": "CT", "ratings.2.name": "Aphid count", "ratings.2.unit": "per plant",
                                    "ratings.2.dataType": "categorical"})
  assert "rating &#39;CT&#39;: categorical type cannot declare a unit" in beside(page, "ratings.2")
  page = refused(pages, "ratings", {"ratings.2.name": "Aphid count"})
  assert "This is needed." in beside(page, "ratings.2.ratingCode") and "This is needed." in beside(page, "ratings.2.dataType")

  pages.save("ratings", {
    "ratings.2.ratingCode": "CT", "ratings.2.name": "Aphid count", "ratings.2.dataType": "numeric",
    "ratings.2.unit": "per plant", "ratings.2.minValue": "0", "ratings.2.measurementKind": "count",
    "ratings.2.transform": "sqrt", "ratings.2.transformOffset": "0.5", "ratings.1.allowedValues": "none\nlow\nhigh"})
  _, severity, count = workspace.loadPackage(trialCode).ratings
  assert severity.allowedValues == ["none", "low", "high"] and severity.dataType is AssessmentDataType.ordinal
  assert (count.ratingCode, count.transform, count.transformOffset, count.minValue, count.maxValue) == ("CT", Transform.sqrt, 0.5, 0.0, None)
  assert edits(workspace)[0]["areas"] == ["assessments"]

  page = refused(pages, "assessments", {
    "assessments.2.assessmentCode": "CT7", "assessments.2.ratingCode": "SEV", "assessments.2.efficacy.method": "abbott"})
  assert "assessment &#39;CT7&#39;: percent control needs a numeric rating" in page
  page = refused(pages, "assessments", {
    "assessments.2.assessmentCode": "CT7", "assessments.2.ratingCode": "CT", "assessments.2.subsamples.count": "1",
    "assessments.2.subsamples.rule": "mean", "assessments.2.efficacy.baselineAssessmentCode": "YIELD"})
  assert "This must be at least 2." in beside(page, "assessments.2.subsamples.count")
  assert "This is needed." in beside(page, "assessments.2.efficacy.method")

  pages.save("assessments", {
    "assessments.2.assessmentCode": "CT7", "assessments.2.ratingCode": "CT", "assessments.2.timing": "7 DA-GS31",
    "assessments.2.date": "2025-05-05", "assessments.2.timedFromApplicationCode": "GS31",
    "assessments.2.sampleSize.value": "10", "assessments.2.sampleSize.unit": "plants",
    "assessments.2.subsamples.count": "4", "assessments.2.subsamples.rule": "sum",
    "assessments.2.untreatedCheck": "excluded", "assessments.0.assessedBy": "Field team"})
  first, _, added = workspace.loadPackage(trialCode).assessments
  assert first.assessedBy == "Field team"
  assert (added.ratingCode, added.date, added.timedFromApplicationCode, added.sampleSize.unit) == (
    "CT", datetime.date(2025, 5, 5), "GS31", "plants")
  assert (added.subsamples.count, added.subsamples.rule, added.untreatedCheck) == (4, SubsampleRule.sum, UntreatedCheck.excluded)

  page = refused(pages, "ratings", {"ratings.2.remove": "yes"})
  assert "assessment &#39;CT7&#39;: rating &#39;CT&#39; is not declared in the package" in page
  pages.save("assessments", {"assessments.2.subsamples.count": "", "assessments.2.subsamples.rule": "",
                             "assessments.1.remove": "yes"})
  assessments = workspace.loadPackage(trialCode).assessments
  assert [(a.assessmentCode, a.subsamples) for a in assessments] == [("YIELD", None), ("CT7", None)]
  pages.save("ratings", {"ratings.1.remove": "yes"})
  assert [rating.ratingCode for rating in workspace.loadPackage(trialCode).ratings] == ["YIELD", "CT"]


def testMoreRowsKeepsWhatWasTypedAndSavesNothing(setup):
  workspace, _, pages = setup
  page = pages.send("applications", {"applications.2.applicationCode": "GS59", "more": "applications"}, save=False)
  body = text(page)
  assert page.status_code == 200 and 'name="applications.2.applicationCode" value="GS59"' in body
  assert body.count('name="applications.') > 0 and 'name="applications.rows" value="6"' in body
  assert len(workspace.loadPackage(trialCode).applications) == 2 and edits(workspace) == []


def testAPartTheRecordDoesNotHaveIsNotFound(setup):
  _, client, _ = setup
  response = client.get(f"/trials/{trialCode}/record/budget")
  assert response.status_code == 404 and "The trial record has no part" in text(response)
  assert client.get("/trials/NO-SUCH/record/soil").status_code == 404


def testTheTrialPageListsTheRecordWithWhatIsRecordedAndUntilWhenItMayBeEdited(setup):
  _, client, _ = setup
  page = text(client.get(f"/trials/{trialCode}"))
  assert f'href="/trials/{trialCode}/record/applications">Applications</a>' in page
  assert "editing.design: the design may be edited until the first value is entered (default)." in page
  assert "editing.values: the values may be edited until the trial is closed (default)." in page
  assert "Change these settings" in page


def testEveryFieldOfTheSchemaIsOnAPageAndEveryFieldAndChoiceHasAName():
  keys = loadCatalog(sourceLocale).keys
  labels: set[str] = set()
  choices: set[str] = set()
  helps: set[str] = set()
  rows: set[str] = set()
  shown: set[str] = set()

  def walk(items, tables: frozenset[str]) -> None:
    for item in items:
      labels.add(labelKey(item.model, item.setting))
      if helpKey(item.model, item.setting) is not None:
        helps.add(helpKey(item.model, item.setting))
      if isinstance(item, FieldGroup):
        if item.repeated and shapeOf(item.name) not in tables and item.setting != "treatments":
          rows.add(f"web.record.row.{item.rowModel}")
        for row in item.rows:
          walk(row, tables)
        continue
      shown.add(shapeOf(item.name))
      if item.kind is FieldKind.choice:
        enumeration = enumerationOf((recordModels | modelsIn(Product) | modelsIn(Instrument) | modelsIn(ServiceRecord) | modelsIn(Batch) | modelsIn(BatchMovement)
                                     | modelsIn(MixAnalysis) | modelsIn(Inspection))[item.model], item.setting)
        choices.update(choiceKey(enumeration, value) for value in item.choices)

  for part in parts.values():
    walk(formItems(TrialPackage, chosen=under(*part.paths, without=part.without)), part.tables)
  walk(formItems(Product), frozenset({"activeSubstances"}))
  for model in (Instrument, ServiceRecord, Batch, BatchMovement, MixAnalysis, Inspection):
    walk(formItems(model), frozenset())
  everyField = {shapeOf(field.name) for field in fields(formItems(TrialPackage))}
  assert everyField - shown == {
    "schemaVersion", "trial.trialCode", "treatments.factorLevels", "trial.protocol.protocolCode", "trial.protocol.version"}
  assert (labels | choices | helps | rows) - keys == set()
  ownNames = {key for key in keys if key.startswith(("web.record.label.", "web.record.choice.", "web.record.help.", "web.record.row."))}
  assert ownNames == {key for key in labels | choices | helps | rows if key.startswith("web.record.")}
  assert {key for key in keys if key.startswith("web.record.part.")} == {
    f"web.record.part.{name}.{what}" for name in parts for what in ("title", "intro")}
  assert {key for key in keys if key.startswith("editing.area.")} == {f"editing.area.{area.value}" for area in EditArea}
  assert {key for key in keys if key.startswith("editing.rule.")} == {f"editing.rule.{rule.value}" for rule in EditRule}
  assert {key for key in keys if key.startswith("web.administration.setting.editing.")} == {
    f"web.administration.setting.editing.{name}" for name in [*(area.value for area in EditArea), "changeReason"]}


def testAnEditOfARecordSomebodyElseChangedSavesNothingAndSaysSo(setup):
  """Two people open the same part; the second is told rather than writing over the first's words."""
  store, client, _ = setup
  ana = RecordPages(client, trialCode)
  ben = RecordPages(client, trialCode)
  anaPage, benPage = ana.show("details"), ben.show("details")
  ana.save("details", {"trial.objective": "What Ana typed"}, page=anaPage)
  refused = ben.send("details", {"trial.site": "What Ben typed"}, page=benPage)
  assert refused.status_code == 409
  assert loadCatalog(sourceLocale).text("web.record.outOfDate") in text(refused)
  held = store.loadPackage(trialCode).trial
  assert held.objective == "What Ana typed" and held.site != "What Ben typed"
  # Opening the page again shows the record as it stands, and saving then works.
  ben.save("details", {"trial.site": "What Ben typed"})
  assert store.loadPackage(trialCode).trial.site == "What Ben typed"
  assert store.loadPackage(trialCode).trial.objective == "What Ana typed"


def testTheRefusedPageShowsWhatIsStoredSoNothingIsSavedOverIt(setup):
  """The refusal says nothing was saved and to open the page again; the page it leaves must not be armed to overwrite."""
  store, client, _ = setup
  ana, ben = RecordPages(client, trialCode), RecordPages(client, trialCode)
  anaPage, benPage = ana.show("details"), ben.show("details")
  ana.save("details", {"trial.objective": "What Ana typed"}, page=anaPage)
  refused = ben.send("details", {"trial.site": "What Ben typed"}, page=benPage)
  assert refused.status_code == 409
  # Saving again from the page the refusal left must not write over Ana's record.
  again = client.post(ben.address("details"), data=MultiDict(filled(recordForm(text(refused)), {}, True)))
  assert store.loadPackage(trialCode).trial.objective == "What Ana typed"
  assert again.status_code in (200, 409)
  assert store.loadPackage(trialCode).trial.site != "What Ben typed"
