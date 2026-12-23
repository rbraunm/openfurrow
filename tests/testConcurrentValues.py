# SPDX-License-Identifier: Apache-2.0
"""Many people recording a value for the same plot at the same moment: the store refuses a second row for a plot,
and whoever loses the race reads the plot again rather than breaking the server."""

import threading

from analysisDocuments import codes, documentOf
from openfurrow import DeviationFacts, Observation, PlotNoteFacts, Sample, SampleError, Submission, Workspace
from openfurrow.identity import Actor, RoleAssignment
from openfurrow.identity.model import ActorKind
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


def testManyHandsWritingNotesAtOnceAllKeepTheirNoteAndItsNumber(newStore):
  """A note takes the trial's next number, which two writers would both read as the same: all of them are kept, numbered without a gap."""
  location = newStore("raceNotes")
  workspace = Workspace.create(location, Actor.operator("t"))
  plot = trialIn(workspace)[0]
  workspace.close()
  faults: list[str] = []
  start = threading.Barrier(12)

  def write(number: int) -> None:
    own = Workspace.open(location, Actor.operator(f"hand{number}"))
    try:
      start.wait(timeout=30)
      for round_ in range(3):
        own.recordPlotNote(trialCode, PlotNoteFacts(
          plotNumber=plot, text=f"note {number}-{round_}", writtenOn="2026-05-11", writtenBy=f"Hand {number}"))
    except Exception as error:
      faults.append(f"{type(error).__name__}: {error}")
    finally:
      own.close()

  hands = [threading.Thread(target=write, args=(number,), daemon=True) for number in range(1, 13)]
  for one in hands:
    one.start()
  for one in hands:
    one.join(180)
  assert not faults, faults
  later = Workspace.open(location, Actor.operator("t"))
  written = later.plotNotes(trialCode)
  assert [one.number for one in written] == list(range(1, 37))
  assert len({one.text for one in written}) == 36
  later.close()


def testADeviationRecordedTwiceAtOnceTakesTwoNumbers(newStore):
  """The same next-number race, where a lost one used to answer that the trial already held that deviation."""
  location = newStore("raceDeviations")
  workspace = Workspace.create(location, Actor.operator("t"))
  plot = trialIn(workspace)[0]
  workspace.close()
  faults: list[str] = []
  start = threading.Barrier(6)

  def record(number: int) -> None:
    own = Workspace.open(location, Actor.operator(f"hand{number}"))
    try:
      start.wait(timeout=30)
      own.recordDeviation(trialCode, DeviationFacts(
        kind="plotLostOrDamaged", noticedOn="2026-06-09", noticedBy=f"Hand {number}", description=f"Hail {number}",
        extent="plots", plotNumbers=[plot], consequence="none"))
    except Exception as error:
      faults.append(f"{type(error).__name__}: {error}")
    finally:
      own.close()

  hands = [threading.Thread(target=record, args=(number,), daemon=True) for number in range(1, 7)]
  for one in hands:
    one.start()
  for one in hands:
    one.join(180)
  assert not faults, faults
  later = Workspace.open(location, Actor.operator("t"))
  assert [one.number for one in later.deviations(trialCode)] == [1, 2, 3, 4, 5, 6]
  later.close()


def testASampleCannotGoIntoTwoConsignmentsAtOnce(newStore):
  """A sample is sent once; two people sending it to two laboratories at the same moment used to put it in both."""
  location = newStore("raceSamples")
  workspace = Workspace.create(location, Actor.operator("t"))
  plot = trialIn(workspace)[0]
  workspace.takeSample(trialCode, Sample(
    sampleCode="S-001", plotNumber=plot, material="grain", takenOn="2026-09-14", takenBy="R. Ortiz",
    assessmentCodes=["YIELD"]))
  workspace.close()
  refused: list[str] = []
  faults: list[str] = []
  start = threading.Barrier(2)

  def send(number: int) -> None:
    own = Workspace.open(location, Actor.operator(f"hand{number}"))
    try:
      start.wait(timeout=30)
      own.submitSamples(trialCode, Submission(
        submissionCode=f"L-{number}", laboratory=f"Laboratory {number}", sentOn="2026-09-16", sentBy="A hand",
        sampleCodes=["S-001"]))
    except SampleError as error:
      refused.append(str(error))
    except Exception as error:
      faults.append(f"{type(error).__name__}: {error}")
    finally:
      own.close()

  hands = [threading.Thread(target=send, args=(number,), daemon=True) for number in (1, 2)]
  for one in hands:
    one.start()
  for one in hands:
    one.join(120)
  assert not faults, faults
  assert len(refused) == 1 and "a sample is sent once" in refused[0]
  later = Workspace.open(location, Actor.operator("t"))
  sent = later.submissions(trialCode)
  assert len(sent) == 1 and sent[0].sampleCodes == ["S-001"]
  later.close()


def testTwoProtocolVersionsAddedAtOnceTakeTwoNumbers(newStore):
  """A protocol's version is the highest it has plus one, which two registrars would both read as the same."""
  location = newStore("raceProtocol")
  workspace = Workspace.create(location, Actor.operator("t"))
  trialIn(workspace)
  workspace.protocolFromTrial(trialCode, "SERIES", "The first")
  workspace.close()
  faults: list[str] = []
  start = threading.Barrier(5)

  def add(number: int) -> None:
    own = Workspace.open(location, Actor.operator(f"hand{number}"))
    try:
      held = own.protocolVersion("SERIES", 1).protocol
      changed = held.model_validate(held.model_dump(mode="json") | {"objective": f"What hand {number} typed"})
      start.wait(timeout=30)
      own.addProtocol(changed, f"Hand {number}")
    except Exception as error:
      faults.append(f"{type(error).__name__}: {error}")
    finally:
      own.close()

  hands = [threading.Thread(target=add, args=(number,), daemon=True) for number in range(1, 6)]
  for one in hands:
    one.start()
  for one in hands:
    one.join(120)
  assert not faults, faults
  later = Workspace.open(location, Actor.operator("t"))
  assert sorted(one.version for one in later.protocolVersions("SERIES")) == [1, 2, 3, 4, 5, 6]
  later.close()


def testTheSameHoldsForPeopleSignedInRatherThanTheOperator(newStore):
  """The operator's own reads ask the store nothing, so this is the path a page takes: accounts, whose permissions are read first."""
  location = newStore("raceAccounts")
  workspace = Workspace.create(location, Actor.operator("t"))
  plot = trialIn(workspace)[0]
  actors = []
  for number in range(1, 7):
    account = workspace.createAccount(f"hand{number}", f"Hand {number}", password="aLongEnoughPassword1")
    workspace.assignRole(RoleAssignment(userName=account.userName, roleCode="dataCollector", scope="server"))
    actors.append(Actor(kind=ActorKind.account, accountID=account.accountID, userName=account.userName, surface="web"))
  workspace.close()
  faults: list[str] = []
  start = threading.Barrier(len(actors))

  def write(actor: Actor) -> None:
    own = Workspace.open(location).actingAs(actor)
    try:
      start.wait(timeout=30)
      for round_ in range(3):
        own.recordPlotNote(trialCode, PlotNoteFacts(
          plotNumber=plot, text=f"{actor.userName}-{round_}", writtenOn="2026-05-11", writtenBy=actor.userName))
    except Exception as error:
      faults.append(f"{type(error).__name__}: {error}")
    finally:
      own.close()

  hands = [threading.Thread(target=write, args=(one,), daemon=True) for one in actors]
  for one in hands:
    one.start()
  for one in hands:
    one.join(180)
  assert not faults, faults
  later = Workspace.open(location, Actor.operator("t"))
  assert [one.number for one in later.plotNotes(trialCode)] == list(range(1, 3 * len(actors) + 1))
  later.close()
