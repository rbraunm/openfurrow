# SPDX-License-Identifier: Apache-2.0
"""Bringing a trial document written under an earlier schema to this build's, so an old export or a kept analysis stays readable."""

from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Any

from openfurrow.version import schemaVersion

oldestSchemaVersion = "0.15.0"


def _addsOnly(document: dict[str, Any]) -> None:
  """The later schema only has more fields, each absent from an earlier document."""


# From each version to the next: its number, and what changes in a document, given with whichever parts are at hand.
steps: dict[str, tuple[str, Callable[[dict[str, Any]], None]]] = {
  "0.15.0": ("0.16.0", _addsOnly),
  "0.16.0": ("0.17.0", _addsOnly),
  "0.17.0": ("0.18.0", _addsOnly),
  "0.18.0": ("0.19.0", _addsOnly),
  "0.19.0": ("0.20.0", _addsOnly),
  "0.20.0": ("0.21.0", _addsOnly),
  "0.21.0": ("0.22.0", _addsOnly),
  "0.22.0": ("0.23.0", _addsOnly),
  "0.23.0": ("0.24.0", _addsOnly),
  "0.24.0": ("0.25.0", _addsOnly),
  "0.25.0": ("0.26.0", _addsOnly),
  "0.26.0": ("0.27.0", _addsOnly),
  "0.27.0": ("0.28.0", _addsOnly),
  "0.28.0": ("0.29.0", _addsOnly),
  "0.29.0": ("0.30.0", _addsOnly),
  "0.30.0": ("0.31.0", _addsOnly),
  "0.31.0": ("0.32.0", _addsOnly),
}


def upgraded(document: dict[str, Any]) -> dict[str, Any]:
  """The document, or a part of one that holds its package, as this build's schema writes it; one of an unknown version as it is."""
  package = document.get("package")
  version = package.get("schemaVersion") if isinstance(package, dict) else None
  if version == schemaVersion or version not in steps:
    return document
  document = copy.deepcopy(document)
  while version in steps:
    version, change = steps[version]
    change(document)
    document["package"]["schemaVersion"] = version
  return document
