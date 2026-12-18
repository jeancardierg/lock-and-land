# Security

## Reporting a problem

Please don't open a public issue for a security problem. Use GitHub's private reporting instead:
**Security → Report a vulnerability** on this repository. Include what you found, how to reproduce it, and which
version or commit you used. You should get a first answer within a week. You can also write to
lock.and.land@gmail.com (put "security" in the subject).

Never include real secrets in a report: no recovery keys, app passwords, tokens, API keys or facts profiles.

## What the app protects

- **Secrets** (Gmail app password or OAuth token, Telegram bot token, job-source keys, the database key) are stored
  only in Windows Credential Manager, the macOS Keychain or the Linux Secret Service, never in files, the database
  or the logs. Tokens and keys
  are redacted from log lines.
- **The database** is encrypted with SQLCipher 4 (AES-256). The recovery key is shown only after an operating-system
  confirmation.
- **No open port.** The app runs no web server. Its window talks to the app over a private named pipe (Windows) or
  Unix socket (macOS and Linux) protected by a random key in your data folder, so nothing listens on the network. Every page
  has a strict Content Security Policy. Risky actions (showing the recovery key, sending an email application, moving the data folder) ask
  in a native OS dialog that page script can't click.
- **Untrusted input.** Job ads and recruiter emails are treated as untrusted text in every AI prompt, links are
  limited to http(s), and links to local or home-network addresses are never fetched.
- **Nothing is sent without you.** Email applications need your approval, the exact recipient on screen and a second
  confirmation. The app never fills in or submits web forms.
- **Your files.** The data folder is readable only by your own user account (mode 700 on macOS and Linux; on
  Windows a folder outside your profile gets an owner-only permission list). **Export backup** writes one encrypted
  file that opens only with your recovery key. Sensitive actions (recovery key shown, backup exported or restored,
  data folder changed, email application sent, assistant approved, everything deleted) leave a `security:` line
  in `lock-and-land.log`, without secrets or addresses.
- **Builds.** GitHub Actions steps are pinned to exact commits, every build publishes SHA256 checksums, and CodeQL
  scans the code on every change. Each release carries a software bill of materials (`sbom-<version>.cdx.json`)
  and GitHub build provenance: check a download with `gh attestation verify <file> --repo jeancardierg/lock-and-land`.
  The installers are not code-signed, which is why Windows and macOS warn on first launch.

## How a report is handled

1. **First answer** within 7 days, saying whether we could reproduce it.
2. **Severity** is rated with CVSS 3.1 (first.org calculator) and our own reading of what an attacker gains:

   | Severity | Examples | Fixed release within |
   |---|---|---|
   | Critical (9.0-10) | someone else's code runs on your computer, the update signature can be bypassed | 7 days |
   | High (7.0-8.9) | your CV, letters or keys can be read by a web page, a job ad or another program | 30 days |
   | Medium (4.0-6.9) | a safety question can be skipped, data leaks into a log | 90 days |
   | Low (0.1-3.9) | hardening, defence in depth | next planned release |

3. **Fix** in a private fork of a GitHub security advisory, with a regression test, then a release.
4. **Advisory** published on GitHub (with a CVE for High and Critical) when the fix is out, crediting the reporter
   if they want. Users are told through the in-app update notice.
5. If the problem is being exploited and Lock & Land is ever sold, it is also reported to ENISA within 24 hours
   (EU Cyber Resilience Act). The free app is outside that law.

## If something goes wrong on our side

- **The release signing key leaks or is lost.** Remove it from the `release` environment, publish a release signed
  with the spare key (kept offline) in which `lock_and_land/updater.py` PUBLIC_KEYS no longer lists the old key, and
  write an advisory. Installs keep trusting only manifests signed by a listed key, and every manifest expires after
  30 days, so a stolen key stops working once users update.
- **The GitHub account or a release is tampered with.** Delete the release, rotate the account's credentials, check
  the attestations of every asset, and publish a clean release.
- **The feedback mailbox is breached.** Change its password, sign out all sessions, check Gmail's account activity
  and the Apps Script versions, and redeploy a known version from this repository. If reports may have been read by
  someone else, notify the Spanish data protection authority (AEPD) within 72 hours (GDPR Art. 33) and, where the
  risk is high, the people who sent them (Art. 34).

## Supported versions

Only the latest release gets fixes.

## How update checks are verified

Lock & Land checks `releases/latest/download/release-manifest.json` on the public repo once a day (code:
`lock_and_land/updater.py`). The manifest lists each installer's name, size and SHA256 and is signed with an Ed25519
key; the app only trusts it if `release-manifest.json.sig` matches one of the public keys built into the app.
The private key lives in a GitHub Actions secret of the protected `release` environment, so it can only sign after
the maintainer approves the release; a spare key is kept offline for rotation. Requests go only to github.com and
GitHub's asset hosts over HTTPS, every redirect is checked, and nothing identifying is sent beyond a User-Agent
with the app version and OS. Check a manifest yourself with `python packaging/update_signing.py verify`.
