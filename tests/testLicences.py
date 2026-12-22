# SPDX-License-Identifier: Apache-2.0
"""The bill of materials names everything a deployment installs, and nothing in it is under the GPL."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))
import billOfMaterials  # noqa: E402

permissive = ("Apache", "BSD", "MIT", "PSF", "Python Software Foundation", "Zlib", "CC0", "ISC", "Unlicense")


@pytest.fixture(scope="module")
def materials():
  return billOfMaterials.billOfMaterials()


def testEveryPartTheProductInstallsIsPermissivelyLicensed(materials):
  told = {one["name"]: " ".join(licence.get("expression") or licence["license"]["name"] for licence in one["licenses"]) for one in materials["components"]}
  assert {"Flask", "numpy", "SQLAlchemy", "pg8000", "pydantic"} <= set(told) and not {"pytest", "statsmodels", "lxml"} & set(told)
  assert {name: licence for name, licence in told.items() if "GPL" in licence or not any(known in licence for known in permissive)} == {}


def testTheBillIsTheSameForTheSameInstallAndEveryEdgeEndsInAPart(materials, monkeypatch):
  monkeypatch.setenv("SOURCE_DATE_EPOCH", "1767225600")
  first, second = billOfMaterials.billOfMaterials(), billOfMaterials.billOfMaterials()
  assert first == second and first["metadata"]["timestamp"] == "2026-01-01T00:00:00Z"
  parts = {one["bom-ref"] for one in (*materials["components"], materials["metadata"]["component"])}
  assert {edge for one in materials["dependencies"] for edge in one["dependsOn"]} <= parts == {one["ref"] for one in materials["dependencies"]}
