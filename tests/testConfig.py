# SPDX-License-Identifier: Apache-2.0
"""Tests for the shipped reference configuration file."""

from pathlib import Path

from openfurrow.config import defaultConfig, defaultConfigRelativePath, loadConfig

_referencePath = Path(__file__).resolve().parent.parent / "examples" / "openfurrow.yaml"


def testReferenceConfigExists():
  assert _referencePath.exists(), "the reference config examples/openfurrow.yaml is missing"


def testReferenceConfigLoadsAndMatchesDefaults():
  assert loadConfig(_referencePath) == defaultConfig()


def testReferenceConfigDocumentsEveryTopLevelSection():
  text = _referencePath.read_text(encoding="utf-8")
  for section in defaultConfig().model_dump(by_alias=True):
    assert f"\n{section}:" in text, f"the reference config does not document the '{section}' section"


def testReferenceConfigMatchesTheDocumentedConventionalPath():
  assert defaultConfigRelativePath.as_posix() in _referencePath.read_text(encoding="utf-8")
