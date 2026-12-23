# SPDX-License-Identifier: Apache-2.0
"""A treatment mean's own confidence interval, beside the mean separation that tests between treatments."""

import subprocess

import pytest

from analysisDocuments import codes, documentOf
from openfurrow import Workspace
from openfurrow.i18n import translatorFor
from openfurrow.identity import Actor
from openfurrow.validation.withR import findRscript
from storeHelpers import standardStudy

english = translatorFor("en-US")
trialCode = "CI-1"
# The same numbers the oracle below is given.
values = [13.08, 11.86, 15.35, 14.04, 14.98, 14.18, 15.49, 14.14, 14.00, 15.40, 14.86, 14.78, 15.85, 16.62, 15.65, 17.52]


def served(newStore, name="intervals"):
  """A four-block trial of four treatments whose values are fixed, so that the oracle is given the same ones."""
  workspace = Workspace.create(newStore(name), Actor.operator("t"))
  document = documentOf({"designType": "rcbd", "replications": 4}, treatments=codes)
  stated = document.package.model_dump(mode="json")
  stated["trial"]["trialCode"] = trialCode
  document = document.model_copy(update={"package": document.package.model_validate(stated)})
  workspace.addDocument(document, standardStudy(workspace))
  plots = sorted(plot.plotNumber for plot in workspace.layoutFor(trialCode).plots)
  assert [one.value for one in sorted(workspace.loadObservations(trialCode), key=lambda one: one.plotNumber)] == values
  return workspace, plots


def testTheIntervalIsLeftOutUntilTheTrialAsksForIt(newStore):
  workspace, _ = served(newStore)
  assert english.text("report.means.column.lower", level="95") not in workspace.buildReport(trialCode)
  workspace.setSetting(f"trial:{trialCode}", "report.meanIntervals", "true")
  assert english.text("report.means.column.lower", level="95") in workspace.buildReport(trialCode)
  workspace.close()


def testEveryIntervalIsTheOneEmmeansGives(newStore, tmp_path):
  """The oracle: R's emmeans on lm(value ~ block + treatment), which is the model the report fits."""
  if findRscript() is None:
    pytest.skip("R is not installed")
  workspace, _ = served(newStore, "intervalsOracle")
  workspace.setSetting(f"trial:{trialCode}", "report.meanIntervals", "true")
  report = workspace.buildReport(trialCode)
  workspace.close()
  rows = {}
  for line in report[report.index("### Treatment means"):].splitlines():
    parts = [cell.strip() for cell in line.strip("|").split("|")]
    if len(parts) == 6 and parts[0] in {"UTC", "a-1", "a_1", 'B"2'}:
      rows[parts[0]] = (float(parts[2]), float(parts[3]), float(parts[4]))
  assert len(rows) == 4

  script = tmp_path / "interval.R"
  script.write_text(
    "suppressMessages(library(emmeans))" + chr(10)
    + f"value <- c({', '.join(str(one) for one in values)})" + chr(10)
    + "block <- factor(rep(1:4, each = 4))" + chr(10)
    + 'treatment <- factor(c("UTC","a-1","B2","a_1", "UTC","a_1","B2","a-1", "UTC","a_1","B2","a-1", "UTC","B2","a_1","a-1"))' + chr(10)
    + "fit <- lm(value ~ block + treatment, data = data.frame(value, block, treatment))" + chr(10)
    + "held <- summary(emmeans(fit, ~ treatment), infer = c(TRUE, FALSE), level = 0.95)" + chr(10)
    + 'write.csv(held[, c("treatment", "emmean", "lower.CL", "upper.CL")], "interval.csv", row.names = FALSE)' + chr(10),
    encoding="utf-8")
  done = subprocess.run([findRscript(), "interval.R"], cwd=tmp_path, capture_output=True, text=True)
  if "there is no package called" in done.stderr:
    pytest.skip("emmeans is not installed in this R")
  assert done.returncode == 0, done.stderr[-2000:]
  told = {}
  for line in (tmp_path / "interval.csv").read_text(encoding="utf-8").splitlines()[1:]:
    code, mean, lower, upper = [cell.strip(chr(34)) for cell in line.split(",")]
    told[{"B2": chr(66) + chr(34) + chr(50)}.get(code, code)] = (float(mean), float(lower), float(upper))
  assert set(told) == set(rows)
  for code, (mean, lower, upper) in told.items():
    assert rows[code] == pytest.approx((mean, lower, upper), abs=5.1e-4), code
