# SPDX-License-Identifier: Apache-2.0
"""An assessment recorded as a circumstance: the report keeps its values and leaves out its analysis."""

from analysisDocuments import codes, documentOf
from openfurrow import TrialPackage, Workspace
from openfurrow.i18n import translatorFor
from openfurrow.identity import Actor
from storeHelpers import standardStudy

english = translatorFor("en-US")
trialCode = "CIRC-1"


def trialIn(workspace, analysed: bool):
  """A trial whose plot weight is recorded, and whose yield follows from it; the weight is analysed or not."""
  document = documentOf(
    {"designType": "rcbd", "replications": 3}, treatments=codes,
    ratings=[{"ratingCode": "WT", "name": "Plot weight", "dataType": "numeric", "unit": "kg"},
             {"ratingCode": "YIELD", "name": "Grain yield", "dataType": "numeric", "unit": "kg/ha"}],
    assessments=[{"assessmentCode": "WT", "ratingCode": "WT", "timing": "At harvest", "analysed": analysed},
                 {"assessmentCode": "YIELD", "ratingCode": "YIELD", "timing": "At harvest",
                  "calculation": {"yieldFromPlot": {"weightAssessmentCode": "WT", "harvestedArea": {"value": 12, "unit": "m2"}}}}])
  stated = document.package.model_dump(mode="json")
  stated["trial"]["trialCode"] = trialCode
  return document.model_copy(update={"package": TrialPackage.model_validate(stated)})


def testAnAssessmentIsAnalysedUnlessTheTrialSaysOtherwise():
  plain = documentOf({"designType": "rcbd", "replications": 3}, treatments=codes).package
  assert all(one.analysed for one in plain.assessments)
  assert [one.analysed for one in trialIn(None, False).package.assessments] == [False, True]


def testTheReportLeavesOutTheAnalysisOfWhatIsOnlyACircumstance(newStore):
  held = Workspace.create(newStore("circumstance"), Actor.operator("t"))
  held.addDocument(trialIn(held, True), standardStudy(held))
  analysed = held.buildReport(trialCode)
  assert "## Assessment: Plot weight (WT)" in analysed and "## Assessment: Grain yield (YIELD)" in analysed
  assert english.text("report.assessments.notAnalysed", assessments="WT") not in analysed
  held.close()

  aside = Workspace.create(newStore("circumstanceAside"), Actor.operator("t"))
  aside.addDocument(trialIn(aside, False), standardStudy(aside))
  report = aside.buildReport(trialCode)
  assert "## Assessment: Plot weight (WT)" not in report
  assert "## Assessment: Grain yield (YIELD)" in report
  assert english.text("report.assessments.notAnalysed", assessments="WT") in report
  # The weight is still in the record, in the table of assessments, and in what leaves the store.
  assert "| WT | WT | At harvest |" in report
  assert [one.value for one in aside.loadObservations(trialCode) if one.assessmentCode == "WT"]
  aside.close()


def testTheFlagSurvivesTheStoreAndTheExchange(newStore, tmp_path):
  workspace = Workspace.create(newStore("circumstanceStore"), Actor.operator("t"))
  workspace.addDocument(trialIn(workspace, False), standardStudy(workspace))
  assert [one.analysed for one in workspace.loadPackage(trialCode).assessments] == [False, True]
  path = str(tmp_path / "trial.json")
  workspace.exportDocument(trialCode, path)
  workspace.close()
  elsewhere = Workspace.create(newStore("circumstanceStoreTo"), Actor.operator("t"))
  standardStudy(elsewhere)
  elsewhere.importDocument(path, "station/trials/study")
  assert [one.analysed for one in elsewhere.loadPackage(trialCode).assessments] == [False, True]
  elsewhere.close()


def testTheProgramsForRAndSASCarryTheValuesWithoutAModel(newStore, tmp_path):
  import zipfile
  workspace = Workspace.create(newStore("circumstanceFiles"), Actor.operator("t"))
  workspace.addDocument(trialIn(workspace, False), standardStudy(workspace))
  with zipfile.ZipFile(__import__("io").BytesIO(workspace.analysisFiles(trialCode))) as archive:
    written = {name: archive.read(name).decode("utf-8") for name in archive.namelist()
               if name.endswith((".csv", ".R", ".sas"))}
  # The weight's values travel; the model fitted is the yield's alone.
  plots = next(text for name, text in written.items() if name.endswith("plots.csv"))
  assert "WT" in plots.splitlines()[0] and "YIELD" in plots.splitlines()[0]
  [script] = [text for name, text in written.items() if name.endswith(".R")]
  assert 'analyse("YIELD"' in script and 'analyse("WT"' not in script
  [sas] = [text for name, text in written.items() if name.endswith(".sas")]
  # The weight keeps its column and its label in both; what it has not is a model.
  assert "input plot block position treatment $ WT YIELD;" in sas
  assert "model YIELD = block treatment" in sas and "model WT = " not in sas
  workspace.close()
