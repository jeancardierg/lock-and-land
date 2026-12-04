/**
 * Lock & Land feedback receiver (Google Apps Script web app). It runs inside the FEEDBACK Gmail account, takes the
 * reports the app's "Report a problem" form posts, and mails each one into that same inbox with its logs and
 * screenshots attached. No password ever ships in the app: the app only knows this script's web address.
 *
 * Set up once (about 5 minutes), signed in to the feedback Gmail account:
 *   1. script.google.com > New project. Name it "Lock & Land feedback". Replace the code with this file. Save.
 *   2. Deploy > New deployment > type "Web app". Description: v1. Execute as: Me. Who has access: Anyone. Deploy.
 *   3. Allow the permissions it asks for (send email as you, store small counters). Google shows "unverified app"
 *      because the script is yours: Advanced > Go to Lock & Land feedback.
 *   4. Copy the Web app URL (ends in /exec) and set ENDPOINT in jobhunter/feedback.py (and ADDRESS to this account).
 *   5. Test: open the URL in a browser. It answers {"ok":true,"service":"lock-and-land-feedback"}.
 *   6. Optional, to get in-app reports in your personal Gmail too: Project Settings (gear) > Script properties >
 *      Add property COPY_TO = your personal address. Gmail doesn't auto-forward mail an account sends to itself,
 *      so the script adds that address as a hidden copy (Bcc). The address stays in the script, never in the repo.
 * After editing this file: Deploy > Manage deployments > edit > Version: New version (the URL stays the same).
 *
 * Limits: a free Gmail account may send about 100 script emails a day, so this stops at MAX_PER_DAY. Each install
 * may send MAX_PER_INSTALL_PER_HOUR reports an hour. Anything that doesn't look like a report from the app is
 * refused, and the hidden "website" field (a honeypot only bots fill) is accepted silently and dropped.
 */
const MAX_BODY_CHARS = 9 * 1024 * 1024;   // 3 screenshots (5 MB) in base64 + logs + text
const MAX_PER_INSTALL_PER_HOUR = 5;
const MAX_PER_DAY = 80;
const KIND = /^\[(Bug|Feature|Question)\] Lock & Land [0-9][0-9A-Za-z.\-+]* - /;
const EMAIL = /^[^@\s<>"',;]+@[^@\s<>"',;]+\.[A-Za-z]{2,}$/;
const IMAGE = /^image\/(png|jpeg|gif|webp)$/;

function doPost(e) {
  try {
    const raw = e && e.postData ? String(e.postData.contents || '') : '';
    if (!raw || raw.length > MAX_BODY_CHARS) return reply_({ ok: false, error: 'too large' });
    const r = JSON.parse(raw);
    if (r.website) return reply_({ ok: true });                       // honeypot: a bot, drop it quietly
    const subject = String(r.subject || '').replace(/[\r\n]+/g, ' ').slice(0, 200);
    if (r.v !== 1 || !/^[A-Z0-9]{6}$/.test(String(r.id || '')) || !KIND.test(subject)) {
      return reply_({ ok: false, error: 'bad format' });
    }
    if (!underLimits_(String(r.install || r.id))) return reply_({ ok: false, error: 'rate limited' });

    const files = [];
    if (r.logs) files.push(Utilities.newBlob(String(r.logs).slice(0, 2000000), 'text/plain', 'logs.txt'));
    (Array.isArray(r.images) ? r.images : []).slice(0, 3).forEach(function (im, i) {
      const type = String(im && im.type || '');
      if (!IMAGE.test(type)) return;
      const ext = type === 'image/jpeg' ? 'jpg' : type.split('/')[1];
      files.push(Utilities.newBlob(Utilities.base64Decode(String(im.data || '')), type, 'screenshot-' + (i + 1) + '.' + ext));
    });
    const options = { name: 'Lock & Land reports', attachments: files };
    const replyTo = String(r.reply_to || '');
    if (EMAIL.test(replyTo)) options.replyTo = replyTo;
    const copyTo = String(PropertiesService.getScriptProperties().getProperty('COPY_TO') || '');
    if (EMAIL.test(copyTo)) options.bcc = copyTo;                    // your personal inbox (see step 6)
    MailApp.sendEmail(Session.getEffectiveUser().getEmail(), subject, String(r.body || '').slice(0, 100000), options);
    return reply_({ ok: true, id: r.id });
  } catch (err) {
    console.error(err);
    return reply_({ ok: false, error: 'server error' });
  }
}

function doGet() {
  return reply_({ ok: true, service: 'lock-and-land-feedback' });
}

function underLimits_(install) {
  const cache = CacheService.getScriptCache();
  const key = 'i:' + install.replace(/[^A-Za-z0-9]/g, '').slice(0, 24);
  const n = Number(cache.get(key) || 0);
  if (n >= MAX_PER_INSTALL_PER_HOUR) return false;
  const lock = LockService.getScriptLock();
  lock.waitLock(10000);
  try {
    const props = PropertiesService.getScriptProperties();
    const today = 'day:' + Utilities.formatDate(new Date(), 'UTC', 'yyyy-MM-dd');
    const sent = Number(props.getProperty(today) || 0);
    if (sent >= MAX_PER_DAY) return false;
    props.getKeys().forEach(function (k) { if (k.indexOf('day:') === 0 && k !== today) props.deleteProperty(k); });
    props.setProperty(today, String(sent + 1));
  } finally {
    lock.releaseLock();
  }
  cache.put(key, String(n + 1), 3600);
  return true;
}

function reply_(obj) {
  return ContentService.createTextOutput(JSON.stringify(obj)).setMimeType(ContentService.MimeType.JSON);
}
