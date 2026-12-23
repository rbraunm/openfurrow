# OpenFurrow

Open, reproducible management for agricultural trials — field, greenhouse, and efficacy research — built as a portable, auditable alternative to the Excel/Access-and-spreadsheet workflows these studies usually run on.

Every result carries its provenance: a trial is described by a package plus its observations, the analysis is computed natively and validated against published tables, and the whole trial hashes to a stable content hash so a report can always be traced back to the exact inputs that produced it. The system of record is a single SQLite file you own and can move; a trial exports losslessly to JSON and CSV.

## Status

Before its first release, and looking for a first university pilot. What works today, in the browser, from the command line and through an HTTP API:

- **Designs:** randomized complete blocks, completely randomized, Latin squares, alpha-lattices, lattice squares (rows and columns in each replication), partially replicated designs (p-rep), augmented designs, split plots, strip plots, factorials of two to four factors, spatially balanced blocks, untreated checks beside the plots, and any layout made elsewhere, kept as planted.
- **Field work:** what every open trial is waiting for on one page, with the day worked out from the application it is timed from, and the same as a calendar to subscribe to (iCalendar).
- **Analysis:** the ANOVA table with means, CV and letters; Fisher's LSD (protected or not), Tukey's HSD, Duncan, Student-Newman-Keuls, Waller-Duncan, Dunnett against the check; planned contrasts with their intervals; ratings over time and the area under their curve; blocks and whole plots as random effects (REML); comparisons by ranks (Friedman, Kruskal-Wallis); counts by generalized linear models; dose-response curves with ED50; quantal bioassay by probit or logit, with the rate at which a share responds and its interval by Fieller's theorem; correlations between assessments; a trial adjusted for where its plots stood, by nearest neighbours (Papadakis), by a trend along and across the rows, or by an error fitted as correlated both ways (AR1 by AR1, REML, with Kenward and Roger's correction); box plots, and the field shaded by its values; the replications a new trial needs; transformations, percent control, subsamples, yields worked out from plot weight, area and moisture, formulas over assessments, missing plots, assumption checks, several trials together, with each treatment's stability variance, its rank-sum of yield and stability, and the AMMI biplot of the interaction; each treatment mean's own confidence interval where a trial asks for it. Computed natively and checked against published tables, statsmodels and R ([VALIDATION.md](VALIDATION.md)). Rates and measures beside their equivalent in the other system of units.
- **In the field:** typing a whole assessment block by block; rating on a phone, plot after plot, with or without a connection; a button for each score, with a picture of what that score looks like where the trial has one; several ratings at one stop; a day of the calendar as a value, with a button for today; a count that goes up and down with a tap; the facts about the plot the person picks; a lock on the phone's own values, for any, for empty plots only, or for none; a sample's label or a bag's number written or scanned into a value; photographs and sound recordings, played back where they are kept; plot labels whose code opens the plot; plot signs and a tour list for a field day; an invitation by link.
- **The trial record:** treatments and product lines, applications, targets, planting, soil, weather, ratings and assessments, after EPPO PP 1/181; a trial run blind, whose rater is shown no plot's treatment on any page, file or interface; protocols, a product catalog, a crop's trait dictionary as Crop Ontology publishes it, which a trial's ratings are picked from, lists of the words a field may hold so that two trials say the same thing the same way, batches of each substance with what they were determined to be, instruments with their calibration and maintenance records, deviations, attachments; samples taken from a plot, the consignment that carried them to a laboratory, and the results read back from the file it returned, written onto the plots the samples came from -- a laboratory that reports after the field work has ended is still recorded, and a trial whose laboratory has not reported is not closed by accident.
- **Under Good Laboratory Practice (40 CFR 160):** a reason for every change of a value; the study director's approval of the protocol, of every change to it and of the final report, each bound to the exact text it approved; an archive with an archivist of its own and the index an inspector is handed; batches of each test, control and reference substance with what a laboratory determined them to be, where every amount went, and the mixtures made from them; a quality assurance unit that inspects but never enters a value, with its master schedule and the statement its inspections put in the report; and a qualification of the installation the facility runs on its own machine and keeps ([QUALIFICATION.md](QUALIFICATION.md)).
- **Reports:** on the page, in print, as a Word file, on Letter or A4; the sections a department wants, and no analysis of what is recorded only as a circumstance; data and programs for R, SAS and Excel; Field Book files both ways. BrAPI 2.1, pictures of a plot among them. A dataset to publish, with its tables documented, its methods written out and a checksum of every file, deposited with a repository that gives it a DOI (Zenodo's API, and its sandbox for a trial run).
- **Running it for a group:** SQLite or PostgreSQL, accounts and roles, sign-in through OpenID Connect, SAML federations and LDAP, SCIM provisioning, an audit log, retention rules, backups, operating-system services or containers.

English is reviewed; Spanish, French and Arabic (right to left) are marked machine drafts.

## Install

**On your own Windows computer:** run `OpenFurrow-<version>-setup.exe` from the releases page. It needs no administrator and no
Python, and adds OpenFurrow to the Start menu. Your trials are in the folder `OpenFurrow` of your documents, with a copy of each of
the last days you used it. (There is no release yet: `python scripts/windowsInstaller.py` builds the file.)

To rate on your phone, press *Rate on your phone* on the trial's page and scan the code. The phone then reaches that trial's field
page and nothing else, over the Wi-Fi both are on or the computer's own mobile hotspot, until the day the link ends (port 8440 to
8449, plain HTTP, a secret in the link). It goes on out of reach and hands the values over when it is back. Windows asks once whether
OpenFurrow's Python may be reached from the network; an administrator can allow it beforehand:

```powershell
New-NetFirewallRule -DisplayName "OpenFurrow field page" -Direction Inbound -Protocol TCP -LocalPort 8440-8449 -Program "$env:LOCALAPPDATA\Programs\OpenFurrow\python\pythonw.exe" -Action Allow
```

For what an IT, security or purchasing office asks, see [INSTITUTIONS.md](INSTITUTIONS.md).

**For a group, in containers:** see [deploy/container](deploy/container/README.md).

**With Python 3.13 or newer**, on any system, from a clone of this repository:

```bash
pip install ".[service]"   # the openfurrow command, the web interface and the HTTP API
openfurrow desktop         # opens it for yourself, as the Windows menu entry does
```

Add `--constraint constraints.txt` for exactly the versions the project is validated with.

**To look around first**, press *Add the demonstration trials* on the empty first page: two lettuce trials with invented numbers.
[examples/lettuceFusarium](examples/lettuceFusarium/README.md) walks through them in ten minutes.

## The loop on the command line

```bash
openfurrow init trials.db                        # create the store
openfurrow place add trials.db station "Research station"           # organization
openfurrow place add trials.db station/fungicides "Fungicides"      # project
openfurrow place add trials.db station/fungicides/wheat "Wheat"     # study
openfurrow add trials.db trial.json --place station/fungicides/wheat  # add a validated trial package
openfurrow randomize trials.db MY-TRIAL          # the field plan: plot -> block, treatment
openfurrow import trials.db MY-TRIAL data.csv    # import observations from CSV
openfurrow report trials.db MY-TRIAL             # the AOV Means Table
openfurrow export trials.db MY-TRIAL --json trial.json --csv obs.csv
openfurrow verify trials.db MY-TRIAL             # round-trip reproducibility check
```

A trial that already has its layout -- made by hand or in another tool, perhaps already
in the ground -- comes in whole with `import-json`: a trial document whose package says
`"randomizationMethod": "imported"` and whose `layout` lists each plot with its block,
position and treatment. Its plot numbers and assignments are kept exactly as supplied.

Other commands: `list`, `info` (design, transforms, and content hash), `delete`,
`import-json` (import a trial document into the store), `sample` (what was taken from a plot, the
laboratory it went to and the result that came back), and `serve` (below). The analysis settings
(significance level, mean-comparison test, missing plots) are set for the server, for a place or for
a trial, on the settings pages or with `openfurrow setting`; the defaults are ARM's conventional
alpha 0.05 and protected LSD.

## What is kept, and for how long

Every file an import reads is kept with the trial exactly as it came, with the columns as
they were mapped, outside the trial's content hash. It can be read back
byte for byte, and travels with the trial in a bundle: the JSON document unchanged, the
files, the value history, holds, closed date, kept analyses and analysis settings beside it, in one zip archive.

```bash
openfurrow received list trials.db MY-TRIAL                  # each file, its SHA-256, mapping and counts
openfurrow received download trials.db MY-TRIAL 1 data.csv   # the bytes as received
openfurrow export trials.db MY-TRIAL --bundle trial.zip
openfurrow import-bundle other.db trial.zip --place station/fungicides/wheat
```

A trial also moves through the API: `openfurrow send`, `openfurrow fetch` and
`openfurrow merge`, each checked by the content hash, and the same three on the trial's own
page (Send or fetch this trial), where the other server's address and a token are typed and
the token is never kept. A merge brings in only the values and deviations this store
lacks: a plot both stores have a value for, and a deviation one of them withdrew, are listed
as disagreements and nothing is overwritten. With no network, the merge reads a bundle carried
on a stick.

What leaves a store, and when, is said by a retention rule for each storage area. Trial
records, received files and the audit log are kept until someone decides otherwise; expired
sessions and tokens leave after 30 days and the records of finished task runs after 90,
unless their rules say `keep`. A rule is a setting, `keep`, `keepFor:<period>` or
`keepUntilClosed:<period>`, with a period such as `P90D`, `P18M` or `P5Y`:

```bash
openfurrow retention status trials.db                        # each area's count, bytes and rule; the holds
openfurrow setting set trials.db server retention.receivedFiles keepUntilClosed:P5Y
openfurrow close trials.db MY-TRIAL 2026-10-31               # the day retention counts from
openfurrow retention hold trials.db MY-TRIAL "Dispute over plot 7"   # nothing of it is pruned or deleted
openfurrow retention preview trials.db                       # exactly what pruning now would remove
openfurrow retention prune trials.db
```

Pruning also runs every day as a scheduled task, when the scheduler (below) is running, and
records what went in the audit log. The web interface has the same in its administration
area (Retention, with the rules under Settings) and on each trial's page.

A closed trial can be put in the archive, which is what a study under Good Laboratory
Practice is held in: the record stops changing, the trial is neither pruned nor deleted nor
reopened, and only a holder of `manageArchive` -- the built-in role `archivist` -- puts a
trial in or takes one out, saying why. Where the raw data and the final report are held is
recorded with it, and what leaves the archive is recorded until it comes back. The index at
`/archive`, also a spreadsheet, is the one an inspector is handed: every archived trial with
its study director, its days, where it is held, and what is held with it.

```bash
openfurrow archive trials.db MY-TRIAL "Cabinet 3, shelf B" --report "Cabinet 3, folder 11"
openfurrow archive-index trials.db                           # one line per archived trial
openfurrow unarchive trials.db MY-TRIAL "A correction the study director asked for"
openfurrow batch list trials.db                              # every lot with what it was determined to be
openfurrow batch movement trials.db received.json            # an amount received, given out or held back
openfurrow instrument list trials.db                         # what measured a trial, and when it is due again
openfurrow inspection schedule trials.db                     # the master schedule, by test substance
```

`openfurrow qualify <store>` qualifies the installation: it records what is installed (the
version, the schema, the store, Python, the machine, and a digest over every installed file),
holds the files against the installer's own record where there is one and against the last
qualification's digest, checks that every required package is installed within its requirement
and that every language answers for every message, computes the published figures again, writes
a trial out and reads it back to the same content hash, and takes the installation's health.
Every run is kept in the store and can be handed over as a document; Administration >
Qualification runs one and shows them. [QUALIFICATION.md](QUALIFICATION.md) is the validation
package around it: what the system is for, what it is built of, what shows that it does what it
says, how a change is controlled, and what a facility records with each release.

The quality assurance unit has a master schedule of every study, indexed by the substance it
tests, with the system it runs on, what it asks, when its work began, where it stands, who
pays for it and who directs it, at `/master-schedule` and as a spreadsheet. Its inspections
are recorded against the trial and the phase they looked at, with what was found, whether the
study departed from its protocol without authorization, and the days that was reported to
management and to the study director; the report then carries the statement those inspections
make. A holder of `inspectQuality` -- the built-in role `qualityAssurance` -- records them,
and an account that may enter a trial's values may not inspect it.

What a study uses is a batch, not just a product: each carries the lot its label does, what a
laboratory determined it to be (strength, purity, composition, and until when it is stable),
where every amount of it went, and what mixtures made from it were found to be -- how evenly
they were mixed, how strong they were and how long they held. An application records the
batches its mixture was made from, the report names each of them with what it was determined
to be, and a trial whose work ran over four weeks says which batches no reserve sample is
recorded for.

### Backups, upgrades and state

```bash
openfurrow backup trials.db                      # a checked copy while the store is in use, with its SHA-256
openfurrow restore backups/openfurrow-20261201T021500Z.db restored.db
openfurrow upgrade trials.db                     # after installing a new OpenFurrow: backs up, then brings the store along
openfurrow status trials.db                      # exit code 0, 1 (a warning) or 2 (something failed)
```

A scheduled task of the kind `backup` does the first every night and keeps the newest fourteen. A PostgreSQL store is
backed up with PostgreSQL's own `pg_dump`. A monitor can ask the web server for `/health` (it runs) and `/ready` (it can serve).

### Taking the data to R, SAS or Excel

```bash
openfurrow export trials.db MY-TRIAL --analysis trial-files.zip   # plots.csv, its columns explained, analysis.R, analysis.sas
openfurrow export trials.db MY-TRIAL --xlsx trial.xlsx
```

The R script computes the same analysis of variance from `plots.csv`; the tests run it in R for every design and compare each
row. The SAS program is written the same way but has not been run by the project.

### BrAPI, for Field Book and other programs

The web server answers [BrAPI](https://brapi.org) 2.1 at `/brapi/v2`: programs (the places of the hierarchy), trials (the
trials of one protocol), studies (single trials), locations, germplasm, seasons, variables (assessments), observation units
(plots, and subsamples as units of their own) and observations to read, observations to write. A client signs in with an API
token from the page of its user's account and sees and does what that user may. `/brapi/v2/serverinfo` lists the calls.

A new observation never replaces a value the plot already has, a changed one goes through the trial's rules for changes, and
a request is saved whole for each trial or not at all. Studies are not written: BrAPI has no words for a design and its randomization. A client announces a picture of a plot with `POST /images`, sends its bytes with `PUT /images/{id}/imagecontent`, and they are kept as an attachment of that plot.

### Whether the numbers are right

`openfurrow validate` computes eleven published analyses on your machine and compares every figure with the printed one;
`--with-r` computes them in R as well. [VALIDATION.md](VALIDATION.md) is what it finds.

### Analyses that are kept

A report is computed anew from the record each time. An analysis that somebody will cite is kept: the trial's record, the
settings, the software and every figure, under a number and a hash of its own, whatever happens to the trial afterwards.

```bash
openfurrow analysis keep trials.db MY-TRIAL --note "Annual report 2026"
openfurrow analysis reproduce trials.db MY-TRIAL 1    # computes it again from what was kept, and compares every figure
openfurrow analysis publish trials.db MY-TRIAL 1
```

## The web interface

```bash
openfurrow serve trials.db     # then open http://127.0.0.1:8420
```

The same loop with a face: browse trials, add one from a package, see the randomized
field layout as a plot map, import observations (OpenFurrow CSV or a Field Book export),
take away the files that load the trial into Field Book, read the AOV Means Table in the
browser, and run the reproducibility check. Everything is
served locally with no external assets, so it works offline, and the report renders in
any shipped locale. The same process exposes a JSON API under `/api/v1` for scripting: the page `/api-guide` lists its
calls, and `/api/v1/openapi.json` describes them to machines (OpenAPI 3.1).

It answers on this machine only. Without sign-in (the default) a store is **not served to a network**: everyone who
reached it could change everything. For a group:

1. Make it ready: `openfurrow setup trials.db --administrator ana` makes the administrator's account, switches on sign-in by
   accounts, and has the scheduler back the store up every night.
2. Say in the config file how it is reached, and serve with it (`serve --config`, or `service install --config`):

```yaml
service:
  host: 0.0.0.0
  port: 443
  publicAddress: https://trials.example.edu   # what people open; behind a reverse proxy too
  tls:
    enabled: true
    certificateFile: /etc/openfurrow/server.pem   # read again whenever it changes, so a renewal needs no restart
    privateKeyFile: /etc/openfurrow/server.key
  trustedProxies: []                            # proxies whose X-Forwarded-For is believed
```

Behind a reverse proxy that ends HTTPS, leave `tls` out, keep the service on 127.0.0.1 and set `publicAddress`. Five wrong
passwords for a name make the next try wait a quarter of an hour. API tokens expire (`identity.longestTokenDays`, a year at most
unless the server says otherwise), and a changed password ends the account's other sessions.

The **Administration** area, linked from the top of every page for whoever may use part of
it, manages what the command line does: accounts, groups, roles and who holds them where,
settings at the server, a place or a trial with where each value comes from, the sign-in
mode, identity providers, trusted workload rules, scheduled tasks, retention and the audit
log. It works without JavaScript and on a phone, and a refusal is a page that says which
permission is missing and where.

In containers, with PostgreSQL and HTTPS, see [deploy/container](deploy/container/README.md).

### The scheduler

Work on a schedule -- reading a research federation's list of institutions every six
hours, pruning by the retention rules every day -- is done by the scheduler, a second
process run beside the web server on the same store:

```bash
openfurrow scheduler trials.db     # Ctrl+C stops it; running tasks finish or are recorded stopped
openfurrow task list trials.db     # the tasks, their schedules, next and last runs
openfurrow task run trials.db federationRefresh-edugain    # run one now
```

Without it nothing scheduled happens; the web interface's Tasks page says when it last
checked in, and is where a task is added, changed, run at once or deleted. Schedules are
five-field cron expressions read in the setting `tasks.timeZone` (UTC by default).

### Running as a service

On a machine that serves a store all the time, the web server and the scheduler are
installed as services of the operating system: Windows services, systemd units on Linux,
launchd daemons on macOS. They start with the machine and are started again if they fail.
In an elevated shell (an administrator's on Windows, `sudo` elsewhere):

```bash
openfurrow service install /srv/openfurrow/trials.db   # on Windows, say, C:\OpenFurrow\trials.db
openfurrow service start
openfurrow service status      # each service's state, and when the scheduler last checked in
openfurrow service stop
openfurrow service uninstall   # the store, its logs and the environment file stay
```

- **The store** lives in a folder of its own, because the services are given that folder.
  On Windows they run as LocalService and the folder is given to the two services alone
  (`NT SERVICE\openfurrow-web`, `NT SERVICE\openfurrow-scheduler`); on Linux they run as
  the account `openfurrow` and on macOS as `_openfurrow`, made by the install and removed
  with it. On Linux the folder cannot be in a home directory or in `/tmp`, which a service
  does not see; `/srv` and `/var/lib` are the usual places.
- **The logs** are in `logs` beside the store (`--logs` puts them elsewhere): one file for
  each service, a new one each UTC day, 90 days kept. They name routes and outcomes,
  never a person, an address or what was typed.
- **The environment file**, `--environment-file`, holds what the services take from their
  environment, such as identity providers' secrets, as `NAME=value` lines; put a value
  with a quote or a backslash in single quotes. The install closes the file to everyone
  but administrators and the services. A PostgreSQL store's URL goes in it too, as
  `OPENFURROW_STORE`, with `--logs` naming a folder for the logs.
- **The address** is `--host` and `--port`, 127.0.0.1:8420 unless given; HTTPS, the public address and the
  limits come from the file named with `--config`.
- **A second deployment** on the same machine takes `--suffix`: `--suffix pilot` makes
  `openfurrow-web-pilot` and `openfurrow-scheduler-pilot`, and every other `service`
  command then takes the same suffix.

Python and OpenFurrow must be installed where a service can read them: for all users on
Windows, outside home directories on Linux. The install refuses, saying why, when they
are not. The store's folder is closed to everyone but administrators and the services, so run
`openfurrow` commands on a served store from an elevated shell.

### When people leave

One account answers for each trial: whoever added it, until it is handed over on the trial's page, on the account's page for all of a
person's trials at once, or with `openfurrow hand-over`. What was recorded stays under the names it was recorded under. The setting
`audit.reads` also keeps who read a trial and who took data out of it, once a day for each part.

### From your own computer to the department's server

`openfurrow send trials.db MY-TRIAL https://trials.example.edu --place station/fungicides/wheat` sends a trial with its files, history and kept
analyses, and `openfurrow fetch` brings one back. The content hash proves that it arrived as it left. A trial that the other side has
already, but different, is refused: nothing is merged and nothing is written over.

`openfurrow merge trials.db MY-TRIAL https://trials.example.edu` brings in the values of the same trial from the server's store where two people
rated different plots. Only values this store lacks are added, each marked as merged and saying where it came from; a plot both have a value for is
left as it is and named, so that whoever runs the merge decides. The two must agree on the treatments, the design, the layout and what is rated. With `--bundle` it reads a bundle carried on a stick instead of a server.

### Calling the API from a GitHub Actions job

With sign-in by accounts (the setting `identity.signInMode`), a script calls the API with
an account's API token. A CI job needs no stored secret: it proves what it is with the
token its platform signs for it, and acts with the roles given to the rule that trusts it. On the server, once:

```bash
openfurrow setting set trials.db server identity.workloadAudience https://trials.example.org
openfurrow workload add trials.db nightly-weather githubActions repository_id=123456789 ref=refs/heads/main
openfurrow role assign trials.db analyst place:station/fungicides/wheat2025 --workload nightly-weather
```

`repository_id` is the repository's number (`gh api repos/<owner>/<name> --jq .id`), which
stays its own through a rename; a rule that names only the repository's name is refused.
In the workflow, the job asks GitHub for a token for the server's audience and sends it:

```yaml
permissions:
  contents: read
  id-token: write
steps:
  - run: |
      token=$(curl --fail --silent --show-error -H "Authorization: bearer $ACTIONS_ID_TOKEN_REQUEST_TOKEN" \
        "$ACTIONS_ID_TOKEN_REQUEST_URL&audience=https://trials.example.org" | jq -r .value)
      curl --fail --silent --show-error -H "Authorization: Bearer $token" --data-binary @observations.csv \
        https://trials.example.org/api/v1/trials/WHEAT-2025-01/observations
```

The token lasts minutes and is never stored. `openfurrow audit trials.db` names the rule
and the run behind every change the job makes. Any other OpenID Connect issuer is trusted
the same way, by its https address and the claims its tokens must carry.

## Worked example

[`examples/yatesOats/`](examples/yatesOats/) runs the whole loop on Yates's 1935 oat
variety trial and reproduces its published analysis of variance. Start there.

## What one assessment's analysis says

Every design above is analysed into the same AOV Means Table, after ARM's: the
analysis-of-variance table with one line per source of the design (blocks, rows and
columns within a replication, whole plots and sub-plots, each factor and its
interactions, error, total), each with its degrees of freedom, sums of squares, mean
square, F and P; then the treatment means with the grand mean and the coefficient of
variation; then the mean separation -- Fisher's LSD protected or not, Tukey's HSD,
Duncan, Student-Newman-Keuls, Waller-Duncan, or Dunnett against the check -- with a
compact letter display. Planned contrasts come with their intervals.

Dunnett's check is the untreated control; `analysis.dunnettCheck` makes it the standard
the products are judged against (`reference`) or a treated control (`otherControl`)
instead, for the trial where the question is whether a product differs from the
standard rather than from bare ground. The trial must carry that role on exactly one
treatment, or the assessment is not analysed and the report says why.

The F, t, studentized-range and chi-square distributions are computed natively; SciPy
and R are never a runtime dependency, and every statistic the report prints is checked
in the test suite against a published table or an independent implementation
([VALIDATION.md](VALIDATION.md)).

Equal variance across treatments is tested by Levene's, corrected for blocks after
O'Neill and Mathews (2002), or by Brown-Forsythe where there are no blocks;
`analysis.equalVariance` set to `bartlett` prints instead the Bartlett chi-square that
ARM prints, for the reader who reads the two reports side by side.

A table with missing plots is refused by default, naming the plots. The setting
`analysis.missingPlots` analyses it instead, by least squares on the plots present
(adjusted means, each pair compared on its own standard error), in complete blocks, a completely
randomized design, a Latin square, a split plot or a strip plot, or with Yates' estimates in the
first two; the report records the policy and how each missing plot was handled.

## Reproducibility and ownership

- A trial's **input hash** (over the package, the field layout and the observations)
  makes every report traceable to its exact inputs. The layout -- which treatment stands
  on which plot -- is recorded with the trial. One the tool generated can be regenerated
  from its seed and checked; one made elsewhere is kept exactly as supplied.
- The **store** is one SQLite file (via SQLAlchemy, schema portable to PostgreSQL for a
  future team mode). Numeric values are stored exactly, so hashes are stable.
- **Export** to JSON (validated, deterministic, archival) or CSV (long format,
  annotated with block and treatment). The database and a JSON export agree on the
  content hash — your data is never trapped in the store.

## Development

```bash
bash scripts/bootstrap.sh      # installs Python 3.13, creates .venv, installs everything
source .venv/bin/activate
python -m pytest
```

On Windows, and for the validation oracles, see [`CONTRIBUTING.md`](CONTRIBUTING.md).

---

Supported in part by the work of [OneSourceIT](https://onesourceit.us/open-source.html).

## License

Apache-2.0. See [LICENSE](LICENSE).
