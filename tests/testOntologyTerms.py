# SPDX-License-Identifier: Apache-2.0
"""The ontology term a rating names: what is accepted, where it is kept, and everything it travels in."""

import copy
import csv
import io
import json
import zipfile
from pathlib import Path

import pytest
from pydantic import ValidationError

from openfurrow.design import generateLayout
from openfurrow.identity import Actor
from openfurrow.interop.brapi import variable
from openfurrow.interop.dataset import Creator, DatasetFacts
from openfurrow.interop.miappe import miappeOf
from openfurrow.schema import Ontology, OntologyTerm, TrialDocument, TrialPackage
from openfurrow.schema.protocol import Protocol
from openfurrow.schema.trialPackage import TrialMetadata
from openfurrow.workspace import Workspace
from storeHelpers import standardStudy

height = {"ontology": "plantTrait", "identifier": "TO:0000207", "label": "plant height", "release": "2024-11-27"}


def packageWith(term, which=0):
  """The factorial fixture, one of its ratings carrying a term."""
  data = json.loads((Path(__file__).parent / "fixtures" / "factorialEfficacyTrial.json").read_text(encoding="utf-8"))
  data = copy.deepcopy(data)
  if term is not None:
    data["ratings"][which]["term"] = term
  return TrialPackage.model_validate(data)


def testATermIsOfItsOwnOntologyOrItIsRefused():
  held = OntologyTerm.model_validate(height)
  assert (held.ontology, held.identifier, held.label) == (Ontology.plantTrait, "TO:0000207", "plant height")
  assert held.address == "http://purl.obolibrary.org/obo/TO_0000207"
  assert OntologyTerm(ontology=Ontology.cropOntology, identifier="CO_321:0000020", label="plant height").address ==     "https://cropontology.org/term/CO_321:0000020"
  for ontology, identifier in (("cropOntology", "TO:0000207"), ("plantTrait", "CO_321:0000020"), ("agronomyOntology", "AGRO:0000002"),
                               ("plantTrait", "TO:207"), ("plantOntology", "PO:00000003")):
    with pytest.raises(ValidationError, match="is not an identifier of the"):
      OntologyTerm.model_validate({"ontology": ontology, "identifier": identifier, "label": "x"})
  with pytest.raises(ValidationError):
    OntologyTerm.model_validate({"ontology": "plantTrait", "identifier": "TO:0000207", "label": " "})


def testTheTermIsKeptAndComesBack(newStore):
  workspace = Workspace.create(newStore("terms"), Actor.operator("t"))
  workspace.addPackage(packageWith(height), standardStudy(workspace))
  [rating] = [one for one in workspace.loadPackage("PAGES-1").ratings if one.term is not None]
  assert rating.term.model_dump(mode="json") == height
  assert workspace.loadPackage("PAGES-1").ratings[1].term is None, "a rating without a term keeps none"
  workspace.close()


def testATrialMadeFromAProtocolTakesItsTerms(newStore):
  workspace = Workspace.create(newStore("termsFromProtocol"), Actor.operator("t"))
  package = packageWith(height)
  workspace.addProtocol(Protocol.fromPackage("ESV", package), "first")
  trial = TrialMetadata.model_validate(package.trial.model_dump(mode="json") | {"trialCode": "FROM-1"})
  made = workspace.addTrialFromProtocol("ESV", 1, trial, standardStudy(workspace), seed=7)
  assert [one.term for one in made.ratings if one.term is not None][0].identifier == "TO:0000207"
  workspace.close()


def documentOf(package):
  layout = generateLayout(package)
  return TrialDocument(package=package, layout=layout.plots, checkPlots=layout.checkPlots, observations=[])


def testTheTermTravelsInTheChecklistAndInBrAPI():
  package = packageWith(height)
  document = documentOf(package)
  rows = {row["variableId"]: row for row in miappeOf(document).rows["Observed Variable"]}
  carried = [row for row in rows.values() if row.get("traitAccNumber")]
  assert carried and all(row["traitAccNumber"] == "TO:0000207" for row in carried)
  assert not any(row.get("variableAccNumber") for row in rows.values()), "a plant trait term is the trait's, not the variable's"

  crop = {"ontology": "cropOntology", "identifier": "CO_321:0000020", "label": "plant height"}
  rows = {row["variableId"]: row for row in miappeOf(documentOf(packageWith(crop))).rows["Observed Variable"]}
  assert any(row.get("variableAccNumber") == "CO_321:0000020" for row in rows.values())

  assessment = next(one for one in package.recordedAssessments if package.ratingFor(one.assessmentCode).term is not None)
  told = variable(package, assessment)
  assert told["trait"]["ontologyReference"]["ontologyName"] == "Plant Trait Ontology"
  assert told["trait"]["ontologyReference"]["documentationLinks"] == [{"URL": "http://purl.obolibrary.org/obo/TO_0000207", "type": "OBO"}]
  assert told["trait"]["externalReferences"] == [{"referenceId": "TO:0000207", "referenceSource": "Plant Trait Ontology"}]
  assert "ontologyReference" not in told, "a trait's term describes the trait, not the variable"
  byCrop = packageWith(crop)
  cropTold = variable(byCrop, next(one for one in byCrop.recordedAssessments if byCrop.ratingFor(one.assessmentCode).term is not None))
  assert cropTold["ontologyReference"]["ontologyName"] == "Crop Ontology" and "ontologyReference" not in cropTold["trait"]


def testTheReportAndTheDatasetSayTheTerm(newStore):
  workspace = Workspace.create(newStore("termsPublished"), Actor.operator("t"))
  workspace.addPackage(packageWith(height), standardStudy(workspace))
  assert "| plant height (TO:0000207) |" in workspace.buildReport("PAGES-1")
  facts = DatasetFacts(title="Fungicides on wheat", description="Septoria.", creators=[Creator.fromLine("Doe, Jane")], keywords=["wheat"],
                       publishedOn="2026-03-01")
  with zipfile.ZipFile(io.BytesIO(workspace.dataset("PAGES-1", facts))) as archive:
    dictionary = list(csv.reader(io.StringIO(archive.read("data/dataDictionary.csv").decode("utf-8-sig"))))
    crate = json.loads(archive.read("ro-crate-metadata.json"))
  term = dictionary[0].index("term")
  told = "plant height (TO:0000207) http://purl.obolibrary.org/obo/TO_0000207"
  assert set(row[term] for row in dictionary[1:] if row[term]) == {told}, "every column of that rating names its term"
  measured = [one for one in next(part for part in crate["@graph"] if part["@id"] == "./")["variableMeasured"] if one.get("propertyID")]
  assert set(one["propertyID"] for one in measured) == {"http://purl.obolibrary.org/obo/TO_0000207"}
  workspace.close()
