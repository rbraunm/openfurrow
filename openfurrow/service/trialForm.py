# SPDX-License-Identifier: Apache-2.0
"""The new-trial form: what a person types, turned into a trial package."""

from __future__ import annotations

import re
import math
import secrets

from openfurrow.schema.trialPackage import RandomizationMethod
from openfurrow.version import schemaVersion

trialFields = ("trialCode", "title", "crop", "season", "year", "site", "objective", "investigator", "organization",
               "assessmentKnowledge")
optionalTrialFields = {"year", "investigator", "organization"}
treatmentFields = ("code", "name", "role")
assessmentFields = ("code", "name", "dataType", "unit", "minValue", "maxValue", "categories")
startingRows = {"treatments": 6, "assessments": 3}
moreRows = 4
_number = re.compile(r"^[+-]?(\d+(\.\d*)?|\.\d+)$")


class FormProblem(ValueError):
  """Something typed in the form that cannot make a trial; `reasonKey` names it for display."""

  def __init__(self, reasonKey: str, **placeholders: str) -> None:
    super().__init__(reasonKey)
    self.reasonKey = reasonKey
    self.placeholders = placeholders


def emptyForm() -> dict:
  return {
    "trial": dict.fromkeys(trialFields, "") | {"assessmentKnowledge": "open"},
    "treatments": [dict.fromkeys(treatmentFields, "") for _ in range(startingRows["treatments"])],
    "assessments": [
      dict.fromkeys(assessmentFields, "") | {"dataType": "numeric"} for _ in range(startingRows["assessments"])
    ],
    "replications": "4",
    "designType": "rcbd",
    "layoutSource": "generate",
    "seed": "",
    "plotsAcross": "",
    "incompleteBlocks": "",
    "rowsInReplicate": "",
    "replicatedEntries": "",
  }


def formFromRequest(form) -> dict:
  """What was typed, as it was typed, with the rows a "more rows" button asked for."""
  def rows(prefix: str, fields: tuple[str, ...]) -> list[dict]:
    count = int(form.get(f"{prefix}Rows", startingRows[prefix]))
    typed = [{field: form.get(f"{prefix}-{index}-{field}", "") for field in fields} for index in range(count)]
    if form.get("more") == prefix:
      typed += [dict.fromkeys(fields, "") | ({"dataType": "numeric"} if prefix == "assessments" else {})
                for _ in range(moreRows)]
    return typed

  return {
    "trial": {field: form.get(field, "") for field in trialFields},
    "treatments": rows("treatments", treatmentFields),
    "assessments": rows("assessments", assessmentFields),
    "replications": form.get("replications", ""),
    "designType": form.get("designType", "rcbd"),
    "layoutSource": form.get("layoutSource", "generate"),
    "seed": form.get("seed", ""),
    "plotsAcross": form.get("plotsAcross", ""),
    "incompleteBlocks": form.get("incompleteBlocks", ""),
    "rowsInReplicate": form.get("rowsInReplicate", ""),
    "replicatedEntries": form.get("replicatedEntries", ""),
  }


def _replicatedDefault(treatments: int, blocks: int) -> int:
  """About a third of the treatments on two plots, raised to the next number whose plots fill every block alike."""
  for replicated in range(max(blocks, -(-treatments // 3)), treatments):
    if (treatments + replicated) % blocks == 0 and 2 * replicated % blocks == 0:
      return replicated
  raise FormProblem("web.form.problem.replicatedEntriesFit")


def packageFromForm(typed: dict, decimalSeparator: str) -> dict:
  """The trial package the form describes, as data for the schema to validate."""
  def number(text: str, field: str, row: int):
    text = text.strip()
    if not text:
      return None
    if decimalSeparator != "." and decimalSeparator in text and "." in text:
      raise FormProblem("web.form.problem.number", field=field, row=str(row))
    text = text.replace(decimalSeparator, ".")
    if not _number.match(text):
      raise FormProblem("web.form.problem.number", field=field, row=str(row))
    return float(text)

  trial = {field: typed["trial"][field].strip() for field in trialFields}
  for field in optionalTrialFields:
    if not trial[field]:
      trial[field] = None
  if not trial["assessmentKnowledge"]:
    # A form that says nothing about it leaves the trial at the schema's own answer.
    del trial["assessmentKnowledge"]
  treatments = []
  for row in typed["treatments"]:
    if not any(row[field].strip() for field in ("code", "name")):
      continue
    treatment = {"treatmentCode": row["code"].strip(), "name": row["name"].strip()}
    if row["role"]:
      treatment["role"] = row["role"]
    treatments.append(treatment)
  ratings, assessments = [], []
  for index, row in enumerate(typed["assessments"], start=1):
    if not any(row[field].strip() for field in ("code", "name")):
      continue
    code = row["code"].strip()
    rating = {"ratingCode": code, "name": row["name"].strip(), "dataType": row["dataType"]}
    if row["dataType"] == "numeric":
      if row["unit"].strip():
        rating["unit"] = row["unit"].strip()
      for field in ("minValue", "maxValue"):
        value = number(row[field], field, index)
        if value is not None:
          rating[field] = value
    else:
      rating["allowedValues"] = [value.strip() for value in row["categories"].split(",") if value.strip()]
    ratings.append(rating)
    assessments.append({"assessmentCode": code, "ratingCode": code})
  try:
    replications = int(typed["replications"].strip())
  except ValueError as error:
    raise FormProblem("web.form.problem.replications") from error
  design: dict = {"designType": typed["designType"], "replications": replications}
  lattice = typed["designType"] == "alphaLattice"
  if lattice:
    written = typed["incompleteBlocks"].strip()
    if written and not (written.isascii() and written.isdigit()):
      raise FormProblem("web.form.problem.incompleteBlocks")
    # A square lattice has as many blocks as plots in each; near it the plots of a block stay close and its comparisons good.
    design["incompleteBlocks"] = int(written) if written else max(2, round(math.sqrt(len(treatments))))
  square = typed["designType"] == "rowColumn"
  if square:
    written = typed["rowsInReplicate"].strip()
    if written and not (written.isascii() and written.isdigit()):
      raise FormProblem("web.form.problem.rowsInReplicate")
    design["rowsInReplicate"] = int(written) if written else max(2, round(math.sqrt(len(treatments))))
  partial = typed["designType"] == "partiallyReplicated"
  if partial:
    written = typed["replicatedEntries"].strip()
    if written and not (written.isascii() and written.isdigit()):
      raise FormProblem("web.form.problem.replicatedEntries")
    design["replicatedEntries"] = int(written) if written else _replicatedDefault(len(treatments), replications)
  if typed["layoutSource"] == "upload":
    design["randomizationMethod"] = RandomizationMethod.imported.value
  else:
    design["randomizationMethod"] = (RandomizationMethod.sha256AlphaLattice1 if lattice else RandomizationMethod.sha256LatticeSquare1 if square
                                     else RandomizationMethod.sha256PartialReplication1 if partial else RandomizationMethod.sha256FisherYates1).value
    seed = typed["seed"].strip()
    if seed and not seed.isdigit():
      raise FormProblem("web.form.problem.seed")
    design["randomizationSeed"] = int(seed) if seed else secrets.randbelow(10 ** 9)
    across = typed["plotsAcross"].strip()
    if across and not across.isdigit():
      raise FormProblem("web.form.problem.plotsAcross")
    if across and typed["designType"] not in ("latinSquare", "rowColumn"):
      design["fieldMap"] = {"plotsAcross": int(across)}
  return {
    "schemaVersion": schemaVersion,
    "trial": trial,
    "treatments": treatments,
    "design": design,
    "ratings": ratings,
    "assessments": assessments,
  }
