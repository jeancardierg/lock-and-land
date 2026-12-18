# Compliance notes for maintainers

Lock & Land is kept in line with **ISO/IEC 27001:2022 Annex A** (the controls that fit a desktop app and its
build and release pipeline), the **GDPR**, and **CIS Controls v8.1 Implementation Group 2** (the safeguards that fit
an app). None of these certifies an app: ISO 27001 certifies an organisation's management system and CIS is
self-assessed. This page is the checklist that keeps the app aligned. Re-check it before every release.

`tests/test_compliance.py` fails the build when a promise below stops being true in the code or the docs.

## What the app does for each area

| Area | Where it lives |
|---|---|
| Data stays local, database encrypted (SQLCipher AES-256), secrets in the OS keychain | `lock_and_land/sqldb.py`, `lock_and_land/secrets.py` |
| Data folder private to the user (700, or an owner-only ACL on Windows outside the profile) | `lock_and_land/folder_access.py` |
| Backup export encrypted with a key derived from the database key (AES-256-GCM) | `lock_and_land/backup.py` |
| Disk encryption shown in Configuration (BitLocker, FileVault, LUKS) | `connections.disk_encryption_now` |
| Delete everything (data folder, keychain entries, start at login) | `connections.erase_everything` |
| Security event lines (`security: ...` in lock-and-land.log) | `lock_and_land/audit.py`, `desktop/confirm.require` |
| Feedback reports kept 180 days, then trashed by the Apps Script | `packaging/feedback/apps-script.gs` (`purgeOldReports`) |
| Privacy notice with controller, legal basis, recipients, transfers, retention | `PRIVACY.md`, `PRIVACIDAD.md` |
| Vulnerability policy, severity scale, fix times, breach and key-compromise steps | `SECURITY.md` |
| Third-party licence notices in every installer | `packaging/third_party_notices.py`, `packaging/lock-and-land.spec` |
| SBOM (CycloneDX) and build provenance on every release | `packaging/sbom.py`, `.github/workflows/build.yml` |
| Static analysis (CodeQL), dependency alerts (Dependabot), pip-audit | `.github/workflows/codeql.yml`, `.github/dependabot.yml` |
| Tests never reach the internet | `tests/conftest.py` (outside hosts blocked) |
| No longer listed checks: only the ad's own site, through the SSRF-guarded fetcher (public addresses, each redirect checked, size and time caps), 1 request per site every 5 s, every mark change in `job_events` with actor and reason, switch in Configuration | `lock_and_land/listing.py`, `enrich._get`, `tests/test_no_longer_listed.py` |

## Settings only the maintainer can check (GitHub and Google)

The cloud sessions that write code can't read these, so the maintainer confirms them by hand each quarter:

- [ ] Two-factor authentication on the GitHub account (Settings > Password and authentication).
- [ ] Two-factor authentication on the feedback Gmail account (lock.and.land@gmail.com).
- [ ] Secret scanning and push protection on (repository Settings > Code security).
- [ ] Code scanning shows CodeQL results (Security > Code scanning) and has no open high alerts.
- [ ] The `release` environment lists only the maintainer as required reviewer.
- [ ] The claude.ai account that sorts feedback has model training turned off (Settings > Privacy).
- [ ] The Apps Script's daily `purgeOldReports` trigger exists (script editor > Triggers). After the first deploy
      of this version: run `installPurgeTrigger` once and allow the Gmail permission. That permission lets the
      script search the feedback mailbox and move old reports to the Trash; the code uses nothing else
      (`tests/test_feedback_script.py` checks this).
- [ ] Reports forwarded to the maintainer's own mailbox are also deleted after 180 days: the daily feedback triage task
      does it with one fixed search (`label:LL-Inbox older_than:180d`), its only allowed delete.

## Commit identities

Older commits on main carry an earlier personal address as author, and two (v0.5.2 and v0.5.4) carry the
identity `k3rber0s`. History is not rewritten: rewriting would break every tag and signed
manifest. New commits use the GitHub no-reply address, and GitHub's "Block command line pushes that expose my
email" setting should stay on.

## Code signing

The installers are not code-signed: a paid certificate breaks the rule that everything stays free. The signed
update manifest (Ed25519) and the build provenance protect updates and downloads. Free routes if this changes: the
Microsoft Store (signs MSIX packages for free) or the SignPath Foundation programme for open source projects.

## If Lock & Land is ever sold

The free, non-monetised app is outside the EU Cyber Resilience Act (CRA). Selling it makes the maintainer a
"manufacturer". Before the first sale:

- **CRA:** report actively exploited vulnerabilities and severe incidents to ENISA within 24 hours (in force since
  11 Sep 2026); from 11 Dec 2027 also state a support period, keep the SBOM and vulnerability process (already in
  place), draw up the technical documentation and the EU declaration of conformity, and add the CE marking.
- **GDPR:** PRIVACY.md must name the controller with a legal name and a postal or business address; describe the
  payment provider's role (Paddle or Gumroad act as merchant of record and their own controller for payments); get
  a data processing agreement for the feedback mailbox (Google Workspace has one, consumer Gmail does not); keep a
  one-page record of processing (Art. 30).
- **Contract:** check the maintainer's employment contract for side-work and IP clauses, and see a gestor.
