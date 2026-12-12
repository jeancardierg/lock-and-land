// Runs packaging/feedback/apps-script.gs in Node with stand-ins for the Google services it uses, so the tests can
// throw hostile reports at it without a Google account or touching the real feedback inbox.
// stdin: {"posts": [...], "at": [<ISO time of each post>, ...] (optional), "inbox": [...], "purge": true (optional)}
// stdout: {"answers": [...], "mails": [...], "purged": n, "trashed": [<inbox index>, ...]}
'use strict';
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const input = JSON.parse(fs.readFileSync(0, 'utf8'));
const cache = new Map();
const props = new Map();
const mails = [];
const ME = 'feedback-inbox@example.com';
let fakeNow = null;
class FakeDate extends Date {
  constructor(...a) { if (a.length || fakeNow === null) super(...a); else super(fakeNow); }
}

// input.inbox: mails already in the mailbox, for purgeOldReports ({from, subject, body, date (ISO)}).
const inbox = (input.inbox || []).map((m, i) => Object.assign({ i: i, trashed: false }, m));
const searches = [];

const sandbox = {
  GmailApp: {
    search: function (q, start, max) {
      searches.push(q);
      return [{ getMessages: () => inbox.map((m) => ({
        getFrom: () => m.from, getSubject: () => m.subject, getPlainBody: () => m.body, getDate: () => new Date(m.date),
        moveToTrash: () => { m.trashed = true; },
      })) }];
    },
  },
  Date: FakeDate,
  console: { error: function () {}, log: function () {} },
  Session: { getEffectiveUser: () => ({ getEmail: () => ME }) },
  MailApp: {
    sendEmail: function (to, subject, body, options) {
      mails.push({
        to: to, subject: subject, body: body, replyTo: options.replyTo || null, name: options.name,
        bcc: options.bcc || null, cc: options.cc || null,
        attachments: (options.attachments || []).map((b) => ({ name: b.name, type: b.type, size: b.bytes.length,
          text: b.type === 'text/plain' ? Buffer.from(b.bytes).toString('utf8') : null })),
      });
    },
  },
  Utilities: {
    base64Decode: function (s) {
      if (!/^[A-Za-z0-9+/]*={0,2}$/.test(s)) throw new Error('bad base64');
      return Array.from(Buffer.from(s, 'base64')).map((x) => (x > 127 ? x - 256 : x)); // Java bytes are signed
    },
    newBlob: function (data, type, name) {
      const bytes = typeof data === 'string' ? Array.from(Buffer.from(data, 'utf8')) : data.map((x) => x & 0xFF);
      return { bytes: bytes, type: type, name: name };
    },
    formatDate: function (d, tz, fmt) {
      const iso = d.toISOString();
      return fmt === 'yyyy-MM-dd' ? iso.slice(0, 10) : iso.slice(0, 10) + '-' + iso.slice(11, 13);
    },
  },
  CacheService: { getScriptCache: () => ({ get: (k) => (cache.has(k) ? cache.get(k) : null), put: (k, v) => cache.set(k, v) }) },
  LockService: { getScriptLock: () => ({ waitLock: () => {}, releaseLock: () => {} }) },
  PropertiesService: {
    getScriptProperties: () => ({
      getProperty: (k) => (props.has(k) ? props.get(k) : null), setProperty: (k, v) => props.set(k, v),
      getKeys: () => Array.from(props.keys()), deleteProperty: (k) => props.delete(k),
    }),
  },
  ContentService: {
    MimeType: { JSON: 'json' },
    createTextOutput: (t) => ({ setMimeType: () => t }),
  },
};
vm.createContext(sandbox);
const gs = path.join(__dirname, '..', 'packaging', 'feedback', 'apps-script.gs');
vm.runInContext(fs.readFileSync(gs, 'utf8'), sandbox, { filename: gs });

const answers = input.posts.map((body, i) => (fakeNow = input.at ? input.at[i] : null, 0) || JSON.parse(sandbox.doPost(body === null ? {} : { postData: { contents: body } })));
const purged = input.purge ? sandbox.purgeOldReports() : null;
process.stdout.write(JSON.stringify({ answers: answers, mails: mails, purged: purged, searches: searches,
  trashed: inbox.filter((m) => m.trashed).map((m) => m.i) }));
