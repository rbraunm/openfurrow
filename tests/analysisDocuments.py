# SPDX-License-Identifier: Apache-2.0
"""Trials of every design with invented values, for tests that hand them to other programs."""

import itertools
import random

from openfurrow.design import generateLayout
from openfurrow.schema import Observation, TrialDocument, TrialPackage
from openfurrow.version import schemaVersion


def documentOf(design, factors=None, treatments=None, ratings=None, assessments=None, without=(), seed=5, deviations=()):
  """A trial of a design, a value for every plot and numeric assessment but those of the plots at the positions in `without`."""
  if factors:
    treatments = [{"treatmentCode": "".join(levels), "name": " ".join(levels), "factorLevels": dict(zip(factors, levels))}
                  for levels in itertools.product(*factors.values())]
  package = TrialPackage.model_validate({
    "schemaVersion": schemaVersion,
    "trial": {"trialCode": "KIT-1", "title": "Seed treatments; \"early\" & late */", "crop": "Wheat", "season": "2026", "site": "North",
              "objective": "Compare"},
    "factors": [{"factorCode": code, "name": f"Factor {code}", "levels": [{"levelCode": level, "name": level} for level in levels]}
                for code, levels in (factors or {}).items()],
    "treatments": treatments, "design": {"randomizationMethod": "sha256FisherYates1", "randomizationSeed": seed} | design,
    "ratings": ratings or [{"ratingCode": "YIELD", "name": "Grain yield", "dataType": "numeric", "unit": "t/ha"}],
    "assessments": assessments or [{"assessmentCode": "YIELD", "ratingCode": "YIELD", "timing": "Harvest"}],
  })
  layout = generateLayout(package)
  chance = random.Random(seed)
  effect = {treatment.treatmentCode: chance.uniform(0, 4) for treatment in package.treatments}
  observations = []
  for assessment in package.recordedAssessments:
    rating = package.ratingFor(assessment.assessmentCode)
    for position, plot in enumerate(layout.plots):
      if position not in without:
        value = round(10 + effect[plot.treatmentCode] + 0.7 * plot.block + chance.gauss(0, 0.8), 2)
        observations.append(Observation(
          plotNumber=plot.plotNumber, assessmentCode=assessment.assessmentCode,
          value=value if rating.dataType.value == "numeric" else f"2026-05-{10 + position % 20:02d}" if rating.dataType.value == "date"
          else f"{assessment.assessmentCode}-{plot.plotNumber}" if rating.dataType.value == "text"
          else rating.allowedValues[position % len(rating.allowedValues)]))
  return TrialDocument(package=package, layout=layout.plots, checkPlots=layout.checkPlots, observations=observations, deviations=list(deviations))


codes = [{"treatmentCode": code, "name": f"Treatment {code}"} for code in ("UTC", "a-1", "a_1", "B\"2")]
codes[0]["role"] = "untreatedControl"
entries = [{"treatmentCode": f"E{number:02d}", "name": f"Entry {number}"} for number in range(1, 12)]
lattice = {"designType": "alphaLattice", "replications": 3, "incompleteBlocks": 4, "randomizationMethod": "sha256AlphaLattice1"}
newLines = [{"treatmentCode": code, "name": code, "role": "reference"} for code in ("C1", "C2", "C3")] + [{"treatmentCode": f"N{number}", "name": f"Line {number}"} for number in range(1, 11)]
augmented = {"designType": "augmentedBlocks", "replications": 4}
varieties = [{"treatmentCode": f"V{number:02d}", "name": f"Variety {number}"} for number in range(1, 26)]
latticeSquare = {"designType": "rowColumn", "replications": 3, "rowsInReplicate": 5, "randomizationMethod": "sha256LatticeSquare1"}
partlyReplicated = {"designType": "partiallyReplicated", "replications": 2, "replicatedEntries": 10, "randomizationMethod": "sha256PartialReplication1"}
kinds = {
  "blocks": lambda: documentOf({"designType": "rcbd", "replications": 4}, treatments=codes),
  "blocks with missing plots": lambda: documentOf({"designType": "rcbd", "replications": 4}, treatments=codes, without=(2, 9)),
  "transformed, the untreated left out": lambda: documentOf(
    {"designType": "rcbd", "replications": 4}, treatments=codes,
    ratings=[{"ratingCode": "SEV", "name": "Severity", "dataType": "numeric", "transform": "log10", "transformOffset": 0.5},
             {"ratingCode": "VIG", "name": "Vigour", "dataType": "ordinal", "allowedValues": ["poor", "good"]}],
    assessments=[{"assessmentCode": "SEV 14", "ratingCode": "SEV", "untreatedCheck": "excluded"}, {"assessmentCode": "SEV-14", "ratingCode": "SEV"},
                 {"assessmentCode": "function", "ratingCode": "VIG"}]),
  "completely randomized": lambda: documentOf({"designType": "crd", "replications": 5}, treatments=codes, without=(3,)),
  "two factors": lambda: documentOf({"designType": "rcbd", "replications": 3}, {"N": ["0", "60", "120"], "V": ["early", "late"]}),
  "two factors with missing plots": lambda: documentOf(
    {"designType": "rcbd", "replications": 3}, {"N": ["0", "60", "120"], "V": ["early", "late"]}, without=(1, 11)),
  "three factors": lambda: documentOf({"designType": "crd", "replications": 2}, {"N": ["0", "60"], "V": ["x", "y"], "D": ["1", "2", "3"]}),
  "split plot": lambda: documentOf({"designType": "splitPlot", "replications": 4, "mainPlotFactor": "N", "subPlotFactor": "V"},
                                   {"N": ["0", "60", "120"], "V": ["early", "late"]}),
  "split plot, its main-plot factor declared last": lambda: documentOf(
    {"designType": "splitPlot", "replications": 3, "mainPlotFactor": "V", "subPlotFactor": "N"}, {"N": ["0", "60", "120"], "V": ["early", "late"]}),
  "strip plot": lambda: documentOf({"designType": "stripPlot", "replications": 4, "mainPlotFactor": "N", "subPlotFactor": "V"},
                                   {"N": ["0", "60", "120"], "V": ["early", "late", "x"]}),
  "alpha-lattice": lambda: documentOf(lattice, treatments=entries),
  "alpha-lattice with missing plots": lambda: documentOf(lattice, treatments=entries, without=(0, 14)),
  "augmented blocks": lambda: documentOf(augmented, treatments=newLines),
  "augmented blocks with missing plots": lambda: documentOf(augmented, treatments=newLines, without=(2, 11)),
  "percent of the untreated in each block": lambda: documentOf(
    {"designType": "rcbd", "replications": 4}, treatments=codes, assessments=[{"assessmentCode": "YIELD", "ratingCode": "YIELD", "efficacy": {"method": "percentOfUntreated"}}]),
  "percent control against the untreated of a square": lambda: documentOf(
    {"designType": "latinSquare", "replications": 5}, treatments=[*codes, {"treatmentCode": "E", "name": "E"}],
    assessments=[{"assessmentCode": "YIELD", "ratingCode": "YIELD", "efficacy": {"method": "abbott"}}]),
  "lattice square": lambda: documentOf(latticeSquare, treatments=varieties),
  "partially replicated": lambda: documentOf(partlyReplicated, treatments=varieties[:24]),
  "partially replicated with missing plots": lambda: documentOf(partlyReplicated, treatments=varieties[:24], without=(3, 20)),
  "lattice square with missing plots": lambda: documentOf(latticeSquare, treatments=varieties, without=(4, 40)),
  "Latin square": lambda: documentOf({"designType": "latinSquare", "replications": 5}, treatments=[*codes, {"treatmentCode": "E", "name": "E"}]),
  "Latin square with missing plots": lambda: documentOf(
    {"designType": "latinSquare", "replications": 5}, treatments=[*codes, {"treatmentCode": "E", "name": "E"}], without=(0, 13)),
}
