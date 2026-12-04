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
 * Updating the script (every time this file changes; the app's web address stays the same):
 *   1. Open script.google.com, signed in to the feedback Gmail account, and open "Lock & Land feedback".
 *   2. Select all the code in the editor, delete it, paste this whole file in its place, and Save.
 *   3. Deploy > Manage deployments > select the web app > Edit (pencil) > Version: New version > Deploy.
 *      Do NOT use "New deployment": that makes a new web address the app doesn't know.
 *   4. Test: open the Web app URL in a browser. It answers {"ok":true,"service":"lock-and-land-feedback"}.
 *   5. If an old COPY_TO script property is still set (Project Settings > Script properties), delete it: this
 *      version no longer sends hidden copies anywhere.
 *
 * Limits: a free Gmail account may send about 100 script emails a day, so this stops at MAX_PER_DAY, and at
 * MAX_PER_HOUR for everyone together (so one sender with made-up install ids can't use up the day in minutes).
 * Each install may send MAX_PER_INSTALL_PER_HOUR reports an hour. Over a limit the answer is "rate limited" and
 * the app keeps the report and tries again later. Anything that doesn't look like a report from the app is
 * refused, and the hidden "website" field (a honeypot only bots fill) is accepted silently and dropped.
 * Screenshots are attached only when their first bytes really are a PNG, JPEG, GIF or WebP image; anything else
 * is dropped. Reply-To is set only to one plain, valid address.
 */
const MAX_BODY_CHARS = 9 * 1024 * 1024;   // 3 screenshots (5 MB) in base64 + logs + text
const MAX_PER_INSTALL_PER_HOUR = 5;
const MAX_PER_HOUR = 20;                  // all installs together
const MAX_PER_DAY = 80;
const KIND = /^\[(Bug|Feature|Question)\] Lock & Land [0-9][0-9A-Za-z.\-+]* - /;
const EMAIL = /^[^@\s<>"',;]+@[^@\s<>"',;]+\.[A-Za-z]{2,}$/;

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
      let bytes;
      try { bytes = Utilities.base64Decode(String(im && im.data || '')); } catch (err) { return; }
      const type = imageType_(bytes);                                 // the bytes decide, never the sender's label
      if (!type) return;                                              // not a real image: drop it
      const ext = type === 'image/jpeg' ? 'jpg' : type.split('/')[1];
      files.push(Utilities.newBlob(bytes, type, 'screenshot-' + (i + 1) + '.' + ext));
    });
    const options = { name: 'Lock & Land reports', attachments: files };
    const replyTo = String(r.reply_to || '');
    if (isOneAddress_(replyTo)) options.replyTo = replyTo;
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

// The image type from its first bytes (magic bytes), or '' when it isn't a PNG, JPEG, GIF or WebP.
function imageType_(bytes) {
  const b = function (i) { return i < bytes.length ? bytes[i] & 0xFF : -1; };
  const starts = function (sig, at) {
    for (let i = 0; i < sig.length; i++) if (b((at || 0) + i) !== sig[i]) return false;
    return true;
  };
  if (starts([0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A])) return 'image/png';
  if (starts([0xFF, 0xD8, 0xFF])) return 'image/jpeg';
  if (starts([0x47, 0x49, 0x46, 0x38])) return 'image/gif';                                   // GIF8
  if (starts([0x52, 0x49, 0x46, 0x46]) && starts([0x57, 0x45, 0x42, 0x50], 8)) return 'image/webp'; // RIFF....WEBP
  return '';
}

// One plain address only: no commas, no line breaks, at most 254 characters.
function isOneAddress_(s) {
  return s.length > 0 && s.length <= 254 && !/[,;\r\n]/.test(s) && EMAIL.test(s);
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
    const now = new Date();
    const today = 'day:' + Utilities.formatDate(now, 'UTC', 'yyyy-MM-dd');
    const hour = 'hour:' + Utilities.formatDate(now, 'UTC', 'yyyy-MM-dd-HH');
    const sent = Number(props.getProperty(today) || 0);
    const sentHour = Number(props.getProperty(hour) || 0);
    if (sent >= MAX_PER_DAY || sentHour >= MAX_PER_HOUR) return false;
    props.getKeys().forEach(function (k) {
      if ((k.indexOf('day:') === 0 && k !== today) || (k.indexOf('hour:') === 0 && k !== hour)) props.deleteProperty(k);
    });
    props.setProperty(today, String(sent + 1));
    props.setProperty(hour, String(sentHour + 1));
  } finally {
    lock.releaseLock();
  }
  cache.put(key, String(n + 1), 3600);
  return true;
}

function reply_(obj) {
  return ContentService.createTextOutput(JSON.stringify(obj)).setMimeType(ContentService.MimeType.JSON);
}
