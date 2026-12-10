# Phone API (v1)

What the Lock & Land phone app can call on the desktop app. It is off until you turn on **Configuration > Phone app**.
The code is in `jobhunter/phonelink.py`.

## Connection

- **Pairing code:** `LL1:` followed by base64url (no padding) of JSON `{v, h, p, t, f, n}`:
  - `v`: format version (1)
  - `h`: the computer's IPv4 addresses, best first
  - `p`: the port (default 8503)
  - `t`: the bearer token
  - `f`: the SHA-256 of the certificate (DER), in hex
  - `n`: the computer's name
- **TLS:** the computer's certificate is self-signed. The phone checks it against `f` (pinning) instead of a CA.
- **Token:** every request sends `Authorization: Bearer <t>`. After 10 wrong tokens in 10 minutes the link refuses
  everyone for 10 minutes (HTTP 429). **Unpair phones** on the computer makes a new token.
- **Reaching the computer:** the same Wi-Fi, or a VPN such as Tailscale (free Personal plan). The phone link is never
  meant to face the internet.
- **Bodies:** JSON, at most 64 KB. Fields not listed below are dropped. Answers are JSON with no local file paths.
  An error is `{"detail": "<message in the app's language>"}`.

## Routes

| Method | Path | Body | Answer |
|---|---|---|---|
| GET | `/api/phone/hello` | | `{app: "lockandland", version, lang}` |
| GET | `/api/queue[?open=<id>]` | | Review and waiting lists, as the app window gets them (`review`, `waiting`, `counts`, ...) |
| GET | `/api/jobs/<id>/card` | | One letter card (letter, fit notes, checks, route `web` or `email`) |
| GET | `/api/tracker` | | Applied jobs with their stage, and counts per stage |
| POST | `/api/jobs/<id>/approve` | `{override?}` | Web jobs only: `{open, copy, done}` (apply by hand). Email jobs: 409, approve on the computer |
| POST | `/api/jobs/<id>/reject` | `{reason}` | `{done}`. Reasons: `wrong role`, `location`, `salary or level`, `company`, `other` |
| POST | `/api/jobs/<id>/redraft` | | `{done}`: a new AI letter is written on the computer (about a minute); poll the card |
| POST | `/api/jobs/<id>/submitted` | | `{done}`: marks it applied |
| POST | `/api/jobs/<id>/stage` | `{stage}` | `{done}`. Stages: `applied`, `interview`, `offer`, `rejected`, `withdrawn` |
| POST | `/api/phone/search` | `{text?, stage?, min_score?, source?, limit?}` | `{jobs: [...], more}` (at most 25). Stages: `new`, `scored`, `letter_ready`, `apply_now`, `applied`, `filtered_out`, `skipped`, `error`, `any` |
| GET | `/api/phone/jobs/<id>` | | One job: list fields plus `fit`, `letter_draft`, `ad_text_untrusted`, `history` |
| GET | `/api/jobs/<id>/notes` | | The job's AI notes in the app's language: `{reasons, red_flags, gaps}` |
| POST | `/api/jobs/add` | `{title, text, company?, location?, url?, apply_email?, tailor_cv?}` | `{id, done}`. The job is scored and a letter is written on the computer, as with Add a job there. `text` is the whole ad (at least 150 characters) |

A job in `search` and `jobs/<id>` has: `id, title, company, location, remote, score, list, source, url, posted, found`,
and `tracker_stage` once applied.

## AI letters and scores

The phone does no AI. Scores and letters are made on the computer by its local AI (Ollama):
- A job added from the phone is scored, and its letter appears in `/api/queue` under `review` when it is ready.
- **Redraft** writes a new letter for a job.

The phone polls for these. It can also rely on the computer's Telegram alerts if they are on.

## Not available from the phone

Configuration, secrets, backups, accounts, CV files, sending email applications, and every other page of the app.
