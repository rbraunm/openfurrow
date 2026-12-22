# SPDX-License-Identifier: Apache-2.0
"""Whatever people type stays text on every page that shows it."""

import html
import json
import re
from collections import deque
from html.parser import HTMLParser
from pathlib import Path

from analysisDocuments import documentOf
from openfurrow.identity import Actor, RoleAssignment
from openfurrow.schema import TrialPackage
from openfurrow.schema.deviation import DeviationFacts
from openfurrow.schema.product import Product
from openfurrow.service import createApp
from openfurrow.workspace import Workspace
from storeHelpers import standardStudy

hostile = "\"'><img src=x onerror=alert(1)><script>alert(2)</script>"
typed = {"title", "crop", "season", "site", "objective", "investigator", "organization", "address", "exposure", "slope", "name", "scientificName", "cultivar",
         "precedingCrop", "tillage", "soilType", "texture", "method", "placement", "equipment", "nozzle", "cropStage", "targetStage", "notes",
         "ratingType", "partRated", "timing"}
password = "a long enough password"
origin = {"Origin": "http://localhost"}


def spoiled(part, key=""):
  if isinstance(part, dict):
    return {name: spoiled(value, name) for name, value in part.items()}
  if isinstance(part, list):
    return [spoiled(value, key) for value in part]
  return part + hostile if key in typed and isinstance(part, str) and part != "hendersonTilton" else part


class Page(HTMLParser):
  def __init__(self):
    super().__init__()
    self.links, self.foreign, self.shown = [], [], []

  def handle_starttag(self, tag, attributes):
    given = dict(attributes)
    if tag == "a" and given.get("href"):
      self.links.append(given["href"])
    self.foreign += [f"{tag} {name}" for name in given if name.startswith("on")]
    if (tag == "script" and not (given.get("src") or "").startswith("/static/")) or given.get("src") == "x":
      self.foreign.append(f"{tag} {given}")

  def handle_data(self, data):
    self.shown.append(data)


def testNoPageRunsWhatSomeoneTyped(newStore):
  location = newStore("hostile")
  workspace = Workspace.create(location, Actor.operator("test"))
  place = standardStudy(workspace)
  package = TrialPackage.model_validate(spoiled(json.loads((Path(__file__).parent / "fixtures" / "factorialEfficacyTrial.json").read_text(encoding="utf-8"))))
  workspace.addPackage(package, place)
  code = package.trial.trialCode
  document = documentOf({"designType": "rcbd", "replications": 3}, treatments=[{"treatmentCode": one, "name": one + hostile} for one in "ABC"],
                        ratings=[{"ratingCode": "V", "name": "Vigour" + hostile, "dataType": "numeric", "unit": "%"},
                                 {"ratingCode": "N", "name": "Note" + hostile, "dataType": "ordinal", "allowedValues": ["1" + hostile, "2"]}],
                        assessments=[{"assessmentCode": "V", "ratingCode": "V"}, {"assessmentCode": "N", "ratingCode": "N"}])
  workspace.addDocument(document, place)
  other = document.package.trial.trialCode
  workspace.recordDeviation(other, DeviationFacts(
    kind="other", noticedOn="2026-06-01", noticedBy="Ana" + hostile, description="Flooded" + hostile, extent="plots", plotNumbers=[101],
    consequence="none"))
  workspace.keepAnalysis(other, "Kept" + hostile)
  workspace.addAttachment(other, "a<b>.txt", b"text", "Caption" + hostile)
  workspace.protocolFromTrial(other, "PROTO", "Note" + hostile)
  workspace.saveProduct(Product.model_validate({"name": "Product" + hostile, "kind": "fungicide"}))
  workspace.addPlace(place.rsplit("/", 1)[0], "hostile", "Study" + hostile)
  workspace.invite(other, "viewer", 3, note="For" + hostile)
  workspace.createAccount("ada", "Ada" + hostile, None, password)
  workspace.assignRole(RoleAssignment(roleCode="administrator", scope="server", userName="ada"))
  workspace.setSetting("server", "identity.signInMode", "accounts")
  client = createApp(location).test_client()
  client.post("/signin", data={"userName": "ada", "password": password}, headers=origin)

  waiting, seen, shownOn, faults = deque(["/", f"/trials/{code}/report?locale=ar"]), set(), set(), {}
  while waiting:
    address = waiting.popleft()
    pattern = re.sub(r"\d+", "0", address)
    if address in seen or not address.startswith("/") or address.startswith("//") or len([one for one in seen if re.sub(r"\d+", "0", one) == pattern]) > 2:
      continue
    seen.add(address)
    answer = client.get(address)
    if answer.mimetype != "text/html":
      continue
    page = Page()
    page.feed(answer.get_data(as_text=True))
    if page.foreign or answer.status_code != 200:
      faults[address] = (answer.status_code, page.foreign)
    if any("onerror=alert(1)" in text for text in page.shown):
      shownOn.add(pattern.split("?")[0])
    waiting += [link.split("#")[0] for link in page.links if not link.startswith("mailto:")]
  assert faults == {}
  assert len(seen) > 40 and len(shownOn) > 15, (len(seen), sorted(shownOn))
  assert html.unescape(html.escape(hostile)) == hostile
