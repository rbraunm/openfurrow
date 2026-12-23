# Qualification

A facility that holds raw data under 40 CFR 160 (or OECD GLP, or EU GMP Annex 11) is asked
for a validation package for the software it holds them in: what the system is for, how it is
built, what shows that it does what it says, how a change to it is controlled, and a record of
what is installed. This document is that package. Two of its parts a machine can answer, and
`openfurrow qualify` does: the installation qualification and the operational qualification.

## What the system is for

OpenFurrow plans, records, analyses and reports agricultural trials: field, greenhouse and
efficacy research. It holds the trial's design and layout, the applications made, the
assessments taken and every value recorded against a plot, together with who recorded it, when,
and what it was before. It computes the analysis of variance and the comparisons a report of
such a trial carries, and it writes that report. It is the raw data of a study, and the
instrument that reduces it.

It is not a laboratory information management system, it does not drive instruments, and it
does not decide anything: every statistic it reports comes with the method, the software
version, the input hash and the settings it was computed under.

## What it is built of

- A Python package (`openfurrow`) that holds the schema, the store, the analysis and the
  reports. Python 3.13 or newer; the computation is native (numpy). No GPL code.
- One schema on SQLite or PostgreSQL, upgraded forward one version at a time, never in place
  without a backup. A database and its JSON export agree on the content hash.
- A web service (Flask) and a command line over the same facade (`Workspace`), through which
  every permission check and every audit entry passes. Nothing reaches the store around it.
- Message catalogs for each language the pages and reports are written in.

## What shows that it does what it says

- **The published figures.** Analyses printed in the standard texts are computed again, figure
  by figure, and compared with what those texts print. [VALIDATION.md](VALIDATION.md) lists
  every one with its source. `openfurrow validate` runs them on the machine that holds them.
- **Independent implementations.** The project's tests compare the analyses with statsmodels,
  scipy and R, on these data and on generated trials. `openfurrow validate --with-r` makes the
  comparison with R where R is installed.
- **The test suite.** Every change runs it in full, on Python 3.13 and 3.14, on Linux and
  Windows, against SQLite and PostgreSQL, and in Chromium, Firefox and WebKit.
- **The pages.** [ACCESSIBILITY.md](ACCESSIBILITY.md) says what the pages are held to and how
  that is checked.

## Installation qualification

`openfurrow qualify <store>` records what is installed and checks it:

| Check | What it establishes |
|---|---|
| The installed files | Every file of the package is hashed into one digest, which is kept with the run. A later run says whether the files changed, and fails when they changed while the version did not. |
| The installation record | Where the package was installed from a release, every file is held against the hash the installer recorded for it. A copy of the source says so rather than passing quietly. |
| The packages it runs on | Each required package is installed, at a version its requirement allows. |
| The languages | Every language shipped answers for every message of the source language. |
| The store | The store is at the version this build writes. |

## Operational qualification

The same command then checks that the installation computes what it says:

| Check | What it establishes |
|---|---|
| The published figures | Every figure of [VALIDATION.md](VALIDATION.md) is computed again on this machine and agrees with what its source prints. |
| A trial written out and read back | A trial of this build is written to JSON and read back, and the content hash is the same: the installation keeps data whole. |
| The installation's health | The store answers, the scheduler checks in, no task's last run failed, the store is backed up, there is disk, the certificate is in date. |

Each run is kept in the store with the day, the version, the digest of the installed files, the
verdict and every check, under Administration > Qualification, and any of them can be handed
over as a document. A facility repeats the qualification after every installation or upgrade of
OpenFurrow, and whenever its own procedures ask.

## Performance qualification

Performance qualification is the facility's own: it shows that the system does what *that*
facility needs, on its data, with its people. OpenFurrow gives it the pieces -- the
demonstration trial the web interface adds in one click, the worked example in the README, exports for R
and SAS, and the reports of a kept analysis -- but what to run and what to accept is written by
the facility, and the record of it is the facility's.

## How a change is controlled

- Every change to the software is a commit in the public repository, with what changed in its
  message, and reaches a release only through the branch the releases are cut from.
- Every change runs the full test suite before it lands; a failing suite blocks it.
- What is planned, found or decided is an issue in the project's tracker, and the issue is what
  says why a change was made.
- A change to the stored schema is a numbered upgrade step with a test that an earlier store
  reaches the current one and ends with the same tables, columns and indexes as a new one.
- A change to a published statistic goes with the figure it is held against; no statistic is
  reported that no source or independent implementation has checked.

## The release record

A release is a tag. Its workflow builds the wheel and the source archive, writes a bill of
materials, the checksums of each artifact, and provenance attestations, and attaches them to the
release. A facility records with its installation: the version installed, the day, the checksum
of the artifact it installed, and the digest `openfurrow qualify` recorded for the files on its
own machine. Those four lines are the record an auditor asks for.

## When the software is retired

The data outlive it. A trial exports as one JSON document whose content hash can be recomputed
by any reader, its values as CSV, its report as Markdown or Word, and the whole trial with its
received files as a bundle. A facility that stops using OpenFurrow keeps those, and they stand
on their own.
