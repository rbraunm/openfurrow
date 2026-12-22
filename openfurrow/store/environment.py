# SPDX-License-Identifier: Apache-2.0
"""The store a process finds in its environment, its password out of the command line."""

from __future__ import annotations

import os
from pathlib import Path

from sqlalchemy.engine import make_url

from openfurrow.store.database import StoreError

storeWord = "@store"
storeVariable = "OPENFURROW_STORE"
passwordFileVariable = "OPENFURROW_STORE_PASSWORD_FILE"


def storeFromEnvironment() -> str:
  """The store OPENFURROW_STORE names, with the password from the file OPENFURROW_STORE_PASSWORD_FILE names, if any."""
  location = os.environ.get(storeVariable)
  if not location:
    raise StoreError(f"{storeWord} is the store that {storeVariable} names in the environment, and it is not set")
  passwordFile = os.environ.get(passwordFileVariable)
  if not passwordFile:
    return location
  password = Path(passwordFile).read_text(encoding="utf-8").strip()
  if not password:
    raise StoreError(f"the file {passwordFileVariable} names is empty")
  return make_url(location).set(password=password).render_as_string(hide_password=False)
