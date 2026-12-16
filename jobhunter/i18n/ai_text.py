"""AI-written notes (fit reasons, red flags, missing skills, the checker's doubts) shown in the app's language.

The local AI wrote them in whatever language the app had at the time. Switching language must not leave them
behind, so each note is translated by the same local model (free, nothing leaves the computer) and the result is
kept in the database per language: table ai_text_lang, keyed by the original text. Switching back reuses the copy.

Pages never wait for the model: a page shows the cached copy, or the original while a background thread translates
the rest (the page's refresh then picks them up). A note already in the target language is never sent to the model.
"""
from __future__ import annotations

import logging
import re
import threading
import time

log = logging.getLogger(__name__)

TABLE = """CREATE TABLE IF NOT EXISTS ai_text_lang (
    src TEXT NOT NULL, lang TEXT NOT NULL, text TEXT NOT NULL, created_at TEXT,
    PRIMARY KEY (src, lang))"""
NAMES = {"en": "English", "es": "Spanish (Spain, informal tú)"}
SYSTEM = """You translate short notes in a job-search app into {lang}.
Translate every item; keep their order and count. Keep product, tool, company, certification and job-title names,
numbers and quotes exactly as they are. Keep it short and plain. Do not add or drop facts.
Return JSON {{"items": [string, ...]}} with one translation per input item."""
SCHEMA = {"type": "object", "required": ["items"], "additionalProperties": False,
          "properties": {"items": {"type": "array", "items": {"type": "string"}}}}
BATCH = 10
FIRST = 3  # notes on screen go in small batches so the open card is ready within seconds (QA R4)

_ES = re.compile(r"[áéíóúñ¿¡]|\b(el|la|los|las|de|del|que|con|para|por|una?|es|está|tiene|experiencia|puesto|"
                 r"candidat[oa]|oferta|empleo)\b", re.I)
_EN = re.compile(r"\b(the|and|with|of|to|for|is|are|has|have|experience|role|job|candidate|position|in|on)\b", re.I)


def detect(text: str) -> str | None:
    """'es', 'en', or None when there is too little to tell (a tool name, a number)."""
    es, en = len(_ES.findall(text or "")), len(_EN.findall(text or ""))
    if es + en < 2:
        return None
    return "es" if es > en else "en" if en > es else None


def needs(text, code: str) -> bool:
    if not isinstance(text, str) or not text.strip() or code not in NAMES:
        return False
    d = detect(text)
    return d is not None and d != code


def _ensure(db) -> None:
    if not getattr(db, "_ai_text_table", False):
        db.conn.execute(TABLE)
        db.conn.commit()
        db._ai_text_table = True


def cached(db, texts, code: str) -> dict[str, str]:
    """{original: translation} for the texts already translated to code."""
    want = sorted({t for t in texts if needs(t, code)})
    if not want:
        return {}
    _ensure(db)
    out: dict[str, str] = {}
    for i in range(0, len(want), 400):
        part = want[i:i + 400]
        rows = db.conn.execute(f"SELECT src, text FROM ai_text_lang WHERE lang=? AND src IN ({','.join('?' * len(part))})",
                               (code, *part)).fetchall()
        out.update({r[0]: r[1] for r in rows})
    return out


def store(db, pairs: dict[str, str], code: str) -> None:
    from ..db import now
    _ensure(db)
    with db.conn:
        db.conn.executemany("INSERT OR REPLACE INTO ai_text_lang (src, lang, text, created_at) VALUES (?,?,?,?)",
                            [(s, code, t, now()) for s, t in pairs.items()])


def translate(cfg: dict, texts: list[str], code: str) -> dict[str, str]:
    """One call to the local model. Returns only the items it answered sensibly."""
    from .. import llm
    prompt = "\n".join(f"{i + 1}. {t}" for i, t in enumerate(texts))
    out = llm.structured(cfg, SYSTEM.format(lang=NAMES[code]), prompt, SCHEMA, task="extractor", temperature=0.0) or {}
    items = out.get("items") if isinstance(out, dict) else None
    if not isinstance(items, list) or len(items) != len(texts):
        return {}
    res = {}
    for src, t in zip(texts, items):
        t = re.sub(r"^\s*\d+\.\s*", "", str(t or "")).strip()
        if t and len(t) < 4 * len(src) + 40:
            res[src] = t
    return res


class _Worker:
    """One background thread per process: translates what pages asked for, most recent page first."""

    def __init__(self):
        self.lock = threading.Lock()
        self.pending: dict[str, list[str]] = {}   # lang -> texts, in the order pages asked
        self.urgent: set[tuple[str, str]] = set()  # (text, lang) that a page is showing now
        self.failed: dict[tuple[str, str], int] = {}
        self.thread: threading.Thread | None = None
        self.retry_at = 0.0

    def add(self, texts, code: str, urgent: bool = True) -> bool:
        with self.lock:
            q = self.pending.setdefault(code, [])
            keep = [t for t in texts if self.failed.get((t, code), 0) < 2]
            if urgent:                                         # what is on screen now goes first
                q[:] = keep + [t for t in q if t not in keep]
                self.urgent.update((t, code) for t in keep)
            else:
                q.extend(t for t in keep if t not in q)
            busy = bool(q)
            if busy and (self.thread is None or not self.thread.is_alive()) and time.time() >= self.retry_at:
                self.thread = threading.Thread(target=self.run, name="ai-text-translate", daemon=True)
                self.thread.start()
        return busy

    def _next(self):
        with self.lock:
            from . import lang
            code = lang() if self.pending.get(lang()) else next((c for c, q in self.pending.items() if q), None)
            if not code:
                return None, []
            q = self.pending[code]
            n = 0
            while n < len(q) and n < FIRST and (q[n], code) in self.urgent:
                n += 1
            n = n or BATCH
            part, self.pending[code] = q[:n], q[n:]
            self.urgent.difference_update((t, code) for t in part)
            return code, part

    def run(self):
        from ..config import load_config
        from ..db import DB
        try:
            cfg, db = load_config(), DB()
        except Exception as e:
            log.warning("AI note translation could not start: %s", e)
            return
        while True:
            code, part = self._next()
            if not code:
                return
            part = [t for t in part if t not in cached(db, part, code)]
            if not part:
                continue
            try:
                got = translate(cfg, part, code)
            except Exception as e:  # Ollama off, paused, out of memory: try again on a later page load
                log.info("AI note translation stopped for now: %s", e)
                with self.lock:
                    self.pending[code] = part + self.pending.get(code, [])
                    self.retry_at = time.time() + 60
                return
            if got:
                store(db, got, code)
            with self.lock:
                for t in part:
                    if t not in got:
                        self.failed[(t, code)] = self.failed.get((t, code), 0) + 1


WORKER = _Worker()


def localize(db, texts, code: str | None = None, wait: bool = False,
             urgent: bool = True) -> tuple[dict[str, str], bool]:
    """({original: shown text}, still_translating). Cached copies now; the rest is queued for the background thread.
    wait=True translates the missing ones right here instead (one job's notes, when you open it)."""
    from . import lang
    code = code or lang()
    texts = [t for t in dict.fromkeys(texts or []) if isinstance(t, str)]
    have = cached(db, texts, code)
    missing = [t for t in texts if needs(t, code) and t not in have]
    if missing and wait:
        try:
            from ..config import load_config
            got = {}
            for i in range(0, len(missing), BATCH):
                got.update(translate(load_config(), missing[i:i + BATCH], code))
            if got:
                store(db, got, code)
                have.update(got)
            missing = [t for t in missing if t not in got]
        except Exception as e:
            log.info("AI note translation not available now: %s", e)
    busy = WORKER.add(missing, code, urgent) if missing else False
    return {t: have.get(t, t) for t in texts}, busy


def prewarm(code: str | None = None) -> None:
    """After a language switch: queue the notes of every letter waiting for review, so they are ready to read."""
    import json

    from ..db import DB
    try:
        db = DB()
        notes: list[str] = []
        for r in db.conn.execute("""SELECT j.score_reasons, a.validation_json, a.retrieval_json FROM jobs j
                                    LEFT JOIN applications a ON a.id = (SELECT max(id) FROM applications WHERE job_id=j.id)
                                    WHERE j.state='needs_review' ORDER BY j.score DESC""").fetchall():
            d, v, rt = (json.loads(x) if x else {} for x in r)
            d, v, rt = (x if isinstance(x, dict) else {} for x in (d, v, rt))
            notes += [*d.get("reasons", []), *d.get("red_flags", []), *rt.get("gaps", []),
                      *doubts(v.get("hard")), *doubts(v.get("soft"))]
        localize(db, notes, code, urgent=False)  # behind whatever a page is showing
    except Exception as e:
        log.info("could not queue AI note translation: %s", e)


DOUBT = re.compile(r"^(sentence \d+: checker doubts it: )(.*)$", re.S)


def doubts(messages) -> list[str]:
    """The checker's own words inside stored letter checks."""
    return [m[2] for m in (DOUBT.match(x) for x in (messages or []) if isinstance(x, str)) if m]


def swap_doubts(messages, shown: dict[str, str]) -> list:
    return [DOUBT.sub(lambda m: m[1] + shown.get(m[2], m[2]), x) if isinstance(x, str) else x for x in (messages or [])]
