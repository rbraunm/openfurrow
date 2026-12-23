# SPDX-License-Identifier: Apache-2.0
"""benchmark.py [--store LOCATION] [--trials N]: how long the loop and the pages take on a store of many trials."""

from __future__ import annotations

import argparse
import copy
import time
from pathlib import Path

from openfurrow import Observation, TrialPackage, Workspace
from openfurrow.service import createApp
from openfurrow.store.repository import readAgain
from openfurrow.version import schemaVersion

smallTrial = {
  "schemaVersion": schemaVersion,
  "trial": {"trialCode": "BENCH-0", "title": "A trial of the benchmark", "crop": "Wheat", "season": "2026", "site": "North Field",
            "objective": "Measure the loop", "organization": "Research Station"},
  "treatments": [{"treatmentCode": "T1", "name": "Untreated", "role": "untreatedControl"},
                 {"treatmentCode": "T2", "name": "Program A", "role": "test", "lines": [
                   {"product": "Fungicide A", "rate": {"value": 2.5, "unit": "L/ha"}, "rateBasis": "formulatedProduct", "applicationCodes": ["A"]}]},
                 {"treatmentCode": "T3", "name": "Program B", "role": "reference", "lines": [
                   {"product": "Fungicide B", "rate": {"value": 1.0, "unit": "L/ha"}, "rateBasis": "formulatedProduct", "applicationCodes": ["A"]}]}],
  "applications": [{"applicationCode": "A", "timing": "BBCH 31", "date": "2026-03-02"}],
  "design": {"designType": "rcbd", "replications": 4, "randomizationMethod": "sha256FisherYates1", "randomizationSeed": 42},
  "ratings": [{"ratingCode": "Y", "name": "Grain yield", "dataType": "numeric", "unit": "kg/ha", "minValue": 0.0}],
  "assessments": [{"assessmentCode": "Y", "ratingCode": "Y", "date": "2026-05-11"}],
}


def bigTrial(treatments: int, blocks: int) -> dict:
  return smallTrial | {
    "trial": smallTrial["trial"] | {"trialCode": "BENCH-BIG", "title": "A big trial"},
    "treatments": [{"treatmentCode": f"T{index:02d}", "name": f"Treatment {index}", "role": "untreatedControl" if index == 0 else "test"}
                   for index in range(treatments)],
    "design": smallTrial["design"] | {"replications": blocks},
  }


def took(call, times: int = 3, cold: bool = False) -> float:
  """The shortest of a few runs, in milliseconds; with `cold`, nothing is read from memory first."""
  best = None
  for _ in range(times):
    if cold:
      readAgain()
    start = time.perf_counter()
    call()
    held = time.perf_counter() - start
    best = held if best is None else min(best, held)
  return best * 1000.0


def valuesFor(workspace: Workspace, trialCode: str, assessmentCode: str = "Y") -> list[Observation]:
  plots = sorted(plot.plotNumber for plot in workspace.layoutFor(trialCode).plots)
  return [Observation(plotNumber=plot, assessmentCode=assessmentCode, value=1000.0 + (plot % 97) * 3.1) for plot in plots]


def _profiled(work) -> str:
  """What `work` spends its time on, the slowest fifteen lines of the project's own code first."""
  import cProfile
  import io
  import pstats

  profile = cProfile.Profile()
  profile.enable()
  work()
  profile.disable()
  out = io.StringIO()
  pstats.Stats(profile, stream=out).sort_stats("cumulative").print_stats(60)
  held = [line for line in out.getvalue().splitlines() if "openfurrow" in line or "sqlalchemy" in line or "pg8000" in line]
  return "\n".join(held[:15])


def _addedAgain(workspace: Workspace, package: dict, place: str) -> None:
  """The same trial under another code, so that adding it can be profiled a second time."""
  held = copy.deepcopy(package)
  held["trial"]["trialCode"] = "BENCH-AGAIN"
  workspace.addPackage(TrialPackage.model_validate(held), place)


def main() -> None:
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--store", default=None, help="a SQLite file that does not exist yet, or a PostgreSQL URL; a temporary file when left out")
  parser.add_argument("--trials", type=int, default=100, help="how many small trials the store holds (default 100)")
  parser.add_argument("--treatments", type=int, default=50, help="the treatments of the big trial (default 50)")
  parser.add_argument("--blocks", type=int, default=40, help="the blocks of the big trial (default 40)")
  parser.add_argument("--profile", action="store_true", help="also profile the two slowest writes and print where their time goes")
  given = parser.parse_args()
  location = given.store or str(Path(__import__("tempfile").mkdtemp()) / "benchmark.db")
  workspace = Workspace.create(location)
  parent = None
  for code, name in (("station", "Research station"), ("trials", "Trials"), ("study", "Study")):
    workspace.addPlace(parent, code, name)
    parent = code if parent is None else f"{parent}/{code}"
  place = parent
  lines = []

  package = copy.deepcopy(smallTrial)
  package["trial"]["trialCode"] = "BENCH-1"
  lines.append(("one trial added", took(lambda: workspace.addPackage(TrialPackage.model_validate(package), place), times=1)))
  lines.append((f"{len(valuesFor(workspace, 'BENCH-1'))} values of that trial recorded",
                took(lambda: workspace.recordValues("BENCH-1", "Y", valuesFor(workspace, "BENCH-1")), times=1)))

  start = time.perf_counter()
  for index in range(2, given.trials + 1):
    held = copy.deepcopy(smallTrial)
    held["trial"]["trialCode"] = f"BENCH-{index}"
    workspace.addPackage(TrialPackage.model_validate(held), place)
    workspace.recordValues(f"BENCH-{index}", "Y", valuesFor(workspace, f"BENCH-{index}"))
  built = time.perf_counter() - start
  lines.append((f"{given.trials} trials with their values, each in turn", built * 1000.0 / max(given.trials, 1)))

  big = bigTrial(given.treatments, given.blocks)
  plots = given.treatments * given.blocks
  lines.append((f"a trial of {plots} plots added", took(lambda: workspace.addPackage(TrialPackage.model_validate(big), place), times=1)))
  values = valuesFor(workspace, "BENCH-BIG")
  lines.append((f"{len(values)} values recorded at once", took(lambda: workspace.recordValues("BENCH-BIG", "Y", values), times=1)))
  again = [one.model_copy(update={"value": (one.value or 0.0) + 1.0}) for one in values]
  lines.append((f"{len(values)} values recorded over them", took(lambda: workspace.recordValues("BENCH-BIG", "Y", again, reason="Again"), times=1)))
  lines.append(("the analysis of that trial", took(lambda: workspace.analyze("BENCH-BIG", "Y"))))
  lines.append(("its report", took(lambda: workspace.buildReport("BENCH-BIG"), times=1)))

  client = createApp(location).test_client()
  for name, address in (("the trials page", "/"), ("the calendar of what is due", "/calendar"), ("the master schedule", "/master-schedule"),
                        ("a small trial's page", "/trials/BENCH-1"), ("the big trial's page", "/trials/BENCH-BIG"),
                        ("the big trial's report", "/trials/BENCH-BIG/report"),
                        ("typing one block of it", "/trials/BENCH-BIG/entry?assessment=Y"),
                        ("typing every plot of it", "/trials/BENCH-BIG/entry?assessment=Y&plots=all"),
                        ("collecting on a phone", "/trials/BENCH-BIG/collect?assessment=Y")):
    answer = client.get(address)
    if answer.status_code != 200:
      raise SystemExit(f"{address} answered {answer.status_code}")
    size = len(answer.get_data())
    lines.append((f"{name} ({size // 1024} kB)", took(lambda address=address: client.get(address), cold=True)))

  if given.profile:
    # Values that differ from the ones already recorded: writing the same ones again changes nothing and would profile a refusal to work.
    third = [one.model_copy(update={"value": (one.value or 0.0) + 7.0}) for one in values]
    for name, work in (("a trial of 2,000 plots added", lambda: _addedAgain(workspace, big, place)),
                       ("2,000 values recorded over them", lambda: workspace.recordValues("BENCH-BIG", "Y", third, reason="Profiled"))):
      print(f"\nWhere the time goes: {name}")
      print(_profiled(work))
  width = max(len(name) for name, _ in lines)
  print(f"{'What':{width}}  milliseconds")
  for name, held in lines:
    print(f"{name:{width}}  {held:11.0f}")
  workspace.close()


if __name__ == "__main__":
  main()
