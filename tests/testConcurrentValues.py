# SPDX-License-Identifier: Apache-2.0
"""Many people recording a value for the same plot at the same moment: the store refuses a second row for a plot,
and whoever loses the race reads the plot again rather than breaking the server."""

import threading

from analysisDocuments import codes, documentOf
from openfurrow import Observation, Workspace
from openfurrow.identity import Actor
from openfurrow.workspace import ValueConflict
from storeHelpers import standardStudy

trialCode = "RACE-1"


def trialIn(workspace):
  document = documentOf({"designType": "rcbd", "replications": 3}, treatments=codes, without=range(10 ** 6))
  stated = document.package.model_dump(mode="json")
  stated["trial"]["trialCode"] = trialCode
  workspace.addDocument(document.model_copy(update={"package": document.package.model_validate(stated)}),
                        standardStudy(workspace))
  return [plot.plotNumber for plot in workspace.layoutFor(trialCode).plots]


def testManyRatersOnOnePlotAreAllAnsweredAndNoneBreaksTheServer(newStore):
  """A guard, not a proof: the race may not fire in a given run, but when it does nothing but a conflict comes out."""
  location = newStore("raceMany")
  workspace = Workspace.create(location, Actor.operator("t"))
  plot = trialIn(workspace)[0]
  workspace.close()
  faults: list[Exception] = []
  written: list[float] = []
  start = threading.Barrier(12)

  def rate(number: int) -> None:
    own = Workspace.open(location, Actor.operator(f"rater{number}"))
    try:
      start.wait(timeout=30)
      for round_ in range(4):
        value = float(number * 10 + round_)
        try:
          own.recordValues(trialCode, "YIELD", [Observation(plotNumber=plot, assessmentCode="YIELD", value=value)])
          written.append(value)
        except ValueConflict:
          pass
    except Exception as error:
      faults.append(error)
    finally:
      own.close()

  raters = [threading.Thread(target=rate, args=(number,), daemon=True) for number in range(1, 13)]
  for one in raters:
    one.start()
  for one in raters:
    one.join(120)
  assert not [repr(one) for one in faults], [repr(one) for one in faults]
  later = Workspace.open(location, Actor.operator("t"))
  [held] = [one for one in later.loadObservations(trialCode) if one.assessmentCode == "YIELD"]
  assert held.value in written
  assert len(later.valueHistory(trialCode, "YIELD", plot)) >= 1
  later.close()
