# SPDX-License-Identifier: Apache-2.0
"""The validation as a Markdown document."""

from __future__ import annotations

from openfurrow.validation.cases import CaseOutcome, FigureOutcome
from openfurrow.validation.withR import RComparison
from openfurrow.version import softwareVersion


def _computed(outcome: FigureOutcome) -> str:
  return f"{outcome.computed:.{min(outcome.figure.decimals + 2, 6)}f}"


def _verdict(outcome: FigureOutcome) -> str:
  if not outcome.agrees:
    return "**NO**"
  return "yes" + (f", within {outcome.figure.within:g}: {outcome.figure.because}" if outcome.figure.within is not None else "")


def validationReport(outcomes: list[CaseOutcome], environment: dict[str, str] | None = None,
                     withR: dict[str, list[RComparison]] | None = None, rVersion: str | None = None) -> str:
  """What was compared with what, figure by figure; the environment and R's figures where they were asked for."""
  figures = [one for outcome in outcomes for one in outcome.figures]
  agreeing = sum(one.agrees for one in figures)
  lines = [
    "# Statistical validation", "",
    f"OpenFurrow {softwareVersion}: {agreeing} of {len(figures)} published figures reproduced, in {len(outcomes)} analyses. `openfurrow validate` "
    "computes them again on the machine it runs on; the project's tests do so for every change.", "",
    "A figure agrees when the computed value, rounded as the source prints it, is the printed one. Where a source rounded before it computed further, "
    "the allowed difference and its reason stand beside the figure.", ""]
  if environment:
    lines += ["Computed with " + ", ".join(f"{name} {version}" for name, version in environment.items()) + ".", ""]
  for outcome in outcomes:
    lines += [f"## {outcome.case.title}", "", f"Source: {outcome.case.source}.", "", "| Figure | Printed | Computed | Agrees |", "|---|---:|---:|---|"]
    lines += [f"| {one.figure.name} | {one.figure.printed} | {_computed(one)} | {_verdict(one)} |" for one in outcome.figures]
    lines.append("")
  if withR is not None:
    lines += ["## The same analyses in R", "", f"Each table computed by {rVersion} from the files `openfurrow export --analysis` writes.", "",
              "| Analysis | Figures compared | Largest relative difference |", "|---|---:|---:|"]
    lines += [f"| {title} | {len(compared)} | {max(one.relativeDifference for one in compared):.1e} |" for title, compared in withR.items()]
    lines.append("")
  else:
    lines += [
      "## Independent implementations", "",
      "The project's tests also compare with other software, on these data and on generated trials: the analyses of variance, least-squares means and "
      "their errors with statsmodels and R; the t, F, normal and studentized range distributions, Dunnett's test and the assumption tests with scipy; "
      "the log-logistic dose-response curves with R's drc and minpack.lm; the quantal curves of a count out of a whole with R's glm, binomial and "
      "quasibinomial on the probit and the logit scale, and with MASS's dose.p, on the beetle mortality of Bliss (1935) as Table 7.2 of Dobson (2001) "
      "prints it (`scripts/quantalOracle.R` computes that comparison). "
      "`openfurrow validate --with-r` makes the comparison with R on a machine that has it.", "",
      "SAS has not been used for any comparison: the project has no licence. `openfurrow export --analysis` writes a SAS program for whoever does.", ""]
  return "\n".join(lines)
