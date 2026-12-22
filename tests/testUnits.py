# SPDX-License-Identifier: Apache-2.0
"""Units of measure: the exact factors of NIST SP 811, held against the same arithmetic in whole fractions, and the conversions a report shows."""

from fractions import Fraction

import pytest

from analysisDocuments import documentOf
from openfurrow.identity import Actor
from openfurrow.reports import buildReport
from openfurrow.schema import TrialLayout
from openfurrow.service import createApp
from openfurrow.units import UnitKind, inOtherSystem, partsOf, sizeIn, unitNamed
from openfurrow.workspace import Workspace
from storeHelpers import standardStudy

# NIST SP 811, Appendix B.6 and B.8: the international pound, foot and gallon, from which the rest follow exactly.
pound, foot, gallon = Fraction(45359237, 100_000_000), Fraction(3048, 10_000), Fraction(231) * Fraction(254, 10_000) ** 3
exact = {
  ("lb", UnitKind.mass): pound, ("oz", UnitKind.mass): pound / 16, ("ton", UnitKind.mass): 2000 * pound, ("cwt", UnitKind.mass): 100 * pound,
  ("t", UnitKind.mass): Fraction(1000), ("g", UnitKind.mass): Fraction(1, 1000), ("mg", UnitKind.mass): Fraction(1, 1_000_000),
  ("gal", UnitKind.volume): gallon * 1000, ("qt", UnitKind.volume): gallon * 250, ("pt", UnitKind.volume): gallon * 125, ("fl oz", UnitKind.volume): gallon * 1000 / 128,
  ("mL", UnitKind.volume): Fraction(1, 1000), ("m3", UnitKind.volume): Fraction(1000),
  ("in", UnitKind.length): foot / 12, ("ft", UnitKind.length): foot, ("yd", UnitKind.length): 3 * foot, ("mi", UnitKind.length): 5280 * foot,
  ("ft2", UnitKind.area): foot ** 2, ("in2", UnitKind.area): (foot / 12) ** 2, ("ac", UnitKind.area): 43_560 * foot ** 2, ("ha", UnitKind.area): Fraction(10_000),
}
# What the tables of extension services print, from NIST's factors.
published = [("1 kg/ha", 0.892179, "lb/ac"), ("1 lb/ac", 1.120851, "kg/ha"), ("1 t/ha", 892.179, "lb/ac"), ("1 L/ha", 13.68405, "fl oz/ac"), ("1 gal/ac", 9.35396, "L/ha"),
             ("1 ha", 2.471054, "ac"), ("1 ac", 0.4046856, "ha"), ("1 kg", 2.204623, "lb"), ("1 m", 3.280840, "ft"), ("1 L", 0.2641721, "gal")]


@pytest.mark.parametrize("name, kind", list(exact))
def testEveryFactorIsTheExactOne(name, kind):
  assert sizeIn(name, kind) == pytest.approx(float(exact[(name, kind)]), rel=1e-15)
  assert unitNamed(name).kind is kind


@pytest.mark.parametrize("given, expected, unit", published)
def testTheConversionsOfTheTablesComeOut(given, expected, unit):
  value, _, name = given.partition(" ")
  found = inOtherSystem(float(value), name)
  assert found[1] == unit and found[0] == pytest.approx(expected, rel=1e-6)


@pytest.mark.parametrize("value, unit, expected", [
  (2.5, "L/ha", (34.21, "fl oz/ac")), (100, "L/ha", (10.69, "gal/ac")), (32, "fl oz/ac", (2.338, "L/ha")), (0.05, "kg/ha", (0.7137, "oz/ac")), (4, "oz/ac", (280.2, "g/ha")),
  (100, "g/L", (0.8345, "lb/gal")), (3, "plants/m2", (0.2787, "plants/ft2")), (1, "seeds/ac", (2.471, "seeds/ha")), (20, "m2", (215.3, "ft2")), (12, "ft", (3.658, "m")),
  (1000, "kg/ha", (892.2, "lb/ac")), (5000, "kg/ha", (2.231, "ton/ac"))])
def testTheUnitShownIsTheOneALabelWrites(value, unit, expected):
  assert inOtherSystem(value, unit) == (pytest.approx(expected[0], rel=1e-3), expected[1])


@pytest.mark.parametrize("unit", ["kg/ac", "units", "plants", "mg/kg", "L/gal", "", "/ha"])
def testWhatHasNoCounterpartIsLeftAsItIs(unit):
  assert inOtherSystem(1.0, unit) is None


def testAnAmountOfSomethingUnknownKeepsItsNameAndChangesWhatItIsOn():
  assert inOtherSystem(170.0, "bu/ac") == (pytest.approx(420.07, rel=1e-4), "bu/ha")


def testACaseThatDecidesIsKeptAndTheRestIsNot():
  assert (sizeIn("Mg", UnitKind.mass), sizeIn("mg", UnitKind.mass)) == (1000.0, 1e-6)
  assert (sizeIn("KG", UnitKind.mass), sizeIn("Ha", UnitKind.area), sizeIn("m\N{SUPERSCRIPT TWO}", UnitKind.area)) == (1.0, 10_000.0, 1.0)
  for name in ("MG", "stone", "", "ha"):
    with pytest.raises(ValueError, match="no unit of mass"):
      sizeIn(name, UnitKind.mass)
  assert partsOf("kg/ha") == ("kg", "ha") and partsOf("kg") == ("kg", None) and partsOf(" fl oz / ac ") == ("fl oz", "ac")


def trialOf():
  """Three treatments in blocks, two of them sprayed; the layout follows from the treatments alone, so the lines are added after it is drawn."""
  document = documentOf({"designType": "rcbd", "replications": 3}, treatments=[
    {"treatmentCode": "UTC", "name": "Untreated", "role": "untreatedControl"}, {"treatmentCode": "A", "name": "A"}, {"treatmentCode": "B", "name": "B"}])
  package = document.package.model_dump(mode="json")
  package["applications"] = [{"applicationCode": "A", "timing": "BBCH 31", "actualDoses": [{"treatmentCode": "A", "product": "Fungicide A", "rate": {"value": 1.45, "unit": "L/ha"}}]}]
  package["design"]["plotDimensions"] = {"grossLength": {"value": 8, "unit": "m"}, "grossWidth": {"value": 2, "unit": "m"}}
  for treatment, line in zip(package["treatments"][1:], (("Fungicide A", 1.5, "L/ha", "formulatedProduct"), ("Fungicide B", 250, "g/ha", "activeSubstance"))):
    treatment["lines"] = [{"product": line[0], "rate": {"value": line[1], "unit": line[2]}, "rateBasis": line[3], "applicationCodes": ["A"]}]
  return document.model_copy(update={"package": type(document.package).model_validate(package)})


def testTheReportWritesBothSystemsWhereAsked():
  document = trialOf()
  held = (document.package, TrialLayout.forPackage(document.package, document.layout, []), document.observations)
  assert "1.5 L/ha (20.53 fl oz/ac)" not in buildReport(*held) and "1.5 L/ha" in buildReport(*held)
  text = buildReport(*held, otherUnits=True)
  assert "1.5 L/ha (20.53 fl oz/ac)" in text and "250 g/ha (3.569 oz/ac)" in text
  assert "1.45 L/ha (19.84 fl oz/ac)" in text and "8 m (26.25 ft)" in text
  assert buildReport(*held, otherUnits=True, locale="ar").count("\N{FIRST STRONG ISOLATE}") >= 8


def testTheSettingReachesThePageAndTheKeptAnalysis(newStore):
  location = newStore("units")
  workspace = Workspace.create(location, Actor.operator("t"))
  code = workspace.addDocument(trialOf(), standardStudy(workspace))
  client = createApp(location).test_client()
  assert "20.53 fl oz/ac" not in client.get(f"/trials/{code}/report").text
  workspace.setSetting("server", "report.otherUnits", True)
  assert "20.53 fl oz/ac" in client.get(f"/trials/{code}/report").text
  assert "20.53 fl oz/ac" in workspace.keptReport(code, workspace.keepAnalysis(code, "").number)
  workspace.close()
