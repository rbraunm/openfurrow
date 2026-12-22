# Security

## Reporting a problem

Report it privately on GitHub: **Security**, then **Report a vulnerability**, in this repository. Please do not open a
public issue for it. Say what you did, what happened, and which version (`openfurrow --version`). The aim is an answer
within five working days, and a fix or a dated plan within thirty.

## Which versions get fixes

Until version 1.0 the newest release only. A store of any version from 24 on is upgraded by the newest release, so
moving to it is always possible.

## What is protected, and against what

A store holds unpublished trial results, the names of the people who worked on them, and the record of who changed
what. The design assumes a hostile network, a curious colleague, and a file from someone else; it does not protect
against an administrator of the server or of the database.

| Threat | What stands against it |
|---|---|
| Someone without an account reads or changes trials | A store without sign-in answers on its own machine only. Every page, API call and command goes through one place that checks the permission at that trial and refuses without saying whether the trial exists. |
| A guessed or stolen password | Passwords are kept as scrypt hashes; five wrong ones for a name make the next try wait a quarter of an hour. Sign-in through the institution (OpenID Connect, SAML, CAS, LDAP over TLS) brings its second factor. A changed password ends the other sessions. |
| A stolen token or session | Only hashes are kept. Tokens end after a year at most, sessions after the hours the server sets; the cookie is `HttpOnly`, `SameSite=Strict` and, over HTTPS, `Secure`. Both are listed and can be withdrawn. |
| Another web site acts through a signed-in browser | A changing request from another origin is refused, as is one that names another host (DNS rebinding). |
| Text typed by one person runs in another's browser | Everything shown is escaped, reports included; the content policy allows this site's own scripts only. The test suite feeds hostile text through every page. |
| SQL, path or command injection | Statements are parameterised; files are kept in the store under their hash, never under the name they came with; programs are run without a shell. |
| A file made to exhaust or mislead the server | Requests are bounded before they are read, workbooks and bundles before they are unpacked; XML with a document type is refused; a bundle is taken whole, with every hash checked, or not at all. |
| A quiet change of results | Every change is in the audit log with who, when, and whether by page, API or command. Each value keeps its history. A content hash covers a trial's design, layout and data, and an analysis that is kept can be checked against it. |
| Loss of the store | Nightly backups that are read back after they are written, with checksums; `/ready` and `openfurrow status` for a monitor. |
| A dependency with a flaw or a hostile release | Every version is pinned and tested; a release carries a bill of materials (CycloneDX), checksums and GitHub's build attestation. |
| Personal data in logs | Logs name routes and outcomes, never a person, an address or what was typed. |

## What is left to whoever runs it

HTTPS, the operating system's and the database's updates, who may read the store's folder and the backups, and a copy of
the backups on another machine. A PostgreSQL store or a disk that is encrypted at rest is a matter of the database or
the disk. A CSV export carries what was typed unchanged, so that R and SAS read what was recorded; a cell that begins
with `=` is a formula to Excel. Use the `.xlsx` export for Excel, where text stays text.

## Checking a release

```bash
sha256sum --check SHA256SUMS
gh attestation verify openfurrow-*.whl --repo rbraunm/openfurrow
```
