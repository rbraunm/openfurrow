# SPDX-License-Identifier: Apache-2.0
"""Build OpenFurrow's installer for Windows, which brings its own Python: python scripts/windowsInstaller.py [--try]

Needs Windows and Inno Setup 6 (https://jrsoftware.org/isinfo.php). With --try the installer is run for the present user in a folder of
its own, OpenFurrow is opened, used and stopped, installed over itself, and removed again.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import tomllib
import urllib.request
import zipfile
from pathlib import Path

root = Path(__file__).resolve().parent.parent
pythonVersion, pythonDigest = "3.14.11", "52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964"
pythonAddress = f"https://www.python.org/ftp/python/{pythonVersion}/python-{pythonVersion}-embed-amd64.zip"
compilers = [Path(os.environ.get(variable, "C:\\")) / "Inno Setup 6" / "ISCC.exe" for variable in ("ProgramFiles(x86)", "ProgramFiles")]
command = '@"%~dp0python\\python.exe" -P -m openfurrow.cli.main %*\r\n'


def run(*words, **options) -> str:
  done = subprocess.run([str(word) for word in words], text=True, capture_output=True, **options)
  if done.returncode != 0:
    raise SystemExit(f"{' '.join(map(str, words))} failed ({done.returncode}):\n{done.stdout[-3000:]}\n{done.stderr[-3000:]}")
  return done.stdout


def iconOf(pictures: list[Path]) -> bytes:
  """An .ico file of PNG pictures."""
  contents = [picture.read_bytes() for picture in pictures]
  offset, entries = 6 + 16 * len(contents), []
  for content in contents:
    width, height = struct.unpack(">II", content[16:24])
    entries.append(struct.pack("<BBBBHHII", width % 256, height % 256, 0, 0, 1, 32, len(content), offset))
    offset += len(content)
  return struct.pack("<HHH", 0, 1, len(contents)) + b"".join(entries) + b"".join(contents)


def gather(folder: Path, cache: Path) -> None:
  """Everything that is installed, in `folder`."""
  package = cache / pythonAddress.rsplit("/", 1)[1]
  if not package.exists():
    cache.mkdir(parents=True, exist_ok=True)
    package.write_bytes(urllib.request.urlopen(pythonAddress, timeout=120).read())
  if hashlib.sha256(package.read_bytes()).hexdigest() != pythonDigest:
    raise SystemExit(f"{package} is not the Python {pythonVersion} this script knows")
  python = folder / "python"
  with zipfile.ZipFile(package) as archive:
    archive.extractall(python)
  short = "".join(pythonVersion.split(".")[:2])
  (python / f"python{short}._pth").write_text(f"python{short}.zip\n.\nLib\\site-packages\n", encoding="ascii")
  packages = python / "Lib" / "site-packages"
  wheels = cache / "wheels"
  shutil.rmtree(wheels, ignore_errors=True)
  run(sys.executable, "-m", "pip", "wheel", "--quiet", "--no-deps", "--wheel-dir", wheels, root)
  [wheel] = wheels.glob("openfurrow-*.whl")
  run(sys.executable, "-m", "pip", "install", "--quiet", "--target", packages, "--constraint", root / "constraints.txt", "--only-binary", ":all:",
      "--platform", "win_amd64", "--python-version", ".".join(pythonVersion.split(".")[:2]), "--implementation", "cp", f"{wheel}[service,postgresql]")
  shutil.rmtree(packages / "bin", ignore_errors=True)
  for tests in [path for path in packages.rglob("tests") if path.is_dir()]:
    shutil.rmtree(tests)
  run(python / "python.exe", "-m", "compileall", "-q", packages)
  static = root / "openfurrow" / "service" / "static"
  (folder / "openfurrow.ico").write_bytes(iconOf([static / "icon192.png", static / "icon180.png"]))
  shutil.copy(root / "deploy" / "windows" / "start.pyw", folder)
  shutil.copy(root / "LICENSE", folder / "LICENSE.txt")
  (folder / "openfurrow.cmd").write_text(command, encoding="ascii", newline="")


def build(output: Path) -> Path:
  compiler = next((path for path in compilers if path.exists()), None)
  if compiler is None:
    raise SystemExit("Inno Setup 6 is not installed (winget install JRSoftware.InnoSetup)")
  with (root / "pyproject.toml").open("rb") as handle:
    assert tomllib.load(handle)["project"]["name"] == "openfurrow"
  sys.path.insert(0, str(root))
  from openfurrow.version import softwareVersion
  with tempfile.TemporaryDirectory() as folder:
    gather(Path(folder), root / "build" / "windowsInstaller")
    run(compiler, "/Qp", f"/Dversion={softwareVersion}", f"/Dbuild={folder}", f"/Doutput={output}", root / "deploy" / "windows" / "openfurrow.iss")
  return output / f"OpenFurrow-{softwareVersion}-setup.exe"


def tryOut(setup: Path) -> None:
  with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
    place, state = Path(folder) / "program files", Path(folder) / "state"
    environment = dict(os.environ, LOCALAPPDATA=str(state))
    state.mkdir()
    silently = [setup, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/CURRENTUSER", "/NORESTART", "/TASKS=", f"/DIR={place}", f"/LOG={Path(folder) / 'setup.log'}"]
    run(*silently, env=environment)
    store = Path(folder) / "documents" / "trials.db"
    opened = subprocess.Popen([place / "python" / "pythonw.exe", "-P", "-m", "openfurrow.desktop", "--no-page", "--store", store], env=environment)
    try:
      told = state / "OpenFurrow" / "running.json"
      end = time.monotonic() + 90
      while not told.exists():
        if time.monotonic() > end or opened.poll() is not None:
          raise SystemExit(f"OpenFurrow did not open: {(state / 'OpenFurrow' / 'logs' / 'openfurrow-desktop.log').read_text(encoding='utf-8')[-2000:]}")
        time.sleep(0.2)
      port = json.loads(told.read_text(encoding="utf-8"))["port"]
      page = urllib.request.urlopen(f"http://127.0.0.1:{port}/places", timeout=30).read().decode("utf-8")
      if "My trials" not in page:
        raise SystemExit("the first page is not what it should be")
      print(run(place / "openfurrow.cmd", "--version", env=environment).strip())
      run(*silently, env=environment)
      if opened.wait(30) != 0:
        raise SystemExit("installing over a running OpenFurrow did not stop it cleanly")
      run(place / "openfurrow.cmd", "list", store, env=environment)
    finally:
      if opened.poll() is None:
        opened.kill()
    run(place / "unins000.exe", "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", env=environment)
    end = time.monotonic() + 60
    while (place / "python").exists() and time.monotonic() < end:
      time.sleep(0.5)
    if (place / "python").exists() or not store.exists():
      raise SystemExit("uninstalling left the program or took the store")
  print("the installer installs, opens, upgrades and uninstalls")


if __name__ == "__main__":
  parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
  parser.add_argument("--output", type=Path, default=root / "dist")
  parser.add_argument("--try", dest="isTried", action="store_true")
  given = parser.parse_args()
  made = build(given.output.resolve())
  print(f"{made}, {made.stat().st_size / 1e6:.0f} MB")
  if given.isTried:
    tryOut(made)
