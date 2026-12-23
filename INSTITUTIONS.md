# For the institution that runs it

What a department's IT office, a security office, a purchasing office and a head of research ask about OpenFurrow, answered
in one place. The answers follow the subjects of EDUCAUSE's HECVAT 4, so that they can be carried over. Where the answer is no, it says no.

## What it is

Software that a department runs itself, for planning, rating, analysing and reporting agricultural field trials. It is not a
service: nobody but the institution holds its data, and OpenFurrow contacts nobody. The licence is Apache 2.0; there is nothing to buy
and no contract to sign.

| | |
|---|---|
| On one person's computer | A Windows installer, no administrator needed; the data in the person's documents |
| On a server of the institution | A service on Windows, Linux or macOS, or containers; SQLite or PostgreSQL |
| In somebody else's data centre | Only if the institution puts it there |
| What people need | A browser: Chrome 83, Firefox, Safari 13.1, Edge, or newer |
| What a server needs | The web server takes about 130 MB of memory, the scheduler less; the container image is 330 MB. On two cores, 30 people rating at once, a value every ten seconds each, and 5 reading reports: a value is saved in 0.1 s on SQLite and 0.3 s on PostgreSQL, 95 of 100 within 0.4 s and 0.9 s (`scripts/loadTest.py`). At 7 values a second PostgreSQL falls behind; phones then keep their values and send them together |

## The data

| Data | What of it | Where it is | How long (each a setting) |
|---|---|---|---|
| Trials | Design, layout, treatments, values, reports; unpublished research | The store | Until deleted |
| Names in the record | As typed by whoever keeps it: the investigator and the organization, who took a sample, who sent a consignment, who noticed a deviation, who wrote a note about a plot, who inspected and who approved. A value also keeps the account that recorded it | The store | With the trial; a dataset published from it carries none of them |
| What trials draw on | Protocols, the product catalog with its labels, crops' trait dictionaries, the words a field may hold, instruments with their calibration, batches of each substance | The store | Until deleted |
| Files as received | What people imported, byte for byte; photographs and documents they attached | The store | Until deleted |
| People | User name, display name, e-mail if given, roles, a scrypt hash of a local password | The store | An account is switched off, not deleted, so that the record keeps its names |
| Who did what | Audit log and the history of every value: user name, time, whether by page, API or command, what changed | The store | Kept, unless a rule is set |
| Sessions and tokens | Hashes only | The store | 30 days after they end |
| Logs | Routes and outcomes, no names, addresses or input | The server's disk, or the container's output | 90 days |
| Backups | The whole store | A folder the institution chooses | The newest 14 |
| On a field phone | The plots being rated, values and photographs not sent yet | The browser's own storage | Until sent; the page's copy until sign-out |

OpenFurrow needs no health, payment, student or government identification data and has no field for any. Under a scheme such as the University of
Arizona's (public, internal, confidential, regulated) a trial is internal, or confidential where a sponsor's agreement says so.

**Where it flows:** between browsers and the server; between the server and the database, when that is PostgreSQL; between the server and the institution's
identity provider, when sign-in uses one; from a research federation's published list of institutions, when that is switched on. Nowhere else: no telemetry, no
update checks, no fonts or scripts from other sites, no artificial intelligence service.

## Security

[SECURITY.md](SECURITY.md) has the threats and what stands against each. In short, by subject:

| Subject | Answer |
|---|---|
| Sign-in | The institution's own: OpenID Connect, SAML 2.0 (InCommon and eduGAIN metadata), CAS, LDAP over TLS. Local accounts can be left out, or kept to one for emergencies (`identity.passwordSignIn`). Multi-factor sign-in is the provider's: a provider can be set to count only when it says that several factors were used (REFEDS MFA profile, `acr`, `amr`), and what it said is in the audit log. Over SAML this waits for the next version of the sign-in library. |
| Accounts | Provisioned over SCIM 2.0, by groups or by hand; roles hold for the server, a place or one trial; the last administrator cannot be locked out. |
| Encryption in transit | TLS from OpenFurrow itself or a proxy in front; without sign-in and an address of its own it answers only on its own machine. There, its user can let phones on the local network in to one trial's field page for 1 to 30 days: over plain HTTP, behind a secret link, and to nothing else. |
| Encryption at rest | Not by OpenFurrow: of the disk or the database. |
| Audit | Every change and every sign-in, with person, time and whether it came by page, API or command; on the Administration pages and as text (`openfurrow audit`). Refused sign-ins are among them. A setting keeps the network address with each, for as many days as another says; one more keeps who read a trial or took data out of it. A scheduled task sends the log on, to a file or a syslog server (RFC 5424, over TLS). |
| Development | Public source, every change tested on three systems, two databases and three browsers; dependencies pinned and listed in a CycloneDX bill of materials; releases with checksums and build attestations. |
| Penetration test, SOC 2, ISO 27001 | None. There is no company whose controls could be attested; a test by the institution is welcome. |
| Reporting a flaw | Privately on GitHub; see SECURITY.md. |

## Accessibility

[ACCESSIBILITY.md](ACCESSIBILITY.md) is a conformance report for WCAG 2.1 A and AA. No screen reader user has evaluated it yet, and it says so.

## What a field technician needs

A browser, and nothing installed. The field pages are web pages: they work on a phone, on a tablet, on a laptop, with a
touch screen or without, and offline once opened.

| Tested on every change | What is checked |
|---|---|
| Chromium, Firefox and WebKit | Every page of the workflow, in English and in Arabic (right to left): the rules of WCAG 2.1 A and AA, and that no page is wider than the screen. WebKit is the engine Safari is built on, which is the browser of an iPhone and an iPad. |
| A phone, 360 by 640, and on its side | The collection page plot by plot, with the keyboard over half the screen; nothing to tap under 43.5 px; the whole trial carried along and rated without a connection. |
| A tablet, 800 by 1280 | The same, and the trial's own pages. |
| A Surface, 912 by 1368, and a Chromebook, 1366 by 768 | The same, with a touch screen. |
| 320 px wide, and wider text spacing | A page at 400 % zoom on a 1280 px screen still reads, and nothing is cut off (WCAG 1.4.10, 1.4.12). |

What is **not** tested: real hardware. The sizes and the engines above are Playwright's, on a build machine; no iPhone,
Android phone or Chromebook has been held in a hand and used in a field. Nor has a screen reader. A pilot that does
either is worth more than any of the above, and we would like to hear what it found.

## How many people at once

A value is written in one transaction that waits for the disk before it answers, so that a power cut cannot lose a
value somebody was told was recorded. On the workstation below one such write takes about 50 ms with nobody else
writing at all, and the store serialises writes, so what one server takes in a second is that and little else: a
faster disk raises it, more threads do not. Raising the threads from 16 to 64 changed it by three per cent.

Measured with `python scripts/loadTest.py`, which anyone can point at their own server, on one ordinary workstation
with the store on SQLite:

| At once, for a minute | What they waited |
|---|---|
| 30 recording | median 63 ms, 95 % within 355 ms, none failed |
| 100 recording | about 16 values a second, median 1.0 s; the disk, not the threads |
| 5 opening reports, beside the 30 | median 527 ms |

A station is nowhere near the second row: a person gives a value every few seconds at most, so thirty technicians at
once are thirty values in a few seconds. A department that wants a hundred people recording at the same moment runs
the store on PostgreSQL, where a write locks a row and not the store.

How many trials the store holds matters to one page only: the list a person lands on and the calendar beside it both
ask every open trial what it is waiting for. On a store of 300 open trials the list takes 607 ms and the calendar
539 ms (`python scripts/benchmark.py --trials 300`); a trial's own page takes 67 ms whatever else is there.

## The numbers

[VALIDATION.md](VALIDATION.md) sets every figure of published worked analyses beside what OpenFurrow computes and what R computes. Anyone can repeat it on the machine it
runs on: `openfurrow validate --with-r`. Each trial's data also leaves with programs for R and SAS that fit the same models.

## Backup, recovery and upgrades

- A backup is made every night while the scheduler runs, read back whole, and written with its SHA-256. Copying it to another machine is the institution's part.
- To recover: `openfurrow restore <backup> <new place>`. What was entered since the backup is lost, but for what field phones still hold.
- An upgrade is one step, backs the store up first, and is refused when the store is newer than the program. There is no downgrade but the backup.
- `/ready` answers a monitor; `openfurrow status` and Administration, State say how the scheduler, tasks, backups, disk and certificate are.

## If the project ends, or you leave

- **The data is yours without OpenFurrow.** The store is SQLite or PostgreSQL. Every trial leaves as JSON with a published schema, as CSV with every column
  explained, as an Excel workbook, as Word and Markdown reports, and with its programs for R and SAS,
  and after MIAPPE 1.2, the checklist repositories of plant phenotyping data ask for.
- **The program is yours too:** the licence cannot be withdrawn, and a release needs nothing from the project's servers once its files are here.
- To leave: export each trial (`openfurrow export --bundle --dataset`), keep a last backup, uninstall. Uninstalling takes the program and leaves the store.

## Support

OpenFurrow is before its first release and is developed by one maintainer. There is no help desk and no service level. Questions and faults go to the project's issues on
GitHub. An institution that starts now should count on a person of its own who knows the server, and can agree with the maintainer on how to work together
during a pilot. Python 3.13 and 3.14, PostgreSQL 18, and current Windows, Debian or Ubuntu and macOS are tested.
