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
      "Beside the published figures above, the project's tests hold what it computes against other software, on these data and on generated "
      "trials. Some of those comparisons run in the suite itself; the rest are figures from a run made once, kept in the test that uses them and "
      "named there with the version that produced them.", "",
      "Run in the suite, on every machine that has the library:", "",
      "- **statsmodels**: the analyses of variance of every design, their least-squares means and errors, the residual correlations between "
      "assessments, the studentized residuals, the slopes of a treatment on its environments, and the lattice square's own model.",
      "- **scipy**: the t, F, normal, chi-square and studentized-range distributions, Dunnett's test, Friedman's and Kruskal and Wallis's tests, "
      "Bartlett's test of equal variance, Shapiro and Wilk's test, and the correlations between assessments.",
      "- **openpyxl**: the workbooks this project's own reader reads.",
      "- **R**, where `Rscript` is on the machine and the package is installed; a test whose package is missing stands aside and says so. "
      "*agricolae* for the partition of a treatment by its environments and the stability components; *emmeans* for the adjusted means of an "
      "unbalanced or spatially adjusted design and for a mean's own confidence interval; *lmerTest* for the mixed model of a row-column design; "
      "*lme4* with *pbkrtest* for Kenward and Roger's correction under an error correlated both ways. "
      "`openfurrow validate --with-r` also recomputes every published analysis above from the files `openfurrow export --analysis` writes.", "",
      "Figures from a run made once, each named in the test that holds them:", "",
      "- **drc 4.0** and **minpack.lm**: the log-logistic dose-response curves on the ryegrass of Inderjit et al. (2002), the estimates from drc and "
      "the standard errors from minpack.lm with car's delta method, since drc takes its errors from the curvature of the likelihood instead of "
      "the design.",
      "- **MASS 7.3-65** with R's glm: the quantal curves of a count out of a whole, binomial and quasibinomial, on the probit and the logit "
      "scale, with dose.p and Fieller's theorem on the fitted covariance, on the beetle mortality of Bliss (1935) as Table 7.2 of Dobson (2001) "
      "prints it. `scripts/quantalOracle.R` computes that comparison.",
      "- **car 3.1**: the Type III table of a split or strip plot with plots missing, Greenhouse and Geisser's epsilon for a rating over time, "
      "and the test for an outlying plot.",
      "- **ExpDes 1.2.2**: Levene's test on the residuals of a design with blocks.", "",
      "SAS has not been used for any comparison: the project has no licence. `openfurrow export --analysis` writes a SAS program for whoever does.", ""]
  return "\n".join(lines)
