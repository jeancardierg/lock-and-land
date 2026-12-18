# Privacy

**English** · [Español](PRIVACIDAD.md)

Lock & Land is built so that your job search stays on your computer. This page lists everything the app stores, every
service it talks to and what that service can see. It covers the free app in this repository.

## The short version

- No account, no sign-up, no analytics, no tracking, no ads. The app doesn't send usage data anywhere.
- Your CV, facts profile, letters, settings and job list stay in a data folder on your computer.
- The AI that reads your CV and writes letters (Ollama) runs on your computer. Your CV is never sent to an AI company,
  unless you connect an AI assistant such as Claude Desktop, ChatGPT or Grok and switch on sharing your CV facts with it (off by
  default).
- The makers of Lock & Land only receive something from you when you press **Send** on **Report a problem**, and
  you see exactly what will be sent first.

## What stays on your computer

| What | Where |
|---|---|
| CV, facts profile, letters, tailored CVs, settings, logs | The app's data folder (`%LOCALAPPDATA%\lock-and-land` on Windows, `~/Library/Application Support/lock-and-land` on macOS, `~/.local/share/lock-and-land` on Linux), readable only by your own user account |
| Jobs, applications and the tracker | A database in the data folder, encrypted (SQLCipher, AES-256) |
| Passwords, tokens and keys | Windows Credential Manager, the macOS Keychain or the Linux Secret Service (GNOME Keyring or KWallet) |

Only the database is encrypted by the app. Your CV, letters, facts profile and logs are ordinary files, so turn on
disk encryption (BitLocker on Windows, FileVault on macOS, LUKS on Linux) to protect them if the computer is stolen.
Configuration shows whether it is on. **Export backup** writes one encrypted file that only opens with your
recovery key.

To remove everything, use **Configuration > Advanced > Delete everything**: it deletes the data folder, every
`lock-and-land` entry in the keychain and the start-at-login entry. Uninstalling alone keeps your data in case you
reinstall.

## Services the app connects to

Each of these sees your IP address, like any website you visit. None of them gets your CV or your letters, except
where the table says so.

| Service | When | What it receives |
|---|---|---|
| Job sites (Himalayas, Jobicy, Jooble, Careerjet and the others you switch on) | Each job search | The search words and places from your Job criteria, and your free key where the site needs one |
| Ollama on your own computer | Scoring and writing letters | Everything it needs, but it never leaves your computer |
| Gmail, only if you connect it | Reading job alerts and recruiter emails; sending an email application you approved | Google already holds your mailbox. The app sends only the applications you approve, to the recipient you confirm |
| Telegram, only if you set up phone alerts | When a notice is due | A short notice and the job title, never letter text |
| OpenStreetMap services (Photon, map tiles) | When you search for a place or open the map on Job criteria | The place you type or the map area shown |
| GitHub | Update checks and downloads | The app version and operating system (in the User-Agent) |
| ChatGPT (OpenAI) or Grok (xAI), only if you turn on their link and approve them | When you ask them about your jobs | The same as for an AI assistant (next row), through a tunnel you run (Cloudflare or ngrok carry the encrypted traffic). Each one must be approved with a pairing code shown only in the app |
| An AI assistant (Claude Desktop or another MCP app), only if you connect it | When you ask it about your jobs | What it reads becomes part of your chat with that company (Anthropic for Claude): job titles, ads, scores, letters, your job criteria, and your CV facts only if you switch that on. Never passwords, keys, your contact details or file paths. Changes it asks for wait for your Confirm |
| Company review sites (Glassdoor, Indeed, Comparably, Kununu) | Only when you click a review link | They open in your own browser; the app never contacts them |
| The ad's own site (the company's job board API, such as Greenhouse or Lever, or the ad page), unless you switch it off | Every 3 days, for jobs from the last 90 days, to see whether the ad is no longer listed | The address of that one ad, the app version (User-Agent) and nothing about you. Sites that block apps (LinkedIn, Indeed, InfoJobs and the like) are never visited |

Their own privacy policies apply to what they receive.

## Report a problem

When you send a report, the text you see in the preview goes to the Lock & Land feedback mailbox
(lock.and.land@gmail.com) through a Google Apps Script. Device details, redacted logs and up to 3 screenshots are
included only if you tick them. A random install number, not linked to you or your computer, groups reports from
the same install. Your email address is included only if you choose to share it for a reply.

| | |
|---|---|
| Who is responsible (controller) | The Lock & Land maintainer (GitHub: jeancardierg), lock.and.land@gmail.com |
| Why | To fix the problem you report and answer you. You ask for this by pressing Send (GDPR Art. 6(1)(b)); keeping reports to spot repeated problems is our legitimate interest in a working app (Art. 6(1)(f)) |
| Who handles it for us | Google (Apps Script and Gmail host the mailbox). An AI assistant, Claude by Anthropic, reads new reports to sort them and draft a summary for the maintainer; it decides nothing about you |
| Where | Google and Anthropic may process it in the United States, under their own transfer safeguards (such as the EU-US Data Privacy Framework or standard contractual clauses) |
| How long | 180 days from arrival, then deleted automatically. A report that is part of an open security fix may be kept until that fix ships |
| Nothing else | Reports are never sold, shared for advertising, or combined with other data |

To see, correct or delete a report you sent, write to lock.and.land@gmail.com with its report number.

## Your rights

If you live in the EU or the UK you can ask for a copy of the data we hold about you (only reports you sent), have it
corrected or deleted, restrict or object to its use, by writing to lock.and.land@gmail.com. We answer within one month. You can also complain to your
data protection authority (in Spain, the [AEPD](https://www.aepd.es)).

## Changes

Changes to this page are listed in [CHANGES.md](CHANGES.md) and in the history of this file.
