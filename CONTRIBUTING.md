# Contributing to OpenFurrow

How to set up, test and validate a change. Work is tracked in Jira, project OF; the rules of
the project are in `CLAUDE.md`.

## Setup

OpenFurrow needs Python 3.13 or newer. On Ubuntu, bootstrap the environment before
anything else:

```bash
bash scripts/bootstrap.sh
source .venv/bin/activate
pytest
```

The script installs Python 3.13 if it is missing, creates `.venv`, and installs the project
editable with its test extras. It is idempotent. New system-level dependencies belong in
that script, and new Python dependencies in `pyproject.toml`.

On Windows, with Python 3.13 or newer installed, from the repository root in PowerShell:

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install --constraint constraints.txt --editable ".[test,service]"
.venv\Scripts\python -m pytest
```

### Pinned versions

`pyproject.toml` states what the library accepts, with lower bounds only. `constraints.txt`
states what was tested: the exact version of every dependency of the test and service
extras, and of the build backend. The bootstrap script, the validation workflow and the
product smoke all install with it, so a validation run can be repeated. Outside the
bootstrap script the same install is:

```bash
python -m pip install --constraint constraints.txt --editable ".[test,service]"
```

To move the pins, install without the file, run the suite and `scripts/productSmoke.py`,
write the versions that passed (`python -m pip freeze --exclude-editable`, plus the
setuptools the build used), and let the workflow confirm them on every platform. A
pre-release is never pinned when a release satisfies the requirement.

The `latest` workflow (`.github/workflows/latest.yml`), started by hand, runs the suite on Linux
and Windows with Python 3.13 and 3.14 against the newest releases, without
`constraints.txt`, and records what it installed. It does not gate `main`: a red run there
says a new release breaks the project, and is the cue to fix the code or hold the pin.

The lower bounds follow the Scientific Python community's SPEC 0: a core dependency's
release is supported for two years, a Python release for three, so a bound is the release
that is two years old (or the first that runs on the oldest supported Python, when that is
later). The validation workflow's `oldest` job proves them: `scripts/lowestConstraints.py`
pins every direct dependency to its bound, and the suite runs on that install with the
oldest supported Python. Raise a bound when its release passes two years, and whenever the
code starts to need something newer; the job fails until the bound says so.

## Validation: every change is tested on Linux and Windows

Work is tested locally. On the machine you develop on:

```bash
python -m ruff check --select F openfurrow tests scripts
python -m pytest
python scripts/productSmoke.py
```

`productSmoke.py` builds the source distribution and the wheel, installs the wheel into a
clean environment, and runs the worked example and the service from there. On any Linux
machine with Docker, `scripts/localCI.py` runs the Linux jobs of the workflow in containers:
the suite on Python 3.13 and 3.14, on the oldest allowed versions and on PostgreSQL, the
tests that use R, the pages in three browsers, the wheel, the services under systemd, and the
container image with its deployment.
Name jobs to run only those:

```bash
python3 scripts/localCI.py oldest postgresql-3.14
```

A pull request into `main` runs the `validate` workflow (`.github/workflows/validate.yml`)
on Linux, Windows and macOS. `main` accepts it only when the workflow's `validated` check
has passed, and that rule has no bypass. Pushes to `claude` run nothing: the runners'
minutes are for merges.

The suite runs on every processor core (pytest-xdist, `-n auto` in `pyproject.toml`), so
each test must stand alone: its own store and files, no shared state, no fixed port. Add
`-n0` to run in one process, for a single test or a debugger. The workflow caches the
packages it installs, keyed on `constraints.txt` and `pyproject.toml`.

### Real browsers

The pages of the field work, their speed on a slowed-down phone, the WCAG 2.1 AA rules (axe)
and the sizes of what is tapped are tested in the browsers Playwright installs. The tests
fetch axe once and check it against its known content; `OPENFURROW_AXE` names a copy to use
instead:

```bash
python -m pip install --constraint constraints.txt --editable ".[test,service,browser]"
python -m playwright install chromium firefox webkit
python -m pytest tests/testInBrowser.py -n0 --in-browser=chromium,firefox,webkit
```

### Real services

`openfurrow service install` is tested up to the service manager by the
suite on every platform. The tests that go through it are behind an option, because they
need an elevated shell and change the machine: they install both services of a throwaway
store under a random suffix, start them, use them, kill one and wait for the service
manager to start it again, stop them, uninstall them and check that nothing is left; a
finalizer uninstalls whatever a failed assertion leaves. The workflow's `service` job runs
them on Windows, Linux (systemd) and macOS (launchd). In an elevated shell (PowerShell
"as administrator"; with `sudo` elsewhere, where OpenFurrow must also be installed outside
your home directory):

```bash
python -m pytest tests/testServiceInstall.py --service-install -n0
```

### Measuring, not testing

Two scripts measure instead of asserting; neither is part of the suite, because a figure that
depends on the machine is no pass or fail.

```bash
python scripts/benchmark.py --trials 300        # the loop and the pages on a store of many trials
python scripts/loadTest.py http://127.0.0.1:8420 --trial LFW-2026 --report LFW-2025 --raters 30
```

`benchmark.py` builds a store and times the writes, the analyses and the pages; `--profile`
also says where the time of the two slowest writes goes. `loadTest.py` needs a store already
being served without sign-in, and reports what the raters and the readers waited, what failed,
and what met a value somebody else had changed. Run either before and after a change that is
meant to make something faster, and put the two numbers in the issue.

### The testbed: PostgreSQL and the other fixtures

The store runs on SQLite and on PostgreSQL, and the suite runs on either: `--store
postgresql` puts every test's store in a fresh database on the server named by
`OPENFURROW_TEST_POSTGRES` (a `postgresql+pg8000://` URL of a role that may create
databases), and fails at once if it is not set. The fixtures are defined once, in
`testbed/compose.yaml`, with every password from the environment:

- **The workflow** starts them for one run and throws them away (the `postgresql` job).
- **For development**, any Debian or Ubuntu host with root keeps them running:
  `sudo sh testbed/setupHost.sh <directory holding compose.yaml>` installs Docker if needed,
  makes the password once (in `testbed.env` beside the file, root only) and starts every
  service; run it again to reprovision, with `--fresh` to throw the data away too.

```bash
OPENFURROW_TEST_POSTGRES=postgresql+pg8000://openfurrow:<password>@<host>:5432/openfurrow python -m pytest --store postgresql
```

The identity providers (Keycloak for OpenID Connect and SAML, a Samba Active Directory for
LDAP) are [Carnelian](https://github.com/rbraunm/carnelian)'s testbed: its
`testbed/README.md` says how to prepare and start them. The sign-in tests run against them when given the
`testbed.json` it writes, and the directory tests also with `--directory`; the workflow's
`providers` job does that for one run, at the tag of the Carnelian release installed.

```bash
python -m pytest tests/testProviders.py "--testbed=<carnelian>/testbed/generated/testbed.json" --directory
```

Trusted workloads are tested with tokens signed by the suite's own stand-in
issuer (`tests/openIDConnectStandIn.py`), on every platform. One test needs a token only a
running GitHub Actions job can ask for: the `providers` job asks for its own, puts it in
`OPENFURROW_GITHUB_TOKEN`, and presents it to the API; anywhere else that test is skipped.

## Oracles: every reported number is validated

OpenFurrow never presents an unvalidated statistic as a fact. Each analysis result is
checked against at least one oracle and carries its method, library versions, and
validation status. The oracles, strongest first:

- **Published tables** -- an ANOVA table from the literature, independent of any software,
  and the strongest anchor. The primary anchor is the Yates oats RCBD (see the registry).
- **statsmodels** -- an independent implementation, used as a cross-check oracle and a
  test-only dependency. It validates; it is never part of the runtime analysis path.
- **scipy** and **openpyxl** -- test-only cross-checks for the assumption tests and Dunnett's
  distribution (scipy), and for the native `.xlsx` reader (openpyxl).
- **agricolae** (R) -- a reference for mean-separation behavior (Fisher's Protected LSD,
  alpha 0.05) and for the partition of a treatment by its environments, consulted for parity,
  not vendored.
- **emmeans, lmerTest, lme4 and pbkrtest** (R) -- the adjusted means of an unbalanced,
  incomplete or spatially adjusted design, a mean's own confidence interval, the mixed models,
  and Kenward and Roger's correction.

`VALIDATION.md` names every oracle, what each one checks, and which comparisons run in the suite
as against those whose figures come from a run made once (drc, minpack.lm, MASS, car, ExpDes);
it is written by `openfurrow validate`, never by hand.

Where an oracle is an R package, the test stands aside when that R has not got it, so the suite
still runs on a machine with base R or with none. That means a package the workflow does not
install is checked by hand: the testbed's image carries emmeans and lmerTest, which Debian has
built, and it is run before anything lands; agricolae has no Debian package and is installed with
`install.packages` where it is used.

A result that matches no oracle is not trustworthy: the self-authored computation must
agree with an oracle within a documented tolerance.

## Test data: referenced by provenance, never vendored

`tests/fixtures/README.md` names the source, the citation, the licence and the known answer of
every dataset the suite uses. Third-party files are not committed: a fixture is transcribed or
exported from its cited source, and material from agridat (MIT) cites both agridat and the
original publication. A new dataset gets its entry there before a test uses it.

## Comments and documents

Code carries almost no comments: one survives only when it records a reason the code cannot
show and that someone would break the code without knowing. A docstring is one line, or none
when it would restate the name. One commit per logical checkpoint, listing what changed; work
lands on `claude` and reaches `main` by pull request once `validated` has passed.
