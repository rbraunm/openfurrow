# SPDX-License-Identifier: Apache-2.0
"""What the menu entry runs: shows a page at once, for OpenFurrow itself takes some seconds to start."""

import json
import os
import socket
import sys
import urllib.request
import webbrowser
from pathlib import Path

folder = Path(os.environ["LOCALAPPDATA"]) / "OpenFurrow"
waiting = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>OpenFurrow</title>
<style>body { font: 1.2rem/1.5 "Segoe UI", sans-serif; background: #FBFAF7; color: #17231D; display: grid; place-content: center; min-height: 90vh; text-align: center; }</style></head>
<body><p>OpenFurrow is starting ...</p><p id="slow" hidden>This takes longer than usual. If nothing happens, close this page and open OpenFurrow once more.</p>
<script>
const address = "http://localhost:PORT/";
const ask = () => fetch(address + "health", { mode: "no-cors", cache: "no-store" }).then(() => location.replace(address), () => setTimeout(ask, 300));
setTimeout(ask, 500);
setTimeout(() => { document.getElementById("slow").hidden = false; }, 45000);
</script></body></html>
"""


def isRunning() -> bool:
  try:
    port = json.loads((folder / "running.json").read_text(encoding="utf-8"))["port"]
    urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2).close()
  except (OSError, ValueError, KeyError):
    return False
  webbrowser.open(f"http://localhost:{port}/")
  return True


def freePort() -> int:
  for port in range(8420, 8430):
    with socket.socket() as probe:
      try:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        probe.bind(("127.0.0.1", port))
        return port
      except OSError:
        continue
  return 8420


if __name__ == "__main__" and not isRunning():
  folder.mkdir(parents=True, exist_ok=True)
  arguments = ["--no-page"]
  if not (folder / "opening").exists():
    port = freePort()
    page = folder / "starting.html"
    page.write_text(waiting.replace("PORT", str(port)), encoding="utf-8")
    webbrowser.open(page.as_uri())
    arguments += ["--port", str(port)]
  from openfurrow.desktop import main
  sys.exit(main(arguments))
