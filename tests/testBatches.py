# SPDX-License-Identifier: Apache-2.0
"""Batches of a substance: what each was determined to be, where its amounts went, and what mixtures made from it were found to be."""

import copy
import datetime

import pytest
from markupsafe import escape

from openfurrow import TrialPackage, Workspace
from openfurrow.i18n import translatorFor
from openfurrow.identity import Permission, RoleAssignment
from openfurrow.schema.batch import Batch, BatchMovement, Characterization, MixAnalysis, MovementKind, recoveryPercent
from openfurrow.schema.product import Product
from openfurrow.schema.quantity import Quantity
from openfurrow.service import createApp
from openfurrow.store import NotFoundError, StoreError
from openfurrow.workspace import NotPermitted

from storeHelpers import standardPath, standardStudy

english = translatorFor("en-US")
password = "correct horse battery"
origin = {"Origin": "http://localhost"}
code = "ESV-2025-01"
start = datetime.datetime(2026, 6, 1, 9, 0, tzinfo=datetime.UTC)


@pytest.fixture
def location(newStore):
  return newStore("batches")


def withMix(validPackageDict, batches=(("Fungicide A", "L-2026-03"),)):
  package = copy.deepcopy(validPackageDict)
  package["applications"][0]["date"] = "2026-03-02"
  package["applications"][1]["date"] = "2026-05-06"
  package["assessments"][0]["date"] = "2026-05-11"
  package["applications"][0]["mix"] = [{"product": product, "batchCode": lot, "amount": {"value": 0.5, "unit": "L"}} for product, lot in batches]
  return package


@pytest.fixture
def store(location, validPackageDict):
  workspace = Workspace.create(location, clock=lambda: start)
  standardStudy(workspace)
  for name in ("Fungicide A", "Fungicide B"):
    workspace.saveProduct(Product(name=name, formulationType="SC"))
  workspace.addPackage(TrialPackage.model_validate(withMix(validPackageDict)), standardPath)
  return workspace


def characterized() -> Characterization:
  return Characterization(determinedOn="2026-02-10", determinedBy="Station laboratory", method="HPLC",
                          strength=Quantity(value=480.0, unit="g/L"), purity=98.4, documentReference="Binder 7, page 12")


def aBatch(product="Fungicide A", batchCode="L-2026-03", characterization=...) -> Batch:
  return Batch(batchCode=batchCode, product=product, characterization=characterized() if characterization is ... else characterization,
               stableUntil="2027-02-10", storedAt="Cool and dry, under 25 C")


def testABatchBelongsToAProductOfTheCatalog(store):
  with pytest.raises(NotFoundError, match="the catalog has no product 'Fungicide C'"):
    store.saveBatch(aBatch(product="Fungicide C"))
  store.saveBatch(aBatch(product="fungicide a"))
  [held] = store.batches()
  assert held.product == "Fungicide A" and held.batchCode == "L-2026-03"
  assert store.batch("FUNGICIDE A", "L-2026-03") == held
  assert store.batches("Fungicide B") == [] and store.batches("Fungicide A") == [held]


def testACharacterizationSaysWhatWasFound(store):
  with pytest.raises(ValueError, match="says what was found: the strength, the purity, or the composition"):
    Characterization(determinedOn="2026-02-10", determinedBy="Station laboratory")
  with pytest.raises(ValueError, match="the strength must be greater than zero"):
    Characterization(determinedOn="2026-02-10", determinedBy="Station laboratory", strength=Quantity(value=0.0, unit="g/L"))
  told = characterized()
  store.saveBatch(aBatch())
  assert store.batch("Fungicide A", "L-2026-03").characterization == told


def testEveryAmountIsRecordedAndAReserveSampleNamesItsTrial(store):
  store.saveBatch(aBatch())
  with pytest.raises(ValueError, match="a reserve sample is held back for one trial"):
    BatchMovement(batchCode="L-2026-03", product="Fungicide A", kind=MovementKind.reserved, happenedOn="2026-02-20", party="Cabinet 2")
  received = store.recordMovement(BatchMovement(batchCode="L-2026-03", product="Fungicide A", kind=MovementKind.received, happenedOn="2026-02-20",
                                                amount=Quantity(value=5.0, unit="L"), party="Agri Supplies"))
  assert received.movementID > 0 and received.product == "Fungicide A"
  store.recordMovement(BatchMovement(batchCode="L-2026-03", product="Fungicide A", kind=MovementKind.distributed, happenedOn="2026-03-01",
                                     amount=Quantity(value=0.5, unit="L"), party="North Field crew", trialCode=code))
  store.recordMovement(BatchMovement(batchCode="L-2026-03", product="Fungicide A", kind=MovementKind.reserved, happenedOn="2026-03-02",
                                     amount=Quantity(value=0.1, unit="L"), party="Cabinet 2, shelf A", trialCode=code))
  assert [one.kind for one in store.batchMovements("Fungicide A", "L-2026-03")] == [MovementKind.reserved, MovementKind.distributed, MovementKind.received]
  assert [one.kind for one in store.batchMovements(trialCode=code)] == [MovementKind.reserved, MovementKind.distributed]
  with pytest.raises(StoreError, match="name the product with it"):
    store.batchMovements(batchCode="L-2026-03")
  with pytest.raises(NotFoundError, match="trial 'NOPE' not found"):
    store.recordMovement(BatchMovement(batchCode="L-2026-03", product="Fungicide A", kind=MovementKind.distributed, happenedOn="2026-03-01",
                                       party="Someone", trialCode="NOPE"))
  with pytest.raises(NotFoundError, match="no batch 'L-2026-04' of 'Fungicide A'"):
    store.recordMovement(BatchMovement(batchCode="L-2026-04", product="Fungicide A", kind=MovementKind.received, happenedOn="2026-03-01", party="Agri Supplies"))


def testWhatAMixtureWasFoundToBe(store):
  store.saveBatch(aBatch())
  with pytest.raises(ValueError, match="says what was found: its concentration, how evenly it was mixed, or how long it held"):
    MixAnalysis(batchCode="L-2026-03", product="Fungicide A", trialCode=code, sampledOn="2026-03-02", determinedBy="Station laboratory")
  with pytest.raises(ValueError, match="give both in one unit"):
    MixAnalysis(batchCode="L-2026-03", product="Fungicide A", trialCode=code, sampledOn="2026-03-02", determinedBy="Station laboratory",
                expected=Quantity(value=1.0, unit="g/L"), found=Quantity(value=1.0, unit="mg/L"))
  analysis = store.recordMixAnalysis(MixAnalysis(
    batchCode="L-2026-03", product="Fungicide A", trialCode=code, applicationCode="GS31", sampledOn="2026-03-02", determinedBy="Station laboratory",
    expected=Quantity(value=2.4, unit="g/L"), found=Quantity(value=2.28, unit="g/L"), uniformityPercent=3.1, stableForHours=24.0,
    documentReference="Binder 7, page 20"))
  assert analysis.analysisID > 0 and recoveryPercent(analysis) == pytest.approx(95.0)
  assert [one.analysisID for one in store.mixAnalyses(trialCode=code)] == [analysis.analysisID]
  assert store.mixAnalyses("Fungicide B") == []
  assert recoveryPercent(analysis.model_copy(update={"found": None})) is None


def testABatchWithARecordStays(store):
  store.saveBatch(aBatch())
  store.saveBatch(aBatch(batchCode="L-2026-04"))
  store.deleteBatch("Fungicide A", "L-2026-04")
  assert [one.batchCode for one in store.batches()] == ["L-2026-03"]
  store.recordMovement(BatchMovement(batchCode="L-2026-03", product="Fungicide A", kind=MovementKind.received, happenedOn="2026-02-20", party="Agri Supplies"))
  with pytest.raises(StoreError, match="has a record of where it went"):
    store.deleteBatch("Fungicide A", "L-2026-03")


def testTheMixtureOfAnApplicationNamesWhatWasAppliedAtIt(validPackageDict):
  package = withMix(validPackageDict)
  package["applications"][0]["mix"] = [{"product": "Fungicide B", "batchCode": "L-1"}]
  with pytest.raises(ValueError, match="the mixture holds 'Fungicide B', which no treatment takes at it"):
    TrialPackage.model_validate(package)
  package["applications"][0]["mix"] = [{"product": "Fungicide A", "batchCode": "L-1"}, {"product": "Fungicide A", "batchCode": "L-1"}]
  with pytest.raises(ValueError, match="is in the mixture of the application more than once"):
    TrialPackage.model_validate(package)


def testTheTrialKeepsItsMixtureAndNamesItsBatches(store):
  store.saveBatch(aBatch())
  package = store.loadPackage(code)
  [one] = package.applications[0].mix
  assert (one.product, one.batchCode, one.amount.value, one.amount.unit) == ("Fungicide A", "L-2026-03", 0.5, "L")
  held = store.batchesInTheMixtures(code)
  assert [batch.batchCode for batch in held.batches] == ["L-2026-03"] and held.missing == []
  store.deleteBatch("Fungicide A", "L-2026-03")
  gone = store.batchesInTheMixtures(code)
  assert gone.batches == [] and gone.missing == ["Fungicide A L-2026-03"]


def testAReserveSampleIsDueWhereTheWorkRanOverFourWeeks(store, validPackageDict):
  store.saveBatch(aBatch())
  assert store.batchesInTheMixtures(code).reserveSamplesDue == ["Fungicide A L-2026-03"]
  store.recordMovement(BatchMovement(batchCode="L-2026-03", product="Fungicide A", kind=MovementKind.reserved, happenedOn="2026-03-02",
                                     amount=Quantity(value=0.1, unit="L"), party="Cabinet 2", trialCode=code))
  assert store.batchesInTheMixtures(code).reserveSamplesDue == []

  brief = withMix(validPackageDict)
  brief["trial"]["trialCode"] = "SHORT-1"
  brief["applications"][1]["date"] = "2026-03-10"
  brief["assessments"][0]["date"] = "2026-03-20"
  store.addPackage(TrialPackage.model_validate(brief), standardPath)
  assert store.batchesInTheMixtures("SHORT-1").reserveSamplesDue == []


def testTheReportNamesEachBatchAndTheMixtureItWasMadeFrom(store):
  store.saveBatch(aBatch())
  report = store.buildReport(code)
  assert f"## {english.text('report.heading.substances')}" in report
  assert "| Fungicide A | L-2026-03 |" in report.replace("  ", " ") or "Fungicide A | L-2026-03" in report
  assert "480 g/L" in report and "98.4%" in report and "Binder 7, page 12" in report
  assert "Fungicide A L-2026-03 (0.5 L)" in report
  assert english.text("report.substances.notCharacterized") not in report
  store.saveBatch(aBatch(characterization=None))
  assert english.text("report.substances.notCharacterized") in store.buildReport(code)


def testAReportWithoutBatchesHasNoSubstancesSection(store, validPackageDict):
  package = copy.deepcopy(validPackageDict)
  package["trial"]["trialCode"] = "PLAIN-1"
  store.addPackage(TrialPackage.model_validate(package), standardPath)
  assert f"## {english.text('report.heading.substances')}" not in store.buildReport("PLAIN-1")


def pageOf(response):
  return response.get_data(as_text=True)


def testTheBatchPagesShowAndTakeWhatIsRecorded(store, location):
  store.saveBatch(aBatch())
  store.recordMovement(BatchMovement(batchCode="L-2026-03", product="Fungicide A", kind=MovementKind.reserved, happenedOn="2026-03-02",
                                     amount=Quantity(value=0.1, unit="L"), party="Cabinet 2", trialCode=code))
  client = createApp(location).test_client()
  page = pageOf(client.get("/batches"))
  assert "L-2026-03" in page and "480" in page and english.text("web.batches.nothing") not in page
  assert english.text("web.batches.reserved") in page
  assert "L-2026-03" not in pageOf(client.get("/batches?find=nothing"))

  one = pageOf(client.get("/batch?product=Fungicide A&batch=L-2026-03"))
  assert "Station laboratory" in one and "Cabinet 2" in one and english.text("web.batches.noMovements") not in one
  assert english.text("web.batches.noAnalyses") in one
  assert client.get("/batch?product=Fungicide A").status_code == 404

  assert client.post("/batches/edit", data={"batchCode": "L-2026-09", "product": "Fungicide A", "labelled": "yes",
                                            "characterization.determinedOn": "2026-05-01", "characterization.determinedBy": "Station laboratory",
                                            "characterization.purity": "97.2"}, headers=origin).status_code == 302
  assert store.batch("Fungicide A", "L-2026-09").characterization.purity == pytest.approx(97.2)
  refused = client.post("/batches/edit", data={"batchCode": "L-2026-10", "product": "Fungicide C", "labelled": "yes"}, headers=origin)
  assert refused.status_code == 400 and escape("the catalog has no product 'Fungicide C'") in pageOf(refused)

  address = "/batch/movement?product=Fungicide A&batch=L-2026-03"
  assert client.post(address, data={"kind": "received", "happenedOn": "2026-02-20", "party": "Agri Supplies",
                                    "amount.value": "5", "amount.unit": "L"}, headers=origin).status_code == 302
  assert [one.party for one in store.batchMovements("Fungicide A", "L-2026-03", )][-1] == "Agri Supplies"
  problem = client.post(address, data={"kind": "reserved", "happenedOn": "2026-02-20", "party": "Cabinet 2"}, headers=origin)
  assert problem.status_code == 400 and "held back for one trial" in pageOf(problem)

  analysis = "/batch/analysis?product=Fungicide A&batch=L-2026-03"
  assert client.post(analysis, data={"trialCode": code, "applicationCode": "GS31", "sampledOn": "2026-03-02", "determinedBy": "Station laboratory",
                                     "expected.value": "2.4", "expected.unit": "g/L", "found.value": "2.28", "found.unit": "g/L",
                                     "uniformityPercent": "3.1"}, headers=origin).status_code == 302
  [kept] = store.mixAnalyses("Fungicide A", "L-2026-03")
  assert kept.found.value == pytest.approx(2.28)
  assert english.text("report.value.percent", value=english.significant(95.0)) in pageOf(client.get("/batch?product=Fungicide A&batch=L-2026-03"))


def testTheTrialPageNamesItsBatchesAndWhatIsMissing(store, location):
  client = createApp(location).test_client()
  page = pageOf(client.get(f"/trials/{code}"))
  assert english.text("web.batches.missing") in page and "Fungicide A L-2026-03" in page
  assert english.text("web.batches.reserveDue") not in page
  store.saveBatch(aBatch())
  page = pageOf(client.get(f"/trials/{code}"))
  assert english.text("web.batches.missing") not in page and "L-2026-03" in page
  assert english.text("web.batches.reserveDue") not in page
  store.setSetting(f"trial:{code}", "records.underGLP", True)
  page = pageOf(client.get(f"/trials/{code}"))
  assert english.text("web.batches.reserveDue") in page
  store.recordMovement(BatchMovement(batchCode="L-2026-03", product="Fungicide A", kind=MovementKind.reserved, happenedOn="2026-03-02",
                                     amount=Quantity(value=0.1, unit="L"), party="Cabinet 2", trialCode=code))
  assert english.text("web.batches.reserveDue") not in pageOf(client.get(f"/trials/{code}"))


def testOnlyAHolderOfManageRegistryChangesTheBatches(store, location):
  store.saveBatch(aBatch())
  for userName, roleCode in (("vic", "viewer"), ("tia", "trialManager"), ("ada", "administrator")):
    store.createAccount(userName, userName.title(), None, password)
    store.assignRole(RoleAssignment(roleCode=roleCode, scope="server" if roleCode == "administrator" else f"place:{standardPath}", userName=userName))
  store.setSetting("server", "identity.signInMode", "accounts")

  def acting(userName):
    _, token = store.signIn(userName, password, "web")
    return store.actingAs(store.actorForSession(token, "web"))

  vic, tia = acting("vic"), acting("tia")
  assert Permission.manageRegistry not in vic.permissionsAt("server")
  with pytest.raises(NotPermitted, match="vic may not manageRegistry"):
    vic.saveBatch(aBatch(batchCode="L-2026-05"))
  assert [batch.batchCode for batch in vic.batches()] == ["L-2026-03"]
  tia.saveBatch(aBatch(batchCode="L-2026-05"))
  assert len(tia.batches()) == 2

  client = createApp(location).test_client()
  assert client.post("/signin", data={"userName": "vic", "password": password}, headers=origin).status_code == 302
  assert english.text("web.batches.add") not in pageOf(client.get("/batches"))
  refused = client.post("/batches/edit", data={"batchCode": "L-2026-07", "product": "Fungicide A", "labelled": "yes"}, headers=origin)
  assert refused.status_code == 403 and '<span class="code">manageRegistry</span>' in pageOf(refused)


def testTheAPIAnswersTheBatchesTheirAmountsAndTheirMixtures(store, location):
  store.saveBatch(aBatch())
  store.recordMovement(BatchMovement(batchCode="L-2026-03", product="Fungicide A", kind=MovementKind.received, happenedOn="2026-02-20",
                                     amount=Quantity(value=5.0, unit="L"), party="Agri Supplies"))
  store.recordMixAnalysis(MixAnalysis(batchCode="L-2026-03", product="Fungicide A", trialCode=code, sampledOn="2026-03-02",
                                      determinedBy="Station laboratory", found=Quantity(value=2.28, unit="g/L")))
  client = createApp(location).test_client()
  [batch] = client.get("/api/v1/batches?product=Fungicide A").get_json()
  assert batch["batchCode"] == "L-2026-03" and batch["characterization"]["purity"] == pytest.approx(98.4)
  [movement] = client.get("/api/v1/batch-movements?product=Fungicide A&batch=L-2026-03").get_json()
  assert movement["kind"] == "received" and movement["amount"]["value"] == pytest.approx(5.0)
  [analysis] = client.get(f"/api/v1/mix-analyses?trial={code}").get_json()
  assert analysis["found"]["unit"] == "g/L"
  assert client.get("/api/v1/batches?product=Fungicide B").get_json() == []
