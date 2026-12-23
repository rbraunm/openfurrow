# SPDX-License-Identifier: Apache-2.0
"""Protocols, the product catalog, and what is attached to a trial."""

import datetime
import io
import json
import zipfile

import pytest
from pydantic import ValidationError

from analysisDocuments import codes, documentOf, kinds
from openfurrow.cli.main import main
from openfurrow.exchange import ExchangeError
from openfurrow.identity import Actor, Permission, RoleAssignment, RoleDefinition
from openfurrow.schema import TrialPackage
from openfurrow.schema.product import Product, labelFindings
from openfurrow.schema.protocol import Protocol, differencesFrom
from openfurrow.schema.trialPackage import TrialMetadata
from openfurrow.service import createApp
from openfurrow.workspace import NotFoundError, NotPermitted, StoreError, Workspace
from storeHelpers import standardStudy

photo = b"\xff\xd8\xff\xe0" + b"picture" * 20


@pytest.fixture
def location(newStore):
  return newStore("registry")


@pytest.fixture
def store(location):
  workspace = Workspace.create(location, Actor.operator("test"))
  data = json.loads(kinds["blocks"]().package.model_dump_json())
  data["applications"] = [{"applicationCode": "A", "timing": "BBCH 31", "date": "2026-05-02", "windSpeed": {"value": 2, "unit": "m/s"}}]
  data["treatments"][1]["lines"] = [{"product": "Fungicide X", "rate": {"value": 0.8, "unit": "L/ha"}, "rateBasis": "formulatedProduct",
                                     "applicationCodes": ["A"]}]
  data["assessments"][0] |= {"date": "2026-08-01", "assessedBy": "Ana"}
  workspace.addPackage(TrialPackage.model_validate(data), standardStudy(workspace))
  yield workspace
  workspace.close()


facts = TrialMetadata(trialCode="NEXT-1", title="Second site", crop="Wheat", season="2027", site="South", objective="Compare", year=2027)


def testAProtocolKeepsThePlanAndNotWhatOnlyTheTrialSays(store):
  held = store.protocolFromTrial("KIT-1", "SEED-26", " First version ")
  assert (held.version, held.note, held.protocol.crop) == (1, "First version", "Wheat")
  plan = held.protocol.plan
  assert plan["applications"] == [{"applicationCode": "A", "timing": "BBCH 31"}]
  assert plan["assessments"] == [{"assessmentCode": "YIELD", "ratingCode": "YIELD", "timing": "Harvest"}]
  assert plan["design"] == {"replications": 4, "randomizationMethod": "sha256FisherYates1"} and "trial" not in plan
  with pytest.raises(StoreError, match="protocol 'SEED-26' already says this, as version 1"):
    store.protocolFromTrial("KIT-1", "SEED-26")


def testATrialMadeFromAProtocolFollowsItUntilItsPlanIsChanged(store):
  store.protocolFromTrial("KIT-1", "SEED-26")
  made = store.addTrialFromProtocol("SEED-26", 1, facts, store.placeOf("KIT-1"), seed=11)
  assert (made.trial.protocol.protocolCode, made.trial.protocol.version, made.design.randomizationSeed) == ("SEED-26", 1, 11)
  assert [plot.treatmentCode for plot in store.layoutFor("NEXT-1").plots] != [plot.treatmentCode for plot in store.layoutFor("KIT-1").plots]
  assert store.protocolDifferences("NEXT-1") == [] and store.protocolDifferences("KIT-1") is None
  assert "The trial plans what its protocol says." in store.buildReport("NEXT-1")
  package = store.loadPackage("NEXT-1")
  line = package.treatments[1].lines[0].model_copy(update={"rate": package.treatments[1].lines[0].rate.model_copy(update={"value": 0.6})})
  store.editPackage("NEXT-1", package.model_copy(update={"treatments": [
    package.treatments[0], package.treatments[1].model_copy(update={"lines": [line], "name": "Lower rate"}), *package.treatments[2:]]}))
  assert store.protocolDifferences("NEXT-1") == [
    "treatments a-1 name: Treatment a-1 -> Lower rate", "treatments a-1 lines Fungicide X rate: 0.8 L/ha -> 0.6 L/ha"]
  assert "- treatments a-1 lines Fungicide X rate: 0.8 L/ha -> 0.6 L/ha" in store.buildReport("NEXT-1")
  second = store.protocolFromTrial("NEXT-1", "SEED-26", "Lower rate")
  assert second.version == 2 and [one.version for one in store.protocolVersions("SEED-26")] == [2, 1]
  assert store.protocolVersion("SEED-26", 1).protocol.plan["treatments"][1]["lines"][0]["rate"]["value"] == 0.8
  assert [(one.protocolCode, one.latestVersion, one.trialCount) for one in store.protocols()] == [("SEED-26", 2, 1)]
  made = store.protocolProgress("SEED-26")
  assert [(one.trialCode, one.version, one.isLatestVersion) for one in made] == [("NEXT-1", 1, False)]
  with pytest.raises(NotFoundError, match="protocol 'SEED-26' has no version 3"):
    store.addTrialFromProtocol("SEED-26", 3, facts, None)


def testAnEntryAddedOrTakenAwayIsADifference():
  package = kinds["blocks"]().package
  protocol = Protocol.fromPackage("P", package)
  fewer = package.model_copy(update={"treatments": package.treatments[:-1]})
  [gone] = differencesFrom(protocol, fewer)
  assert gone.startswith('treatments B"2: {') and gone.endswith("} -> -")
  [added] = differencesFrom(Protocol.fromPackage("P", fewer), package)
  assert added.startswith('treatments B"2: - -> {')
  redrawn = package.model_copy(update={"design": package.design.model_copy(update={"randomizationSeed": 999})})
  assert differencesFrom(protocol, redrawn) == []


def product(**changes):
  return Product.model_validate({
    "name": "Fungicide X", "kind": "fungicide", "formulationType": "SC", "registrationNumber": "100-1098",
    "activeSubstances": [{"name": "azoxystrobin", "concentration": {"value": 250, "unit": "g/L"}}],
    "labelRates": [{"crop": "wheat", "highest": {"value": 1.0, "unit": "L/ha"}, "perSeason": {"value": 1.5, "unit": "L/ha"}}]} | changes)


@pytest.mark.parametrize("rate, applications, rates, findings", [
  ({"value": 1.0, "unit": "L/ha"}, ["A"], None, []),
  ({"value": 1.2, "unit": "L/ha"}, ["A"], None, ["1.2 L/ha is above the label's 1 L/ha"]),
  ({"value": 0.9, "unit": "L/ha"}, ["A", "B"], None, ["1.8 L/ha over 2 applications is above the label's 1.5 L/ha a season"]),
  ({"value": 900, "unit": "mL/ha"}, ["A"], None, ["the rate is in mL/ha, the label's in L/ha; they are not compared"]),
  ({"value": 0.9, "unit": "L/ha"}, ["A"], [{"crop": "Barley", "highest": {"value": 1, "unit": "L/ha"}}], ["the label in the catalog has no use on Wheat"]),
  ({"value": 9, "unit": "L/ha"}, ["A"], [], []),
])
def testAPlannedRateIsHeldAgainstTheLabel(rate, applications, rates, findings):
  data = json.loads(kinds["blocks"]().package.model_dump_json())
  data["applications"] = [{"applicationCode": "A"}, {"applicationCode": "B"}]
  data["treatments"][1]["lines"] = [{"product": "fungicide x", "rate": rate, "rateBasis": "formulatedProduct", "applicationCodes": applications}]
  held = product() if rates is None else product(labelRates=rates)
  assert labelFindings(TrialPackage.model_validate(data), {"fungicide x": held}) == [f"treatment a-1, fungicide x: {finding}" for finding in findings]


def testALabelsRatesAgreeWithOneAnother():
  with pytest.raises(ValidationError, match="the lowest rate 2 is above the highest 1"):
    product(labelRates=[{"lowest": {"value": 2, "unit": "L/ha"}, "highest": {"value": 1, "unit": "L/ha"}}])
  with pytest.raises(ValidationError, match="give a label's rates in one unit"):
    product(labelRates=[{"perSeason": {"value": 2, "unit": "kg/ha"}, "highest": {"value": 1, "unit": "L/ha"}}])


def testTheCatalogFillsInWhatATrialsLinesLeaveOutAndChangesNoTrialByItself(store):
  store.saveProduct(product())
  with pytest.raises(StoreError, match="the catalog has a product 'FUNGICIDE  X' already"):
    store.saveProduct(product(name="FUNGICIDE  X"))
  before = store.contentHashFor("KIT-1")
  filled = store.filledFromCatalog("KIT-1").treatments[1].lines[0]
  assert (filled.kind.value, filled.formulationType, filled.activeSubstances[0].name, filled.rate.value) == ("fungicide", "SC", "azoxystrobin", 0.8)
  assert store.contentHashFor("KIT-1") == before
  store.saveProduct(product(name="Fungicide X Plus", formulationType="WG"), was="fungicide x")
  assert [one.name for one in store.products()] == ["Fungicide X Plus"]
  assert store.filledFromCatalog("KIT-1") == store.loadPackage("KIT-1")
  event = store.auditEvents()[0]
  assert (event.action, event.detail["before"]["name"], event.detail["after"]["name"]) == ("product.save", "Fungicide X", "Fungicide X Plus")
  store.deleteProduct("Fungicide X Plus")
  assert store.products() == []


def testAnAttachmentIsKeptByteForByteAndTravelsWithTheTrial(store, newStore):
  added = store.addAttachment("KIT-1", "plot 101.jpg", photo, " Lodging ", None, 101, "YIELD")
  store.addAttachment("KIT-1", "report.pdf", b"%PDF-1.7 lab")
  assert (added.mediaType, added.caption, added.isPicture) == ("image/jpeg", "Lodging", True)
  assert store.attachment("KIT-1", added.attachmentID) == (added, photo)
  hashBefore = store.contentHashFor("KIT-1")
  assert f"| Lodging | 101 | YIELD | plot 101.jpg | {added.sha256} |" in store.buildReport("KIT-1")
  target = Workspace.create(newStore("target"), Actor.operator("test"))
  target.addBundle(store.bundleFor("KIT-1"), standardStudy(target))
  assert [one.record() for one in target.attachments("KIT-1")] == [one.record() for one in store.attachments("KIT-1")]
  assert target.attachment("KIT-1", target.attachments("KIT-1")[0].attachmentID)[1] == photo and target.contentHashFor("KIT-1") == hashBefore
  target.close()
  store.removeAttachment("KIT-1", added.attachmentID, "Wrong plot")
  assert [one.fileName for one in store.attachments("KIT-1")] == ["report.pdf"]
  gone = store.auditEvents("trial:KIT-1")[0]
  assert (gone.action, gone.detail["reason"], gone.detail["sha256"]) == ("attachment.remove", "Wrong plot", added.sha256)


@pytest.mark.parametrize(("content", "kind", "heard"), [
  (bytes((0x1A, 0x45, 0xDF, 0xA3)) + b"x" * 30 + b"A_OPUS", "audio/webm", True),
  (bytes((0x1A, 0x45, 0xDF, 0xA3)) + b"x" * 30 + b"V_VP9" + b"A_OPUS", "video/webm", False),
  (b"RIFF" + bytes(4) + b"WAVE" + b"x" * 20, "audio/wav", True),
  (bytes(4) + b"ftypM4A " + b"x" * 20 + b"mp4a", "audio/mp4", True),
  (bytes(4) + b"ftypisom" + b"x" * 20 + b"avc1mp4a", "video/mp4", False),
  (b"OggS" + b"x" * 20, "audio/ogg", True),
])
def testARecordingOfAPlotIsKnownBySoundAndPlayedBack(store, location, content, kind, heard):
  """What a file is comes from its bytes: a container that holds sound alone is a recording, one that also holds pictures is not."""
  added = store.addAttachment("KIT-1", "said.bin", content, "What the plot looked like", None, 101)
  assert (added.mediaType, added.isRecording, added.isPicture) == (kind, heard, False)
  page = createApp(location).test_client().get(f"/trials/KIT-1/attachments")
  assert (f'<audio controls preload="none" src="/trials/KIT-1/attachments/{added.attachmentID}">' in page.get_data(as_text=True)) is heard
  served = createApp(location).test_client().get(f"/trials/KIT-1/attachments/{added.attachmentID}")
  assert served.mimetype == (kind if heard else "application/octet-stream")
  store.removeAttachment("KIT-1", added.attachmentID, "test")


@pytest.mark.parametrize("arguments, message", [
  (("a.jpg", b""), "'a.jpg' is empty"), (("a\t.jpg", photo), "is not a file name to keep"), (("a.jpg", photo, "", None, 999), "has no plot 999"),
  (("a.jpg", photo, "", None, None, "NOPE"), "has no assessment 'NOPE'"),
])
def testAnAttachmentThatCannotBeKeptIsRefused(store, arguments, message):
  with pytest.raises(StoreError, match=message):
    store.addAttachment("KIT-1", *arguments)
  assert store.attachments("KIT-1") == []


def testABundleWithAChangedAttachmentIsRefused(store, newStore):
  added = store.addAttachment("KIT-1", "a.jpg", photo)
  out = io.BytesIO()
  with zipfile.ZipFile(io.BytesIO(store.bundleFor("KIT-1"))) as source, zipfile.ZipFile(out, "w") as target:
    for name in source.namelist():
      target.writestr(name, b"other" if name == f"attachments/{added.sha256}" else source.read(name))
  other = Workspace.create(newStore("target"), Actor.operator("test"))
  with pytest.raises(ExchangeError, match="manifest names for attachment 'a.jpg'"):
    other.addBundle(out.getvalue(), standardStudy(other))
  other.close()


def testWhoMayDoWhat(store):
  store.defineRole(RoleDefinition(roleCode="photographer", name="Photographer", permissions=frozenset({Permission.view, Permission.enterValues})))
  place = store.placeOf("KIT-1")
  acting = {}
  for userName, role in (("pia", "photographer"), ("max", "trialManager"), ("vic", "viewer")):
    store.createAccount(userName, userName.title(), None, "a long enough password")
    store.assignRole(RoleAssignment(roleCode=role, scope=f"place:{place}", userName=userName))
    acting[userName] = store.actingAs(store.actorForSession(store.signIn(userName, "a long enough password", "web")[1], "web"))
  added = acting["pia"].addAttachment("KIT-1", "a.jpg", photo)
  assert added.addedBy.name == "pia"
  for attempt in (lambda: acting["vic"].addAttachment("KIT-1", "a.jpg", photo), lambda: acting["pia"].removeAttachment("KIT-1", added.attachmentID, "x"),
                  lambda: acting["pia"].protocolFromTrial("KIT-1", "P"), lambda: acting["vic"].saveProduct(product())):
    with pytest.raises(NotPermitted):
      attempt()
  # A manager of one place adds to the catalog every place draws on.
  acting["max"].saveProduct(product())
  assert acting["vic"].products() == [product()]
  assert acting["max"].protocolFromTrial("KIT-1", "P").addedByName == "max"


def testThePagesKeepAttachments(store, location):
  client = createApp(location).test_client()
  sent = client.post("/trials/KIT-1/attachments", data={"files": (io.BytesIO(photo), "field.jpg"), "caption": "Bare <patch>", "plotNumber": "102"},
                     content_type="multipart/form-data")
  assert sent.status_code == 302
  page = client.get("/trials/KIT-1/attachments").get_data(as_text=True)
  assert "Bare &lt;patch&gt;" in page and '<img src="/trials/KIT-1/attachments/1"' in page
  shown = client.get("/trials/KIT-1/attachments/1")
  assert (shown.data, shown.mimetype, shown.headers["X-Content-Type-Options"]) == (photo, "image/jpeg", "nosniff")
  store.addAttachment("KIT-1", "page.html", b"<script>alert(1)</script>")
  held = client.get("/trials/KIT-1/attachments/2")
  assert held.mimetype == "application/octet-stream" and held.headers["Content-Disposition"].startswith("attachment")
  assert client.post("/trials/KIT-1/attachments", data={"remove": "2", "reason": ""}).status_code == 400
  assert client.post("/trials/KIT-1/attachments", data={"remove": "2", "reason": "Test"}).status_code == 302


def testThePagesMakeTrialsFromProtocolsAndHoldRatesAgainstLabels(store, location):
  client = createApp(location).test_client()
  assert client.post("/trials/KIT-1/protocol", data={"protocolCode": "SEED-26", "note": "One"}).location == "/protocols/SEED-26"
  page = client.get("/protocols/SEED-26").get_data(as_text=True)
  assert "A new trial from this version" in page and "Fungicide X" in page
  typed = {"version": "1", "trialCode": "NEXT-1", "title": "South", "season": "2027", "year": "2027", "site": "South", "investigator": "", "organization": "",
           "seed": "5", "place": store.placeOf("KIT-1")}
  assert client.post("/protocols/SEED-26?version=1", data=typed).location == "/trials/NEXT-1" and store.loadPackage("NEXT-1").trial.year == 2027
  problem = client.post("/protocols/SEED-26?version=1", data=typed | {"trialCode": "NEXT-2", "title": ""})
  assert problem.status_code == 400 and 'value="NEXT-2"' in problem.get_data(as_text=True)

  form = {"name": "Fungicide X", "kind": "fungicide", "formulationType": "SC", "activeSubstances.rows": "1", "activeSubstances.0.name": "azoxystrobin",
          "activeSubstances.0.concentration.value": "250", "activeSubstances.0.concentration.unit": "g/L", "registrationNumber": "100-1098", "registrant": "",
          "labelRates.rows": "1", "labelRates.0.highest.value": "0.5", "labelRates.0.highest.unit": "L/ha", "notes": "", "save": "yes"}
  form |= {f"labelRates.0.{name}": "" for name in ("crop", "target", "lowest.value", "lowest.unit", "perSeason.value", "perSeason.unit", "preHarvestDays",
                                                   "reEntryHours", "notes")}
  assert client.post("/products/edit", data=form).location == "/products"
  assert "0.8 L/ha is above the label&#39;s 0.5 L/ha" in client.get("/trials/KIT-1").get_data(as_text=True)
  assert '<option value="Fungicide X"></option>' in client.get("/trials/KIT-1/record/products").get_data(as_text=True)
  assert client.post("/trials/KIT-1/record/products/from-catalog").status_code == 302
  assert store.loadPackage("KIT-1").treatments[1].lines[0].formulationType == "SC"
  assert "azoxystrobin" in client.get("/products?find=azoxy").get_data(as_text=True)
  assert "No product is found." in client.get("/products?find=zzz").get_data(as_text=True)
  assert client.post("/products/edit?name=Fungicide%20X", data=form | {"name": " "}).status_code == 400

  listed = client.get("/?year=2027").get_data(as_text=True)
  assert "NEXT-1" in listed and "KIT-1" not in listed
  assert "No trial fits what is looked for." in client.get("/?find=nothing").get_data(as_text=True)
  for locale in ("en-GB", "es", "fr", "ar"):
    for address in ("/", "/protocols", "/protocols/SEED-26", "/products", "/products/edit", "/trials/KIT-1/attachments", "/trials/NEXT-1/protocol"):
      assert client.get(address, query_string={"locale": locale} | ({"name": "Fungicide X"} if "edit" in address else {})).status_code == 200, address


def testTheAPIAndTheCommandLineDoTheSame(store, location, tmp_path, capsys):
  client = createApp(location).test_client()
  assert client.put("/api/v1/products/Fungicide%20X", data=product().model_dump_json()).get_json()[0]["registrationNumber"] == "100-1098"
  assert client.post("/api/v1/trials/KIT-1/attachments?fileName=a.jpg&plot=101&takenOn=2026-06-01", data=photo).status_code == 201
  assert client.get("/api/v1/trials/KIT-1/attachments/1").data == photo

  def said(*words, code=0):
    assert main([words[0], words[1], location, *words[2:]]) == code
    return capsys.readouterr().out

  place = store.placeOf("KIT-1")
  assert said("protocol", "from-trial", "KIT-1", "SEED-26") == "Added protocol 'SEED-26' version 1\n"
  assert json.loads(said("protocol", "show", "SEED-26"))["protocolCode"] == "SEED-26"
  assert said("protocol", "new-trial", "SEED-26", "NEXT-1", "--season", "2027", "--site", "South", "--place", place, "--seed", "3").endswith("seed 3\n")
  assert said("protocol", "differences", "NEXT-1") == "(none)\n"
  made = client.post(f"/api/v1/protocols/SEED-26/1/trials?place={place}", data=facts.model_copy(update={"trialCode": "NEXT-3"}).model_dump_json())
  assert made.status_code == 201 and made.get_json()["trialCode"] == "NEXT-3"
  assert said("product", "export", str(tmp_path / "c.json")).startswith("Wrote")
  assert said("product", "delete", "Fungicide X").startswith("Deleted")
  assert said("product", "import", str(tmp_path / "c.json")) == "Saved 1 products\n" and store.products() == [product()]
  assert said("product", "check", "KIT-1") == "(no planned rate is above a label in the catalog)\n"
  (tmp_path / "map.pdf").write_bytes(b"%PDF-1.4 map")
  assert "attachment 2" in said("attachment", "add", "KIT-1", str(tmp_path / "map.pdf"), "--caption", "Map")
  said("attachment", "download", "KIT-1", "2", str(tmp_path / "back.pdf"))
  assert (tmp_path / "back.pdf").read_bytes() == b"%PDF-1.4 map"


def testAProtocolSaysHowFarEachOfItsTrialsHasCome(newStore):
  from openfurrow import Observation
  store = Workspace.create(newStore("protocolProgress"), Actor.operator("t"))
  place = standardStudy(store)
  document = documentOf({"designType": "rcbd", "replications": 3}, treatments=codes,
                        assessments=[{"assessmentCode": "SEV", "ratingCode": "YIELD", "timing": "14 days"},
                                     {"assessmentCode": "YIELD", "ratingCode": "YIELD", "timing": "Harvest"}])
  stated = document.package.model_dump(mode="json")
  stated["trial"]["trialCode"] = "SITE-A"
  store.addDocument(document.model_copy(update={"package": document.package.model_validate(stated)}), place)
  store.protocolFromTrial("SITE-A", "SERIES-1")
  for code, site in (("SITE-B", "South Field"), ("SITE-C", "West Field")):
    store.addTrialFromProtocol("SERIES-1", 1, TrialMetadata(
      trialCode=code, title="A series", crop="Wheat", season="2027", site=site, objective="Compare"), place, seed=7)
  plots = [plot.plotNumber for plot in store.layoutFor("SITE-B").plots]
  store.recordValues("SITE-B", "SEV", [Observation(plotNumber=number, assessmentCode="SEV", value=3.0) for number in plots])
  store.closeTrial("SITE-C", datetime.date(2026, 10, 1))

  told = {one.trialCode: one for one in store.protocolProgress("SERIES-1")}
  assert sorted(told) == ["SITE-B", "SITE-C"]
  assert (told["SITE-B"].site, told["SITE-B"].season) == ("South Field", "2027")
  assert (told["SITE-B"].plots, told["SITE-B"].assessments) == (len(plots), 2)
  assert (told["SITE-B"].values, told["SITE-B"].finished) == (len(plots), 1)
  assert told["SITE-B"].waitingFor.code == "YIELD" and told["SITE-B"].isLatestVersion
  assert told["SITE-C"].closedOn is not None and told["SITE-C"].waitingFor is None
  assert told["SITE-C"].values == 0
  store.close()


def testTheProtocolPageShowsThatProgress(newStore):
  from administrationHelpers import text
  from openfurrow.i18n import translatorFor
  location = newStore("protocolProgressPage")
  store = Workspace.create(location, Actor.operator("t"))
  place = standardStudy(store)
  document = documentOf({"designType": "rcbd", "replications": 3}, treatments=codes)
  stated = document.package.model_dump(mode="json")
  stated["trial"]["trialCode"] = "SITE-A"
  store.addDocument(document.model_copy(update={"package": document.package.model_validate(stated)}), place)
  store.protocolFromTrial("SITE-A", "SERIES-2")
  store.addTrialFromProtocol("SERIES-2", 1, TrialMetadata(
    trialCode="SITE-D", title="A series", crop="Wheat", season="2027", site="East Field", objective="Compare"), place, seed=7)
  store.close()
  page = text(createApp(location).test_client().get("/protocols/SERIES-2"))
  english = translatorFor("en-US")
  assert "SITE-D" in page and "East Field" in page
  assert english.text("web.protocols.waiting") in page
  assert english.text("web.protocols.ofPlots", values="0", plots="12") in page


def testAProtocolKeepsTheTrialItWasMadeFrom(store):
  """A protocol made from a trial says so; the trial is not itself one of the trials made from it."""
  made = store.protocolFromTrial("KIT-1", "FROMTRIAL", "the first of them")
  assert made.fromTrialCode == "KIT-1"
  [held] = store.protocolVersions("FROMTRIAL")
  assert held.fromTrialCode == "KIT-1"
  assert [one.trialCode for one in store.protocolProgress("FROMTRIAL")] == []
  assert store.protocolDifferences("KIT-1") is None
  typed = store.addProtocol(held.protocol.model_copy(update={"protocolCode": "TYPEDIN"}), "typed in")
  assert typed.fromTrialCode is None
  [event] = [one for one in store.auditEvents(limit=50) if one.action == "protocol.add" and one.detail.get("fromTrial")]
  assert event.detail["fromTrial"] == "KIT-1"


def testTheProtocolsPageSaysWhichTrialAVersionCameFrom(store, location):
  from openfurrow.service import createApp
  store.protocolFromTrial("KIT-1", "SHOWN", "from the first trial")
  store.addProtocol(store.protocolVersions("SHOWN")[0].protocol.model_copy(update={"protocolCode": "PLAIN"}), "typed in")
  client = createApp(location).test_client()
  page = client.get("/protocols/SHOWN").get_data(as_text=True)
  assert "made from trial" in page and 'href="/trials/KIT-1"' in page
  assert "made from trial" not in client.get("/protocols/PLAIN").get_data(as_text=True)
