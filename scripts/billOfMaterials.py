# SPDX-License-Identifier: Apache-2.0
"""Print a CycloneDX bill of materials of the OpenFurrow installed in this Python: python scripts/billOfMaterials.py > openfurrow.cdx.json"""

from __future__ import annotations

import datetime
import importlib.metadata
import json
import os
import re
import sys
import uuid


def canonical(name: str) -> str:
  return re.sub(r"[-_.]+", "-", name).lower()


def licencesOf(metadata) -> list[dict]:
  expression = metadata.get("License-Expression")
  if expression:
    return [{"expression": expression}]
  classified = [line.rsplit(" :: ", 1)[-1] for line in metadata.get_all("Classifier", []) if line.startswith("License :: ")]
  told = classified or ([metadata["License"].splitlines()[0][:120]] if metadata.get("License") else [])
  return [{"license": {"name": name}} for name in told if name and name != "OSI Approved"]


def needed(name: str, extras: frozenset[str], found: dict[str, importlib.metadata.Distribution], edges: dict[str, set[str]], seen: set) -> None:
  """Walk what a distribution requires on this machine, extras included, and note each edge."""
  from packaging.requirements import Requirement
  key = canonical(name)
  if (key, extras) in seen:
    return
  seen.add((key, extras))
  found[key] = importlib.metadata.distribution(name)
  edges.setdefault(key, set())
  for text in found[key].requires or []:
    requirement = Requirement(text)
    if requirement.marker is None or any(requirement.marker.evaluate({"extra": extra}) for extra in extras or {""}):
      edges[key].add(canonical(requirement.name))
      needed(requirement.name, frozenset(requirement.extras), found, edges, seen)


def billOfMaterials(extras: frozenset[str] = frozenset({"service", "postgresql"})) -> dict:
  found: dict[str, importlib.metadata.Distribution] = {}
  edges: dict[str, set[str]] = {}
  needed("openfurrow", extras, found, edges, set())

  def component(key: str) -> dict:
    metadata, version = found[key].metadata, found[key].version
    reference = f"pkg:pypi/{key}@{version}"
    return {"type": "application" if key == "openfurrow" else "library", "bom-ref": reference, "name": metadata["Name"], "version": version,
            "purl": reference, "licenses": licencesOf(metadata)}

  components = {key: component(key) for key in sorted(found)}
  # A build that names its moment gives the same document again.
  stamp = datetime.datetime.fromtimestamp(int(os.environ.get("SOURCE_DATE_EPOCH", datetime.datetime.now(datetime.UTC).timestamp())), datetime.UTC)
  identity = json.dumps(components, sort_keys=True)
  return {
    "bomFormat": "CycloneDX", "specVersion": "1.6", "serialNumber": f"urn:uuid:{uuid.uuid5(uuid.NAMESPACE_URL, identity)}", "version": 1,
    "metadata": {"timestamp": stamp.isoformat().replace("+00:00", "Z"), "component": components["openfurrow"]},
    "components": [one for key, one in components.items() if key != "openfurrow"],
    "dependencies": [{"ref": components[key]["bom-ref"], "dependsOn": sorted(components[one]["bom-ref"] for one in edges[key])} for key in components],
  }


if __name__ == "__main__":
  json.dump(billOfMaterials(), sys.stdout, indent=2)
  sys.stdout.write("\n")
