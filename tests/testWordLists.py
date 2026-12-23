# SPDX-License-Identifier: Apache-2.0
"""Word lists: the words an institution allows in a field of the trial record that is otherwise free text."""

import pytest

from openfurrow import TrialPackage, Workspace
from openfurrow.schema.wordList import ListedField, WordList, wordsRefused
from openfurrow.store.database import NotFoundError, StoreError
from storeHelpers import standardStudy
from testDunnett import checkTrial


def trialOf(**changes):
  package, layout, observations = checkTrial()
  if changes:
    package = package.model_copy(update={"trial": package.trial.model_copy(update=changes)})
  return package, layout, observations


def workspaceWith(newStore, lists=(), **changes):
  workspace = Workspace.create(newStore("t"))
  for field, words in lists:
    workspace.setWordList(field, words)
  return workspace, trialOf(**changes)[0]


def testAFieldWithNoListHoldsWhateverAnybodyTypes(newStore):
  workspace, package = workspaceWith(newStore)
  workspace.addPackage(package, standardStudy(workspace))
  assert workspace.wordLists() == {}


def testAWordTheListDoesNotHoldIsRefusedWithTheListsWords(newStore):
  workspace, package = workspaceWith(newStore, [("trial.crop", ["Lettuce", "Spinach"])])
  with pytest.raises(StoreError) as refused:
    workspace.addPackage(package, standardStudy(workspace))
  said = str(refused.value)
  assert "the trial's crop is 'Wheat', which the list for trial.crop does not hold" in said
  assert "'Lettuce', 'Spinach'" in said
  assert workspace.listTrials() == []


def testAWordTheListHoldsIsKept(newStore):
  workspace, package = workspaceWith(newStore, [("trial.crop", ["Lettuce", "Wheat"])])
  workspace.addPackage(package, standardStudy(workspace))
  assert [code for code, _ in workspace.listTrials()] == ["DUN-1"]


def testASpellingThatDiffersOnlyInCaseIsRefusedWithTheListsSpelling(newStore):
  workspace, package = workspaceWith(newStore, [("trial.crop", ["wheat"])])
  with pytest.raises(StoreError, match="the trial's crop is 'Wheat', and the list for trial.crop spells it 'wheat'"):
    workspace.addPackage(package, standardStudy(workspace))


def testAListNamesTheFieldsItRefusesInOneMessage(newStore):
  workspace, package = workspaceWith(
    newStore, [("trial.crop", ["Lettuce"]), ("trial.site", ["Yuma"])], site="Field 1")
  with pytest.raises(StoreError) as refused:
    workspace.addPackage(package, standardStudy(workspace))
  assert "the trial's crop is 'Wheat'" in str(refused.value) and "the trial's site is 'Field 1'" in str(refused.value)


def testEditingATrialAfterAListIsMadeIsRefusedToo(newStore):
  workspace = Workspace.create(newStore("t"))
  package, _, _ = trialOf()
  workspace.addPackage(package, standardStudy(workspace))
  workspace.setWordList("trial.crop", ["Lettuce"])
  with pytest.raises(StoreError, match="which the list for trial.crop does not hold"):
    workspace.editPackage("DUN-1", package.model_copy(update={"trial": package.trial.model_copy(update={"title": "Changed"})}))
  assert workspace.loadPackage("DUN-1").trial.title == "Against the check"


def testAListIsSetAndTakenAway(newStore):
  workspace = Workspace.create(newStore("t"))
  assert workspace.setWordList("trial.crop", ["Wheat", "Lettuce"]) == 2
  assert workspace.wordLists() == {ListedField.crop: ["Lettuce", "Wheat"]}
  assert workspace.setWordList(ListedField.crop, ["Barley"]) == 1
  assert workspace.wordLists() == {ListedField.crop: ["Barley"]}
  workspace.removeWordList("trial.crop")
  assert workspace.wordLists() == {}
  with pytest.raises(NotFoundError, match="no list of words is held for trial.crop"):
    workspace.removeWordList("trial.crop")


def testTheSameWordTwiceIsRefusedWhateverItsCase(newStore):
  workspace = Workspace.create(newStore("t"))
  with pytest.raises(ValueError, match="a list holds each word once"):
    workspace.setWordList("trial.crop", ["Wheat", "wheat"])
  with pytest.raises(ValueError, match="a word of a list is not empty"):
    workspace.setWordList("trial.crop", ["Wheat", " "])


def testAFieldThatIsNoFieldOfTheRecordIsRefused(newStore):
  workspace = Workspace.create(newStore("t"))
  with pytest.raises(ValueError, match="trial.weather"):
    workspace.setWordList("trial.weather", ["Rain"])


def fullPackage():
  """A trial that holds something in every field a list may be made for."""
  package, _, _ = trialOf(investigator="A Scientist", organization="A University")
  return TrialPackage.model_validate(package.model_dump(mode="json") | {
    "targets": [{"targetCode": "SEPT", "name": "Septoria leaf blotch", "kind": "disease"}],
    "applications": [{"applicationCode": "A", "timing": "BBCH 31", "method": "broadcast spray", "placement": "foliar",
                      "equipment": "knapsack", "nozzle": "flat fan", "sprayQuality": "medium"}],
  })


def testEveryFieldAListMayBeMadeForIsReadFromTheTrial():
  package = fullPackage()
  for field in ListedField:
    assert wordsRefused(package, {field: ["a word no field of this trial holds"]}), f"{field.value} was not read"
  assert wordsRefused(package, {
    ListedField.crop: ["Wheat"], ListedField.season: ["2026"], ListedField.site: ["Field 1"],
    ListedField.investigator: ["A Scientist"], ListedField.organization: ["A University"],
    ListedField.targetName: ["Septoria leaf blotch"], ListedField.applicationMethod: ["broadcast spray"],
    ListedField.applicationPlacement: ["foliar"], ListedField.applicationEquipment: ["knapsack"],
    ListedField.applicationNozzle: ["flat fan"], ListedField.applicationSprayQuality: ["medium"],
  }) == []


def testWhatEachFieldRefusesNamesWhereTheTrialHoldsIt():
  package = fullPackage()
  said = {field: wordsRefused(package, {field: ["elsewhere"]})[0] for field in ListedField}
  assert said[ListedField.targetName].startswith("target 'SEPT' is 'Septoria leaf blotch'")
  assert said[ListedField.applicationNozzle].startswith("application 'A' is 'flat fan'")
  assert said[ListedField.organization].startswith("the trial's organization is 'A University'")


def testTheWordsOfAListAreKeptSorted():
  assert WordList(field=ListedField.crop, words=["Wheat", "Barley", "Lettuce"]).words == ["Barley", "Lettuce", "Wheat"]


def testTheWordsPageSetsAListAndTakesItAway(newStore, validPackageDict):
  from administrationHelpers import origin, seededStore, signedIn, text
  location = seededStore(newStore, validPackageDict)
  admin = signedIn(location, "admin")
  page = text(admin.get("/administration/words"))
  assert "trial.crop" in page and "application.nozzle" in page
  set = admin.post("/administration/words", data={"field": "trial.crop", "words": "Lettuce\nWheat\n\n"}, headers=origin)
  assert set.status_code == 302
  assert Workspace.open(location).wordLists() == {ListedField.crop: ["Lettuce", "Wheat"]}
  assert "Lettuce, Wheat" in text(admin.get("/administration/words"))
  refused = admin.post("/administration/words", data={"field": "trial.crop", "words": "Wheat\nwheat"}, headers=origin)
  assert refused.status_code == 400 and "a list holds each word once" in text(refused)
  assert Workspace.open(location).wordLists() == {ListedField.crop: ["Lettuce", "Wheat"]}
  away = admin.post("/administration/words", data={"field": "trial.crop", "remove": "yes"}, headers=origin)
  assert away.status_code == 302 and Workspace.open(location).wordLists() == {}


def testThePageIsRefusedToWhoeverMayNotManageTheRegistry(newStore, validPackageDict):
  from administrationHelpers import origin, seededStore, signedIn
  location = seededStore(newStore, validPackageDict)
  viewer = signedIn(location, "viewer")
  assert viewer.get("/administration/words").status_code == 403
  assert viewer.post("/administration/words", data={"field": "trial.crop", "words": "Wheat"}, headers=origin).status_code == 403
  assert Workspace.open(location).wordLists() == {}


def testTheRecordFormOffersTheWordsOfAListedField(newStore, validPackageDict):
  from administrationHelpers import seededStore, signedIn, text, trialCode
  location = seededStore(newStore, validPackageDict)
  operator = Workspace.open(location)
  crop = operator.loadPackage(trialCode).trial.crop
  admin = signedIn(location, "admin")
  typed = text(admin.get(f"/trials/{trialCode}/record/details"))
  assert 'name="trial.crop"' in typed and "<select id=\"field-trial.crop\"" not in typed
  operator.setWordList("trial.crop", [crop, "Zucchini"])
  offered = text(admin.get(f"/trials/{trialCode}/record/details"))
  assert '<select id="field-trial.crop" name="trial.crop">' in offered
  assert f'<option value="{crop}" selected>{crop}</option>' in offered and 'value="Zucchini"' in offered
