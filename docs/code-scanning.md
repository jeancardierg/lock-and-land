# Code scanning review (14 Dec 2026)

CodeQL (`security-extended`, Python and JavaScript, see `.github/workflows/codeql.yml`) reported 62 open alerts on
main 55c4608. Each was checked by hand against the code. 30 were fixed in code, each with a regression test in
`tests/test_code_scanning.py`. The other 32 are false positives and were dismissed with a link to this page. Reasons
for each are given below, so that a later review can check them again.

## Background: where "user-provided" values come from

CodeQL counts any value that arrives through the app's own page routes (`lock_and_land/review/*.py`) as coming from a
user. Those routes:

- are served to the app's own window in-process, and are never listened on a network port;
- refuse any request whose Host is not local and any cross-site write (`_same_origin_only` in `review/app.py`), and
  the Configuration routes also require a local peer and the `X-Lock-And-Land` header (`review/connections.py`);
- ask a native Yes/No (`desktop/confirm.py`, which fails closed) before every risky step: moving the data folder,
  restoring a backup, restoring the recovery key, Delete everything.

So the "user" in those alerts is the person at the keyboard, choosing their own folders and files. The only route
that faces the network is the opt-in assistant link (`assistant_link.py`, OAuth-protected). The log-injection fixes
cover that route.

## Fixed (30)

| Rule | Alerts | Fix | Regression test |
|---|---|---|---|
| py/stack-trace-exposure | 9 | Pages show `errors.describe(e)` (based on the error type and HTTP status) or a message written for the user (`errors.UserError.text`). They never show `str(e)`, which for requests errors quotes the URL, including Adzuna's `app_key`. | `test_adzuna_test_error_never_shows_key`, `test_status_page_errors_never_show_exception_text`, `test_pdf_and_backup_problems_never_show_exception_text`, `test_telegram_proxy_and_tls_errors_never_show_exception_text`, `test_own_refusals_keep_their_words` |
| py/log-injection | 8 | `errors.one_line()` at each spot. The log filter (`secrets.RedactFilter`) also keeps every message on one line, so this is covered everywhere. | `test_log_line_cannot_be_split`, `test_assistant_link_tool_name_cannot_split_log_line` |
| py/polynomial-redos | 10 | Patterns rewritten so that no two parts can match the same characters: `profile_setup` headings and bullets, `cv_criteria.first_email`, `_looks_like_name`, `PLACE`. Email checks moved to `textcheck.is_email`, which uses no regex. | `test_cv_parsing_regex_is_linear`, `test_cv_parsing_results_unchanged`, `test_email_checks_are_linear`, `test_job_add_and_report_still_check_emails` |
| py/bad-tag-filter, py/incomplete-url-substring-sanitization | 3 | Tests only. The script finder is now case-insensitive, and the URL checks compare `urlsplit(...).hostname`. | `test_script_finder_in_i18n_test_catches_upper_case_tags` |

## False positives (32, dismissed)

| Rule | Alerts | Where | Why it is safe |
|---|---|---|---|
| py/path-injection | 25 | `connections.py` (import of an older install, retire), `secrets.py` (wiping old plain secret files), `sqldb.py` (encrypting the imported database), `desktop/move.py` (moving the data folder), `backup.py` (export), `criteria.py` (CV file), `review/connections.py` (static files, CV upload) | The person chooses these folders, behind the protections listed above. A data folder or backup on any drive or network share is a supported use, so the paths cannot be limited to a single root. Backup restore only accepts a name from the real backup list (`backup.request_restore`). The static-files route resolves the path and checks that it stays inside its folder. The CV file name is reduced to `[A-Za-z0-9_-]`. |
| py/command-line-injection | 1 | `desktop/confirm.py` | zenity or kdialog is started with an argument list and never through a shell. The text is HTML-escaped for zenity, and angle brackets are replaced for kdialog. The text always starts with a fixed question, never with a `-`. |
| py/sql-injection | 1 | `connections.restore_key` | The recovery key is filtered to hex digits, and it must be exactly 64 of them before it goes into `PRAGMA key` (SQLCipher can't bind parameters in a PRAGMA). |
| py/clear-text-logging-sensitive-data | 4 | `__main__.py` (`connections`, `profile`, `doctor` commands), `notify.telegram` | The CLI prints only whether each key is saved (true or false), plus counts. The Telegram warning is already redacted (`notify._redact`), and every log line goes through `secrets.RedactFilter`. |
| py/clear-text-storage-sensitive-data | 1 | `notify._record` | The Telegram status file stores "Sent", or a reason with the bot token already removed. |

## Re-checking

Run the same scan locally with the CodeQL bundle (from github.com/github/codeql-action/releases):

```
codeql database create db --language=python --build-mode=none --source-root=.
codeql database analyze db codeql/python-queries:codeql-suites/python-security-extended.qls --format=sarif-latest --output=py.sarif
```

After the 16 Dec change below, 30 dismissed alerts should remain: the 32 above minus the 5 in `sqldb.py`, plus the 3 from PR 47 at the end of this page. If an alert shows up that this page doesn't list, it is new and needs a review.

## 16 Dec 2026: alerts 68 and 69 (py/path-injection, `sqldb.py` line 101)

These were not new code. They were the same backup-restore path as the `sqldb.py` false positives above
(`review/connections.py` restore route, `connections.restore_backup`, `backup.request_restore`, `sqldb.connect`,
`sqldb.encrypt_file`, `os.replace(tmp, path)`). The 14 Dec fix changed the log line right after `os.replace`, which
changed the alert fingerprint, so GitHub opened them again under new numbers after the old ones were dismissed.

The restore was already safe (the name had to match the backup list). Instead of dismissing again, the taint is now
cut where the value comes in: `backup.request_restore` takes the file name from `backups()` itself, so the caller's
text never reaches the file system. That closes 68 and 69, and the 3 dismissed `sqldb.py` alerts (lines 65, 82, 97)
no longer appear either, so a later line shift can't bring them back. Regression test:
`test_backup_restore_opens_only_the_listed_file_name` (a caller string that compares equal to a listed name but holds
`../../outside.db` reached the file system before the fix).

## PR 47 (16 Dec 2026): 3 more py/path-injection, dismissed as false positives

`desktop/move.py` (`request`, the "Use that folder" check and the new folder's path) and `home_folder.own_folder`
read the folder the person typed on the Configuration page, to check whether it is a folder of its own (empty or
only Lock & Land's entries) before anything is moved there. Same reasons as the 25 above: the person chooses their
own data folder, on any drive or share, behind the local-only, same-origin and native Yes/No protections, so the
path can't be limited to one root. The check itself is what stops a drive root or a folder with other files from
being used (RC2 Q1, tests in `tests/test_qa_dec16_rc2.py`).

## PR 51 (18 Dec 2026, rename to Lock & Land): 9 known alerts with new fingerprints, dismissed as false positives

The rename touched almost every line, so GitHub recomputed fingerprints and reported these as new. They are the same
flows already reviewed above, with the module path and file names changed:

| Rule | Where | Same as |
|---|---|---|
| py/path-injection (4) | `connections.py` `import_install` | import of an older install (the 25 above) |
| py/path-injection (1) | `review/connections.py` retire | retire of an older install (the 25 above) |
| py/path-injection (2) | `legacy.py` `db_file` | picks `lock-and-land.db` or the old database name inside a data folder the person chose (the 25 above) |
| py/clear-text-logging-sensitive-data (1) | `notify.py` Telegram warning | `notify.telegram` above (already redacted) |
| py/clear-text-storage-sensitive-data (1) | `notify.py` `_record` | `notify._record` above (bot token removed) |

`legacy.py` and its old-name handling are deleted in 0.7.3, which removes the 2 `legacy.py` alerts for good.

## 19 Dec 2026 (main bffe1ce): 22 more rename re-fingerprints dismissed, alert 106 fixed in code

The PR 51 section above lists 9 alerts, but the same scan reopened 22 more under new numbers. When the files moved
to `lock_and_land/`, GitHub marked the old dismissed alerts "fixed" and opened new ones for the
same flows. Each was checked again against the code and dismissed as a false positive (same reasons as above):

| Alerts | Rule | Where | Old alert |
|---|---|---|---|
| 83 | py/path-injection | `backup.py` export | 34 |
| 84 | py/path-injection | `criteria.py` CV file | 39 |
| 85-87 | py/path-injection | `review/connections.py` static files | 35-37 |
| 88-89 | py/path-injection | `connections.py` import of an older install | 41-42 |
| 90 | py/path-injection | `home_folder.py` | 71 |
| 91-93 | py/path-injection | `desktop/move.py` | 45, 72, 73 |
| 94-100 | py/path-injection | `secrets.py` wiping old plain secret files | 47-53 |
| 101 | py/command-line-injection | `desktop/confirm.py` | 30 |
| 102-104 | py/clear-text-logging-sensitive-data | `__main__.py` | 7-9 |

Alert 106 (py/sql-injection, `sqldb._keyed`) came from PR 53, which moved `PRAGMA key` into a shared helper that
`sqldb.opens` also calls with the key from `restore_key`. That key was already filtered to 64 hex digits (the
dismissed alert 31). The check now sits in `sqldb._hex_key`, used by `PRAGMA key` and `ATTACH ... KEY` alike, so no
caller can put anything but 64 lower-case hex digits into the SQL text. Regression test:
`test_db_key_pragma_refuses_non_hex_key`. CodeQL does not count the regex check alone as a safeguard, so the key is
also rebuilt from its number (`int(key, 16)`) before it goes into the SQL text, which closes 106 without a dismissal.

Expect this again after any change that moves these lines: a "new" alert at a place listed on this page is the
same flow with a new fingerprint, not new code.
