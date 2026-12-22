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
from openfurrow.config import defaultConfig
from openfurrow.identity import Actor
from openfurrow.service import createApp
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

  def __init__(self, port):
    self.server, self.state, self._pairs = port, "good", []
    self._listener = socket.create_server(("127.0.0.1", 0))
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
    browser = getattr(started, browserName).launch()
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
         "/trials/FIELD-1/analyses", "/trials/FIELD-1/dataset", "/trials/FIELD-1/quality", "/trials/FIELD-1/field-sheet", "/trials/FIELD-1/attachments", "/trials/FIELD-1/record/ratings"]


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


@pytest.mark.parametrize("locale", ["en-US", "ar"])
def testNoPageBreaksARuleOfWCAG(site, phone, axe, locale):
  problems = {}
  for address in pages:
    answer = phone.goto(f"{site.base}{address}{'&' if '?' in address else '?'}locale={locale}")
    assert answer.status == 200, (address, answer.status)
    phone.wait_for_load_state("networkidle")
    phone.evaluate(axe)
    found = phone.evaluate("""() => axe.run(document, {runOnly: ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]}).then(({violations}) => violations.map((one) =>
      `${one.id}: ${one.nodes.slice(0, 3).map((node) => node.target.join(" ")).join(" | ")}`))""")
    wide = phone.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
    if found or wide > 0:
      problems[address] = found + ([f"{wide} px wider than the screen"] if wide > 0 else [])
  assert not problems, json.dumps(problems, indent=1)


fieldPages = [f"/trials/FIELD-1/collect?{both}", "/trials/FIELD-1/entry", "/trials/FIELD-1", "/"]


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
