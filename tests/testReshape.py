# SPDX-License-Identifier: Apache-2.0
"""A level is added to a hierarchy that holds trials, or taken out: everything keeps its trials, its access and its settings."""

import pytest

from analysisDocuments import kinds
from openfurrow.cli.main import main
from openfurrow.identity import Actor, IdentityError, RoleAssignment
from openfurrow.schema.hierarchy import HierarchyLevel
from openfurrow.service import createApp
from openfurrow.store import StoreError
from openfurrow.store.reshape import LevelAddition
from openfurrow.workspace import NotPermitted, Workspace

password = "a long enough password"


def department(above="project", code="plants"):
  return LevelAddition(level=HierarchyLevel(levelCode="department", name="Department"), above=above, placeCode=code, placeName="Plant sciences")


@pytest.fixture
def location(newStore):
  return newStore("levels")


@pytest.fixture
def store(location):
  """Two projects of one organization with a study `A` in each, a trial in every study, and roles and settings along the way."""
  workspace = Workspace.create(location, Actor.operator("test"))
  document = kinds["blocks"]()
  workspace.addPlace(None, "uni", "University")
  for project in ("wheat", "lettuce"):
    workspace.addPlace("uni", project, project.title())
    workspace.addPlace(f"uni/{project}", "A", "Study A")
    trial = document.package.trial.model_copy(update={"trialCode": project.upper()})
    workspace.addDocument(document.model_copy(update={"package": document.package.model_copy(update={"trial": trial})}), f"uni/{project}/A")
  for userName, role, scope in (("ada", "analyst", "place:uni/wheat"), ("sam", "viewer", "place:uni/lettuce/A"), ("root", "administrator", "server")):
    workspace.createAccount(userName, userName.title(), None, password)
    workspace.assignRole(RoleAssignment(roleCode=role, scope=scope, userName=userName))
  workspace.setSetting("place:uni/wheat", "analysis.significanceLevel", 0.1)
  workspace.setSetting("place:uni/lettuce", "analysis.meanComparison", "tukeyHSD")
  workspace.setSetting("place:uni/lettuce/A", "analysis.meanComparison", "lsd")
  workspace.setSetting("server", "identity.signInMode", "accounts")
  yield workspace
  workspace.close()


def acting(store, userName):
  return store.actingAs(store.actorForSession(store.signIn(userName, password, "web")[1], "web"))


def standing(store):
  """Who may do what on each trial, and the settings that hold there."""
  return {code: ({name: acting(store, name).permissionsAt(f"trial:{code}") for name in ("ada", "sam", "root")},
                 {one.key: one.value for one in store.effectiveSettings(f"trial:{code}") if one.key.startswith("analysis.")}) for code in ("WHEAT", "LETTUCE")}


@pytest.mark.parametrize(("above", "places"), [
  ("organization", ["plants", "plants/uni", "plants/uni/lettuce", "plants/uni/lettuce/A", "plants/uni/wheat", "plants/uni/wheat/A"]),
  ("project", ["uni", "uni/plants", "uni/plants/lettuce", "uni/plants/lettuce/A", "uni/plants/wheat", "uni/plants/wheat/A"]),
  ("study", ["uni", "uni/lettuce", "uni/lettuce/plants", "uni/lettuce/plants/A", "uni/wheat", "uni/wheat/plants", "uni/wheat/plants/A"]),
  (None, ["uni", "uni/lettuce", "uni/lettuce/A", "uni/lettuce/A/plants", "uni/wheat", "uni/wheat/A", "uni/wheat/A/plants"])])
def testALevelGoesInAnywhereAndComesOutAgain(store, above, places):
  before, was = standing(store), [place.path for place in store.places()]
  told = store.reshapeLevels(department(above), apply=False)
  assert [place.path for place in store.places()] == was, "looking changes nothing"
  assert store.reshapeLevels(department(above)) == told
  assert [place.path for place in store.places()] == places and standing(store) == before
  assert told.trials == (2 if above is None else 0) and told.carriedDown == [] and "department" in told.levels
  assert store.placeOf("WHEAT") == next(path for path in reversed(places) if "wheat" in path)
  store.reshapeLevels("department")
  assert [place.path for place in store.places()] == was and standing(store) == before
  assert [event.action for event in store.auditEvents() if event.action.startswith("levels")] == ["levels.remove", "levels.add"]


def testWhatALevelTakenOutGaveIsGivenToWhatWasInIt(store):
  before = standing(store)
  told = store.reshapeLevels("project")
  assert [place.path for place in store.places()] == ["uni", "uni/lettuce-A", "uni/wheat-A"], "two studies of one code keep apart"
  assert told.carriedDown == ["analysis.meanComparison of uni/lettuce", "analysis.significanceLevel of uni/wheat", "analyst at uni/wheat"] and told.trials == 0
  assert [(one.before, one.after) for one in told.places] == [("uni/lettuce", None), ("uni/lettuce/A", "uni/lettuce-A"), ("uni/wheat", None), ("uni/wheat/A", "uni/wheat-A")]
  assert standing(store) == before, "Tukey of the project does not come over the study's own LSD"
  last = store.reshapeLevels("study")
  assert last.trials == 2 and store.placeOf("WHEAT") == "uni" and standing(store) == before
  assert {(one.userName, one.scope) for one in store.assignments() if one.userName != "root"} == {("ada", "trial:WHEAT"), ("sam", "trial:LETTUCE")}
  store.reshapeLevels("organization")
  assert store.places() == [] and store.placeOf("WHEAT") is None and standing(store) == before
  store.reshapeLevels(department(above=None))
  assert store.placeOf("WHEAT") == store.placeOf("LETTUCE") == "plants" and standing(store) == before


def testWhatCannotBeIsRefusedAndChangesNothing(store):
  was = [place.path for place in store.places()]
  for change, said in ((department(above="faculty"), "no level 'faculty'"), ("faculty", "no level 'faculty'"),
                       (LevelAddition(level=HierarchyLevel(levelCode="study"), placeCode="x", placeName="X"), "a level 'study' already"),
                       (LevelAddition(level=HierarchyLevel(levelCode="trial", name="T"), placeCode="x", placeName="X"), "a level 'trial' already")):
    with pytest.raises(StoreError, match=said):
      store.reshapeLevels(change)
  with pytest.raises(ValueError, match="is not a code"):
    store.reshapeLevels(department(code="two words"))
  store.addPlace("uni", "wheat-A", "In the way")
  store.addPlace("uni", "more", "More")
  store.addPlace("uni/more", "wheat-A", "In the way")
  with pytest.raises(StoreError, match="would leave two places at 'uni/wheat-A'"):
    store.reshapeLevels("project")
  assert [place.path for place in store.places()] == sorted([*was, "uni/more", "uni/more/wheat-A", "uni/wheat-A"], key=lambda path: path.split("/"))
  with pytest.raises((NotPermitted, IdentityError)):
    acting(store, "ada").reshapeLevels("project")


def testThePageAndTheCommandLineShowItFirst(store, location, capsys):
  client = createApp(location).test_client()
  origin = {"Origin": "http://localhost"}
  client.post("/signin", data={"userName": "root", "password": password}, headers=origin)
  assert 'href="/places/levels"' in client.get("/places").get_data(as_text=True)
  asked = {"levelCode": "department", "levelName": "Department", "above": "project", "placeCode": "plants", "placeName": "Plant sciences"}
  page = client.post("/places/levels", data=asked, headers=origin).get_data(as_text=True)
  assert "uni/plants/wheat/A" in page and "organization / department / project / study" in page and len(store.hierarchyLevels()) == 3
  assert client.post("/places/levels", data=asked | {"placeName": ""}, headers=origin).status_code == 400
  assert client.post("/places/levels", data=asked | {"confirm": "yes"}, headers=origin).status_code == 302 and len(store.hierarchyLevels()) == 4
  assert main(["levels", location, "--remove", "department"]) == 0
  out = capsys.readouterr().out
  assert "uni/plants\t-\n" in out and "0 trials get another place; nothing has changed yet: say --yes to do it" in out and len(store.hierarchyLevels()) == 4
  assert main(["levels", location, "--remove", "department", "--yes"]) == 0
  assert main(["levels", location, "--add", "bed=Bed", "--place", "main=Main bed", "--yes"]) == 0
  assert "2 trials get another place\n" in capsys.readouterr().out and store.placeOf("WHEAT") == "uni/wheat/A/main"
