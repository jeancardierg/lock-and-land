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
| CV, facts profile, letters, tailored CVs, settings, logs | The app's data folder (`%LOCALAPPDATA%\jobhunter` on Windows, `~/Library/Application Support/jobhunter` on macOS) |
| Jobs, applications and the tracker | A database in the data folder, encrypted (SQLCipher, AES-256) |
| Passwords, tokens and keys | Windows Credential Manager or the macOS Keychain |

Uninstalling the app and deleting the data folder removes all of it. The database key also needs deleting from the
keychain (service `jobhunter`) if you want no trace left.

## Services the app connects to

Each of these sees your IP address, like any website you visit. None of them gets your CV or your letters, except
where the table says so.

| Service | When | What it receives |
|---|---|---|
| Job sites (Himalayas, Jobicy, Jooble, Careerjet and the others you switch on) | Each job search | The search words and places from your Job criteria, and your free key where the site needs one |
| Ollama on your own computer | Scoring and writing letters | Everything it needs, but it never leaves your computer |
| Gmail, only if you connect it | Reading job alerts and recruiter emails; sending an email application you approved | Google already holds your mailbox. The app sends only the applications you approve, to the recipient you confirm |
| Telegram, only if you set up phone alerts | When a notice is due | A short notice and the job title, never letter text |
| OpenStreetMap services (Photon, Overpass, map tiles) | When you search for a place or open the map on Job criteria | The place you type or the map area shown |
| GitHub | Update checks and downloads | The app version and operating system (in the User-Agent) |
| ChatGPT (OpenAI) or Grok (xAI), only if you turn on their link and approve them | When you ask them about your jobs | The same as for Claude above, through a tunnel you run (Cloudflare or ngrok carry the encrypted traffic). Each one must be approved with a pairing code shown only in the app |
| An AI assistant (Claude Desktop or another MCP app), only if you connect it | When you ask it about your jobs | What it reads becomes part of your chat with that company (Anthropic for Claude): job titles, ads, scores, letters, your job criteria, and your CV facts only if you switch that on. Never passwords, keys, your contact details or file paths. Changes it asks for wait for your Confirm |
| Company review sites (Glassdoor, Indeed, Comparably, Kununu) | Only when you click a review link | They open in your own browser; the app never contacts them |

Their own privacy policies apply to what they receive.

## Phone app (optional)

If you turn on **Configuration > Phone app**, your phone app connects straight to Lock & Land on your computer over
your own network (or a VPN you run). The connection is encrypted, and only a phone with your pairing code can use it.
Nothing goes through a Lock & Land server or any other company. The phone keeps the pairing code in its own secure
storage (iOS Keychain, Android Keystore) and stores no job data after you close it. It is off until you turn it on.

## Report a problem

When you send a report, the text you see in the preview goes to the Lock & Land feedback mailbox
(lock.and.land@gmail.com) through a Google Apps Script. Device details, redacted logs and up to 3 screenshots are
included only if you tick them. A random install number, not linked to you or your computer, groups reports from
the same install. Your email address is included only if you choose to share it for a reply.

Reports are used only to fix problems and answer you, and are deleted once they are no longer needed. To see, correct
or delete a report you sent, write to lock.and.land@gmail.com with its report number.

## Your rights

If you live in the EU or the UK you can ask for a copy of the data we hold about you (only reports you sent), have it
corrected or deleted, or object to its use, by writing to lock.and.land@gmail.com. You can also complain to your
data protection authority (in Spain, the [AEPD](https://www.aepd.es)).

## Changes

Changes to this page are listed in [CHANGES.md](CHANGES.md) and in the history of this file.
