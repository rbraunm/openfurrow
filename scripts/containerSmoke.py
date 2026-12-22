# SPDX-License-Identifier: Apache-2.0
"""Build the container image, run the deployment of deploy/container from it, sign in, back up, and throw it away."""

from __future__ import annotations

import http.cookiejar
import json
import os
import re
import secrets
import shutil
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

root = Path(__file__).resolve().parent.parent
image, project, httpsPort, plainPort = "openfurrow-smoke", "openfurrow-smoke", 18443, 18420
password = secrets.token_urlsafe(18)


def run(*command: str, **options) -> str:
  done = subprocess.run(command, text=True, capture_output=True, **options)
  if done.returncode != 0:
    raise SystemExit(f"{' '.join(command)} failed:\n{done.stdout}\n{done.stderr}")
  return done.stdout


def until(what: str, check, seconds: float = 120):
  end = time.monotonic() + seconds
  while True:
    try:
      found = check()
    except (OSError, urllib.error.URLError):
      found = None
    if found:
      return found
    if time.monotonic() > end:
      raise SystemExit(f"{what}: not within {seconds:.0f} seconds")
    time.sleep(1)


def signIn(base: str) -> urllib.request.OpenerDirector:
  context = ssl.create_default_context()
  context.check_hostname, context.verify_mode = False, ssl.CERT_NONE
  browser = urllib.request.build_opener(urllib.request.HTTPSHandler(context=context), urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
  until(f"{base} answers", lambda: json.loads(browser.open(f"{base}/ready", timeout=5).read())["ready"])
  given = urllib.parse.urlencode({"userName": "ana", "password": password}).encode()
  page = browser.open(urllib.request.Request(f"{base}/signin", given, {"Origin": base}), timeout=30).read().decode("utf-8")
  if ">ana<" not in page:
    raise SystemExit(f"signing in at {base} did not work")
  return browser


def deployment(folder: Path) -> None:
  for name in ("compose.yaml", "Caddyfile"):
    shutil.copy(root / "deploy" / "container" / name, folder)
  (folder / ".env").write_text(f"OPENFURROW_IMAGE={image}\nOPENFURROW_HOST=localhost:{httpsPort}\nOPENFURROW_TLS=tls internal\n"
                               f"OPENFURROW_HTTPS_PORT={httpsPort}\nOPENFURROW_HTTP_PORT=18080\n", encoding="utf-8")
  (folder / "storePassword").write_text(secrets.token_hex(24), encoding="utf-8")
  compose = ["docker", "compose", "--project-name", project]
  text = (folder / "compose.yaml").read_text(encoding="utf-8").replace("HTTPS_PORT:-443}:443", f"HTTPS_PORT:-443}}:{httpsPort}")
  (folder / "compose.yaml").write_text(text, encoding="utf-8")
  try:
    run(*compose, "up", "--detach", cwd=folder)
    until("the web server asks for a store", lambda: "there is no store yet" in run(*compose, "logs", "web", cwd=folder))
    print(run(*compose, "run", "--rm", "-T", "web", "setup", "--administrator", "ana", cwd=folder, input=password + "\n").strip())
    browser = signIn(f"https://localhost:{httpsPort}")
    until("the scheduler checks in", lambda: re.search(r"^scheduler\tok", _status(compose, folder), re.M))
    print(run(*compose, "exec", "-T", "web", *entry, "backup", "@store", "--folder", "/backups", cwd=folder).strip())
    print(_status(compose, folder).strip())
    if browser.open(f"https://localhost:{httpsPort}/administration/status", timeout=30).status != 200:
      raise SystemExit("the state of the installation is not shown")
    until("the web container is healthy", lambda: "(healthy)" in run("docker", "ps", "--filter", f"name={project}-web", "--format", "{{.Status}}"))
    started = time.monotonic()
    run(*compose, "stop", "web", "scheduler", cwd=folder)
    if time.monotonic() - started > 9:
      raise SystemExit("the containers did not stop when asked")
  except SystemExit:
    print(subprocess.run([*compose, "logs", "--tail", "40"], cwd=folder, text=True, capture_output=True).stdout)
    raise
  finally:
    subprocess.run([*compose, "down", "--volumes"], cwd=folder, capture_output=True)


entry = ("python", "-P", "-m", "openfurrow.osService.container")


def _status(compose: list[str], folder: Path) -> str:
  return subprocess.run([*compose, "exec", "-T", "web", *entry, "status", "@store"], cwd=folder, text=True, capture_output=True).stdout


def oneContainer() -> None:
  volumes = ["--volume", f"{project}-data:/data", "--volume", f"{project}-backups:/backups"]
  try:
    run("docker", "run", "--rm", "--interactive", *volumes, image, "setup", "--administrator", "ana", input=password + "\n")
    run("docker", "run", "--detach", "--name", f"{project}-one", "--read-only", "--tmpfs", "/tmp", *volumes, "--publish", f"127.0.0.1:{plainPort}:8420", image)
    signIn(f"http://localhost:{plainPort}")
    print("one container on SQLite: signed in")
  finally:
    subprocess.run(["docker", "rm", "--force", f"{project}-one"], capture_output=True)
    subprocess.run(["docker", "volume", "rm", f"{project}-data", f"{project}-backups"], capture_output=True)


def main() -> None:
  run("docker", "build", "--quiet", "--file", str(root / "deploy" / "container" / "Dockerfile"), "--tag", image, str(root))
  size = int(run("docker", "image", "inspect", "--format", "{{.Size}}", image))
  print(f"built the image, {size / 1e6:.0f} MB")
  oneContainer()
  with tempfile.TemporaryDirectory(dir=os.environ.get("OPENFURROW_SMOKE_FOLDER")) as folder:
    os.chmod(folder, 0o755)
    deployment(Path(folder))
  print("container smoke passed")


if __name__ == "__main__":
  sys.exit(main())
