# CLAUDE.md -- OpenFurrow

Open, reproducible, auditable management of agricultural trials: field, greenhouse and
efficacy research. The target is a university running real trials on it. Read
`CONTRIBUTING.md` for setup, validation and the oracles.

## Where work is tracked
Everything planned, found, decided or researched is an issue in Jira, project **OF**. The
repository holds no roadmap, worklist or decision records: the code, its tests and the
README say what exists. A leftover becomes an issue before the work is called done; a design
decision with a rejected alternative becomes an issue under the epic "Design decisions".

## Rules of this project
- **Greenfield.** No users and no published API or schema yet: change signatures and the
  schema freely, update every call site, keep no old shape beside the new. This ends with the
  first pilot (a store must then be upgraded, never refused).
- **Reproducible.** The layout is recorded with the trial and covered by its content hash;
  one the tool generated comes from its recorded seed by a procedure specified in the code.
  Every result carries its method, versions, input hash and settings.
- **Never an unvalidated number.** Every reported statistic is checked against a published
  table or an independent implementation, and the test names the source.
- **Own the core math.** Computation is native (numpy). statsmodels, scipy and R validate in
  the tests and are never a runtime dependency. No GPL code in the product.
- **Open, portable storage.** One schema on SQLite and PostgreSQL. CSV, spreadsheets and JSON
  are exchange formats. A database and its JSON export agree on the content hash.
- **Fail loud.** Invalid data is refused where it enters. A missing plot is refused unless the
  setting `analysis.missingPlots` says how to analyse it, and the report says what was done.
- **Policies are settings.** How missing plots are handled, what may be edited and when, how
  long data is kept: set per server, place or trial, never fixed in code.
- **Match the field.** The report follows ARM's AOV Means Table; the trial record follows EPPO
  PP 1/181; imports follow Field Book and BrAPI. Scientific notation (pH, EPPO and BBCH codes,
  units) keeps its own spelling.
- **Every surface goes through `Workspace`.** The command line, the API and the web pages never
  reach the store or the analysis themselves; permissions and the audit log live there.
- **Localized.** No user-facing string in code: every one is in the catalogs of all five
  locales. Stored data, exchange and the hash are locale-neutral. Pages mirror for
  right-to-left languages, work without JavaScript, on a phone, and offline.

## Environment
Python 3.13 or newer; CI tests 3.13 and 3.14 on Linux and Windows. On Ubuntu run
`bash scripts/bootstrap.sh`; on Windows the three commands in `CONTRIBUTING.md`. A new
dependency goes in `pyproject.toml` and `constraints.txt`.

Host-specific notes live in `CLAUDE.local.md` (gitignored).
