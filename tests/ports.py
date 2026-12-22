# SPDX-License-Identifier: Apache-2.0
"""A port for a server that a test starts later."""

import itertools
import os
import socket

# Below the ports a system hands out by itself, so that no connection takes one between the look and the use; each process of a run, and each run, has its own stretch.
_worker = int(os.environ.get("PYTEST_XDIST_WORKER", "gw0").removeprefix("gw"))
_ports = itertools.count(20_000 + _worker * 400 + os.getppid() % 40 * 10)


def freePort() -> int:
  for port in _ports:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
      try:
        probe.bind(("127.0.0.1", port))
      except OSError:
        continue
      return port
  raise AssertionError("unreachable")
