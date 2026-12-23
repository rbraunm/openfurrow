# SPDX-License-Identifier: Apache-2.0
"""A crop's trait dictionary: reading one as Crop Ontology publishes it, what a rating made from a variable says, and the page it is read in on."""

import csv
import html
import io
import zipfile

import pytest
from pydantic import ValidationError

from analysisDocuments import kinds
from openfurrow.identity import Actor
from openfurrow.importers.traitDictionary import TraitDictionaryError, columns, readTraitDictionary
from openfurrow.schema import Rating
from openfurrow.schema.assessment import AssessmentDataType
from openfurrow.schema.traitDictionary import ScaleClass, TraitVariable, codeFor
from openfurrow.service import createApp
from openfurrow.store.database import StoreError
from openfurrow.workspace import Workspace
from storeHelpers import standardStudy

header = ["curation", *columns.values(), *(f"Category {number}" for number in range(1, 11))]
# A row of the published template, as the red clover dictionary (CO_374, Crop Ontology, CC BY 4.0) writes one.
flowering = {
  "Variable ID": "CO_374:0000003", "Variable name": "FlowerBegin_DOY_Comp_day", "Crop": "Red clover", "Trait ID": "CO_374:0000031",
  "Trait name": "Beginning of flowering", "Trait class": "Phenological", "Trait description": "The day the first flowers open.", "Entity": "Plant",
  "Method ID": "CO_374:0000055", "Method name": "Begin of flowering time - Computation", "Method class": "Computation",
  "Scale ID": "CO_374:0000083", "Scale name": "day", "Scale class": "Duration", "Decimal places": "0", "Lower limit": "0", "Upper limit": "365"}
severity = {
  "Variable ID": "CO_374:0000012", "Variable name": "CloverRot_Vis_1to9", "Crop": "Red clover", "Trait name": "Clover rot resistance",
  "Trait class": "Biotic stress", "Entity": "Plant", "Method name": "Visual scoring", "Scale name": "1-9", "Scale class": "Ordinal",
  "Category 1": "1=none", "Category 2": "5=some", "Category 3": "9=all"}
loose = {"Variable ID": "CO_374:0000001", "Variable name": "AnthracRes_Comp_%", "Crop": "Red clover", "Trait name": "Anthracnose resistance",
         "Scale name": "%", "Scale class": "Ordinal"}


def dictionaryFile(path, rows, missing=()):
  """A dictionary as a comma-separated file of the published columns."""
  kept = [one for one in header if one not in missing]
  with open(path, "w", encoding="utf-8", newline="") as handle:
    writer = csv.writer(handle)
    writer.writerow(kept)
    for row in rows:
      writer.writerow([row.get(name, "") for name in kept])
  return path


def workbookFile(path, rows):
  """The same, as the workbook Crop Ontology's report gives, whose cells hold their own text."""
  def cell(column, value):
    return f'<c r="{chr(65 + column)}1" t="inlineStr"><is><t>{value}</t></is></c>'
  sheet = ["<worksheet><sheetData>"]
  for number, row in enumerate([{name: name for name in header}, *rows], start=1):
    sheet.append(f'<row r="{number}">' + "".join(
      f'<c t="inlineStr"><is><t>{row.get(name, "")}</t></is></c>' for name in header) + "</row>")
  sheet.append("</sheetData></worksheet>")
  with zipfile.ZipFile(path, "w") as bundle:
    bundle.writestr("xl/worksheets/sheet1.xml", "".join(sheet))
    bundle.writestr("xl/workbook.xml", "<workbook/>")
  return path


def testADictionaryIsReadFromTheWorkbookItIsPublishedAsAndFromACommaSeparatedFile(tmp_path):
  for path in (dictionaryFile(tmp_path / "d.csv", [flowering, severity]), workbookFile(tmp_path / "d.xlsx", [flowering, severity])):
    held = readTraitDictionary(path)
    assert [one.variableIdentifier for one in held] == ["CO_374:0000003", "CO_374:0000012"], path.name
    first, second = held
    assert (first.traitName, first.scaleClass, first.scaleName, first.lowerLimit, first.upperLimit) == (
      "Beginning of flowering", ScaleClass.duration, "day", 0.0, 365.0), path.name
    assert (first.entity, first.methodName, first.decimalPlaces) == ("Plant", "Begin of flowering time - Computation", 0), path.name
    assert second.categories == ["1=none", "5=some", "9=all"] and second.scaleClass is ScaleClass.ordinal, path.name


def testWhatIsNoDictionaryIsRefusedByTheColumnsItLacks(tmp_path):
  with pytest.raises(TraitDictionaryError, match="no column Scale class"):
    readTraitDictionary(dictionaryFile(tmp_path / "d.csv", [flowering], missing=("Scale class",)))
  (tmp_path / "empty.csv").write_text("", encoding="utf-8")
  with pytest.raises(TraitDictionaryError, match="is empty"):
    readTraitDictionary(tmp_path / "empty.csv")
  with pytest.raises(TraitDictionaryError, match="holds no variable"):
    readTraitDictionary(dictionaryFile(tmp_path / "none.csv", []))
  (tmp_path / "other.xlsx").write_bytes(b"PKnot a workbook")
  with pytest.raises(TraitDictionaryError, match="no workbook and no comma-separated file"):
    readTraitDictionary(tmp_path / "other.xlsx")
  with pytest.raises(TraitDictionaryError, match="is not a Crop Ontology variable"):
    readTraitDictionary(dictionaryFile(tmp_path / "wrong.csv", [flowering | {"Variable ID": "TO:0000207"}]))


@pytest.mark.parametrize(("scale", "dataType"), [
  ("Numerical", AssessmentDataType.numeric), ("Duration", AssessmentDataType.numeric), ("Ordinal", AssessmentDataType.ordinal),
  ("Nominal", AssessmentDataType.categorical), ("Code", AssessmentDataType.categorical), ("Date", AssessmentDataType.date),
  ("Text", AssessmentDataType.text),
])
def testEachScaleOfTheDictionaryMakesTheRatingItShould(scale, dataType):
  given = {"variableIdentifier": "CO_374:0000003", "variableName": "A_Variable", "crop": "Red clover", "traitName": "A trait", "scaleClass": scale,
           "categories": ["1=none", "9=all"] if dataType.isEnumerated else []}
  held = TraitVariable.model_validate(given).rating("CODE")
  assert held["dataType"] == dataType.value and held["term"]["identifier"] == "CO_374:0000003"
  assert Rating.model_validate(held).dataType is dataType, "the rating a variable makes is a rating this package takes"


def testARatingOfAVariableCarriesWhatTheVariableSays(tmp_path):
  first, second = readTraitDictionary(dictionaryFile(tmp_path / "d.csv", [flowering, severity]))
  held = Rating.model_validate(first.rating("FLWR"))
  assert (held.name, held.unit, held.minValue, held.maxValue) == ("Beginning of flowering", "day", 0.0, 365.0)
  assert (held.ratingType, held.partRated, held.method) == ("Phenological", "Plant", "Begin of flowering time - Computation")
  assert held.term.identifier == "CO_374:0000003" and held.term.label == "FlowerBegin_DOY_Comp_day" and held.term.address.endswith("CO_374:0000003")
  scored = Rating.model_validate(second.rating("ROT"))
  assert scored.allowedValues == ["1=none", "5=some", "9=all"] and scored.unit is None


def testAVariableWhoseScaleNamesNoValuesIsKeptAsPublishedAndMakesNoRating(tmp_path):
  """A published dictionary is kept as published: some of its ordinal variables name no values, and the refusal comes where a rating is made."""
  [held] = readTraitDictionary(dictionaryFile(tmp_path / "d.csv", [loose]))
  assert held.usable == "noValues" and held.scaleClass is ScaleClass.ordinal
  with pytest.raises(ValueError, match="names no values"):
    held.rating("ROT")


def testACodeIsMadeOfTheVariablesOwnNameAndNeverTakenTwice(tmp_path):
  [held] = readTraitDictionary(dictionaryFile(tmp_path / "d.csv", [severity]))
  assert codeFor(held, set()) == "CloverRot_Vis_1to9"
  assert codeFor(held, {"CloverRot_Vis_1to9"}) == "CloverRot_Vis_1to9_2"
  assert Rating.model_validate(held.rating(codeFor(held, set()))).ratingCode == "CloverRot_Vis_1to9"


def testTheStoreKeepsADictionaryAndFindsAVariableInIt(newStore, tmp_path):
  location = newStore("traits")
  store = Workspace.create(location, Actor.operator("test"))
  path = dictionaryFile(tmp_path / "d.csv", [flowering, severity, loose])
  assert store.importTraitDictionary(path) == 3
  assert store.traitCrops() == [("Red clover", 3)]
  assert [one.variableIdentifier for one in store.traitVariables(words="flowering")] == ["CO_374:0000003"]
  assert [one.variableIdentifier for one in store.traitVariables(words="biotic visual")] == ["CO_374:0000012"], "every word asked for has to fit"
  assert store.traitVariables(words="nothing of the sort") == []
  assert store.traitVariables("Other crop") == [] and len(store.traitVariables("red clover")) == 3, "the crop is matched whatever its case"
  assert store.traitVariable("CO_374:0000012").categories == ["1=none", "5=some", "9=all"] and store.traitVariable("CO_374:0000099") is None
  assert store.importTraitDictionary(dictionaryFile(tmp_path / "again.csv", [severity | {"Trait name": "Clover rot"}])) == 1
  assert store.traitCrops() == [("Red clover", 3)] and store.traitVariable("CO_374:0000012").traitName == "Clover rot", "a dictionary is republished whole"
  [event] = [one for one in store.auditEvents(limit=50) if one.action == "traitDictionary.import" and one.detail["variables"] == 3]
  assert event.detail["crops"] == ["Red clover"] and event.detail["usable"] == 2
  store.close()


def testThePageReadsADictionaryInAndFindsAVariable(newStore, tmp_path):
  location = newStore("traits")
  store = Workspace.create(location, Actor.operator("test"))
  store.close()
  client = createApp(location).test_client()
  page = client.get("/trait-dictionaries").get_data(as_text=True)
  assert "No trait dictionary is held yet." in page and "Read a dictionary in" in page
  path = dictionaryFile(tmp_path / "d.csv", [flowering, severity])
  answer = client.post("/trait-dictionaries", headers={"Origin": "http://localhost"},
                       data={"file": (io.BytesIO(path.read_bytes()), "redClover.csv")}, content_type="multipart/form-data")
  assert answer.status_code == 200 and "2 variables were read in." in answer.get_data(as_text=True)
  page = client.get("/trait-dictionaries?crop=Red+clover").get_data(as_text=True)
  assert "CO_374:0000003" in page and "Beginning of flowering" in page and "cropontology.org/term/CO_374:0000003" in page
  found = client.get("/trait-dictionaries?find=rot").get_data(as_text=True)
  assert "CO_374:0000012" in found and "CO_374:0000003" not in found
  refused = client.post("/trait-dictionaries", headers={"Origin": "http://localhost"},
                        data={"file": (io.BytesIO(b"nothing,of,the,sort" + b"\n"), "other.csv")}, content_type="multipart/form-data")
  assert refused.status_code == 400 and "no trait dictionary of Crop Ontology" in refused.get_data(as_text=True)


def testATrialTakesARatingFromAVariableAndThePageOffersIt(newStore, tmp_path):
  location = newStore("traits")
  store = Workspace.create(location, Actor.operator("test"))
  trialCode = store.addDocument(kinds["blocks"](), standardStudy(store))
  store.importTraitDictionary(dictionaryFile(tmp_path / "d.csv", [flowering, severity, loose]))
  outcome = store.addRatingFromVariable(trialCode, "CO_374:0000003")
  assert outcome.changed and outcome.hashBefore != outcome.hashAfter
  package = store.loadPackage(trialCode)
  [added] = [one for one in package.ratings if one.term is not None]
  assert (added.ratingCode, added.name, added.unit) == ("FlowerBegin_DOY_Comp", "Beginning of flowering", "day")
  assert added.term.identifier == "CO_374:0000003" and added.dataType.value == "numeric"
  assert [one.assessmentCode for one in package.assessments if one.ratingCode == added.ratingCode] == [added.ratingCode]
  with pytest.raises(StoreError, match="no variable 'CO_374:0009999' is held"):
    store.addRatingFromVariable(trialCode, "CO_374:0009999")
  with pytest.raises(ValueError, match="names no values"):
    store.addRatingFromVariable(trialCode, "CO_374:0000001")

  client = createApp(location).test_client()
  page = html.unescape(client.get(f"/trials/{trialCode}/ratings/from-dictionary").get_data(as_text=True))
  assert "CO_374:0000012" in page and "Add this to the trial" in page
  assert "This variable's scale names no values" in page, "a variable no rating can be made from says so instead of offering a button"
  answer = client.post(f"/trials/{trialCode}/ratings/from-dictionary", headers={"Origin": "http://localhost"}, data={"variable": "CO_374:0000012"})
  assert answer.status_code == 302, answer.get_data(as_text=True)[-400:]
  held = [one for one in store.loadPackage(trialCode).ratings if one.ratingCode == "CloverRot_Vis_1to9"]
  assert len(held) == 1 and held[0].allowedValues == ["1=none", "5=some", "9=all"] and held[0].dataType.value == "ordinal"
  ratings = client.get(f"/trials/{trialCode}/record/ratings").get_data(as_text=True)
  assert "A rating from a trait dictionary" in ratings
  store.close()
