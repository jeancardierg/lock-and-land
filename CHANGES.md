# v0.7.1: one name, Lock & Land, everywhere (Dec 2026)

- **The app now uses its own name inside too.** The program is `LockAndLand.exe` in
  `%LOCALAPPDATA%\Programs\lock-and-land`, the data folder is `lock-and-land` (`%LOCALAPPDATA%` on Windows,
  `~/Library/Application Support` on macOS, `~/.local/share` on Linux), the keychain entries are under
  `lock-and-land`, the database is `data/lock-and-land.db` and the start-at-login entry, the Mac app id
  (`app.lock-and-land`) and the code itself (`lock_and_land`) follow. Nothing to do for you: update in
  Configuration > Updates as usual.
- **How your install moves over.** The update installs the new program and removes the old one. The first start runs
  on your data exactly where it was, so if the update has to be undone, the version you had finds everything in
  place. Once the update has proven healthy, the next start renames the data folder and the files in it (a folder
  you picked yourself keeps its place and name), copies each keychain entry, reads it back and checks the database
  opens with it before the old entry goes, carries waiting background tasks, your saved filters and window choices
  over, and fixes the start-at-login and Claude Desktop entries. Each step can repeat, so a power cut halfway just
  continues at the next start. Configuration > Updates says where your data folder is now. Old backups keep their
  names and stay restorable. On a Mac, macOS may ask once to allow keychain access.
- Regression tests: `tests/test_rename_lock_and_land.py` (and a build check that the old name never comes back).

# v0.7.0: Linux, AI assistants and who-hires-you filters (Dec 2026)

- **Fixed: the towns in your commute radius never filled in.** "Finding towns in the circle" asked a busy free map
  server (Overpass) whose main server dropped connections and whose backup mirror sent an error page, so each press
  waited up to about 2 minutes (longer with a slow answer) and then failed. Towns now come from a free town list
  shipped with the app (GeoNames, CC BY 4.0): every town in a 50 km circle in about 0.01 s, offline. They fill in
  by themselves when you set your home and when you let go of the radius slider; **Refresh towns** runs it again.
  Each town chip shows its distance, nearest first, grouped by 10, 25 and 50 km; towns you remove with × stay
  removed. Map tiles and place search no longer slow down while a lookup runs. Regression tests:
  `tests/test_commute_towns_dec17.py`.
- **New: Distance filter in All jobs.** With your home on the Job criteria map, All jobs can show only hybrid and
  on-site jobs within 10, 25 or 50 km or your own radius (remote jobs always stay), and each job says how far it is.
- **New: No longer listed.** Jobs whose ad has been taken down leave All jobs and every group in it (Everything
  included) and show under the new **No longer listed** group, with a grey badge that says since when and how the
  app knows. Their history, letters, answers and Tracker stage are all kept; applied jobs stay in the Tracker with
  the badge. Every 3 days the app asks each recent job's own site: the company's job board API (Greenhouse, Lever,
  Workable, SmartRecruiters), its board list (Ashby, Personio, Company watchlist), or the ad page (404 twice a day
  apart, 410, or a past closing date). Bot protection, errors and timeouts never count, and sites that block apps
  are never visited. **Mark as no longer listed** and **Still listed** buttons let you decide; your choice always
  wins. Switch the checks off in Configuration > Job sites. Ads taken down get no new scoring or letters, and a
  letter waiting for review leaves To review (one notice tells you).
- **Fixed:** the All jobs group menu showed (0) next to every group.
- **Fixes from the 0.7.0 hands-on test on Windows** (every one has its own regression test in `tests/test_qa_dec16.py`):
  - **Every confirmation box opens in front.** The recovery-key confirm and "Close Ollama too?" opened behind the
    window; they now belong to the app window and open on top of every app (Windows, and macOS brings them forward
    too). If you don't answer the recovery-key box in time, the page now says so instead of showing nothing.
  - **The app's own question box** replaces the plain "This page says" boxes, with the question first and buttons
    that say what they do (for example Replace / Keep mine in Fill from your CV).
  - **Never runs as administrator**: started from an admin PowerShell or an elevated installer, it restarts itself
    as you.
  - **Quit no longer leaves Ollama off**: if the local AI isn't running when the app starts, it is started. The
    "Close Ollama too?" question waits at most 45 seconds.
  - **Reopening right after Minimise to tray** always shows the window, and it comes back on the job you were on.
  - **Fit scores mean something again**: missing must-haves and a level above what you ticked lower the score, so
    100 is rare. Scores already in the list are worked out again once after the update (no AI needed).
  - **"Why it fits" talks to you** ("You have…", "Tienes…"), drops reasons that name tools you've never used, and no
    longer lists a language you speak as something you don't have.
  - **Letters**: broad claims your facts don't back ("advanced knowledge of security frameworks", "incident
    response") are blocked, sentences the checker doubts are taken out before review, Approve asks first if any are
    left, every letter opens with a line on why this job, and a too-short letter is written again.
  - **Fill from your CV** keeps only job titles (no employers or cities), leaves the main target for the job you
    want next, and never unticks the seniority you chose.
  - **One header on every page**, the same tabs in the same place, on one row in English and Spanish.
  - **Job criteria asks before you leave with unsaved changes** (Save / Discard changes / Stay here).
  - **Forms say what's wrong at the field**: Add a job and Report a problem mark and focus the first bad field at
    once (title, link, email, ad text) instead of a toast or a 5-second wait.
  - Switching to All jobs never shows the old review card with a live Approve button; the letter editor stays above
    the action bar; dates sent as Unix time show as dates; a Tracker stage change keeps the applied date; All jobs
    left open no longer rebuilds the whole list every 30 seconds (and stops refreshing when you're away); the
    recruiter check stops after 90 seconds so other background work doesn't wait; file pickers and dropdowns use
    the app's style.
- **Fixes from the second hands-on test** (regression tests in `tests/test_qa_dec16_retest.py`):
  - **The header is really the same everywhere now**: Job criteria, Report a problem and Configuration show the
    stats line and the live "Waiting for you (n)" count, with EN | ES and the theme buttons on the right. The data
    folder moved to the bottom of Configuration.
  - **Letters written before the update are checked again**: a letter waiting for review that still has a sentence
    the checker doubts, or is too short, is written again with the new checks, a couple at a time. If the new one
    can't pass, the letter you had stays.
  - Configuration > Updates shows which build you have (the commit next to the version).
  - Switching to Spanish translates the notes of the job you're looking at first, in seconds.
  - The window opens maximised again if you left it maximised; the Windows title bar follows light or dark mode;
    the file pickers say "Choose file" in the app's language; the recovery-key steps no longer mention a button
    that isn't there once the key is saved.

- **Fixes from the release-candidate test** (regression tests in `tests/test_qa_dec16_rc2.py`):
  - **The data folder is always a folder of its own.** Choosing a drive (like `F:\`), your user folder or a folder
    that already holds other files now uses a "Lock and Land" folder inside it, in the installer and in the app.
    The private-access step never touches anything that isn't the app's own. If your data is already in a shared
    folder, the app moves only its own files into a folder of their own when it next starts, and Delete everything
    removes only the app's own files there (it says so before the Yes/No box, not after).
  - **Sentences the checker doubts are always taken out of new letters**, also when the letter gets shorter than
    the aim and when the check runs later in the background.
  - **"Why it fits" only lists points for the job**; drawbacks move to a new "Against it" list, and an empty list
    says so instead of showing a dash.
  - **Fill from your CV reads whole items**: job title words like "business" or "developer" no longer count on
    their own, lines a PDF broke mid-sentence become one fact, and duty sentences are no longer listed as skills.
  - **A tailored CV with a red check is never attached or offered**: a skill, bullet or summary line that fails
    is left out, and if a red check still stands the standard CV is used until you build it again. Screening
    answers go through the same second-opinion check as letters.
  - **Delete everything starts you from a clean slate**, also when you open the app again straight away: the
    next start first finishes deleting the old files, clears the keychain and start at login again, then shows
    first-run setup. Before, opening it within seconds found the old encrypted files with a new key and needed a
    reinstall.
  - **The Yes/No boxes from the computer** (recovery key, sending an email, deleting data and the rest) are in
    Spanish when the app is.
- **Privacy and security in line with ISO 27001, GDPR and CIS Controls.** A gap audit against all three found
  nothing unsafe, and everything it found is now fixed (see [docs/COMPLIANCE.md](docs/COMPLIANCE.md)):
  - **Export backup now writes one encrypted file** (`.llbackup`) that opens only with your recovery key, so a lost
    USB stick shows nothing. **Import exported backup** puts it back on a new computer. Older `.zip` exports still
    import.
  - **New: Delete everything** (Configuration > Advanced) removes the data folder, every keychain entry and start
    at login, after a native confirmation.
  - **Your data folder is private to your account**: mode 700 on Linux and macOS, and an owner-only permission list
    on Windows when you keep it outside your user folder (for example on D:).
  - **Disk encryption is now checked on Linux too** (LUKS), next to BitLocker and FileVault.
  - Sensitive actions leave a `security:` line in the log (no secrets, no addresses).
  - **PRIVACY.md** now names who is responsible for Report a problem, why reports are kept, who handles them
    (Google, and Claude to sort them), where, and for how long: 180 days, then they are deleted automatically.
  - **SECURITY.md** has a severity scale with fix times, and what happens if a key leaks or the mailbox is breached.
  - Every installer includes the licence notices of everything it bundles (THIRD-PARTY-NOTICES.txt). Each release
    carries a software bill of materials and GitHub build provenance; CodeQL checks the code on every change; the
    tests can no longer reach the internet.
- **Code scanning clean-up.** All 62 CodeQL alerts were checked (see [docs/code-scanning.md](docs/code-scanning.md)):
  - If the Adzuna key test failed, the error on the Configuration page could include your Adzuna key. Error messages
    on the pages are now short plain words ("the service answered HTTP 500", "could not connect"); the details go to
    the log, which hides keys.
  - Text from outside (an AI assistant's tool name, a file or backup name) can no longer add fake lines to the log.
  - Pasting a CV with odd spacing can no longer freeze the setup step; email checks are faster on long input.
- **Safer on Linux.** The questions the app asks before a risky step (sending an application email, showing the
  recovery key, restoring a backup, turning on AI assistants or the ChatGPT/Grok link) now really appear on Linux,
  through zenity or kdialog. With neither installed the step is refused with a message saying what to install,
  never let through. The app's private channel moves to your own runtime folder instead of the shared /tmp.
- **Filters never hide a job on a weak hint.** Only a sure sign (a clear phrase, the job site, your list or your
  correction) or the AI naming the kind itself hides a job; a weak hint keeps its badge and Score down. "ETT" in a
  company name is matched in capitals only, so Swedish firms named "Ett ..." are no longer taken for temp agencies.
- **ChatGPT/Grok link hardened.** Tool calls reach only the assistant tools. The approval page warns, and asks for a
  tick, when the return address isn't ChatGPT's or Grok's. A stranger can no longer use up your pairing code, a
  bad refresh request no longer signs the real assistant out, and at most 16 connections are served at once
  (extra callers get a clean "busy, retry" reply, which Windows used to cut off).
- **All jobs remembers your filters, and says so.** The filters were already kept between visits; now a note next
  to the job count says "Filters saved for next time" with a Reset button whenever they differ from the defaults. A
  saved source with no jobs left no longer hides everything while the menu says "All sources", and a filter chip
  added by a newer version starts switched on instead of quietly hiding those jobs.
- **The Muse shows as Paused, not Failing.** The Muse closed its free jobs API in November 2026 (every request
  now answers "not found", and its search pages sit behind a browser check Lock & Land doesn't get around). The
  source stays in the list, marked Paused with a plain explanation, is looked at once a day instead of every fetch,
  and starts working again by itself if The Muse brings the API back. A site whose free feed is closed no longer
  counts as a failure or sends a "failing" alert.
- The paused phone app is no longer in the repository; about 70 lines of unused code are gone.
- **Dependencies brought up to date, and kept there.** GitHub Actions moved to their Node 24 releases (checkout v7,
  setup-python v7, upload-artifact v7, download-artifact v8), which ends the Node.js 20 deprecation warning. Python:
  soupsieve 4.1.4 (fixes three CSS-selector denial-of-service advisories), cryptography 51.0.1, pydantic 2.14.4,
  pypdf 7.2.0 and other minor updates; httpx replaced by httpx2 for the test client.
  Dependabot now proposes one grouped update per ecosystem every Monday. Building from source needs Python 3.11.5+.
- **New: Linux.** Each release now has `LockAndLand-<version>-x86_64.AppImage` for 64-bit Linux (Ubuntu 22.04,
  Debian 12, Fedora 36 or newer): one file, no installation, no administrator password. It uses the desktop's own
  window engine (WebKitGTK), tray icon (AppIndicator) and keychain (GNOME Keyring or KWallet), shows desktop
  notifications, can start at login, and updates itself from Configuration > Updates like the Windows and Mac apps
  (the old AppImage is kept for an automatic rollback). The setup guide lists the one install command if a desktop
  lacks WebKitGTK.
- **New: ask Claude about your jobs.** Configuration > AI assistants connects Claude Desktop (and other local MCP
  apps such as Codex CLI, Cursor or LM Studio) to Lock & Land. Claude can search your jobs, read an ad and its letter,
  see your review queue, tracker and criteria. It works on this computer through a small helper,
  `lock-and-land-mcp`, with no network port. Off until you switch it on; CV facts only if you tick that too.
- **New: ChatGPT and Grok.** Configuration > AI assistants > ChatGPT and Grok lets them use the same tools through a
  free tunnel you run (cloudflared or ngrok); Lock & Land itself listens on this computer only. Each assistant is
  approved once in your browser with a 6-digit pairing code that only the Lock & Land window shows (OAuth with PKCE;
  access tokens last 1 hour, refresh tokens 30 days and change on every use; Disconnect all ends them). An access key
  is there for assistants that take a key instead. New read-only `search` and `fetch` tools work on every ChatGPT
  plan, including Free and Pro, which may only use read tools. Off until you turn it on.
- **Assistants can't change anything by themselves.** Adding a job, skipping one, moving a tracker stage or adding a
  note becomes a proposal under **Waiting for you**, and runs only when you press Confirm. No assistant can apply,
  send an email, open a browser or read passwords and keys.
- **New: who hires you.** Every job is tagged by who would employ you (consultancy / outsourcing, temp agency
  (ETT), recruitment agency) and how (freelance / autónomo, fixed-term). Job criteria has a new "5. Who hires you"
  card: Hide, Score down, Show or Prefer for each kind. New installs start with Show everywhere, and jobs with no
  clear sign are never hidden.
- Tags come from the job site itself where it says so (BA Jobsuche, NAV, Platsbanken, remote boards), Spain's ETT
  disclosure rule, a starter list of large firms plus your own list, phrases in 11 languages, and the local AI's
  reading of the ad. Each tag shows its reason; **Not right?** corrects one job or a whole company.
- All jobs gets filter chips for the tags. A freelance day or hourly rate is compared with your salary floor as a
  rough employee equivalent (rate / 1.3).

# v0.6.5: first release from the public repository, security and reliability fixes (5 Dec 2026)

- **Built in the open.** This release is built, tested and signed by GitHub Actions in the public lock-and-land
  repository. Installers are uploaded by a separate job, and the update manifest is signed only after approval. The
  build installs exact, hash-checked packages. pypdf and Pillow are updated, which clears their known advisories.
- **Updates:** a signed update notice now has an expiry date, so an old one can't be replayed. A rollback only runs
  an installer it can verify.
- **Stricter app window:** pages run only the app's own scripts, so stray markup in a job ad can't run code.
- **Changing where alerts and mail go** (Telegram bot or chat, Gmail app password, Google sign-in file) now asks you
  in a system Yes/No box. Telegram is linked with a 6-digit pairing code.
- **Job ad pages** are checked again when the connection is made, so a site can't redirect the app to your own
  network.
- **Report a problem:** the form's script checks screenshots are real images and has a global hourly limit.
- **New: Export backup** (Configuration, Advanced) saves the database backup, your facts, CVs and settings to a folder
  you choose, such as a USB stick. Secrets stay in your keychain.
- **Job sites that keep failing** are flagged after 3 failures in a row, and you get one alert.
- **Tidier data folder:** console.log is rotated and redacted, files from the removed browser feature are deleted,
  and only the newest replaced database copy is kept.
- **Saved job site passwords** from older versions can be shown once to save them in your password manager, then
  forgotten. The app no longer uses them.
- Removed: the old `run` command and unused vision-model settings. Työmarkkinatori is marked "not yet tested".

# v0.6.4: Recruiters tab, safer letters and backups (4 Dec 2026)

- **New: Recruiters tab.** Every recruiter email with the reply the local AI drafted for it, newest first: copy the
  reply, open the email in Gmail or LinkedIn, mark it Answered, ask for a new draft, or mark Not a recruiter. Their
  email is shown as plain text only, and the app never sends these replies. Phone alerts for recruiter emails open
  this tab.
- **Fixed:** every page broke with opentelemetry-api 1.46.0; it is now pinned to 1.45.3.
- **Letters you asked for** survive Pause, quitting or an Ollama crash instead of being dropped.
- **Recruiter emails:** one problem email can no longer block the others.
- **Job ad pages** are capped at 2 MB and 60 s, so a huge or slow page can't hold up fetching.
- **Backups** keep a real week of copies and always keep the rollback copy from the last update.
- **Sent today** counts in your local time.
- Removed leftover code from dropped features (form filling, the old recruiter send path).
- Build: pull requests run the tests only; installers are built for release tags or a manual run.

# v0.6.3: stability release, about 60 fixes from the bug hunt (4 Dec 2026)

- **No more double sends:** pressing Send again while an application email is sending, double clicks on Add a job,
  Approve or Tailor CV, and two quick tray clicks all do the action once.
- **Settings are safe:** Configuration saves can no longer wipe or lose changes in config.yaml, and saved choices
  (language, theme, close choice, filters, palette) no longer vanish. "Your own colours" keeps your colours.
- **Restart, restore, data-folder move and updates:** they wait for the old app to really exit, only one app runs per
  data folder, quick restarts after an update no longer roll it back, a damaged folder-change request no longer
  crashes every start, and unreadable backups give a clear message. Two backups at once both succeed.
- **Nothing hangs for ever:** a stuck window connection, a job board that trickles bytes, or Ollama crashing or
  hanging no longer freeze pages or fail queued jobs. Configuration no longer waits on Ollama when it opens, and
  Ollama is reached at 127.0.0.1 (old configs are rewritten).
- **Alerts:** alerts sent at the same moment, held Telegram alerts after a failed send, and a daily summary set
  inside quiet hours are no longer lost; long batched Telegram messages are no longer cut; filtered or rejected
  jobs are no longer announced as strong matches.
- **Privacy:** alert text and job links are no longer logged, more secrets are hidden in problem reports (window.log
  is redacted too), and job link fetches can't be redirected to this computer or your local network.
- **Report a problem:** the preview no longer waits up to 50 s, failed sends say what went wrong, and broken or
  refused reports stop being retried for ever.
- **Pages:** To review keeps a half-typed screening answer and reloads less; All jobs explains jobs in "error" and
  isn't re-sent when nothing changed; EN/ES switch keeps your tab and card (and the tray menu follows); Drop it works
  on every waiting card; Configuration opens at the asked section, no longer jumps, and Advanced stays open;
  more Spanish on Configuration; Backups shows local time.
- **Fetching:** a failed fetch no longer skips a job board for a day, Fetch now while paused really fetches, and jobs
  with non-Latin titles are no longer treated as duplicates.
- **Fixed:** first start could fail with "duplicate column name: ats"; Updates no longer says "Up to date" after a
  failed check, and Skip this version is kept during a check; tray icon status and tooltip language.
- **Build:** every dependency is pinned to an exact version, and installers build only after the tests pass.

# v0.6.2: no more frozen window after a tray click (4 Dec 2026)

- **Fixed:** on Windows the window could freeze (Not Responding, stuck on Loading) after a tray menu click such as
  Report a problem. The window is now brought to the front without blocking, and page scripts have a time limit.
- **Fixed:** pages could wait for ever if a window or a second start closed mid-connection. The app keeps
  answering, and every request has a time limit. Tray Open no longer un-maximises the window.
- **Report a problem:** each waiting report is sent once (it could go out 3 or 4 times), Sending can't hang for
  good (75 s limit), and Use my connected email no longer keeps the page on Loading when offline.
- The window self-test now clicks the tray's page items many times and runs in the build checks.

# v0.6.1: Mac updates from inside the app, Report a problem fixed (3 Dec 2026)

- **Fixed:** in the installed app, Report a problem showed "Lock & Land isn't answering" because its page was
  left out of the build. Every page is now bundled automatically, and a test checks it.
- **Updates install from inside the app on Mac too.** Download the update, then Install now or Install when I
  quit: the new app is copied out of the verified disk image next to the installed one, checked (version and
  signature), and swapped in after the app closes safely; it then opens again. The previous app is kept until the
  new one has started properly, and put back by itself if it doesn't. If your account can't change the folder the
  app is in (a standard account and /Applications), the card says so and offers the download page; moving the app
  to the Applications folder in your home folder lets it update itself.

# v0.6.0: updates from inside the app (3 Dec 2026)

- **Update check.** Once a day Lock & Land asks the public GitHub releases whether a newer version is out and
  tells you once per version (desktop alert on; Telegram only if you switch it on under Notifications). It reads
  one small file signed with Lock & Land's own key and ignores anything whose signature doesn't match. New card:
  Configuration → Updates (installed version, Check now, Skip this version, how often, ask or only tell me).
  Store copies never check.
- **Updates install from inside the app (Windows).** On Configuration → Updates: **Download the update** (first
  yes), then **Install now** or **Install when I quit** (second yes). The download must match the size and SHA256
  in the signed release file. Installing backs up and checks your database, closes the app the safe way (an email
  being sent always finishes), installs silently and opens the new version. If the new version fails to start
  twice, the version you had is put back by itself (and the pre-update backup restored if the database changed).
  Mac and Linux keep the download-page link for now.
- **Report a problem, from inside the app.** A new page (header link, review tabs and the tray menu) for bugs,
  feature ideas and questions. It can add device details (app and OS version, processor, memory, graphics card,
  free disk, local AI status, which sources are on), the last 200 log lines and up to 3 screenshots (add a file or
  paste one). Logs have names, folders, email addresses, phone numbers and keys removed, and the page shows exactly
  what will be sent before anything leaves the computer. Reports go straight to the feedback inbox; offline ones
  wait and go out later, and your own email app is the fallback. Not switched on until the feedback inbox exists.
- **Employer review links on company names.** Point at (or Tab onto) a company name in To review, Waiting for
  you, All jobs or Tracker, and a small card offers links to that company's employee reviews on Glassdoor,
  Indeed and Comparably, plus Kununu for jobs in Germany, Austria and Switzerland. Links use the ad's country
  site (es.indeed.com, glassdoor.es…) and open in your browser. Lock & Land never reads these sites and shows
  no score. Tune it under Configuration → Employer review links: sites and order, hover delay, position, look,
  and where it shows.
- **Typing is no longer interrupted while the AI models download.** Configuration refreshed itself every few
  seconds to move the progress bar and rebuilt the whole page each time, so the box you were typing in lost its
  focus, caret and text, and open sections folded shut. Background refreshes now patch only what changed (Windows
  and Mac). Same for the wait while you sign in to Google.

# v0.5.4: the language note speaks your new language (28 Nov 2026)

- The note on the EN | ES switch is now written in the language you are switching to, so it can be read before
  switching. Includes the v0.5.3 changes below.

# v0.5.3: quitting stops everything (28 Nov 2026)

- **The window's X asks** whether to minimise to the tray (the app keeps fetching and writing letters) or quit,
  with **Remember my choice**. Change it later in the tray menu: When I close the window.
- **Quit stops all background work at once**: letters being written, fetching, batches. If something is still
  running after a moment, a **Stopping… 10 s** window counts down with a **Quit now** button, then the app
  force-closes whatever is left, including its window. Before, Quit could wait up to 10 minutes for a reply from
  Ollama with the tray icon still showing.
- **Close Ollama too?** Quit asks when a local Ollama is running. No keeps Ollama running and only frees the
  memory its models use on the graphics card.
- An email being sent always finishes (and is recorded) before the app closes, so it is never sent twice.
- Backups are written to a temporary file and renamed when complete, so a backup cut off by a force-close or a
  power cut never shows up as a backup you could restore.

# v0.5.2: Spanish, light/dark mode and colour themes (28 Nov 2026)

- **Spanish for the whole app.** An EN | ES switch on every page; the tray, notifications and errors follow it.
  Statuses, counts, check messages and work-mode labels are shown in Spanish too. Notes the local AI wrote (fit
  reasons, red flags, missing skills, checker doubts) are translated once by the same local model and kept in the
  database per language; a note on the switch says this part can take a few minutes. README.es.md is the Spanish
  README.
- **Light or dark mode** with one click on every page, and text boxes that stay readable in both.
- **Colour themes** with a live preview and a contrast guard that refuses unreadable combinations.
- Includes the country-based job sources (phases 2 to 4) below.

# Finland: Työmarkkinatori, opt-in (27 Nov 2026, phase 4)

- New source **Työmarkkinatori** (Finland's public job market, run by KEHA-keskus). Free, but access is by
  application: accept the terms and send the activation notice at tyomarkkinatori.fi; KEHA-keskus sends the
  credentials. Save them on Configuration (TMT_API_KEY) and turn the source on. Never switched on by itself.
- Searches published postings since max_age_days (optionally only some municipalities), matches titles locally (the
  API has no keyword search) and names the source on every card, as the terms require. Built from the published API
  description; not yet tried with real credentials.
- Checked and still closed in Nov 2026: France Travail's job API (withdrawn) and CareerOneStop (new users need board
  approval). France and the US are covered by Jooble, Careerjet, job-alert emails and USAJOBS instead.

# Jobs from the alert emails of big job sites (27 Nov 2026, phase 3)

- New source **Job-alert emails**: reads the alert emails Indeed, StepStone, InfoJobs, Seek, Computrabajo, JobStreet,
  Naukri and Canada's Job Bank send you, from Gmail (API or app password), the way LinkedIn alerts already worked.
  These sites have no free API and forbid scraping, so the app never visits them: you set up alerts on the sites
  for your countries (Configuration lists them with links), and their emails bring the jobs in.
- Only the sites that cover your country and relocation countries are searched (Indeed everywhere). Tracking
  redirects in the emails are followed to the real ad link; the card says the full description is on the ad.
- Switched on by itself once Gmail is connected. Ad pages of these sites (and Glassdoor, LinkedIn) are on the
  never-fetch list, so the description enricher doesn't touch them.

# National job sites: Latin America, US, Norway, Germany (27 Nov 2026, phase 2)

- **Get on Board** (no key): tech and digital jobs in Latin America. On when you live in or would move to a LATAM
  country; keeps jobs in your countries and remote ones open to you. Each job links to Get on Board to apply.
- **USAJOBS** (free key): US federal jobs. Save the key and the email you registered it with on Configuration
  (USAJOBS asks for that email with every request). On for people in the US once the key is saved.
- **NAV** (Norway, free, no account): uses NAV's public token and fetches a fresh one when NAV rotates it. If you
  have your own NAV token, save it as an optional key and it's used instead. The feed is read from its newest page
  and followed forward on each run. Suggested for people in Norway, or moving there with Norwegian.
- **Bundesagentur Jobsuche** (Germany): off unless you turn it on, because there is no official API (it uses the
  shared id of the agency's own site, with this app's own User-Agent; the v6 search endpoint).
- **Jooble keys per country**: on the Jooble row, each country you'd move to gets its own key field
  (`JOOBLE_API_KEY_<code>`). The key test now uses your country's Jooble site and Careerjet locale.

# Job sites picked from the country you live in (27 Nov 2026)

- **Job criteria** has two new fields: **Country you live in** (filled from your home city or your CV) and
  **Countries you'd move to**. With your work mode and languages they decide which job sites are searched
  (`lock_and_land/sources/select.py`). Every site stays in the app; this only switches them on or off.
- Remote boards (Himalayas, Remotive, Jobicy, We Work Remotely, Working Nomads, RemoteOK, HN) keep only jobs open to
  where you live: your country, its regions (EU, Europe, EMEA, CET, LATAM, North America, APAC...) and "worldwide".
  This replaces the fixed Spain/EU list. Countries and regions live in `lock_and_land/regions.py` (about 90 countries).
- **Jooble** uses your country's Jooble site and your home city; a country you'd move to is searched too when its own
  key is saved as `JOOBLE_API_KEY_<code>` (for example `JOOBLE_API_KEY_DE`). **Careerjet** uses your country's locale
  (es_ES, de_DE, pt_BR, en_CA...) and searches up to 4 relocation countries as a whole.
- National sites follow the country: JobTech for Sweden, Arbeitnow for Germany/Austria/Switzerland (and its remote
  EU jobs), The Muse for the US, Canada and the UK. A relocation country whose ads are mostly in a language you don't
  list is left off, with the reason shown. Remote only turns off on-site-only national sites.
- **Configuration → Job sites** says why each site is on or off ("remote jobs open to Spain", "you live in Spain (add
  the free key to use it)"). Your own Turn on/off is kept as **Your choice** and wins over the suggestion;
  **Reset to suggested** forgets those choices. An existing install keeps any on/off it had changed from the
  defaults. Sites that need a free key are only switched on once the key is saved, so nothing nags you about keys.
- Configs with no country set keep the old Spain/EU behaviour. The example config no longer hard-codes Spain for
  Himalayas, Remotive, Jooble and Careerjet.

# Tracker is back, in the app window (27 Nov 2026, v0.4.1)

- The Tracker lived in the old Streamlit dashboard and went away with it when the local server was removed on 23 Nov.
  Nothing was lost: the stages stayed in the database. It is now a **Tracker** tab in the window.
- It lists every job you applied to (sent by email or marked with I applied), last change first: stage, title,
  company, location, the date it last changed and a link to the ad. Click a row for the same details as All jobs.
- Change the stage (Applied, Interview, Offer, Rejected, Withdrawn) from its menu; it saves straight away and is
  logged in the job's history. Stages set in the old dashboard show up as they were.
- A stage change only ever touches jobs you applied to, and doesn't count toward the daily send limit.

# A CV tailored to each ad, and adding a job by pasting its ad (23 Nov 2026)

- **Tailor CV** on a letter card (and on the Waiting tab) builds a one-page ATS CV for that ad, as PDF and Word, in
  `applications/<job id>/` of the data folder (`<Name>_CV_<Company>.pdf`). English or Spanish to match the ad.
- Built only from the facts profile, nothing invented: real titles, employers and MM/YYYY dates from `experience`,
  skills from `skills_verified` (ones the ad names first; a tool you only have a phrasing rule for, like Jamf, is
  shown in the rule's own words, never bare), achievements word for word (closest to the ad first; 6 for the current
  job, 4 for earlier ones), the career break with its fixed line. The 2-3 sentence summary is written by the local AI
  and checked sentence by sentence like letter claims; a failing sentence is dropped, and if none pass the summary is
  made of your summary facts.
- ATS layout: one column, real heading styles (Professional Summary, Skills, Work Experience, Education, Languages),
  no tables, text boxes, headers, footers or images, left-aligned text that PDF readers extract cleanly.
- The card shows a keyword report: the ad's tools and your target keywords that are on the CV, and the ones that
  aren't (never added). Open CV, Open in Word, Show folder, Build again.
- Email applications attach the tailored PDF once one is built; each card can switch back to the standard CV.
  Web hand-offs say which file to upload.
- On demand only. `tailored_cv.auto: true` in config.yaml builds one with every letter. Redrafting a letter keeps the
  CV. A CV problem never blocks the letter: the card shows what went wrong.
- **Add a job**: a new tab to paste an ad (title, text; company, location, link and email optional), for sites behind
  a sign-up wall such as Jobleads or ads that arrive by message. The job is scored and gets a letter whatever its
  score, plus a tailored CV when "Tailor my CV too" is ticked. Source `pasted`; the same title and company twice is
  refused.
- New dependency: fpdf2 (pure Python) for the PDF. It uses Calibri or Arial from the system when present.

# No local server left anywhere; downloads on the Releases page (23 Nov 2026)

- The app has had no web server since the window moved to a private pipe. Now the leftovers are gone too: the
  `review` and `dashboard` commands, the old Streamlit dashboard, the v0.3 PowerShell scripts in `scripts/`, the
  `review:` section of config.yaml (host, port, phone access) and the optional link in Telegram alerts that pointed
  at it. Streamlit and uvicorn are no longer dependencies.
- README, DESKTOP.md and SECURITY.md describe the app as it is: no open port, only outgoing connections.
- Installers are published on the GitHub Releases page; the README links to the latest release.

# Automated applications removed: every web job is a hand-off (23 Nov 2026)

- Bot protection (Cloudflare, DataDome, PerimeterX and similar) blocks automated form filling too often, so the app no
  longer drives a browser at all. Gone: ATS form filling, account sign-up and sign-in, verification-email links,
  bot-check waiting, the Lock & Land Chrome/Edge profile, the sign-in browser, the "Browser to use" setting, the
  browser queue and the `fill` / `try-form` commands. Playwright is no longer bundled, so the installer is smaller
  and Google Chrome is not needed.
- "Approve & fire" is now **Approve & apply** (or **Approve & send** for jobs with an email address). For a web job
  it copies the letter plus any answered screening questions, opens the ad in your usual browser and puts the job on
  the Waiting tab. Apply there, then press **I applied**. The Waiting tab also has **Copy letter** to copy it again.
- Email applications through Gmail are unchanged (recipient shown, two confirmations, CV attached).
- Passwords that the previous build saved for job-site accounts stay in the keychain. The Waiting tab lists them as
  "Saved job site passwords" with Copy (after the OS pop-up) and Forget.
- Drafting, fact checks, scoring, sources and tracking are unchanged. The old `browser:` section in config.yaml is
  ignored, and the old `data/browser` profile folder can be deleted by hand.

# Security checks after Approve & fire, browser choice, "Configuration" (23 Nov 2026)

- Approve & fire on a Himalayas job stuck on Cloudflare's "Performing security verification" page. The app loaded the
  page, didn't recognise that wording, filled nothing and gave no message, so Chrome just sat there.
- Full-page bot checks (Cloudflare "Just a moment...", "Performing security verification", DataDome, PerimeterX
  "Press & hold") are now recognised. The app never clicks or answers them: it brings the window to the front, sends a
  notification ("please complete the check in the Lock & Land window"), shows the same on the Waiting tab, and
  carries on filling by itself once the real page appears. The same happens if the employer's own site shows a check.
- If the check isn't finished within 5 minutes (`browser.challenge_wait_s`), the job stops cleanly: nothing filled,
  moved to "Needs you" with a plain reason, tab left open so you can apply there and press "I applied".
- Job boards (Himalayas, RemoteOK, WWR, Working Nomads, Jobicy, Remotive, The Muse, Arbeitnow, Jooble, Careerjet,
  Findwork): the app follows the ad's Apply link to the employer's real form, in the same tab, instead of filling the
  board's own search or newsletter boxes. Never into LinkedIn, Indeed, InfoJobs or Glassdoor.
- No more stray about:blank tab: the empty tab Chrome opens with is reused for the first job.
- The "Chrome is being controlled by automated test software" bar is gone (as in the sign-in window). Nothing else is
  hidden from sites: no stealth, no fingerprint changes, captchas are always yours.
- Connections is now called **Configuration** (old /connections links still work). It has a "Browser to use" choice:
  Google Chrome or Microsoft Edge, each with its own Lock & Land profile. Your everyday browser profile can't be
  used: Chrome (since version 136) and Edge refuse to let an app drive it. Pass a site's check once in the sign-in
  browser and the profile remembers it.
- The Waiting card's "Open the ad" is now "Open in my usual browser", the hand-off for sites that keep blocking.

# Fix: "database is locked" when saving an edited letter (23 Nov 2026)

- Saving a hand-edited letter (Save and recheck) or approving could wait 30 s and fail with "database is locked".
  Cause: the recruiter mail poll re-sees messages it already stored; the duplicate INSERT failed and left its
  transaction open, so that background thread kept the database's write lock until its next write. The same could
  happen when a job board re-listed a job under a new title.
- Every database write now commits or rolls back on its own, a leftover open transaction is closed (and logged) the
  next time that thread uses the database, and embeddings are saved per batch instead of holding vectors.db locked
  while the local AI works.
- If the database is ever busy, the window now says plainly that nothing was saved and to try again.
- The background second-opinion check no longer overwrites the result of a letter you edited while it was running.

# Accounts on job sites (23 Nov 2026)

- When a form needs an account (Workday, SuccessFactors, Taleo, iCIMS, or any page with a password box), the
  "Waiting for you" card offers: Create account for me, Sign in for me (once saved), Show me the steps,
  Find the verification email, and Account made: fill the application.
- Create account for me asks in an operating-system pop-up first. After Yes, the app's Chrome fills the sign-up form
  with your email, name, phone and country from the checked facts profile and a generated 16-character password.
  It never ticks the site's terms, never solves a captcha and never presses Create account or Sign in: those are
  outlined for you. The only click it makes is on a plain "Create account" link while no sign-up form is showing.
- Passwords are saved only in Windows Credential Manager or the macOS Keychain (one entry per site), never in the
  database, config, logs or screenshots. "Job site accounts" on the Waiting tab lists the sites; copying or forgetting
  a password asks in the OS pop-up.
- If you say No (or do it yourself), the card shows step-by-step instructions with Copy buttons and a generated
  password. The verification-email check reads your mailbox for 15 minutes and only offers links to the same site;
  opening one asks first.

# Security hardening (23 Nov 2026)

- The riskiest actions now ask in an operating-system dialog that page script can't click: showing or restoring the
  recovery key, sending an application by email, and moving the data folder. Outside the desktop app
  (`python -m lock_and_land review`, tests) nothing changes.
- Every page in the app window carries a Content Security Policy: no remote scripts, frames, plugins, form posts or
  `<base>` tricks. `LOCK_AND_LAND_NO_CSP=1` turns it off if a WebView version ever objects.
- Earlier the same day (PR #5): job links are safe in the review page, `javascript:` links don't run, the dev server
  refuses cross-site requests, API keys are kept out of the log (which now rotates), ad links to local or home-network
  addresses aren't fetched, and CI is pinned with SHA256 checksums for each build.

# Local AI suggestions per device (23 Nov 2026)

- Connections -> Local AI now detects this computer (OS, CPU, RAM, NVIDIA/AMD/Intel GPUs and VRAM via nvidia-smi or
  the Windows display-adapter registry, Apple Silicon unified memory and the GPU share macOS allows) and Ollama
  (installed, running, version, installed models, and how much of each loaded model really sits on the GPU).
- It suggests a model, quantisation and context per task (letters, scoring, fact check, embeddings), explains why,
  warns on weak hardware with a fallback (3B models, or Ollama on a stronger computer), and offers a bigger letter
  model when it would run partly on the CPU. "Use these settings" writes `llm.models` + `llm.num_ctx` (backup kept)
  and downloads what's missing with progress. "Start Ollama" button when it's installed but not running.
- New `llm.num_ctx.<task>` (per-task context); `python -m lock_and_land doctor` reports whether the models suit the machine.
- First run: "choose the local AI models" appears in Setup needed until a suggestion has been applied.

# v0.3 (21 Nov 2026): grounded letters, review gateway, form pre-fill

Phase 1: fact grounding (all local, no paid API)
- `facts/master_profile.json`: ~43 atomic facts with IDs, ownership level (supported → designed) and never-say rules,
  verified skills, fixed career-break line, names never to mention, and a Q&A bank (work authorisation, sponsorship...).
- Letters are generated as JSON constrained by Ollama `format`: every claim sentence must cite fact IDs from an enum of
  the retrieved facts. A deterministic validator blocks numbers, tools or stronger verbs not in the cited facts,
  certifications, salary figures, false titles, colleague names and health details; a 7B second opinion lowers the score.
  Up to 3 rewrites with the validator's feedback. Fixes v0.2's false positives (e.g. "Led delivery" of Intune).
- Retrieval with bge-m3 embeddings (numpy, cached in SQLite). Must-haves with no matching fact show as gaps.
- Full job ads from public ATS endpoints (Greenhouse, Lever, Ashby, Workable, SmartRecruiters, Personio, JSON-LD).
- Removed the Anthropic provider and key. LinkedIn alert parser no longer stores the title as the company.
- Optional IMAP/SMTP mail backend with a Gmail app password (no 7-day OAuth expiry).

Phase 2: review gateway
- Job state machine (queued → extracted → scored → generated → needs_review → approved → submitting → awaiting_click →
  submitted, plus filtered / relocation / needs_human / rejected / failed). Every change is a guarded update plus a
  `job_events` row in one transaction: a double click can't approve or send twice.
- `migrate` backs up the database first. v0.2 drafts go back to `scored` for grounded rewriting.
- Local queues (Huey on SQLite): main (ingest every 3 h, recruiter mail, notifications), gpu (one model at a time),
  browser (one Chrome window). Windows toast notifications; optional Telegram (title + link only).
- Review page on :8502 with A/E/R keys, fact tooltips, checks, editable answers saved to the Q&A bank.

Phase 3: form pre-fill that stops at Submit
- Playwright drives your installed Chrome with a separate profile. Adapters for Lever, Ashby, Workable, Greenhouse,
  Workday (first page only) and a generic label matcher (EN/ES). Values come only from config, the master profile,
  the Q&A bank and the answers you reviewed. CV and letter PDF uploaded.
- Never clicks Submit, never solves or hides captchas, no stealth plugins, never opens LinkedIn/Indeed/InfoJobs/Glassdoor.
  Voluntary equal-opportunity questions get "prefer not to say" where offered; consent boxes are left for you.
- Confirmation page detection moves the job to `submitted`; closed tabs and blockers move it to "needs you".
- Daily cap (`limits.submissions_per_day`, default 15).

# v0.2 (20 Nov 2026): review fixes + CV integration
- Attachments point at your final CV PDFs; sends are blocked while a PDF still has contact placeholders.

Safety
- Removed Playwright and all LinkedIn browser automation (login, pre-fill). LinkedIn's terms ban automated activity, and
  pre-filling through a driven browser was still automation. Now: copy the draft, open the link in your own browser.
- Gmail scope narrowed from `gmail.modify` to `gmail.readonly` + `gmail.send`.
- Background runs never start the OAuth browser flow (the old code could hang the scheduled task for an hour); expired
  or revoked tokens fail fast with "run gmail-auth".
- Email sends: exact recipient shown, "I've reviewed" tick required, single valid recipient enforced (no comma lists from
  job ads or Reply-To), CR/LF stripped from subjects, double-click can't send twice (atomic claim), Reply-To re-checked at send.
- Applications are no longer sent silently without the CV when the PDF is missing: the send is blocked.
- Job/recruiter text is marked untrusted in prompts (prompt-injection hygiene). Dashboard bound to 127.0.0.1, only http(s) links rendered.

CV integration
- `cv/` holds up to three CV variants (main, lead, Spanish); the app picks the variant per job and attaches the matching PDF.
- Profile, targets, markets (Barcelona hybrid / remote EU), minimum salary, keywords and drafting rules wired into config.
- Phrasing rules for tools you only know indirectly (for example "Jamf-comparable").

Other fixes
- Off-target sources/queries dropped (Sweden JobTech off, Adzuna Spain only, Remotive customer-support category removed,
  Arbeitnow remote-only). Removed IT support / service desk queries; first-line roles excluded.
- Keyword bonus (+2 per target keyword, max +10) on top of the Ollama score, shown in the dashboard.
- Scoring uses the CV variant that fits the job. SQLite busy timeout raised for scheduler + dashboard running together.
- Logging works under pythonw (no stderr). `gmail-auth` warns if profile.email doesn't match the authorised account.
- Tests: 8 → 16.

Later on 20 Nov
- Drafting provider switch: `llm.drafting.provider: ollama` (default, local qwen2.5:14b, free) or `claude`.
- `scripts\gmail_setup.ps1`: guided Gmail OAuth setup.
- Remotive categories devops + information-technology (verified live). Ollama model qwen2.5:14b.
- Scheduled task time limit 2 h; max 8 drafts per run.
- Fact check v2: letter only, real quotes only, deterministic number and banned-phrase checks, one rewrite retry on banned phrases.
- Forwarded LinkedIn mail recognised; never replies to your own other mailboxes (`profile.other_emails`).
- New dashboard: job table with filters and a detail pane, inline editing, status sidebar (runs, schedule, Gmail
  sign-in expiry with re-sign-in, source health), background Run now, tracker stages, help tab.
- Desktop/Start-menu shortcut (`scripts\install_shortcut.ps1`); `dashboard.cmd` reuses a running dashboard.
- Run lock so a manual run and the scheduled task never overlap; per-source health saved with each run.
- Rules: jobs requiring a language other than English/Spanish are excluded; on-site/hybrid jobs outside
  Barcelona and its ~1 h commute towns go to a "Relocation needed" tab. Search widened to all of Spain.
  Existing jobs are re-sorted automatically on the next run.
