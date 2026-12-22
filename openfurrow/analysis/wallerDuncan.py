# SPDX-License-Identifier: Apache-2.0
"""Waller and Duncan's k-ratio t test (1969): the least difference between two means that minimizes the Bayes risk, small where the F test says that treatments differ, large
where it says they do not. k is how much worse it is to call a difference that is not there, or is the other way, than to miss one.

With S = 1 - 1/g the share of the variance of means that the treatments make, and u the error variance over its estimate, the prior is dS/(1 - S) du/u. Given both, a
difference of t standard errors has a normal posterior; over u it becomes Student's t with f + q degrees of freedom, and the critical t makes the expected gain of a call k times
its expected loss.
"""

from __future__ import annotations

import math
from functools import lru_cache

import numpy

from openfurrow.analysis.anova import AnalysisError
from openfurrow.analysis.distributions import tDistributionSurvival

# What Waller and Duncan give as the counterparts of the usual significance levels.
ratios = {0.10: 50.0, 0.05: 100.0, 0.01: 500.0}
_nodes, _weights = numpy.polynomial.legendre.leggauss(96)
_angles, _shares = (_nodes + 1.0) * math.pi / 4.0, _weights * math.pi / 4.0


def ratioFor(significanceLevel: float) -> float:
  """The k that goes with a significance level; other levels than theirs have none."""
  for level, ratio in ratios.items():
    if math.isclose(level, significanceLevel, rel_tol=1.0e-9):
      return ratio
  raise AnalysisError(f"Waller and Duncan's test goes by k and not by alpha, and only alpha {', '.join(f'{level:g}' for level in ratios)} have a k of theirs, not {significanceLevel:g}")


def _gainOverLoss(value: float, treatmentDf: int, errorDf: int, fStatistic: float) -> float:
  """The expected gain over the expected loss of calling a difference of `value` standard errors."""
  # S is sin² of an angle, so that dS/(1 - S) and the root of S are smooth from end to end.
  sine, cosine = numpy.sin(_angles), numpy.cos(_angles)
  freedom = treatmentDf + errorDf
  spread = errorDf + treatmentDf * fStatistic * cosine ** 2
  height = -0.5 * freedom * numpy.log(spread)
  weight = _shares * sine ** 2 * cosine ** (treatmentDf - 1) * numpy.exp(height - height.max())
  shift = sine * value
  density = numpy.sqrt(spread / (4.0 * math.pi)) * math.exp(math.lgamma((freedom - 1) / 2.0) - math.lgamma(freedom / 2.0)) * (1.0 + shift ** 2 / spread) ** (-(freedom - 1) / 2.0)
  beyond = numpy.array([tDistributionSurvival(float(one), freedom) for one in shift * numpy.sqrt(freedom / spread)])
  return float((weight * (density + shift * (1.0 - beyond))).sum() / (weight * (density - shift * beyond)).sum())


@lru_cache(maxsize=1024)
def wallerDuncanValue(ratio: float, treatmentDf: int, errorDf: int, fStatistic: float) -> float:
  """What the standard error of a difference is multiplied by."""
  if treatmentDf < 1 or errorDf < 1 or fStatistic < 0.0 or ratio <= 1.0:
    raise ValueError(f"degrees of freedom are positive, F is not negative and k is above 1, got {treatmentDf}, {errorDf}, {fStatistic}, {ratio}")
  low, high = 0.0, 2.0
  while _gainOverLoss(high, treatmentDf, errorDf, fStatistic) < ratio:
    low, high = high, high * 2.0
  while high - low > 1.0e-10 * high:
    middle = 0.5 * (low + high)
    low, high = (middle, high) if _gainOverLoss(middle, treatmentDf, errorDf, fStatistic) < ratio else (low, middle)
  return 0.5 * (low + high)
