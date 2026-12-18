# Lock & Land setup guide

**English** · [Español](GUIA.md) · [Back to the README](../README.md)

Everything you need to install Lock & Land, set it up the first time and fix common problems.

## What you need

| | |
|---|---|
| Computer | Windows 10 or 11, or a Mac with an Apple chip (M1 or newer) |
| Memory | 16 GB is best. 8 GB works, but letters are slow |
| Disk | About 15 GB free for the AI models |
| Your CV | PDF or Word |
| Optional | A personal Gmail account (read job-alert emails, send email applications), a Telegram account (phone alerts) |

## 1. Install

Download the installer for your computer from the [latest release](https://github.com/jeancardierg/lock-and-land/releases/latest):

| Computer | File |
|---|---|
| Windows 10 or 11 | `LockAndLand-setup-<version>.exe` |
| Mac with an Apple chip (M1 or newer) | `LockAndLand-<version>.dmg` |
| Linux, 64-bit PC (Ubuntu 22.04, Debian 12, Fedora 36 or newer) | `LockAndLand-<version>-x86_64.AppImage` |

Each release also has `SHA256SUMS-windows.txt`, `SHA256SUMS-macos.txt` and `SHA256SUMS-linux.txt` if you want to check
the download.

### Windows

1. Double-click `LockAndLand-setup-<version>.exe`.
2. Windows shows **Windows protected your PC**, because the app isn't signed with a paid certificate. Click
   **More info**, then **Run anyway**.
3. Click **Next** until **Install**, then **Finish**. No administrator password is needed (it installs for your user only).
4. Lock & Land opens in its own window. Its orange icon also sits near the clock (it may be under the **^** arrow).

If your antivirus asks about the file, choose **Allow**.

### Mac (Apple Silicon)

1. Double-click `LockAndLand-<version>.dmg` and drag **Lock & Land** onto **Applications**.
2. Open **Applications** and double-click **Lock & Land**. macOS says it can't verify the app, because the app isn't
   registered with Apple. Click **Done** (not Move to Bin).
3. Open **System Settings → Privacy & Security**, scroll down to the message about Lock & Land and click
   **Open Anyway**. Enter your Mac password if asked.
4. Open Lock & Land again and click **Open**. From now on it opens normally. Its icon sits in the menu bar.

On macOS 15 Sequoia and later, right-click → **Open** no longer skips this check, so use **Open Anyway** as above.
The **Open Anyway** button only shows for about an hour after macOS blocks the app; if you don't see it, do step 2
again.

If macOS says the app **is damaged**, open **Terminal** (Applications → Utilities), run this line, then try step 2 again:

```bash
xattr -cr "/Applications/Lock & Land.app"
```

### Linux

The AppImage is the whole app in one file: nothing is installed system-wide and no administrator password is needed
to run it. It uses your desktop's own window engine (WebKitGTK), tray icon support (AppIndicator) and keychain
(GNOME Keyring or KWallet), and zenity (or kdialog on KDE) for the questions it asks before a risky step. Most desktops already have them; if the app says its window can't open, install them once:

| Distribution | Command |
|---|---|
| Ubuntu, Debian, Linux Mint, Pop!_OS | `sudo apt install gir1.2-webkit2-4.1 gir1.2-ayatanaappindicator3-0.1 gnome-keyring zenity` |
| Fedora | `sudo dnf install gobject-introspection webkit2gtk4.1 libayatana-appindicator-gtk3 gnome-keyring zenity` |
| Arch, Manjaro | `sudo pacman -S --needed gobject-introspection-runtime webkit2gtk-4.1 libayatana-appindicator gnome-keyring zenity` |

1. Make a folder for it in your home folder, for example `~/Applications`, and move the AppImage there. Keep it in a
   folder of your own: that is what lets the app update itself.
2. Make it executable: right-click → **Properties** → **Allow executing file as program**, or in a terminal
   `chmod +x ~/Applications/LockAndLand-*.AppImage`.
3. Double-click it. The window opens and the orange icon appears in the top bar.

If double-clicking does nothing, start it once from a terminal to see why
(`~/Applications/LockAndLand-*.AppImage`); on a system without FUSE, add `--appimage-extract-and-run`. On GNOME without Ubuntu's tray extension, the icon needs the free **AppIndicator and
KStatusNotifierItem Support** extension; the app keeps working without it, and **Start at login** opens it from there.
Updates replace the AppImage file in place, so it keeps its first name (for example `LockAndLand-0.6.5-x86_64.AppImage`
after updating to a newer version).

## 2. First run

The **Configuration** page has a **Getting started** list that ticks each step off when it's done. The buttons at the
top right of every page switch the app between English and Spanish (**EN | ES**) and between light and dark mode
(Ctrl+Shift+L, or **Dark mode** in the tray menu).

1. **Your CV and job criteria (5 min).** The first page is **Job criteria**. Choose your CV file at the top and the
   app fills in most fields: roles, title words, skills, salary floor, home city, work mode, remote regions and
   languages. Check them, fill in anything marked in orange, tick the box that says your CV is accurate and press
   **Save criteria**.
2. **Check your facts profile.** From your CV the app builds `facts/master_profile.json` in its data folder: one
   short, numbered fact per achievement, each with how much you owned it (supported, executed, led, owned...).
   Letters can only use these facts, so read them once and fix anything that is wrong or overstated. The file also
   holds names never to mention, a fixed line for a career break if you have one, and pre-approved answers for
   common screening questions (work authorisation, sponsorship, languages). Salary and notice period are always left
   for you to answer.
3. **Local AI (20–40 min, mostly waiting).** On Configuration → **Local AI**, press **Download Ollama**, install it
   like any app and come back: the card notices by itself. Then press **Download the models** (several GB). The
   card checks your computer's memory and graphics card and suggests models that fit, for example `qwen2.5:14b` for
   letters, `qwen2.5:7b-instruct` for scoring and checks, and `bge-m3` for matching. You can keep using the app
   while it downloads.
4. **Gmail (optional, 3 min).** Use an **app password**, a 16-letter password Google makes just for this app:
   1. Turn on 2-Step Verification at [myaccount.google.com/signinoptions/twosv](https://myaccount.google.com/signinoptions/twosv).
   2. Open [myaccount.google.com/apppasswords](https://myaccount.google.com/apppasswords), type `Lock and Land` and press **Create**.
   3. Paste the 16 letters with your Gmail address on Configuration → **Gmail** and press **Save and test**.

   Work or school accounts often block app passwords; use a personal Gmail or skip this step. With Gmail connected
   the app also reads LinkedIn job-alert emails you set up in LinkedIn yourself.
5. **Phone alerts with Telegram (optional, 3 min).** On Configuration → **Phone alerts**:
   1. In Telegram, open [@BotFather](https://t.me/BotFather), send `/newbot` and follow the prompts. It gives you a token.
   2. Paste the token in the app and press **Save** (the app checks it with Telegram).
   3. Press **Find my chat** in the app, send the 6-digit code it shows to your bot in Telegram (or tap its link), then press **Find my chat** again.
   4. Press **Send test message**.

   You get a message when letters are ready, when a job is waiting for you, when a sign-in expires or when the
   database has a problem. Messages carry a short notice and the job title only, never letter text.
6. **Job sources (optional).** These work with no setup: Himalayas, Jobicy, We Work Remotely, Working Nomads,
   Remotive, Arbeitnow, RemoteOK, Hacker News "Who is hiring", The Muse, and LinkedIn job-alert emails (needs Gmail).
   For more local jobs, add a free key on Configuration and switch the source on:
   - **Jooble** (good for Spain and many other countries): request a key at [es.jooble.org/api/about](https://es.jooble.org/api/about) (other countries have their own Jooble site). It arrives by email, usually within a day.
   - **Careerjet**: free publisher key from [careerjet.es/partners](https://www.careerjet.es/partners/). **Findwork**: free key from [findwork.dev](https://findwork.dev).
   - **Company watchlist**: public job boards of companies you pick (Greenhouse, Lever, Ashby, Workable, SmartRecruiters).
   - Adzuna is supported but off by default, because it becomes paid after a trial.
7. **Save your recovery key (1 min).** Your database is encrypted and its key is kept in your OS keychain. After the
   first job search, press **Show recovery key**, put it in your password manager and press **I've saved it**. You
   only need it if you move to a new computer or reinstall the OS.

After that the app searches every few hours by itself. Open it from the icon, read the jobs and letters, and
approve, edit or skip each one.

### A CV tailored to one ad

On any letter card, press **Tailor CV**. You get a one-page CV for that ad, as a PDF and a Word file, in English or
Spanish to match the ad. It is built only from your facts profile: your real job titles, employers and MM/YYYY
dates, your verified skills (the ones the ad names first), your achievements word for word (the ones closest to the
ad first) and a 2 to 3 sentence summary the local AI writes and the fact checker checks. The layout is the one
applicant tracking systems read best: one column, standard headings (Professional Summary, Skills, Work Experience,
Education, Languages), no tables, columns or pictures.

The card shows which of the ad's keywords the CV has (green) and which it doesn't (struck through). Missing ones
are never added: if you do have that experience, add it to your facts profile and press **Build again**. Email
applications attach the tailored PDF (switch back to your standard CV on the card); for web applications use
**Open CV** on the Waiting tab and upload it on the site.

### Adding a job yourself

Some job sites hide ads behind a sign-up wall, and some jobs reach you by message. Open **Add a job**, paste the
whole ad with its title (company, location and link are optional) and press **Add and write the letter**. It is
scored like any other job, a letter is written whatever the score and, with **Tailor my CV too** ticked, a tailored
CV as well. It shows under **To review**.

### Asking Claude about your jobs

Lock & Land can answer questions in Claude Desktop (and other apps that run local MCP servers, such as Codex CLI,
Cursor or LM Studio): "Which jobs are waiting for me?", "Compare my three best-scored jobs", "Skip the ones that need
German". Open **Configuration > AI assistants** and press **Connect Claude Desktop**, then quit Claude Desktop
completely and open it again. Lock & Land must be running.

Claude reads your jobs through Lock & Land on this computer; nothing is opened to the internet. What it reads becomes
part of your chat with Anthropic. Your CV facts are shared only if you tick **Also share my CV facts**. Claude can't
apply, send emails or see passwords. When it suggests a change (add a job, skip one, move a tracker stage, add a
note), the change waits under **Waiting for you** on that page until you press **Confirm** or **Discard**.

### Asking ChatGPT or Grok about your jobs

ChatGPT and Grok only reach servers on the internet, so they need a tunnel: a free program that gives Lock & Land a
public https address while it keeps listening on this computer only.

1. In **Configuration > AI assistants > ChatGPT and Grok**, tick **Let ChatGPT and Grok reach Lock & Land through a
   tunnel** and press **Save** (a Yes/No box asks you first).
2. Install [cloudflared](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/)
   (free, no account) and run the `cloudflared tunnel --url …` command the page shows. Leave
   it open.
3. Paste the `https://….trycloudflare.com` address it prints into **Public address from your tunnel** and press
   **Save**. The page then shows the address to add, ending in `/mcp`. A quick tunnel gets a new address each time
   it starts; a named Cloudflare tunnel or a free ngrok static domain keeps the same one.
4. ChatGPT (on the web): chatgpt.com/plugins, **+**, **Add custom MCP server**, paste the address, choose OAuth.
   Grok: grok.com/connectors, **New connector**, **Custom**, paste the address, choose OAuth.
5. A Lock & Land page opens in your browser. Press **Show pairing code** in the app and type the 6 digits there.

ChatGPT Free, Go, Plus and Pro may only use read tools: asking about your jobs works, proposals may not. If an
assistant asks for a key instead of signing in, make an **Access key** on the same page (it is shown once).
**Disconnect all** ends every connection and the key.

## Where your data lives

| What | Where |
|---|---|
| Passwords and keys (Gmail app password, Telegram token, source keys, database key) | Windows Credential Manager, macOS Keychain or the Linux keychain (Secret Service: GNOME Keyring, KWallet), service `lock-and-land` |
| Settings (`config.yaml`), CV, facts profile, letters, tailored CVs (`applications/`), logs | The data folder: `%LOCALAPPDATA%\lock-and-land` on Windows (you can move it on Configuration → Data folder), `~/Library/Application Support/lock-and-land` on macOS, `~/.local/share/lock-and-land` on Linux |
| Jobs database | The data folder, encrypted with SQLCipher (AES-256) |

None of this leaves your computer unless you send it: emails go out only after you approve them, Report a problem sends only what you preview, and update checks just download a file from GitHub without sending anything about you. Don't put the data folder in a public or shared sync folder.

## If something goes wrong

| What you see | What to do |
|---|---|
| The icon turns amber | Open Configuration: the Getting started list or the red banner says what needs you |
| Gmail says the password wasn't accepted | Copy all 16 letters again, or delete the app password at Google and make a new one. Your normal Google password won't work |
| "App passwords" is missing at Google | Turn on 2-Step Verification first. Work or school accounts may not allow it |
| The model download stops | Check your internet and free disk space, then press the download button again. It resumes |
| Letters take many minutes | Normal with 8 GB of memory. They are written in the background |
| The window doesn't open | Click the Lock & Land icon near the clock (Windows) or in the menu bar (Mac) |
| No phone alerts | Configuration → Phone alerts: press Find my chat, send the code to your bot, press Find my chat again, then Send test message |

Bug reports and ideas are welcome in [Issues](https://github.com/jeancardierg/lock-and-land/issues). Please never paste your recovery key, app password,
tokens or your facts profile into an issue.
