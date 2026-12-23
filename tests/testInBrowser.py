# SPDX-License-Identifier: Apache-2.0
"""The pages in real browsers: rating without a connection, how fast the field page is, and what a reader who cannot see or point meets."""

import contextlib
import dataclasses
import hashlib
import json
import os
import re
import select
import socket
import threading
import time
import urllib.request
from pathlib import Path

import pytest

from analysisDocuments import codes, documentOf
from openfurrow import Sample, Submission
from openfurrow.config import defaultConfig
from openfurrow.identity import Actor
from openfurrow.service import createApp, phones
from openfurrow.service.runner import makeServer
from openfurrow.workspace import Workspace
from storeHelpers import standardStudy

pytestmark = pytest.mark.xdist_group("browser")
ratings = [{"ratingCode": "SEV", "name": "Wilt severity", "dataType": "numeric", "unit": "%", "minValue": 0, "maxValue": 100},
           {"ratingCode": "VIG", "name": "Vigour", "dataType": "ordinal", "allowedValues": ["poor", "fair", "good"]}]
both = "assessment=SEV&assessment=VIG"


def fieldTrial(trialCode, treatments, replications):
  document = documentOf(
    {"designType": "rcbd", "replications": replications, "fieldMap": {"plotsAcross": 4}}, treatments=treatments, without=range(10 ** 6), ratings=ratings,
    assessments=[{"assessmentCode": code, "ratingCode": code, "timing": "14 days"} for code in ("SEV", "VIG")])
  return document.model_copy(update={"package": document.package.model_copy(update={"trial": document.package.trial.model_copy(update={"trialCode": trialCode})})})


class Line:
  """The connection between the browser and the server, which can be cut or go silent."""

  def __init__(self, port, address="127.0.0.1"):
    self.server, self.state, self._pairs = port, "good", []
    self._listener = socket.create_server((address, 0))
    self.port = self._listener.getsockname()[1]
    threading.Thread(target=self._accept, daemon=True).start()

  def _accept(self):
    while True:
      try:
        near, _ = self._listener.accept()
      except OSError:
        return
      if self.state == "cut":
        near.close()
        continue
      far = socket.create_connection(("127.0.0.1", self.server))
      self._pairs.append((near, far))
      threading.Thread(target=self._carry, args=(near, far), daemon=True).start()

  def _carry(self, near, far):
    with near, far, contextlib.suppress(OSError):
      while True:
        for source in select.select([near, far], [], [], 1)[0]:
          data = source.recv(65536)
          if not data:
            return
          while self.state == "silent":
            time.sleep(0.05)
          (far if source is near else near).sendall(data)

  def to(self, state):
    self.state = state
    if state == "cut":
      for one in (end for pair in self._pairs for end in pair):
        with contextlib.suppress(OSError):
          one.shutdown(socket.SHUT_RDWR)
      self._pairs = []

  def close(self):
    self._listener.close()


@pytest.fixture
def site(tmp_path):
  path = str(tmp_path / "field.db")
  workspace = Workspace.create(path, Actor.operator("test"))
  place = standardStudy(workspace)
  workspace.addDocument(fieldTrial("FIELD-1", codes, 3), place)
  plots = [plot.plotNumber for plot in workspace.layoutFor("FIELD-1").plots[:2]]
  workspace.takeSamples("FIELD-1", [Sample(
    sampleCode=f"S-{number}", plotNumber=number, material="grain", takenOn="2026-09-14", takenBy="R. Ortiz",
    amount={"value": 500, "unit": "g"}, storage="dried at 60 C", assessmentCodes=["SEV"]) for number in plots])
  workspace.submitSamples("FIELD-1", Submission(
    submissionCode="L-1", laboratory="State Seed Laboratory", sentOn="2026-09-16", sentBy="R. Ortiz",
    consignment="1Z999AA10123456784", sampleCodes=[f"S-{plots[0]}"]))
  config = defaultConfig()
  server = makeServer(createApp(path), config.model_copy(update={"service": config.service.model_copy(update={"port": 0})}))
  threading.Thread(target=server.run, daemon=True).start()
  line = Line(server.port)
  yield dataclasses.make_dataclass("Site", ["base", "line", "workspace", "place"])(f"http://localhost:{line.port}", line, workspace, place)
  line.close()
  server.stop()
  workspace.close()


@pytest.fixture(scope="session")
def browser(browserName):
  playwright = pytest.importorskip("playwright.sync_api")
  with playwright.sync_playwright() as started:
    # A name of the network for this computer, which a browser does not trust as it trusts localhost.
    options = {"chromium": {"args": ["--host-resolver-rules=MAP phone.test 127.0.0.1"]}, "firefox": {"firefox_user_prefs": {"network.dns.localDomains": "phone.test"}}}
    browser = getattr(started, browserName).launch(**options.get(browserName, {}))
    yield browser
    browser.close()


@pytest.fixture
def phone(browser):
  touch = {} if browser.browser_type.name == "firefox" else {"is_mobile": True, "has_touch": True}
  context = browser.new_context(viewport={"width": 360, "height": 640}, device_scale_factor=2, locale="en-US", **touch)
  context.set_default_timeout(20000)
  yield context.new_page()
  context.close()


def part(page, name):
  return page.locator(f'[data-part="{name}"]')


def waitUntil(page, name, text):
  page.wait_for_function("([name, text]) => document.querySelector(`[data-part='${name}']`).textContent.includes(text)", arg=[name, str(text)])


def give(page, text):
  field = page.locator('[data-part="fields"] input').first
  field.fill(text)
  field.press("Enter")


def held(site, code="SEV"):
  return {one.plotNumber: one.value for one in site.workspace.loadObservations("FIELD-1") if one.assessmentCode == code}


def testARatingSurvivesALostConnectionAndAClosedPage(site, phone):
  phone.goto(f"{site.base}/trials/FIELD-1/collect?assessment=SEV")
  waitUntil(phone, "plot", 101)
  give(phone, "12.5")
  waitUntil(phone, "plot", 102)
  waitUntil(phone, "status", "Everything is saved")
  assert held(site) == {101: 12.5}
  phone.wait_for_function("['ready', 'noWorker'].some((name) => !document.querySelector(`[data-part='${name}']`).hidden)")
  assert part(phone, "ready").is_visible(), "the page cannot be opened again without a connection"

  site.line.to("cut")
  give(phone, "20")
  waitUntil(phone, "status", "No connection; kept on this phone: 1")
  give(phone, "21")
  waitUntil(phone, "status", "kept on this phone: 2")
  address, context = phone.url, phone.context
  phone.close()
  again = context.new_page()
  again.goto(address)
  waitUntil(again, "status", "kept on this phone: 2")
  assert part(again, "progress").text_content() == "3 of 12 plots" and held(site) == {101: 12.5}
  scanned = context.new_page()
  scanned.goto(f"{site.base}/trials/FIELD-1/collect?plot=302")
  waitUntil(scanned, "plot", 302)
  scanned.close()

  third = int(part(again, "plot").text_content())
  first, second = [one["plot"] for one in again.evaluate("trial.plots") if one["plot"] != 101][:2]
  site.workspace.recordValues("FIELD-1", "SEV", [site.workspace.loadObservations("FIELD-1")[0].model_copy(update={"plotNumber": second, "value": 33.0})])
  site.line.to("good")
  again.evaluate("dispatchEvent(new Event('online'))")
  waitUntil(again, "status", "Need a decision: 1")
  assert held(site) == {101: 12.5, first: 20.0, second: 33.0} and third not in held(site)
  part(again, "plots").locator("summary").click()
  again.locator(".collect-plot", has_text=str(second)).click()
  assert "has recorded 33 for this plot meanwhile. You gave 21." in part(again, "conflictText").text_content()
  part(again, "keepOwn").click()
  waitUntil(again, "status", "Everything is saved")
  assert held(site) == {101: 12.5, first: 20.0, second: 21.0}


def testANoteAboutAPlotWaitsForAConnectionAndIsKeptWithTheTrial(site, phone):
  phone.goto(f"{site.base}/trials/FIELD-1/collect?assessment=SEV")
  waitUntil(phone, "plot", 101)
  part(phone, "note").locator("summary").click()
  part(phone, "noteSend").click()
  waitUntil(phone, "noteStatus", "Write what you see")
  part(phone, "noteText").fill("Flooded; the water stood over half the plot")
  part(phone, "noteSend").click()
  waitUntil(phone, "noteStatus", "Put your name")

  phone.get_by_text("Who rates, and what is shown", exact=True).click()
  part(phone, "who").fill("Ana")
  part(phone, "noteSend").click()
  waitUntil(phone, "noteStatus", "The note is sent")
  [kept] = site.workspace.plotNotes("FIELD-1")
  assert (kept.plotNumber, kept.assessmentCode, kept.writtenBy) == (101, "SEV", "Ana")
  assert kept.text == "Flooded; the water stood over half the plot"
  assert part(phone, "noteText").input_value() == ""

  site.line.to("cut")
  part(phone, "noteText").fill("The sprayer missed the south end")
  part(phone, "noteSend").click()
  waitUntil(phone, "noteStatus", "Notes waiting to be sent: 1")
  assert len(site.workspace.plotNotes("FIELD-1")) == 1
  site.line.to("good")
  phone.evaluate("dispatchEvent(new Event('online'))")
  waitUntil(phone, "noteStatus", "The note is sent")
  assert [one.text for one in site.workspace.plotNotes("FIELD-1")][1] == "The sprayer missed the south end"

  give(phone, "12.5")
  waitUntil(phone, "plot", 102)
  assert part(phone, "noteStatus").text_content() == "" and not part(phone, "note").get_attribute("open")


def testThePlotShowsTheFactsThePersonPicks(site, phone):
  phone.goto(f"{site.base}/trials/FIELD-1/collect?assessment=SEV")
  waitUntil(phone, "plot", 101)
  assert part(phone, "where").text_content() == "Block 1, row 1, place 1", "block and place to begin with"
  phone.get_by_text("Who rates, and what is shown").click()
  for name in ("Treatment name", "Its place in the block"):
    phone.get_by_label(name).check()
  phone.get_by_label("Block", exact=True).uncheck()
  waitUntil(phone, "where", "Place 1")
  shown = part(phone, "where").text_content()
  assert "Block 1" not in shown and "row 1, place 1" in shown and "Place 1" in shown and "Treatment " in shown

  phone.reload()
  waitUntil(phone, "plot", 101)
  assert part(phone, "where").text_content() == shown, "the choice is remembered on the phone"
  assert phone.get_by_label("Treatment name").is_checked() and not phone.get_by_label("Block", exact=True).is_checked()


def testALockHoldsTheValuesOfThisPhone(site, phone):
  phone.goto(f"{site.base}/trials/FIELD-1/collect?assessment=SEV")
  waitUntil(phone, "plot", 101)
  give(phone, "12")
  waitUntil(phone, "plot", 102)
  untilStored(phone, site, lambda found: [one.value for one in found] == [12.0])

  phone.get_by_text("Who rates, and what is shown").click()
  phone.get_by_label("Only a plot that holds none").check()
  phone.goto(f"{site.base}/trials/FIELD-1/collect?assessment=SEV&plot=101")
  waitUntil(phone, "plot", 101)
  assert part(phone, "locked").is_visible() and phone.locator('[data-part="fields"] input').first.is_editable() is False
  assert part(phone, "nothing").is_disabled(), "a plot that holds a value cannot be marked either"
  part(phone, "next").click()
  waitUntil(phone, "plot", 102)
  assert part(phone, "locked").is_hidden(), "a plot with no value is open under this lock"
  give(phone, "15")
  untilStored(phone, site, lambda found: sorted(one.value for one in found) == [12.0, 15.0])
  assert held(site) == {101: 12.0, 102: 15.0}, "what was already there is untouched and the empty plot takes a value"

  phone.get_by_text("Who rates, and what is shown").click()
  phone.get_by_label("Nothing", exact=True).check()
  phone.goto(f"{site.base}/trials/FIELD-1/collect?assessment=SEV&plot=103")
  waitUntil(phone, "plot", 103)
  assert part(phone, "locked").is_visible() and part(phone, "nothing").is_disabled()
  part(phone, "next").click()
  waitUntil(phone, "plot", 104)
  assert held(site) == {101: 12.0, 102: 15.0}, "nothing at all is recorded while it is shut"


def testAPlotIsFoundByAnythingItKnows(site, phone):
  phone.goto(f"{site.base}/trials/FIELD-1/collect?assessment=SEV")
  waitUntil(phone, "plot", 101)
  part(phone, "plots").locator("summary").click()
  plots = part(phone, "list").locator(".collect-plot")
  assert plots.count() == 12, "every plot to begin with"

  part(phone, "find").fill("203")
  assert [plots.nth(index).text_content() for index in range(plots.count())] == ["203"], "by its number"
  treatment = phone.evaluate("trial.plots.find((one) => one.plot === 203).treatment")
  part(phone, "find").fill(treatment)
  found = [int(plots.nth(index).text_content()) for index in range(plots.count())]
  assert 203 in found and len(found) == 3, "by its treatment, one plot a block"
  part(phone, "find").fill(f"203 {treatment}")
  assert [plots.nth(index).text_content() for index in range(plots.count())] == ["203"], "both words must fit"
  part(phone, "find").fill(f"{treatment} zzz")
  assert plots.count() == 0, "every word must fit, so one that fits nothing leaves nothing"
  part(phone, "find").fill("zzz")
  waitUntil(phone, "findNone", "No plot of this trial matches zzz")
  assert plots.count() == 0
  part(phone, "find").fill("")
  assert plots.count() == 12 and part(phone, "findNone").is_hidden()
  part(phone, "find").fill("203")
  plots.first.click()
  waitUntil(phone, "plot", 203), "the plot found is the plot opened"


@pytest.fixture
def tally(tmp_path):
  """A trial whose ratings are a count to tap up and a day of the calendar."""
  path = str(tmp_path / "tally.db")
  workspace = Workspace.create(path, Actor.operator("test"))
  place = standardStudy(workspace)
  document = documentOf(
    {"designType": "rcbd", "replications": 3, "fieldMap": {"plotsAcross": 4}}, treatments=codes, without=range(10 ** 6),
    ratings=[{"ratingCode": "LARV", "name": "Larvae on ten plants", "dataType": "numeric", "measurementKind": "count", "minValue": 0},
             {"ratingCode": "FLWR", "name": "Date of flowering", "dataType": "date"}],
    assessments=[{"assessmentCode": code, "ratingCode": code} for code in ("LARV", "FLWR")])
  trialCode = workspace.addDocument(document, place)
  config = defaultConfig()
  server = makeServer(createApp(path), config.model_copy(update={"service": config.service.model_copy(update={"port": 0})}))
  threading.Thread(target=server.run, daemon=True).start()
  yield dataclasses.make_dataclass("Tally", ["base", "workspace", "trialCode"])(f"http://localhost:{server.port}", workspace, trialCode)
  server.stop()
  workspace.close()


def testACountGoesUpWithATapAndADayIsGivenAsToday(tally, phone):
  phone.goto(f"{tally.base}/trials/{tally.trialCode}/collect?assessment=LARV")
  waitUntil(phone, "plot", 101)
  for _ in range(3):
    phone.get_by_label("One more").click()
  assert phone.locator('[data-part="fields"] input').first.input_value() == "3"
  phone.get_by_label("One fewer").click()
  assert phone.locator('[data-part="fields"] input').first.input_value() == "2"
  for _ in range(5):
    phone.get_by_label("One fewer").click()
  assert phone.locator('[data-part="fields"] input').first.input_value() == "0", "a count does not go below none"
  phone.get_by_label("One more").click()
  part(phone, "next").click()
  waitUntil(phone, "plot", 102)
  for _ in range(60):
    held = {one.plotNumber: one.value for one in tally.workspace.loadObservations(tally.trialCode) if one.assessmentCode == "LARV"}
    if held:
      break
    phone.wait_for_timeout(100)
  assert held == {101: 1.0}

  phone.goto(f"{tally.base}/trials/{tally.trialCode}/collect?assessment=FLWR")
  waitUntil(phone, "plot", 101)
  phone.get_by_role("button", name="Today").click()
  day = phone.locator('[data-part="fields"] input').first.input_value()
  assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", day), day
  part(phone, "next").click()
  waitUntil(phone, "plot", 102)
  for _ in range(60):
    held = {one.plotNumber: one.value for one in tally.workspace.loadObservations(tally.trialCode) if one.assessmentCode == "FLWR"}
    if held:
      break
    phone.wait_for_timeout(100)
  assert held == {101: day}


def untilStored(phone, site, settled, tries=60):
  """Wait for the store to hold what the page has sent; the page says it is saved before the server has answered."""
  for _ in range(tries):
    found = [one for one in site.workspace.loadObservations("FIELD-1") if one.assessmentCode == "SEV"]
    if settled(found):
      return found
    phone.wait_for_timeout(100)
  raise AssertionError(f"the store still holds {[(one.plotNumber, one.value, one.notAvailable) for one in found]}")


def testAPlotWithNothingToRecordIsMarkedAndCountedAsDone(site, phone):
  phone.goto(f"{site.base}/trials/FIELD-1/collect?assessment=SEV")
  waitUntil(phone, "plot", 101)
  assert part(phone, "absent").is_hidden()
  part(phone, "nothing").click()
  waitUntil(phone, "progress", "1 of 12 plots")
  waitUntil(phone, "status", "Everything is saved")
  [marked] = [one for one in site.workspace.loadObservations("FIELD-1") if one.assessmentCode == "SEV"]
  assert (marked.plotNumber, marked.value, marked.notAvailable) == (101, None, True), "the plot is marked, and holds no value"
  assert held(site) == {101: None}, "the row is there and holds no value"

  phone.goto(f"{site.base}/trials/FIELD-1/collect?assessment=SEV&plot=101")
  waitUntil(phone, "plot", 101)
  assert part(phone, "absent").is_visible() and part(phone, "nothing").get_attribute("aria-pressed") == "true"
  give(phone, "17")
  untilStored(phone, site, lambda found: [one.value for one in found] == [17.0])
  assert held(site) == {101: 17.0}, "a value replaces the mark"
  assert [one.notAvailable for one in site.workspace.loadObservations("FIELD-1") if one.assessmentCode == "SEV"] == [False]

  phone.goto(f"{site.base}/trials/FIELD-1/collect?assessment=SEV&plot=102")
  waitUntil(phone, "plot", 102)
  part(phone, "nothing").click()
  waitUntil(phone, "plot", 103), "a marked plot is left behind, as a rated one is"
  untilStored(phone, site, lambda found: sorted(one.plotNumber for one in found) == [101, 102])
  phone.goto(f"{site.base}/trials/FIELD-1/collect?assessment=SEV&plot=102")
  waitUntil(phone, "plot", 102)
  part(phone, "nothing").click()
  untilStored(phone, site, lambda found: sorted(one.plotNumber for one in found) == [101])


@pytest.fixture
def ownPhone(browser, phone, tmp_path):
  """A phone that keeps pages from one opening to the next, which WebKit does only for a browser with a profile of its own."""
  if browser.browser_type.name != "webkit":
    yield phone
    return
  context = browser.browser_type.launch_persistent_context(str(tmp_path / "profile"), viewport={"width": 360, "height": 640}, is_mobile=True, has_touch=True, locale="en-US")
  context.set_default_timeout(20000)
  yield context.new_page()
  context.close()


def testAPhoneLetInByTheComputersCodeWorksOutOfReachWithoutHTTPS(tmp_path, browser, ownPhone, monkeypatch):
  phone = ownPhone
  name, near = ("phone.test", "127.0.0.1") if browser.browser_type.name != "webkit" else (phones.networkAddresses()[0],) * 2
  monkeypatch.setattr(phones, "listenAddress", "127.0.0.1")
  path = str(tmp_path / "field.db")
  workspace = Workspace.create(path, Actor.operator("test"))
  workspace.addDocument(fieldTrial("FIELD-1", codes, 3), standardStudy(workspace))
  application = createApp(path)
  application.config["openfurrowDesktop"] = True
  letIn = phones.Phones(tmp_path, application)
  link = letIn.open("FIELD-1", 1)
  line = Line(letIn.port, near)
  given = lambda: {one.plotNumber: one.value for one in workspace.loadObservations("FIELD-1")}
  phone.goto(f"http://{name}:{line.port}/phone/{link.token}")
  assert not phone.evaluate("isSecureContext") and re.fullmatch(rf"http://{re.escape(name)}:\d+/trials/FIELD-1/collect\?opened=\w+", phone.url)
  phone.locator("#collect summary", has_text="Who rates, and what is shown").click()
  phone.locator("[name=assessment][value=VIG]").uncheck()
  phone.get_by_role("button", name="Show").click()
  waitUntil(phone, "plot", 101)
  assert part(phone, "noWorker").is_visible() and not part(phone, "toFile").is_visible() and phone.locator("a[href^='/trials/']").count() == 0
  give(phone, "12.5")
  waitUntil(phone, "status", "Everything is saved")
  assert given() == {101: 12.5}

  line.to("cut")
  give(phone, "20")
  waitUntil(phone, "status", "No connection; kept on this phone: 1")
  address, context = phone.url, phone.context
  phone.close()
  again = context.new_page()
  again.goto(address)
  waitUntil(again, "status", "kept on this phone: 1")
  give(again, "21")
  waitUntil(again, "status", "kept on this phone: 2")
  again.locator("#collect summary", has_text="Who rates, and what is shown").click()
  with again.expect_download() as saved:
    part(again, "saveFile").click()
  table = saved.value.path().read_text(encoding="utf-8").splitlines()
  assert re.fullmatch(r"FIELD-1-\d{8}T\d{4}\.csv", saved.value.suggested_filename) and table[0] == "plotNumber,assessmentCode,subsample,value,observedAt,observedBy"
  assert [line.split(",")[:4] for line in table[1:]] == [["102", "SEV", "", "20"], ["103", "SEV", "", "21"]]

  line.to("good")
  again.evaluate("dispatchEvent(new Event('online'))")
  waitUntil(again, "status", "Everything is saved")
  assert given() == {101: 12.5, 102: 20, 103: 21}
  letIn.close("FIELD-1")
  letIn.open("FIELD-1", 1)
  give(again, "22")
  again.wait_for_function("() => !document.querySelector('[data-part=\"signIn\"]').hidden")
  assert "scan the code again" in part(again, "signIn").text_content() and len(given()) == 3
  letIn.stop()
  line.close()
  workspace.close()


def testAValueOutsideItsLimitsIsAskedAboutAndTwoRatingsAreGivenAtOneStop(site, phone):
  phone.goto(f"{site.base}/trials/FIELD-1/collect")
  waitUntil(phone, "plot", 101)
  phone.locator('[data-part="fields"] input').fill("150")
  phone.locator(".collect-choices button", has_text="fair").click()
  assert part(phone, "confirmText").text_content() == "150 is outside the limits (0 to 100). Is it right?"
  part(phone, "confirmNo").click()
  phone.locator('[data-part="fields"] input').fill("15,5")
  phone.locator(".collect-choices button", has_text="fair").click()
  waitUntil(phone, "progress", "1 of 12")
  waitUntil(phone, "status", "Everything is saved")
  part(phone, "next").click()
  waitUntil(phone, "plot", 102)
  assert (held(site), held(site, "VIG")) == ({101: 15.5}, {101: "fair"})
  phone.locator('[data-part="fields"] input').fill("1,250")
  part(phone, "next").click()
  assert part(phone, "problem").text_content() == "1,250 is not a number."


def testPlantAfterPlantIsScoredWithATapEachHoweverFast(site, phone):
  scored = documentOf(
    {"designType": "rcbd", "replications": 2}, treatments=codes, without=range(10 ** 6), assessments=[
      {"assessmentCode": "WILT", "ratingCode": "WILT", "subsamples": {"count": 5, "rule": "mean"}}, {"assessmentCode": "STAND", "ratingCode": "WILT"}],
    ratings=[{"ratingCode": "WILT", "name": "Wilt", "dataType": "numeric", "minValue": 0, "maxValue": 2, "scoreMeanings": ["no symptoms", "yellow", "dead"]}])
  site.workspace.addDocument(scored, site.place)
  trialCode = scored.package.trial.trialCode
  given = lambda: {(one.plotNumber, one.subsample): one.value for one in site.workspace.loadObservations(trialCode)}
  phone.goto(f"{site.base}/trials/{trialCode}/collect?assessment=WILT")
  waitUntil(phone, "plot", 101)
  assert phone.locator(".collect-scores button").all_text_contents() == ["0no symptoms", "1yellow", "2dead"]
  phone.evaluate("for (const score of [2, 0, 1, 1]) document.querySelector(`.collect-scores button[data-value='${score}']`).click()")
  phone.wait_for_function("() => document.querySelector('.collect-sample').textContent === 'Number 5 of 5'")
  phone.get_by_role("button", name="Undo the last one").click()
  phone.wait_for_function("() => document.querySelector('.collect-sample').textContent === 'Number 4 of 5'")
  phone.evaluate("for (const score of [2, 2, 2]) document.querySelector(`.collect-scores button[data-value='${score}']`).click()")
  phone.wait_for_function("() => document.querySelector('.collect-sample').textContent === 'All 5 are scored'")
  assert re.sub(r"\s+", " ", phone.locator(".collect-tally .code.help").text_content()) == "0: 1 1: 1 2: 3"
  waitUntil(phone, "status", "Everything is saved")
  assert given() == {(101, 1): 2, (101, 2): 0, (101, 3): 1, (101, 4): 2, (101, 5): 2}
  phone.goto(f"{site.base}/trials/{trialCode}/collect?assessment=STAND")
  waitUntil(phone, "plot", 101)
  phone.locator(".collect-scores button", has_text="no symptoms").click()
  waitUntil(phone, "plot", 102)
  waitUntil(phone, "status", "Everything is saved")
  assert given()[(101, None)] == 0


def testAValueChangedWhileItIsOnItsWayIsNoConflictWithItself(site, phone):
  phone.goto(f"{site.base}/trials/FIELD-1/collect?assessment=VIG")
  waitUntil(phone, "plot", 101)
  phone.evaluate("""() => { const own = window.fetch; window.fetch = async (address, options) => {
    const answer = await own(address, options); if (options && options.method === "POST" && !window.held) { window.held = true; await new Promise((resolve) => { window.goOn = resolve; }); } return answer; }; }""")
  phone.locator(".collect-choices button", has_text="fair").click()
  waitUntil(phone, "plot", 102)
  phone.wait_for_function("() => window.goOn")
  part(phone, "previous").click()
  waitUntil(phone, "plot", 101)
  phone.locator(".collect-choices button", has_text="good").click()
  waitUntil(phone, "plot", 102)
  phone.evaluate("goOn()")
  phone.wait_for_function("() => !waiting.size", timeout=5000)
  assert held(site, "VIG") == {101: "good"}


def testAnAnswerThatComesWhileTheChangeIsBeingKeptIsNoConflictEither(site, phone):
  phone.goto(f"{site.base}/trials/FIELD-1/collect?assessment=VIG")
  waitUntil(phone, "plot", 101)
  phone.evaluate("""() => { const own = window.fetch; window.fetch = async (address, options) => {
    const answer = await own(address, options); if (options && options.method === "POST" && !window.goOn) await new Promise((resolve) => { window.goOn = resolve; }); return answer; }; }""")
  phone.locator(".collect-choices button", has_text="fair").click()
  waitUntil(phone, "plot", 102)
  phone.wait_for_function("() => window.goOn")
  part(phone, "previous").click()
  waitUntil(phone, "plot", 101)
  phone.evaluate("""() => { const own = window.stored; window.stored = async (...given) => {
    window.stored = own; const kept = await own(...given); await new Promise((resolve) => { window.keptNow = resolve; }); return kept; }; }""")
  phone.locator(".collect-choices button", has_text="good").click()
  phone.wait_for_function("() => window.keptNow")
  phone.evaluate("goOn()")
  phone.wait_for_function("() => trial.plots[0].values.includes('fair')")
  phone.evaluate("keptNow()")
  waitUntil(phone, "plot", 102)
  waitUntil(phone, "status", "Everything is saved")
  assert held(site, "VIG") == {101: "good"}


def testWhatIsGivenWhileSomethingIsBeingSentGoesOutToo(site, phone):
  phone.goto(f"{site.base}/trials/FIELD-1/collect?assessment=SEV")
  waitUntil(phone, "plot", 101)
  # The photographs take their time; the value comes when all values before it are gone and the photographs are not.
  phone.evaluate("""() => { const own = window.fetch; window.fetch = (address, options) => (String(address).includes("/photo?")
    ? new Promise((resolve) => { window.goOn = () => resolve(own(address, options)); }) : own(address, options)); }""")
  part(phone, "photo").set_input_files(files=[{"name": "leaf.png", "mimeType": "image/png", "buffer": bytes([137]) + b"PNG" + bytes(50)}])
  give(phone, "5")
  waitUntil(phone, "plot", 102)
  phone.wait_for_function("() => window.goOn && !waiting.size")
  give(phone, "6")
  waitUntil(phone, "plot", 103)
  phone.evaluate("goOn()")
  phone.wait_for_function("() => !waiting.size", timeout=5000)
  assert held(site) == {101: 5.0, 102: 6.0} and len(site.workspace.attachments("FIELD-1")) == 1


def testASilentConnectionDoesNotHoldThePageUp(site, phone):
  phone.goto(f"{site.base}/trials/FIELD-1/collect")
  part(phone, "ready").wait_for()
  site.line.to("silent")
  started = time.monotonic()
  phone.reload(wait_until="commit")
  part(phone, "work").wait_for()
  taken = time.monotonic() - started
  site.line.to("good")
  assert taken < 3, f"{taken:.1f} s"


# How much text and array work the browser does in a second, after Lighthouse's benchmark index: a desktop has 1000 to 3000, a phone of the
# middle class 125 to 800.
speedOfBrowser = """() => {
  const rate = (work) => {
    const start = performance.now();
    let count = 0;
    while (count % 10 !== 0 || performance.now() - start < 500) { work(count); count += 1; }
    return count / 10 / ((performance.now() - start) / 1000);
  };
  const one = Array.from({ length: 100000 }, (_, index) => index), two = [...one];
  const texts = rate(() => { let text = ""; for (let index = 0; index < 10000; index += 1) text += "a"; return text.length; });
  const arrays = rate((count) => { const [from, to] = count % 2 ? [one, two] : [two, one]; for (let index = 0; index < from.length; index += 1) to[index] = from[index]; });
  return (texts + arrays) / 2;
}"""
speedOfACheapPhone = 300


# On 3G as the browser makers emulate it: 1.6 Mbit/s down, 750 kbit/s up, 150 ms there and back. The best of three first visits counts, so
# that a busy test machine is not taken for a slow page.
def testTheFieldPageKeepsItsBudgetsOnACheapPhoneWithTwoThousandPlots(site, browser, browserName):
  if browserName != "chromium":
    pytest.skip("only Chromium can be slowed down")
  site.workspace.addDocument(fieldTrial("BIG-1", [{"treatmentCode": f"T{number:03}", "name": f"Line {number}"} for number in range(500)], 4), site.place)

  def visit():
    context = browser.new_context(viewport={"width": 360, "height": 640}, is_mobile=True, has_touch=True)
    phone = context.new_page()
    phone.goto(f"{site.base}/places")
    slowdown = max(1, phone.evaluate(speedOfBrowser) / speedOfACheapPhone)
    session, received = context.new_cdp_session(phone), []
    session.send("Network.enable")
    session.send("Network.emulateNetworkConditions", {"offline": False, "latency": 150, "downloadThroughput": 200_000, "uploadThroughput": 93_750})
    session.send("Emulation.setCPUThrottlingRate", {"rate": slowdown})
    session.on("Network.loadingFinished", lambda event: received.append(event["encodedDataLength"]))
    started = time.monotonic()
    phone.goto(f"{site.base}/trials/BIG-1/collect", wait_until="commit")
    part(phone, "work").wait_for()
    opened = time.monotonic() - started
    steps = phone.evaluate("""async () => {
      const times = [], shown = document.querySelector("[data-part='plot']");
      for (let one = 0; one < 20; one += 1) {
        document.querySelector("[data-part='fields'] input").value = "5";
        const before = shown.textContent, started = performance.now();
        document.querySelector("[data-part='next']").click();
        while (shown.textContent === before) await new Promise((resolve) => setTimeout(resolve));
        times.push(performance.now() - started);
        await new Promise((resolve) => setTimeout(resolve, 60));
      }
      return times.sort((a, b) => a - b);
    }""")
    context.close()
    return opened, sum(received), steps[10], steps[18], slowdown

  visits = [visit() for _ in range(3)]
  opened, received, middle, slowest, _ = (min(figures) for figures in zip(*visits))
  assert opened < 3 and received < 150_000 and middle < 100 and slowest < 250, visits


pages = ["/", "/places", "/protocols", "/products", "/trials/new", "/tasks", "/administration", "/across-trials", "/trials/FIELD-1", "/trials/FIELD-1/report",
         "/trials/FIELD-1/entry", f"/trials/FIELD-1/collect?{both}", "/trials/FIELD-1/labels", "/trials/FIELD-1/invitations", "/trials/FIELD-1/deviations",
         "/trials/FIELD-1/analyses", "/trials/FIELD-1/dataset", "/api-guide", "/trials/FIELD-1/move", "/trials/FIELD-1/quality", "/trials/FIELD-1/field-sheet", "/trials/FIELD-1/attachments", "/trials/FIELD-1/record/ratings",
         "/trials/FIELD-1/approvals", "/trials/FIELD-1/inspections", "/trials/FIELD-1/samples", "/trials/FIELD-1/samples/labels",
         "/trials/FIELD-1/submissions/L-1", "/trials/FIELD-1/map", "/trials/FIELD-1/signs", "/trials/FIELD-1/tour", "/trials/FIELD-1/values",
         "/trait-dictionaries"]


@pytest.fixture(scope="session")
def axe():
  """axe-core, the checker of WCAG rules (MPL 2.0), fetched once and checked against its known content."""
  content = "https://cdn.jsdelivr.net/npm/axe-core@4.11.0/axe.min.js"
  path = Path(os.environ.get("OPENFURROW_AXE") or Path(__file__).parent / ".cache" / "axe-4.11.0.min.js")
  if not path.exists():
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(urllib.request.urlopen(content, timeout=60).read())
  text = path.read_bytes()
  assert hashlib.sha256(text).hexdigest() == "e9e5863c33a874f09bc01acd9234b7e3c871479f5eef8802fa582544465e6d01"
  return text.decode("utf-8")


# WCAG 1.4.11, which axe leaves to people: the edge of a field or a button stands out from what is behind it, 3 to 1.
faintControls = r"""() => {
  const light = (color) => { const [r, g, b] = color.match(/[\d.]+/g).map(Number).map((one) => one / 255).map((one) => (one <= 0.04045 ? one / 12.92 : ((one + 0.055) / 1.055) ** 2.4));
    return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
  const behind = (one) => { for (let at = one; at; at = at.parentElement) { const color = getComputedStyle(at).backgroundColor; if (!/, 0\)$/.test(color) && color !== "transparent") return color; } return "rgb(255, 255, 255)"; };
  const contrast = (first, second) => { const [low, high] = [light(first), light(second)].sort((a, b) => a - b); return (high + 0.05) / (low + 0.05); };
  return [...document.querySelectorAll("input:not([type=checkbox]):not([type=radio]):not([type=file]):not([type=hidden]), select, textarea, button, .button")]
    .filter((one) => one.offsetParent && !one.disabled && !one.closest(".visually-hidden")).filter((one) => {
      const style = getComputedStyle(one), back = behind(one.parentElement);
      return Math.max(contrast(style.borderTopColor, back), contrast(behind(one), back)) < 3; })
    .map((one) => `faint edge: ${one.tagName} ${one.name || one.textContent.trim().slice(0, 20)}`);
}"""
axeRun = """() => axe.run(document, {runOnly: ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]}).then(({violations}) => violations.map((one) =>
  `${one.id}: ${one.nodes.slice(0, 3).map((node) => node.target.join(" ")).join(" | ")}`))"""


@pytest.mark.parametrize("locale", ["en-US", "ar"])
def testNoPageBreaksARuleOfWCAG(site, phone, axe, locale):
  problems = {}
  for address in pages:
    answer = phone.goto(f"{site.base}{address}{'&' if '?' in address else '?'}locale={locale}")
    assert answer.status == 200, (address, answer.status)
    phone.wait_for_load_state("networkidle")
    phone.evaluate(axe)
    found = phone.evaluate(axeRun) + phone.evaluate(faintControls)
    wide = phone.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
    if found or wide > 0:
      problems[address] = found + ([f"{wide} px wider than the screen"] if wide > 0 else [])
  assert not problems, json.dumps(problems, indent=1)


administration = ["accounts", "groups", "roles", "assignments", "settings", "sign-in-mode", "providers", "workloads", "tasks", "retention", "audit", "status",
                  "words", "qualification"]


def testTheAdministrationBreaksNoRuleEither(site, phone, axe):
  problems, seen = {}, 0
  for name in administration:
    answer = phone.goto(f"{site.base}/administration/{name}")
    if answer.status == 404:
      continue
    seen += 1
    phone.wait_for_load_state("networkidle")
    phone.evaluate(axe)
    found = phone.evaluate(axeRun)
    if found or answer.status != 200:
      problems[name] = [answer.status, *found]
  assert not problems, json.dumps(problems, indent=1)
  assert seen >= 9


# WCAG 1.4.10 and 1.4.12: at 400 % on a 1280 px screen a page is 320 px wide; and readers may widen the spacing of the text.
def testPagesReflowAndTakeWiderSpacing(site, browser):
  context = browser.new_context(viewport={"width": 320, "height": 640})
  page, faults = context.new_page(), {}
  for address in pages:
    page.goto(f"{site.base}{address}")
    page.wait_for_load_state("networkidle")
    page.evaluate("""() => { for (const one of document.querySelectorAll("body *")) {
      one.style.lineHeight = "1.5"; one.style.letterSpacing = "0.12em"; one.style.wordSpacing = "0.16em"; } }""")
    wide = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
    cut = page.evaluate("""() => [...document.querySelectorAll("button, .button, a, label, th, legend, h1, h2")].filter((one) => one.offsetParent && one.scrollWidth > one.clientWidth + 2
      && getComputedStyle(one).overflowX === "hidden" && !one.closest(".visually-hidden") && !one.classList.contains("visually-hidden")).map((one) => one.textContent.trim().slice(0, 30))""")
    if wide > 0 or cut:
      past = page.evaluate("""() => [...document.querySelectorAll("body *")].filter((one) => one.getBoundingClientRect().right > document.documentElement.clientWidth
        && !one.closest(".table-wrap, .visually-hidden")).map((one) => `${one.tagName}.${one.className} ${one.textContent.trim().slice(0, 30)}`)""")
      faults[address] = [wide, *cut, *past]
  context.close()
  assert not faults, json.dumps(faults, indent=1)


def testAllCanBeDoneWithTheKeyboardAlone(site, browser):
  context = browser.new_context(viewport={"width": 1280, "height": 800})
  page = context.new_page()
  page.goto(f"{site.base}/trials/FIELD-1")
  page.keyboard.press("Tab")
  assert page.evaluate("document.activeElement.className") == "skip-link" and page.evaluate("document.activeElement.getBoundingClientRect().top") >= 0
  page.keyboard.press("Enter")
  reached, last = [], None
  for _ in range(200):
    page.keyboard.press("Tab")
    told = page.evaluate("""() => { const one = document.activeElement, style = getComputedStyle(one), box = one.getBoundingClientRect();
      return [one.tagName, (one.getAttribute("href") || one.name || one.textContent.trim()).slice(0, 60), style.outlineStyle !== "none" && parseFloat(style.outlineWidth) >= 1, box.width > 0]; }""")
    # Past the last link Chromium goes back to the page and the others stay where they are.
    if told[0] == "BODY" or told[1] == last and "/delete" in told[1]:
      break
    assert told[1] != last or told[0] == "INPUT", f"the focus stays on {told}"
    last = told[1]
    reached.append(told)
  assert [one for one in reached if one[3] and not one[2] and one[0] != "INPUT"] == [], "focus is not shown"
  assert any("/collect" in one[1] for one in reached) and any("/delete" in one[1] for one in reached)

  page.goto(f"{site.base}/trials/FIELD-1/collect?{both}")
  waitUntil(page, "plot", 101)
  page.keyboard.type("7")
  for _ in range(2):
    page.keyboard.press("Tab")
  page.keyboard.press("Space")
  page.wait_for_function("() => document.querySelector('.collect-choices button[aria-pressed=\"true\"]')")
  while page.evaluate("document.activeElement.dataset.part") != "next":
    page.keyboard.press("Tab")
  page.keyboard.press("Enter")
  waitUntil(page, "plot", 102)
  waitUntil(page, "progress", "1 of 12")
  waitUntil(page, "status", "Everything is saved")
  assert (held(site), held(site, "VIG")) == ({101: 7.0}, {101: "fair"})
  context.close()


fieldPages = [f"/trials/FIELD-1/collect?{both}", "/trials/FIELD-1/entry", "/trials/FIELD-1/samples", "/trials/FIELD-1", "/"]


@pytest.mark.parametrize("width, height", [(360, 640), (640, 360), (800, 1280), (912, 1368), (1366, 768)],
                         ids=["phone", "phone on its side", "tablet", "Surface", "Chromebook"])
def testEverythingToTapIsLargeEnoughAndNothingRunsOffTheScreen(site, browser, browserName, width, height):
  if browserName == "firefox":
    pytest.skip("Playwright's Firefox has no touch screens")
  context = browser.new_context(viewport={"width": width, "height": height}, has_touch=True, is_mobile=True)
  page, faults = context.new_page(), {}
  for address in fieldPages:
    page.goto(f"{site.base}{address}")
    page.wait_for_load_state("networkidle")
    page.evaluate("document.querySelectorAll('details').forEach((one) => { one.open = true; })")
    small = page.evaluate("""() => [...document.querySelectorAll("button, .button, summary, select, header a, input:not([type=checkbox]):not([type=radio]):not([type=file]), label.choice")]
      .filter((one) => one.offsetParent && !one.closest(".visually-hidden")).map((one) => [(one.textContent.trim() || one.name).slice(0, 24), one.getBoundingClientRect()])
      .filter(([, box]) => box.width < 43.5 || box.height < 43.5).map(([text, box]) => `${text} ${Math.round(box.width)}x${Math.round(box.height)}`)""")
    wide = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
    if small or wide > 0:
      faults[address] = small[:8] + ([f"{wide} px too wide"] if wide > 0 else [])
  context.close()
  assert not faults, json.dumps(faults, indent=1, ensure_ascii=False)


def testWithTheKeyboardOverHalfTheScreenThePlotAndItsFieldAreStillSeen(site, phone):
  phone.set_viewport_size({"width": 360, "height": 300})
  phone.goto(f"{site.base}/trials/FIELD-1/collect?assessment=SEV")
  waitUntil(phone, "plot", 101)
  for expected in (102, 103):
    give(phone, "5")
    waitUntil(phone, "plot", expected)
    for one in (part(phone, "plot"), phone.locator('[data-part="fields"] input')):
      box = one.bounding_box()
      assert box["y"] >= 0 and box["y"] + box["height"] <= 300, box
