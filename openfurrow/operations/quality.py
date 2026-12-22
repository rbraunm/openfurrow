# SPDX-License-Identifier: Apache-2.0
"""The facade's look over what was rated: what is missing and why, what to look at again, who rated what."""

from __future__ import annotations

from collections import Counter

from pydantic import BaseModel, ConfigDict

from openfurrow.analysis.anova import AnalysisError
from openfurrow.analysis.plotValues import plotValues
from openfurrow.analysis.unusual import UnusualValue, unusualValues
from openfurrow.identity.model import Permission
from openfurrow.schema.assessment import AssessmentDataType
from openfurrow.store.database import NotFoundError, StoreError
from openfurrow.store.repository import loadObservations, loadPackage
from openfurrow.store.signOffs import SignOff, addSignOff, digestOf, signOffs


class MissingPlot(BaseModel):
  """A plot without a value, or with a value short of some subsamples, and the deviations that explain it."""

  model_config = ConfigDict(extra="forbid")

  plotNumber: int
  lacking: int
  deviations: list[int]


class AssessmentQuality(BaseModel):
  """How complete one assessment is, and what in it asks for a second look."""

  model_config = ConfigDict(extra="forbid")

  assessmentCode: str
  plots: int
  complete: int
  missing: list[MissingPlot]
  unusual: list[UnusualValue]
  notComputed: str | None = None
  raters: dict[str, int]
  unnamed: int
  firstAt: str | None
  lastAt: str | None
  signedOff: SignOff | None = None
  changedSince: bool = False


class QualityOperations:
  def quality(self, trialCode: str) -> list[AssessmentQuality]:
    """Every assessment of the trial, looked over."""
    trial = self._analysed(trialCode)
    with self._acting(Permission.view, f"trial:{trialCode}") as session:
      signed = {one.assessmentCode: one for one in signOffs(session, trialCode)}
    latest = {(one.assessmentCode, one.plotNumber, one.subsample): one for one in self.valueHistory(trialCode)}
    numbers = [plot.plotNumber for plot in (*trial.layout.plots, *trial.layout.checkPlots)]
    found = []
    for assessment in trial.package.assessments:
      code = assessment.assessmentCode
      if assessment.calculation is not None:
        found.append(self._calculatedQuality(trial, code, numbers))
        continue
      wanted = 1 if assessment.subsamples is None else assessment.subsamples.count
      own = [one for (of, _, _), one in latest.items() if of == code and not one.removed and one.value is not None]
      given = Counter(one.plotNumber for one in own)
      explained = {number: [deviation.number for deviation in trial.deviations if deviation.withdrawal is None and self._concerns(deviation, trial, number)]
                   for number in numbers if given[number] < wanted}
      unusual, problem = [], None
      if trial.package.ratingFor(code).dataType is AssessmentDataType.numeric:
        try:
          unusual = unusualValues(code, trial.package, trial.layout, trial.observations, trial.deviations)
        except AnalysisError as error:
          problem = str(error)
      raters = Counter(one.observedBy or one.actorName for one in own)
      unnamed = raters.pop(None, 0)
      moments = sorted(one.observedAt or one.recordedAt for one in own)
      found.append(AssessmentQuality(
        assessmentCode=code, plots=len(numbers), complete=sum(1 for number in numbers if given[number] >= wanted),
        missing=[MissingPlot(plotNumber=number, lacking=wanted - given[number], deviations=why) for number, why in explained.items()], unusual=unusual,
        notComputed=problem, raters=dict(raters.most_common()), unnamed=unnamed, firstAt=moments[0] if moments else None, lastAt=moments[-1] if moments else None,
        signedOff=signed.get(code), changedSince=code in signed and signed[code].valuesDigest != digestOf(code, trial.observations)))
    return found

  @staticmethod
  def _calculatedQuality(trial, code: str, numbers: list[int]) -> AssessmentQuality:
    """What is worked out has no rater and nothing of its own to miss; its values can be as odd as recorded ones."""
    unusual, problem, complete = [], None, 0
    try:
      complete = sum(value is not None for value in plotValues(code, trial.package, trial.observations).values())
      unusual = unusualValues(code, trial.package, trial.layout, trial.observations, trial.deviations)
    except AnalysisError as error:
      problem = str(error)
    return AssessmentQuality(assessmentCode=code, plots=len(numbers), complete=complete, missing=[], unusual=unusual, notComputed=problem, raters={}, unnamed=0, firstAt=None, lastAt=None)

  def signOff(self, trialCode: str, assessmentCode: str, note: str = "") -> None:
    """Say that the assessment's values, as they are now, were looked over and hold."""
    scope = f"trial:{trialCode}"
    with self._acting(Permission.manageTrials, scope) as session:
      if assessmentCode not in {one.assessmentCode for one in loadPackage(session, trialCode).assessments}:
        raise NotFoundError(f"no assessment '{assessmentCode}' in trial '{trialCode}'")
      own = [one for one in loadObservations(session, trialCode) if one.assessmentCode == assessmentCode]
      if not own:
        raise StoreError(f"assessment '{assessmentCode}' has no values to sign off")
      digest = digestOf(assessmentCode, own)
      addSignOff(session, trialCode, assessmentCode, digest, " ".join(note.split()), self.actor, self._clock())
      self._audit(session, "assessment.signOff", scope, {"assessment": assessmentCode, "values": len(own), "valuesDigest": digest})

  @staticmethod
  def _concerns(deviation, trial, plotNumber: int) -> bool:
    if deviation.extent.value == "trial":
      return True
    if deviation.extent.value == "plots":
      return plotNumber in deviation.plotNumbers
    block = next(plot.block for plot in (*trial.layout.plots, *trial.layout.checkPlots) if plot.plotNumber == plotNumber)
    return block in deviation.blocks
