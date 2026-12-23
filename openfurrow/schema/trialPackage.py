# SPDX-License-Identifier: Apache-2.0
"""Trial package schema: the import/export boundary for an OpenFurrow trial design."""

from __future__ import annotations

from enum import Enum
from itertools import product
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from openfurrow.schema.application import Application
from openfurrow.schema.assessment import AssessmentDataType, Assessment, Rating, UntreatedCheck
from openfurrow.schema.contrast import Contrast
from openfurrow.schema.factor import Factor
from openfurrow.schema.site import PlotDimensions, SiteDetails
from openfurrow.schema.target import Target
from openfurrow.schema.trialConditions import Planting, Soil, WeatherRecord
from openfurrow.schema.treatment import Treatment, TreatmentRole
from openfurrow.schema.upgrade import upgraded
from openfurrow.version import schemaVersion as currentSchemaVersion


class DesignType(str, Enum):
  """Experimental design used to lay out treatments into plots."""

  rcbd = "rcbd"
  crd = "crd"
  splitPlot = "splitPlot"
  latinSquare = "latinSquare"
  stripPlot = "stripPlot"
  alphaLattice = "alphaLattice"
  rowColumn = "rowColumn"
  partiallyReplicated = "partiallyReplicated"
  augmentedBlocks = "augmentedBlocks"

  @property
  def hasStrata(self) -> bool:
    """Whether the design puts its two factors on plots of different sizes, each with an error of its own."""
    return self in (DesignType.splitPlot, DesignType.stripPlot)

  @property
  def isBlocked(self) -> bool:
    return self is not DesignType.crd


maximumFactors = 4


class ProtocolReference(BaseModel):
  """A version of a protocol; versions never change once written."""

  model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

  protocolCode: str = Field(min_length=1)
  version: int = Field(ge=1)


class Knowledge(str, Enum):
  """Whether whoever rates the plots is told which treatment each has."""

  open = "open"
  blind = "blind"


class TrialMetadata(BaseModel):
  """Descriptive metadata for a single trial."""

  model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

  trialCode: str = Field(min_length=1, description="Short stable identifier, e.g. 'ESV-2025-01'.")
  title: str = Field(min_length=1)
  crop: str = Field(min_length=1)
  season: str = Field(min_length=1, description="Free-form season label, e.g. '2025 Spring'.")
  site: str = Field(min_length=1)
  objective: str = Field(min_length=1)
  investigator: str | None = None
  organization: str | None = None
  year: int | None = Field(default=None, ge=1800, le=2200, description="The harvest year, which trials are ordered and compared by.")
  protocol: ProtocolReference | None = Field(default=None, description="The protocol version the trial was made from.")
  assessmentKnowledge: Knowledge = Field(default=Knowledge.open, description="Whether whoever rates the plots is told which treatment each has.")


class CheckArrangement(str, Enum):
  """How untreated checks sit beside the treated plots."""

  none = "none"
  imbricated = "imbricated"
  adjacent = "adjacent"
  paired = "paired"


class RandomizationMethod(str, Enum):
  """How a trial's layout came to be."""

  sha256FisherYates1 = "sha256FisherYates1"
  sha256SpatialBalance1 = "sha256SpatialBalance1"
  sha256AlphaLattice1 = "sha256AlphaLattice1"
  sha256LatticeSquare1 = "sha256LatticeSquare1"
  sha256PartialReplication1 = "sha256PartialReplication1"
  imported = "imported"


class Walking(str, Enum):
  """How the plots of a field are numbered from one row to the next."""

  serpentine = "serpentine"
  straight = "straight"


class FieldMap(BaseModel):
  """How the plots of a generated layout stand in the field; each block begins a new row."""

  model_config = ConfigDict(extra="forbid")

  plotsAcross: int = Field(ge=1, le=500, description="Plots side by side in one row of the field.")
  walking: Walking = Field(default=Walking.serpentine, description="serpentine: every second row runs back; straight: every row the same way.")


class DesignSpecification(BaseModel):
  """How treatments are laid out into plots, and where the layout came from."""

  model_config = ConfigDict(extra="forbid")

  designType: DesignType = DesignType.rcbd
  replications: int = Field(ge=2, description="Complete blocks, for a CRD the plots of each treatment, for an augmented design its blocks; at least 2.")
  randomizationMethod: RandomizationMethod = Field(description="The procedure that made the layout, or 'imported'.")
  randomizationSeed: int | None = Field(
    default=None, ge=0, description="The seed of a generated layout; absent for an imported one.",
  )
  incompleteBlocks: int | None = Field(default=None, ge=2, description="Alpha-lattice: the incomplete blocks each replication is divided into.")
  rowsInReplicate: int | None = Field(
    default=None, ge=2, description="Row-column design: the rows each replication is laid out in; its columns are the treatments over the rows.",
  )
  replicatedEntries: int | None = Field(
    default=None, ge=2, description="Partially replicated design: how many of the treatments stand on two plots; the rest stand on one.",
  )
  mainPlotFactor: str | None = Field(default=None, min_length=1, description="Split plot: the factor on main plots; strip plot: on the strips along the rows.")
  subPlotFactor: str | None = Field(default=None, min_length=1, description="Split plot: the factor on subplots; strip plot: on the strips across.")
  plotDimensions: PlotDimensions | None = None
  fieldMap: FieldMap | None = Field(default=None, description="How a generated layout stands in the field; an imported one gives each plot its row and column.")
  checkArrangement: CheckArrangement = Field(
    default=CheckArrangement.none, description="Untreated checks beside the treated plots, and how.",
  )
  firstBlockInTreatmentOrder: bool = Field(
    default=False,
    description="A generated layout leaves block 1 in treatment order, e.g. for field walks.",
  )

  @model_validator(mode="after")
  def seedGoesWithAGeneratedLayout(self) -> DesignSpecification:
    generated = self.randomizationMethod is not RandomizationMethod.imported
    if generated and self.randomizationSeed is None:
      raise ValueError(
        f"randomizationMethod '{self.randomizationMethod.value}' needs a randomizationSeed"
      )
    if not generated and self.randomizationSeed is not None:
      raise ValueError("an imported layout has no randomizationSeed")
    splitPlot = self.designType.hasStrata
    kind = "strip plot" if self.designType is DesignType.stripPlot else "split plot"
    named = (self.mainPlotFactor, self.subPlotFactor)
    if splitPlot and None in named:
      raise ValueError(f"a {kind.replace(' ', '-')} design names its mainPlotFactor and its subPlotFactor")
    if splitPlot and self.mainPlotFactor == self.subPlotFactor:
      raise ValueError(f"a {kind}'s main-plot and subplot factors must differ")
    if not splitPlot and named != (None, None):
      raise ValueError(f"a {self.designType.value} design has no main-plot or subplot factor")
    if self.designType is DesignType.crd:
      if self.checkArrangement is not CheckArrangement.none:
        raise ValueError("untreated checks beside plots apply to an RCBD, not to a completely randomized design yet")
      if self.firstBlockInTreatmentOrder:
        raise ValueError("a completely randomized design has no blocks, so no first block to keep in order")
      if self.randomizationMethod is RandomizationMethod.sha256SpatialBalance1:
        raise ValueError("spatial balance arranges blocks; a completely randomized design has none")
    if splitPlot and self.checkArrangement is not CheckArrangement.none:
      raise ValueError(f"untreated checks beside plots apply to an RCBD, not to a {kind} yet")
    if self.randomizationMethod is RandomizationMethod.sha256SpatialBalance1 and splitPlot:
      raise ValueError(f"spatial balance applies to an RCBD's blocks, not to a {kind}")
    if self.designType is DesignType.latinSquare:
      if self.checkArrangement is not CheckArrangement.none:
        raise ValueError("untreated checks beside plots apply to an RCBD, not to a Latin square")
      if self.firstBlockInTreatmentOrder:
        raise ValueError("a Latin square's rows and columns are randomized together; none is kept in treatment order")
      if self.randomizationMethod is RandomizationMethod.sha256SpatialBalance1:
        raise ValueError("a Latin square is balanced by its rows and columns; spatial balance applies to an RCBD's blocks")
    if (self.designType is DesignType.rowColumn) != (self.rowsInReplicate is not None):
      raise ValueError("a row-column design says how many rowsInReplicate each replication has, and no other design does")
    if (self.designType is DesignType.rowColumn and generated) != (self.randomizationMethod is RandomizationMethod.sha256LatticeSquare1):
      raise ValueError("a generated row-column design is made by the method sha256LatticeSquare1, and no other design is")
    if self.designType is DesignType.rowColumn:
      if self.checkArrangement is not CheckArrangement.none:
        raise ValueError("untreated checks beside plots apply to an RCBD, not to a row-column design")
      if self.firstBlockInTreatmentOrder:
        raise ValueError("a row-column design's first replication is randomized like the others; none is kept in treatment order")
      if self.fieldMap is not None:
        raise ValueError("a row-column design lays out its own rows and columns in the field, so it takes no fieldMap")
    if (self.designType is DesignType.partiallyReplicated) != (self.replicatedEntries is not None):
      raise ValueError("a partially replicated design says how many replicatedEntries stand on two plots, and no other design does")
    if (self.designType is DesignType.partiallyReplicated and generated) != (self.randomizationMethod is RandomizationMethod.sha256PartialReplication1):
      raise ValueError("a generated partially replicated design is made by the method sha256PartialReplication1, and no other design is")
    if self.designType is DesignType.partiallyReplicated:
      if self.checkArrangement is not CheckArrangement.none:
        raise ValueError("untreated checks beside plots apply to an RCBD, not to a partially replicated design")
      if self.firstBlockInTreatmentOrder:
        raise ValueError("a partially replicated design has no block in treatment order; its blocks hold different treatments")
      if self.replicatedEntries < self.replications:
        raise ValueError(f"{self.replicatedEntries} replicated entries in {self.replications} blocks leave no degrees of freedom for error; "
                         f"a partially replicated design takes at least as many replicated entries as blocks")
    if (self.designType is DesignType.alphaLattice) != (self.incompleteBlocks is not None):
      raise ValueError("an alpha-lattice says how many incompleteBlocks each replication has, and no other design does")
    if (self.designType is DesignType.alphaLattice and generated) != (self.randomizationMethod is RandomizationMethod.sha256AlphaLattice1):
      raise ValueError("a generated alpha-lattice is made by the method sha256AlphaLattice1, and no other design is")
    if self.designType is DesignType.alphaLattice:
      if self.checkArrangement is not CheckArrangement.none:
        raise ValueError("untreated checks beside plots apply to an RCBD, not to an alpha-lattice")
      if self.firstBlockInTreatmentOrder:
        raise ValueError("an alpha-lattice's first replication is randomized like the others; none is kept in treatment order")
    if self.designType is DesignType.augmentedBlocks:
      if self.checkArrangement is not CheckArrangement.none:
        raise ValueError("an augmented design's checks are treatments of their own; untreated checks beside plots apply to an RCBD")
      if self.firstBlockInTreatmentOrder:
        raise ValueError("an augmented design's first block is randomized like the others; none is kept in treatment order")
      if self.randomizationMethod is RandomizationMethod.sha256SpatialBalance1:
        raise ValueError("spatial balance arranges complete blocks; those of an augmented design hold different entries")
    if self.fieldMap is not None:
      if not generated:
        raise ValueError("an imported layout gives each plot its row and column; fieldMap applies to generated ones")
      if self.designType in (DesignType.latinSquare, DesignType.stripPlot):
        raise ValueError(f"a {self.designType.value} design has its own rows and columns; it takes no fieldMap")
    if not generated and self.firstBlockInTreatmentOrder:
      raise ValueError("an imported layout is recorded as supplied; firstBlockInTreatmentOrder applies to generated ones")
    return self


class TrialPackage(BaseModel):
  """The complete design document for one trial."""

  model_config = ConfigDict(extra="forbid")

  schemaVersion: str = Field(description="The schema this package is written in; must be the one this build reads.")
  trial: TrialMetadata
  siteDetails: SiteDetails | None = None
  targets: list[Target] = Field(default_factory=list)
  factors: list[Factor] = Field(default_factory=list)
  planting: Planting | None = None
  soil: Soil | None = None
  weather: list[WeatherRecord] = Field(default_factory=list, description="One record per day.")
  treatments: list[Treatment] = Field(min_length=2, description="At least two treatments to compare.")
  applications: list[Application] = Field(default_factory=list)
  design: DesignSpecification
  ratings: list[Rating] = Field(min_length=1)
  assessments: list[Assessment] = Field(min_length=1)
  contrasts: list[Contrast] = Field(default_factory=list, description="Comparisons between treatment means planned in advance.")

  @model_validator(mode="before")
  @classmethod
  def writtenByThisSchema(cls, given: Any) -> Any:
    return upgraded({"package": given})["package"] if isinstance(given, dict) else given

  @field_validator("schemaVersion")
  @classmethod
  def schemaVersionIsCurrent(cls, declared: str) -> str:
    if declared != currentSchemaVersion:
      raise ValueError(
        f"schemaVersion '{declared}' is not supported; this build reads schema {currentSchemaVersion}"
      )
    return declared

  @field_validator("treatments")
  @classmethod
  def uniqueTreatmentCodes(cls, treatments: list[Treatment]) -> list[Treatment]:
    codes = [t.treatmentCode for t in treatments]
    if len(set(codes)) != len(codes):
      raise ValueError(f"duplicate treatmentCode values: {sorted(_duplicates(codes))}")
    return treatments

  @model_validator(mode="after")
  def treatmentsAreTheFactorCombinations(self) -> TrialPackage:
    """A factorial trial's treatments are every combination of its factors, each once."""
    design = self.design
    codes = [factor.factorCode for factor in self.factors]
    if design.designType is DesignType.latinSquare:
      if design.replications != len(self.treatments):
        raise ValueError(f"a Latin square has as many rows and columns as treatments: replications is {len(self.treatments)}, "
                         f"not {design.replications}")
      if len(self.treatments) < 3:
        raise ValueError("a Latin square needs three treatments or more; with two no error is left")
      if self.factors:
        raise ValueError("a Latin square of factorial treatments is not analysed by factors yet; declare no factors")
    if design.designType is DesignType.alphaLattice:
      if self.factors:
        raise ValueError("an alpha-lattice of factorial treatments is not analysed by factors yet; declare no factors")
      if 2 * design.incompleteBlocks > len(self.treatments):
        raise ValueError(f"{len(self.treatments)} treatments do not fill {design.incompleteBlocks} incomplete blocks with two or more plots each")
    if design.designType is DesignType.rowColumn:
      if self.factors:
        raise ValueError("a row-column design of factorial treatments is not analysed by factors yet; declare no factors")
      rows = design.rowsInReplicate
      if len(self.treatments) % rows:
        raise ValueError(f"a row-column design fills whole rows: {len(self.treatments)} treatments do not divide into {rows} rows a replication")
      if len(self.treatments) // rows < 2:
        raise ValueError(f"{len(self.treatments)} treatments in {rows} rows leave fewer than two columns; a row-column design needs both")
    if design.designType is DesignType.partiallyReplicated:
      if self.factors:
        raise ValueError("a partially replicated design of factorial treatments is not analysed by factors; declare no factors")
      if design.replicatedEntries >= len(self.treatments):
        raise ValueError(f"a partially replicated design leaves some treatments on one plot: {design.replicatedEntries} of {len(self.treatments)} are replicated")
      plots = len(self.treatments) + design.replicatedEntries
      if plots % design.replications:
        raise ValueError(f"{len(self.treatments)} treatments and {design.replicatedEntries} replicated make {plots} plots, which do not divide into "
                         f"{design.replications} blocks of one size")
      if 2 * design.replicatedEntries % design.replications:
        raise ValueError(f"the two plots of each of {design.replicatedEntries} replicated treatments do not spread evenly over {design.replications} blocks")
    if design.designType is DesignType.augmentedBlocks:
      if self.factors:
        raise ValueError("an augmented design of factorial treatments is not analysed by factors; declare no factors")
      if len(self.checkCodes) < 2 or len(self.checkCodes) == len(self.treatments):
        raise ValueError(f"an augmented design has two or more checks, which are the treatments with a role other than test, and entries, which are the others; this one has "
                         f"{len(self.checkCodes)} of {len(self.treatments)}")
    if design.designType.hasStrata:
      if sorted(codes) != sorted([design.mainPlotFactor, design.subPlotFactor]):
        raise ValueError(
          f"a {'strip' if design.designType is DesignType.stripPlot else 'split'} plot declares exactly its two factors {[design.mainPlotFactor, design.subPlotFactor]}, "
          f"got {codes}"
        )
      codes = [design.mainPlotFactor, design.subPlotFactor]
    elif not self.factors:
      if any(treatment.factorLevels for treatment in self.treatments):
        raise ValueError("a treatment states factor levels, but the trial declares no factors")
      return self
    elif not 2 <= len(codes) <= maximumFactors:
      raise ValueError(f"a factorial trial has two to {maximumFactors} factors, got {codes}")
    if len(set(codes)) != len(codes):
      raise ValueError(f"factor codes used more than once: {codes}")
    levels = {factor.factorCode: [level.levelCode for level in factor.levels] for factor in self.factors}
    combinations = []
    for treatment in self.treatments:
      if set(treatment.factorLevels) != set(codes):
        raise ValueError(
          f"treatment '{treatment.treatmentCode}' must state its level of each of {sorted(codes)}"
        )
      for factorCode, levelCode in treatment.factorLevels.items():
        if levelCode not in levels[factorCode]:
          raise ValueError(
            f"treatment '{treatment.treatmentCode}': '{levelCode}' is not a level of factor '{factorCode}'"
          )
      combinations.append(tuple(treatment.factorLevels[code] for code in codes))
    expected = list(product(*(levels[code] for code in codes)))
    if sorted(combinations) != sorted(expected):
      repeated = sorted({combination for combination in combinations if combinations.count(combination) > 1})
      absent = sorted(set(expected) - set(combinations))
      raise ValueError(
        f"the treatments of a factorial trial are every combination of its factors once; "
        f"repeated {repeated}, absent {absent}"
      )
    return self

  @property
  def checkCodes(self) -> list[str]:
    """The treatments the others are judged by: those with a role other than test."""
    return [treatment.treatmentCode for treatment in self.treatments if treatment.role not in (None, TreatmentRole.test)]

  def mainPlotLevelOf(self, treatmentCode: str) -> str:
    """The main-plot level of a split-plot or strip-plot treatment."""
    treatment = next(treatment for treatment in self.treatments if treatment.treatmentCode == treatmentCode)
    return treatment.factorLevels[self.design.mainPlotFactor]

  @field_validator("weather")
  @classmethod
  def oneWeatherRecordPerDayInOrder(cls, weather: list[WeatherRecord]) -> list[WeatherRecord]:
    for earlier, later in zip(weather, weather[1:]):
      if later.date <= earlier.date:
        raise ValueError(
          f"weather records must run one per day in date order; {later.date} follows {earlier.date}"
        )
    return weather

  @field_validator("targets")
  @classmethod
  def uniqueTargetCodes(cls, targets: list[Target]) -> list[Target]:
    codes = [target.targetCode for target in targets]
    if len(set(codes)) != len(codes):
      raise ValueError(f"duplicate targetCode values: {sorted(_duplicates(codes))}")
    return targets

  @model_validator(mode="after")
  def ratingsNameDeclaredTargets(self) -> TrialPackage:
    declared = {target.targetCode for target in self.targets}
    for rating in self.ratings:
      if rating.targetCode is not None and rating.targetCode not in declared:
        raise ValueError(
          f"rating '{rating.ratingCode}': target '{rating.targetCode}' is not declared in the package"
        )
    return self

  @model_validator(mode="after")
  def contrastsNameTheTreatments(self) -> TrialPackage:
    codes = [contrast.contrastCode for contrast in self.contrasts]
    if len(set(codes)) != len(codes):
      raise ValueError(f"duplicate contrastCode values: {sorted(_duplicates(codes))}")
    declared = {treatment.treatmentCode for treatment in self.treatments}
    for contrast in self.contrasts:
      unknown = sorted({term.treatmentCode for term in contrast.terms} - declared)
      if unknown:
        raise ValueError(f"contrast '{contrast.contrastCode}': treatment(s) {unknown} are not in the trial")
    return self

  @field_validator("ratings")
  @classmethod
  def uniqueRatingCodes(cls, ratings: list[Rating]) -> list[Rating]:
    codes = [rating.ratingCode for rating in ratings]
    if len(set(codes)) != len(codes):
      raise ValueError(f"duplicate ratingCode values: {sorted(_duplicates(codes))}")
    return ratings

  @field_validator("assessments")
  @classmethod
  def uniqueAssessmentCodes(cls, assessments: list[Assessment]) -> list[Assessment]:
    codes = [a.assessmentCode for a in assessments]
    if len(set(codes)) != len(codes):
      raise ValueError(f"duplicate assessmentCode values: {sorted(_duplicates(codes))}")
    return assessments

  @model_validator(mode="after")
  def treatmentLinesNameDeclaredApplications(self) -> TrialPackage:
    codes = [application.applicationCode for application in self.applications]
    if len(set(codes)) != len(codes):
      raise ValueError(f"duplicate applicationCode values: {sorted(_duplicates(codes))}")
    declared = set(codes)
    for treatment in self.treatments:
      for line in treatment.lines:
        unknown = sorted(set(line.applicationCodes) - declared)
        if unknown:
          raise ValueError(
            f"treatment '{treatment.treatmentCode}', product '{line.product}': "
            f"application(s) {unknown} are not declared in the package"
          )
    return self

  @model_validator(mode="after")
  def aMixtureIsOfWhatWasApplied(self) -> TrialPackage:
    for application in self.applications:
      applied = {line.product for treatment in self.treatments for line in treatment.lines
                 if application.applicationCode in line.applicationCodes}
      for one in application.mix:
        if one.product not in applied:
          raise ValueError(f"application '{application.applicationCode}': the mixture holds '{one.product}', which no treatment takes at it")
    return self

  @model_validator(mode="after")
  def actualDosesNameWhatWasPlanned(self) -> TrialPackage:
    treatments = {treatment.treatmentCode: treatment for treatment in self.treatments}
    for application in self.applications:
      where = f"application '{application.applicationCode}'"
      for dose in application.actualDoses:
        if dose.treatmentCode not in treatments:
          raise ValueError(f"{where}: the actual dose of treatment '{dose.treatmentCode}', which the trial does not have")
        planned = [line for line in treatments[dose.treatmentCode].lines
                   if line.product == dose.product and application.applicationCode in line.applicationCodes]
        if not planned:
          raise ValueError(f"{where}: treatment '{dose.treatmentCode}' takes no '{dose.product}' at it")
        if planned[0].rate.unit != dose.rate.unit:
          raise ValueError(f"{where}, treatment '{dose.treatmentCode}', '{dose.product}': the actual dose is in {dose.rate.unit}, "
                           f"the planned rate in {planned[0].rate.unit}; give both in one unit")
    return self

  @model_validator(mode="after")
  def assessmentsNameDeclaredRatingsAndApplications(self) -> TrialPackage:
    ratingCodes = {rating.ratingCode for rating in self.ratings}
    applicationCodes = {application.applicationCode for application in self.applications}
    for assessment in self.assessments:
      if assessment.ratingCode not in ratingCodes:
        raise ValueError(
          f"assessment '{assessment.assessmentCode}': rating '{assessment.ratingCode}' is not declared in the package"
        )
      if assessment.efficacy is not None:
        self._checkEfficacy(assessment)
      if assessment.subsamples is not None:
        rating = next(rating for rating in self.ratings if rating.ratingCode == assessment.ratingCode)
        if rating.dataType is not AssessmentDataType.numeric:
          raise ValueError(
            f"assessment '{assessment.assessmentCode}': subsamples give a plot value by a mean or a sum, "
            f"so they need a numeric rating, not {rating.dataType.value}"
          )
      if assessment.untreatedCheck is UntreatedCheck.excluded:
        controls = [t.treatmentCode for t in self.treatments if t.role is TreatmentRole.untreatedControl]
        if len(controls) != 1:
          raise ValueError(
            f"assessment '{assessment.assessmentCode}': leaving the untreated check out needs exactly one "
            f"treatment whose role is untreatedControl, got {controls}"
          )
        if self.factors:
          raise ValueError(
            f"assessment '{assessment.assessmentCode}': a factorial trial keeps every combination in its "
            f"analysis; the untreated check cannot be left out"
          )
      timedFrom = assessment.timedFromApplicationCode
      if timedFrom is not None and timedFrom not in applicationCodes:
        raise ValueError(
          f"assessment '{assessment.assessmentCode}': application '{timedFrom}' is not declared in the package"
        )
    return self

  @model_validator(mode="after")
  def calculationsTakeWhatTheTrialHas(self) -> TrialPackage:
    byCode = {assessment.assessmentCode: assessment for assessment in self.assessments}
    ratings = {rating.ratingCode: rating for rating in self.ratings}
    for code, assessment in byCode.items():
      if assessment.calculation is None:
        continue
      where = f"assessment '{code}'"
      if ratings[assessment.ratingCode].dataType is not AssessmentDataType.numeric:
        raise ValueError(f"{where}: worked out values are numbers, and its rating is {ratings[assessment.ratingCode].dataType.value}")
      for source in assessment.calculation.sourceCodes:
        if source not in byCode:
          raise ValueError(f"{where}: it is worked out from assessment '{source}', which is not declared in the package")
        if ratings[byCode[source].ratingCode].dataType is not AssessmentDataType.numeric:
          raise ValueError(f"{where}: it is worked out from assessment '{source}', whose values are no numbers")
      if code in self.sourcesOf(code):
        raise ValueError(f"{where}: it is worked out from itself")
      parts = assessment.calculation.yieldFromPlot
      if parts is not None:
        try:
          parts.factor(ratings[byCode[parts.weightAssessmentCode].ratingCode].unit, ratings[assessment.ratingCode].unit)
        except ValueError as error:
          raise ValueError(f"{where}: {error}") from error
        if parts.moistureAssessmentCode is not None and ratings[byCode[parts.moistureAssessmentCode].ratingCode].unit != "%":
          raise ValueError(f"{where}: the rating of its moisture, assessment '{parts.moistureAssessmentCode}', is in % of the wet weight")
    return self

  @model_validator(mode="after")
  def wholesAreCounted(self) -> TrialPackage:
    byCode, ratings = {assessment.assessmentCode: assessment for assessment in self.assessments}, {rating.ratingCode: rating for rating in self.ratings}
    for code, assessment in byCode.items():
      if assessment.outOf is None:
        continue
      if ratings[assessment.ratingCode].dataType is not AssessmentDataType.numeric:
        raise ValueError(f"assessment '{code}': a count out of a whole is a number, and its rating is {ratings[assessment.ratingCode].dataType.value}")
      whole = assessment.outOf.assessmentCode
      if whole is not None and (whole not in byCode or ratings[byCode[whole].ratingCode].dataType is not AssessmentDataType.numeric):
        raise ValueError(f"assessment '{code}': the whole it is out of, assessment '{whole}', is not a numeric assessment of the trial")
    return self

  def sourcesOf(self, assessmentCode: str) -> list[str]:
    """The assessments a calculated one takes its values from, theirs among them; none for a recorded one."""
    found: list[str] = []
    waiting = [assessmentCode]
    while waiting:
      calculation = self.assessmentFor(waiting.pop()).calculation
      for source in calculation.sourceCodes if calculation is not None else []:
        if source not in found:
          found.append(source)
          waiting.append(source)
    return found

  @property
  def recordedAssessments(self) -> list[Assessment]:
    """The assessments values are recorded for, those worked out from others left out."""
    return [assessment for assessment in self.assessments if assessment.calculation is None]

  def _checkEfficacy(self, assessment: Assessment) -> None:
    code = assessment.assessmentCode
    if self.design.checkArrangement is CheckArrangement.none:
      controls = [treatment.treatmentCode for treatment in self.treatments if treatment.role is TreatmentRole.untreatedControl]
      if len(controls) != 1:
        raise ValueError(f"assessment '{code}': percent control needs untreated checks beside the plots (design.checkArrangement) or one treatment whose role is untreatedControl, "
                         f"got {controls}")
      if self.factors:
        raise ValueError(f"assessment '{code}': percent control against a treatment is not worked out in a factorial trial, whose treatments are analysed by factors")
    ratings = {rating.ratingCode: rating for rating in self.ratings}
    if ratings[assessment.ratingCode].dataType is not AssessmentDataType.numeric:
      raise ValueError(f"assessment '{code}': percent control needs a numeric rating")
    baseline = assessment.efficacy.baselineAssessmentCode
    if baseline is None:
      return
    if baseline == code:
      raise ValueError(f"assessment '{code}': the baseline is another assessment, taken before application")
    occasions = {other.assessmentCode: other for other in self.assessments}
    if baseline not in occasions:
      raise ValueError(f"assessment '{code}': baseline assessment '{baseline}' is not declared in the package")
    if ratings[occasions[baseline].ratingCode].dataType is not AssessmentDataType.numeric:
      raise ValueError(f"assessment '{code}': baseline assessment '{baseline}' is not numeric")
    counted, now = ratings[occasions[baseline].ratingCode], ratings[assessment.ratingCode]
    if (counted.unit, counted.targetCode) != (now.unit, now.targetCode):
      raise ValueError(
        f"assessment '{code}': the baseline '{baseline}' must count the same thing in the same unit; it rates "
        f"{counted.targetCode or 'no target'} in {counted.unit or 'no unit'}, not {now.targetCode or 'no target'} in {now.unit or 'no unit'}"
      )
    before, after = occasions[baseline].date, assessment.date
    if before is not None and after is not None and before >= after:
      raise ValueError(f"assessment '{code}': the baseline '{baseline}' of {before} is not earlier than {after}")

  def analysedTreatmentCodes(self, assessmentCode: str) -> list[str]:
    """The treatments an assessment's analysis takes in, in package order."""
    excluded = self.assessmentFor(assessmentCode).untreatedCheck is UntreatedCheck.excluded
    return [
      t.treatmentCode for t in self.treatments
      if not (excluded and t.role is TreatmentRole.untreatedControl)
    ]

  def assessmentFor(self, assessmentCode: str) -> Assessment:
    """The assessment with this code; raises if the package has none."""
    for assessment in self.assessments:
      if assessment.assessmentCode == assessmentCode:
        return assessment
    raise KeyError(f"assessment '{assessmentCode}' is not defined in the trial package")

  def ratingFor(self, assessmentCode: str) -> Rating:
    """The rating an assessment takes, which holds the rules its values obey."""
    ratingCode = self.assessmentFor(assessmentCode).ratingCode
    return next(rating for rating in self.ratings if rating.ratingCode == ratingCode)

  def daysAfterApplication(self, assessmentCode: str) -> int | None:
    """Days from the application an assessment is timed from; None until both have a date."""
    assessment = self.assessmentFor(assessmentCode)
    if assessment.timedFromApplicationCode is None or assessment.date is None:
      return None
    application = next(
      application for application in self.applications
      if application.applicationCode == assessment.timedFromApplicationCode
    )
    if application.date is None:
      return None
    return (assessment.date - application.date).days


def _duplicates(values: list[str]) -> set[str]:
  seen: set[str] = set()
  repeated: set[str] = set()
  for value in values:
    if value in seen:
      repeated.add(value)
    seen.add(value)
  return repeated
