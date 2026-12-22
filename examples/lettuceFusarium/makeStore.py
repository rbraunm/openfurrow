# SPDX-License-Identifier: Apache-2.0
"""Make a store with the demonstration trials, whose every number is invented: python examples/lettuceFusarium/makeStore.py lettuce.db"""

from __future__ import annotations

import sys
from pathlib import Path

from openfurrow import Workspace
from openfurrow.demonstration import addDemonstration, note
from openfurrow.identity import Actor


def makeStore(location: str) -> None:
  workspace = Workspace.create(location, Actor.operator("example"))
  addDemonstration(workspace)
  workspace.close()


if __name__ == "__main__":
  if len(sys.argv) != 2 or Path(sys.argv[1]).exists():
    sys.exit("usage: python examples/lettuceFusarium/makeStore.py <a file that does not exist yet>")
  makeStore(sys.argv[1])
  print(f"Made {sys.argv[1]}. {note}")
  print(f"Show it with: openfurrow serve {sys.argv[1]}")
