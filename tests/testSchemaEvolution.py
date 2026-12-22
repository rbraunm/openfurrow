# SPDX-License-Identifier: Apache-2.0
"""A trial written under an earlier schema opens, and keeps the hash it had."""

import copy
import json

import pytest
from pydantic import ValidationError

from openfurrow.exchange import readDocument
from openfurrow.reports import buildReport
from openfurrow.schema import TrialDocument, TrialLayout, TrialPackage
from openfurrow.schema.document import contentHash
from openfurrow.schema.upgrade import oldestSchemaVersion, steps, upgraded
from openfurrow.version import schemaVersion

from analysisDocuments import kinds


def testTheStepsLeadFromTheOldestSchemaToThisOne():
  version, passed = oldestSchemaVersion, []
  while version != schemaVersion:
    passed.append(version)
    version, _ = steps[version]
  assert passed == list(steps)


def testADocumentOfTheEarlierSchemaOpensWithTheHashOfTheSameTrialToday():
  document = kinds["blocks"]()
  written = json.loads(document.model_dump_json(exclude_none=True))
  written["package"]["schemaVersion"] = "0.15.0"
  for part in ("fieldMap", "actualDoses"):
    written["package"]["design"].pop(part, None)
  before = copy.deepcopy(written)
  read = readDocument(json.dumps(written).encode())
  assert read.package.schemaVersion == schemaVersion and read == document
  assert contentHash(read) == contentHash(document)
  upgraded(written)
  assert written == before


def testTheHashCoversWhatTheTrialSaysAndNotWhatIsLeftOut():
  document = kinds["blocks"]()
  explicit = TrialDocument.model_validate(json.loads(document.model_dump_json()))
  assert contentHash(explicit) == contentHash(document)
  hashes = {contentHash(document)}
  for change in ({"package": document.package.model_copy(update={"trial": document.package.trial.model_copy(update={"year": 2026})})},
                 {"observations": document.observations[1:]},
                 {"layout": [document.layout[0].model_copy(update={"plotNumber": 999}), *document.layout[1:]]}):
    hashes.add(contentHash(document.model_copy(update=change)))
  assert len(hashes) == 4


def testASchemaThisBuildDoesNotKnowIsRefused():
  written = json.loads(kinds["blocks"]().package.model_dump_json()) | {"schemaVersion": "0.14.0"}
  with pytest.raises(ValidationError, match="schemaVersion '0.14.0' is not supported"):
    TrialPackage.model_validate(written)


def withRecord(**changes):
  data = json.loads(kinds["blocks"]().package.model_dump_json())
  data["applications"] = [{"applicationCode": "A"}]
  data["treatments"][1]["lines"] = [{"product": "Fungicide X", "rate": {"value": 0.8, "unit": "L/ha"}, "rateBasis": "formulatedProduct",
                                     "applicationCodes": ["A"]}]
  return data | changes


@pytest.mark.parametrize("dose, message", [
  ({"treatmentCode": "Z", "product": "Fungicide X", "rate": {"value": 1, "unit": "L/ha"}}, "treatment 'Z', which the trial does not have"),
  ({"treatmentCode": "UTC", "product": "Fungicide X", "rate": {"value": 1, "unit": "L/ha"}}, "treatment 'UTC' takes no 'Fungicide X' at it"),
  ({"treatmentCode": "a-1", "product": "Fungicide X", "rate": {"value": 800, "unit": "mL/ha"}}, "the actual dose is in mL/ha, the planned rate in L/ha"),
  ({"treatmentCode": "a-1", "product": "Fungicide X", "rate": {"value": -1, "unit": "L/ha"}}, "must not be negative"),
])
def testAnActualDoseIsOfSomethingPlannedInItsUnit(dose, message):
  with pytest.raises(ValidationError, match=message):
    TrialPackage.model_validate(withRecord(applications=[{"applicationCode": "A", "actualDoses": [dose]}]))


def testTheReportShowsTheRatePlannedTheRateAppliedAndHowFarApart():
  package = TrialPackage.model_validate(withRecord(
    applications=[{"applicationCode": "A", "actualDoses": [
      {"treatmentCode": "a-1", "product": "Fungicide X", "rate": {"value": 0.74, "unit": "L/ha"}, "notes": "1.5 L left over"}]}],
    soil={"layers": [{"top": {"value": 0, "unit": "cm"}, "bottom": {"value": 30, "unit": "cm"}, "sand": 41.5, "silt": 32.5, "clay": 26,
                      "electricalConductivity": {"value": 1.8, "unit": "dS/m"}}]}))
  document = kinds["blocks"]()
  report = buildReport(package, TrialLayout.forPackage(package, document.layout, []), document.observations)
  assert "| A | a-1 | Fungicide X | 0.8 L/ha | 0.74 L/ha | -7.5% | 1.5 L left over |" in report
  assert "| 0 to 30 cm | 41.5% | 32.5% | 26% | 1.8 dS/m |" in report


@pytest.mark.parametrize("layer, message", [
  ({"top": {"value": 30, "unit": "cm"}, "bottom": {"value": 0, "unit": "cm"}, "clay": 3}, "runs from a depth to a deeper one"),
  ({"top": {"value": 0, "unit": "cm"}, "bottom": {"value": 1, "unit": "m"}, "clay": 3}, "in the same unit"),
  ({"top": {"value": 0, "unit": "cm"}, "bottom": {"value": 30, "unit": "cm"}, "sand": 50, "silt": 30, "clay": 10}, "add up to 90 percent, not to 100"),
  ({"top": {"value": 0, "unit": "cm"}, "bottom": {"value": 30, "unit": "cm"}, "sand": 80, "clay": 30}, "add up to 110 percent"),
  ({"top": {"value": 0, "unit": "cm"}, "bottom": {"value": 30, "unit": "cm"}, "laboratory": "Lab"}, "the soil layer has no result"),
])
def testASoilLayerHasADepthAndResultsThatAgree(layer, message):
  with pytest.raises(ValidationError, match=message):
    TrialPackage.model_validate(withRecord(soil={"layers": [layer]}))
