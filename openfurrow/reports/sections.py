# SPDX-License-Identifier: Apache-2.0
"""Which sections a report has, and their order: a department's or a sponsor's template."""

from __future__ import annotations

sections = ("details", "protocol", "approvals", "qualityAssurance", "site", "planting", "design", "targets", "treatments", "substances", "applications", "soil", "weather", "ratings",
            "assessments", "contrasts", "deviations", "plotNotes", "samples", "results", "overTime", "attachments", "reproducibility")
# What happened that the plan did not foresee, and where the numbers come from, are part of every report.
required = ("deviations", "results", "reproducibility")
longestLetterhead = 200


def checkedSections(text: str) -> str:
  """The sections as they are kept: names separated by commas."""
  names = [name.strip() for name in text.split(",") if name.strip()]
  unknown = [name for name in names if name not in sections]
  if unknown:
    raise ValueError(f"a report has no section {', '.join(unknown)}; the sections are {', '.join(sections)}")
  if len(set(names)) != len(names):
    raise ValueError("a section is named twice")
  lacking = [name for name in required if name not in names]
  if lacking:
    raise ValueError(f"every report has the sections {', '.join(required)}; missing: {', '.join(lacking)}")
  return ", ".join(names)


def sectionsIn(text: str) -> list[str]:
  return text.split(", ")


def checkedLetterhead(text: str) -> str:
  line = " ".join(text.split())
  if not 0 < len(line) <= longestLetterhead:
    raise ValueError(f"a letterhead is one line of 1 to {longestLetterhead} characters")
  return line
