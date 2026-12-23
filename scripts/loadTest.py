# SPDX-License-Identifier: Apache-2.0
"""How many people one server bears: raters who record a value now and then, readers who open reports. Needs a store without sign-in.

python scripts/loadTest.py http://127.0.0.1:8420 --trial LFW-2026 --report LFW-2025 --raters 30 --readers 5 --seconds 60
"""

from __future__ import annotations

import argparse
import http.client
import json
import random
import statistics
import threading
import time
from urllib.parse import urlparse


class Person(threading.Thread):
  def __init__(self, address: str, pause: float, until: float, work, idle: float) -> None:
    super().__init__(daemon=True)
    self.address, self.pause, self.until, self.work, self.idle = urlparse(address), pause, until, work, idle
    self.taken: list[float] = []
    self.faults: list[str] = []
    self.spoke, self.conflicts = 0.0, 0

  def ask(self, method: str, path: str, body: dict | None = None) -> bytes:
    if time.monotonic() - self.spoke > self.idle:
      # A server closes a connection nobody has used for a while; a browser opens another, and so does this.
      self.connection.close()
      self.connection = http.client.HTTPConnection(self.address.hostname, self.address.port, timeout=60)
    self.spoke = time.monotonic()
    given = None if body is None else json.dumps(body).encode()
    self.connection.request(method, path, given, {"Accept-Encoding": "gzip", "Content-Type": "application/json", "Origin": f"http://{self.address.netloc}"})
    answer = self.connection.getresponse()
    content = answer.read()
    if answer.status != 200:
      raise RuntimeError(f"{method} {path}: {answer.status} {content[:200]!r}")
    return content

  def run(self) -> None:
    self.connection = http.client.HTTPConnection(self.address.hostname, self.address.port, timeout=60)
    self.spoke = time.monotonic()
    time.sleep(random.uniform(0, self.pause))
    while time.monotonic() < self.until:
      started = time.monotonic()
      try:
        self.work(self)
      except (OSError, RuntimeError, http.client.HTTPException) as error:
        self.faults.append(str(error)[:200])
        self.connection.close()
      self.taken.append(time.monotonic() - started)
      time.sleep(max(0.0, random.expovariate(1 / self.pause)) if self.pause else 0)


def told(name: str, people: list[Person], seconds: float) -> None:
  taken = sorted(one for person in people for one in person.taken)
  faults = [fault for person in people for fault in person.faults]
  if not taken:
    return
  at = lambda share: 1000 * taken[min(len(taken) - 1, int(share * len(taken)))]
  conflicts = sum(person.conflicts for person in people)
  print(f"{name}: {len(people)} people, {len(taken)} requests ({len(taken) / seconds:.1f} a second), median {1000 * statistics.median(taken):.0f} ms, "
        f"95 % within {at(0.95):.0f} ms, slowest {1000 * taken[-1]:.0f} ms, {len(faults)} failed" + (f" ({faults[0]})" if faults else "")
        + (f", {conflicts} met a value changed elsewhere" if conflicts else ""))


def main() -> None:
  parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
  parser.add_argument("address")
  parser.add_argument("--trial", required=True, help="the trial rated; its values are written over")
  parser.add_argument("--report", required=True, help="the trial whose report is read")
  parser.add_argument("--raters", type=int, default=30)
  parser.add_argument("--readers", type=int, default=5)
  parser.add_argument("--pause", type=float, default=10.0, help="seconds between a rater's values, on average")
  parser.add_argument("--seconds", type=float, default=60.0)
  parser.add_argument("--assessment", help="which of the trial's assessments the raters record; the first that is due by default")
  parser.add_argument("--idle", type=float, default=25.0,
                      help="open another connection where one has been unused this long; OpenFurrow closes an idle connection after 30 s (default 25)")
  given = parser.parse_args()
  parsed = urlparse(given.address)
  first = http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=60)
  asked = "" if given.assessment is None else f"?assessment={given.assessment}"
  first.request("GET", f"/trials/{given.trial}/collect/data{asked}")
  trial = json.loads(first.getresponse().read())
  [assessment, *_] = trial["assessments"]
  scale = [one["value"] for one in assessment["scores"]] if assessment["scores"] else [1, 2, 3, 4, 5]
  places = [(plot["plot"], number) for plot in trial["plots"] for number in (range(1, assessment["subsamples"] + 1) if assessment["subsamples"] else [None])]
  held = {}
  until = time.monotonic() + given.seconds

  def rater(own: list) -> Person:
    def work(person: Person) -> None:
      plot, subsample = random.choice(own)
      value = random.choice(scale)
      answer = json.loads(person.ask("POST", f"/trials/{given.trial}/collect/values", {"values": [
        {"assessment": assessment["code"], "plot": plot, "subsample": subsample, "value": value, "opened": held.get((plot, subsample))}]}))
      result = answer["results"][0]
      if result["status"] == "conflict":
        # The plot already held a value this rater had not seen: the record stands and the rater is told, as the page tells a person.
        person.conflicts += 1
        held[(plot, subsample)] = result["stored"]
        return
      if result["status"] != "saved":
        raise RuntimeError(str(result))
      held[(plot, subsample)] = value
    return Person(given.address, given.pause, until, work, given.idle)

  raters = [rater(places[number::given.raters] or places) for number in range(given.raters)]
  readers = [Person(given.address, 15.0, until, lambda person: person.ask("GET", f"/trials/{given.report}/report"), given.idle)
             for _ in range(given.readers)]
  for person in (*raters, *readers):
    person.start()
  for person in (*raters, *readers):
    person.join(given.seconds + 90)
  told("rating", raters, given.seconds)
  told("reading a report", readers, given.seconds)


if __name__ == "__main__":
  main()
