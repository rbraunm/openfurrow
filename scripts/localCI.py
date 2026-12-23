# SPDX-License-Identifier: Apache-2.0
"""Run the validation workflow's Linux jobs in containers on this machine: python3 scripts/localCI.py [job ...]"""

from __future__ import annotations

import argparse
import secrets
import subprocess
import sys
import tempfile
import time
from pathlib import Path

root = Path(__file__).resolve().parent.parent
label = "openfurrow-local-ci"

imageRecipe = """
FROM python:{python}-slim
# emmeans and lmerTest are the oracles of the adjusted means and the mixed models; Debian has both built, so
# the testbed checks those numbers where the workflow's own machine, which installs base R alone, cannot.
RUN apt-get update -q && apt-get install -qy --no-install-recommends git r-base-core r-cran-emmeans r-cran-lmertest postgresql-common ca-certificates \
  && /usr/share/postgresql-common/pgdg/apt.postgresql.org.sh -y && apt-get install -qy --no-install-recommends postgresql-client-18 \
  && rm -rf /var/lib/apt/lists/* && useradd --create-home openfurrow
COPY constraints.txt pyproject.toml scripts/lowestConstraints.py /requirements/
RUN python -c "import tomllib; project = tomllib.load(open('/requirements/pyproject.toml', 'rb'))['project']; \
print(chr(10).join(project['dependencies'] + [line for extra in project['optional-dependencies'].values() for line in extra]))" > /requirements/all.txt \
  && python /requirements/lowestConstraints.py /requirements/pyproject.toml > /requirements/lowest.txt \
  && python -m pip install --quiet --root-user-action ignore --constraint {constraints} --requirement /requirements/all.txt setuptools wheel build
COPY --chown=openfurrow . /srv/openfurrow
WORKDIR /srv/openfurrow
RUN python -m pip install --quiet --root-user-action ignore --no-deps --no-build-isolation --editable .
USER openfurrow
"""

systemdRecipe = """
FROM {image}
USER root
RUN apt-get update -q && apt-get install -qy --no-install-recommends systemd systemd-sysv dbus && rm -rf /var/lib/apt/lists/*
STOPSIGNAL SIGRTMIN+3
CMD ["/sbin/init"]
"""

browserRecipe = """
FROM {image}
USER root
RUN python -m pip install --quiet --root-user-action ignore --constraint /requirements/constraints.txt playwright \
  && PLAYWRIGHT_BROWSERS_PATH=/opt/browsers python -m playwright install --with-deps chromium firefox webkit
ENV PLAYWRIGHT_BROWSERS_PATH=/opt/browsers
USER openfurrow
"""

pinned, lowest = "/requirements/constraints.txt", "/requirements/lowest.txt"
suite = "python -m ruff check --select F openfurrow tests scripts && python -m pytest -q --durations=10"
rTests = "OPENFURROW_RSCRIPT=Rscript python -m pytest -q tests/testAnalysisFiles.py tests/testValidation.py && openfurrow validate --with-r"
jobs = {
  "suite-3.13": ("3.13", pinned, suite),
  "suite-3.14": ("3.14", pinned, suite),
  "oldest": ("3.13", lowest, "python -m pytest -q --durations=10"),
  "postgresql-3.13": ("3.13", pinned, "python -m pytest -q --store postgresql --durations=10"),
  "postgresql-3.14": ("3.14", pinned, "python -m pytest -q --store postgresql --durations=10"),
  "r": ("3.14", pinned, rTests),
  "browser": ("3.14", pinned, "python -m pytest tests/testInBrowser.py -q -n0 --in-browser=chromium,firefox,webkit --durations=10"),
  "wheel": ("3.13", pinned, "python scripts/productSmoke.py"),
  "service": ("3.13", pinned, "python -m pytest tests/testServiceInstall.py -q --service-install -n0 -p no:cacheprovider --durations=10"),
  "container": ("3.14", pinned, ""),
  "benchmark-sqlite": ("3.14", pinned, "python scripts/benchmark.py --trials 100"),
  "benchmark-postgresql": ("3.14", pinned, "python scripts/benchmark.py --trials 100 --store \"$OPENFURROW_TEST_POSTGRES\""),
  "profile-postgresql": ("3.14", pinned, "python scripts/benchmark.py --trials 5 --profile --store \"$OPENFURROW_TEST_POSTGRES\""),
}


def docker(*arguments: str, **options) -> subprocess.CompletedProcess:
  return subprocess.run(["docker", *arguments], check=options.pop("check", True), text=True, **options)


def buildImage(name: str, recipeText: str) -> str:
  with tempfile.TemporaryDirectory() as folder:
    recipe = Path(folder) / "Dockerfile"
    recipe.write_text(recipeText, encoding="utf-8")
    (Path(folder) / "Dockerfile.dockerignore").write_text(".git\n.venv\n**/__pycache__\nbuild\ndist\n*.egg-info\n", encoding="utf-8")
    docker("build", "--quiet", "--tag", name, "--file", str(recipe), str(root), stdout=subprocess.DEVNULL)
  return name


def runUnderSystemd(image: str, command: str) -> bool:
  image = buildImage(f"{image}-systemd", systemdRecipe.format(image=image))
  run = f"{label}-{secrets.token_hex(4)}"
  docker("run", "--detach", "--name", run, "--privileged", "--cgroupns", "private", "--tmpfs", "/run", image, stdout=subprocess.DEVNULL)
  try:
    docker("exec", run, "sh", "-c", "until systemctl is-system-running 2>/dev/null | grep -Eq 'running|degraded'; do sleep 1; done", timeout=60)
    return docker("exec", run, "sh", "-c", command, check=False).returncode == 0
  finally:
    docker("rm", "--force", "--volumes", run, check=False, stdout=subprocess.DEVNULL)


def runOnPostgreSQL(image: str, command: str) -> bool:
  run, password = f"{label}-{secrets.token_hex(4)}", secrets.token_hex(16)
  docker("network", "create", run, stdout=subprocess.DEVNULL)
  try:
    docker("run", "--detach", "--name", run, "--network", run, "--env", "POSTGRES_USER=openfurrow", "--env", f"POSTGRES_PASSWORD={password}",
           "--env", "POSTGRES_DB=openfurrow", "postgres:18", stdout=subprocess.DEVNULL)
    waited = 0
    while docker("exec", run, "pg_isready", "--host", "127.0.0.1", "--username", "openfurrow", check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode:
      if waited == 60:
        raise SystemExit("PostgreSQL did not start within a minute")
      waited += 1
      time.sleep(1)
    address = f"OPENFURROW_TEST_POSTGRES=postgresql+pg8000://openfurrow:{password}@{run}:5432/openfurrow"
    return docker("run", "--rm", "--init", "--network", run, "--env", address, image, "sh", "-c", command, check=False).returncode == 0
  finally:
    docker("rm", "--force", "--volumes", run, check=False, stdout=subprocess.DEVNULL)
    docker("network", "rm", run, check=False, stdout=subprocess.DEVNULL)


def runJob(job: str) -> bool:
  if job == "container":
    return subprocess.run([sys.executable, str(root / "scripts" / "containerSmoke.py")]).returncode == 0
  python, constraints, command = jobs[job]
  image = buildImage(f"{label}:{python}{'-lowest' if constraints == lowest else ''}", imageRecipe.format(python=python, constraints=constraints))
  if job == "service":
    return runUnderSystemd(image, command)
  if job == "browser":
    image = buildImage(f"{image}-browsers", browserRecipe.format(image=image))
  if job.startswith("postgresql") or job.endswith("-postgresql"):
    return runOnPostgreSQL(image, command)
  return docker("run", "--rm", "--init", image, "sh", "-c", command, check=False).returncode == 0


def main() -> None:
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("jobs", nargs="*", metavar="job", help=f"any of {', '.join(jobs)}; all of them when none is named")
  chosen = parser.parse_args().jobs or list(jobs)
  unknown = [job for job in chosen if job not in jobs]
  if unknown:
    parser.error(f"no job {', '.join(unknown)}; there are {', '.join(jobs)}")
  results = {}
  for job in chosen:
    print(f"== {job}", flush=True)
    started = time.monotonic()
    results[job] = runJob(job)
    print(f"== {job}: {'passed' if results[job] else 'FAILED'} after {time.monotonic() - started:.0f} s", flush=True)
  print("\n".join(f"{'passed' if passed else 'FAILED'}  {job}" for job, passed in results.items()))
  sys.exit(0 if all(results.values()) else 1)


if __name__ == "__main__":
  main()
