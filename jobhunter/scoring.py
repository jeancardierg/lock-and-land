"""Cheap keyword prefilter, then local Ollama fit score (0-100) plus a small keyword bonus."""
from __future__ import annotations

import logging
import re

from . import llm

log = logging.getLogger(__name__)

SYSTEM_HEAD = """You are a strict recruiter screening jobs for one candidate.
Score how well the job fits the candidate's CV and preferences, 0-100:
90+ near-perfect (every must-have met by the verified facts, same level as the candidate's current title),
70-89 strong, 50-69 possible stretch (a level above the current title, or must-have tools the facts don't show),
<50 poor. Most jobs are not 90+.
Write each reason and red flag to the candidate as "you" ("You have...", "You haven't used..."), never "the
candidate", and only say something the CANDIDATE information shows (languages included). Reasons are only
points in the candidate's favour; every drawback ("not relevant", "not required", "lacks") goes in red_flags.
Penalize: {penalize}.
Judge only from the CANDIDATE information below. It is verified; don't assume skills it doesn't mention.
Return JSON: {"score": int, "reasons": [short strings], "red_flags": [short strings],
"seniority": "junior"|"mid"|"senior"|"lead"|"unknown"}"""
SYSTEM_TAIL = SYSTEM_HEAD[SYSTEM_HEAD.index("Return JSON:"):]


def system_prompt(cfg: dict) -> str:
    """The penalties come from your criteria (setup wizard): languages, things to avoid, home city."""
    from .config import home_city
    p, t = cfg.get("profile") or {}, cfg.get("targets") or {}
    langs = ", ".join(str(l).split("(")[0].strip() for l in p.get("languages") or []) or "English"
    avoid = t.get("avoid")
    if avoid is None:  # configs from before the wizard: the original default penalties
        avoid = ["pure software development", "first-line-only helpdesk"]
    pen = [f"required languages the candidate lacks (they speak only {langs})", "seniority far above or below",
           *avoid, f"onsite or hybrid outside {home_city(cfg)}", "stated pay clearly below the candidate's minimum"]
    from .i18n import ai_note
    return SYSTEM_HEAD.split("Penalize:")[0] + "Penalize: " + ", ".join(pen) + ".\n" + SYSTEM_TAIL + ai_note()


SYSTEM = system_prompt({"profile": {"languages": ["English", "Spanish"]}, "rules": {"home_cities": ["barcelona"]}})


def _term_hit(t: str, text: str) -> bool:
    # short all-caps terms like "IT"/"ABM" must match as a whole word, case-sensitive
    if len(t) <= 3:
        return bool(re.search(rf"\b{re.escape(t)}\b", text))
    return re.search(rf"(?<![A-Za-z]){re.escape(t.lower())}(?![A-Za-z])", text.lower()) is not None


def prefilter(job: dict, cfg: dict) -> tuple[bool, str]:
    s = cfg.get("search") or {}
    title = (job["title"] or "").lower()
    text = f"{job['title']} {job.get('description') or ''}"
    for bad in s.get("exclude_title", []):
        if bad.lower() in title:
            return False, f"excluded title: {bad}"
    terms = s.get("must_have_any", [])
    if terms:
        if any(_term_hit(t, text) for t in terms):
            return True, ""
        return False, "no target keywords"
    return True, ""


def keyword_hits(job: dict, cfg: dict) -> list[str]:
    text = f"{job.get('title') or ''} {job.get('description') or ''}"
    return [k for k in (cfg.get("targets", {}).get("keywords") or []) if _term_hit(k, text)]


def candidate_text(prof, facts: list | None = None, max_facts: int = 12) -> str:
    """What the score sees about the candidate: identity, verified skills and the facts retrieved for this job.
    Smaller than the raw CV (about 40% fewer prompt tokens) and the same verified facts the letter may use."""
    i = prof.identity or {}
    lines = [f"Current title (official): {i.get('current_title_official') or '?'}"
             + (f"; scope: {i['current_scope']}" if i.get("current_scope") else ""),
             f"Years in the field: {i.get('years_corporate_it') or i.get('years_experience') or '?'}",
             f"Location / work mode: {i.get('location') or '?'}; {i.get('work_mode') or ''}".rstrip("; "),
             f"Languages: {', '.join(i.get('languages') or []) or '?'}",
             f"Certifications: {', '.join(i.get('certifications') or []) or 'none'}"]
    tools = sorted(prof.verified_tools())
    if tools:
        lines.append("Verified tools and skills: " + ", ".join(tools[:60]))
    chosen = list(facts or [])[:max_facts] or list(prof.facts)[:max_facts]
    lines.append("Facts most relevant to this job:")
    lines += [f"- {f.text}" for f in chosen]
    return "\n".join(lines)


def build_prompt(job: dict, cv: str, cfg: dict) -> str:
    p, t = cfg["profile"], cfg.get("targets", {})
    # CV + ad must fit the extractor's context (a 4k context on smaller PCs): split what's left between them,
    # at most 6000 characters each as before. The system prompt and the header take ~700 tokens.
    room = llm.char_budget(cfg, "extractor", reserve_tokens=700)
    each = max(1500, min(6000, room // 2))
    desc = (job.get("description") or "")[:each]
    cv = cv[:each]
    return f"""CANDIDATE PREFERENCES
Primary target: {t.get('primary')}
Secondary target: {t.get('secondary')}
Markets: {t.get('markets') or p.get('work_mode')}
Minimum salary: EUR {p.get('min_salary_eur') or 'n/a'} gross/year
Languages: {', '.join(p.get('languages', []))}

CANDIDATE
{cv}

JOB
Title: {job['title']}
Company: {job.get('company')}
Location: {job.get('location')} | Remote: {bool(job.get('remote'))}
Description:
{desc}"""


def score_job(job: dict, cv: str, cfg: dict) -> tuple[int, dict]:
    from .schemas import SCORE_SCHEMA
    out = llm.ollama_json(cfg, system_prompt(cfg), build_prompt(job, cv, cfg), schema=SCORE_SCHEMA, temperature=0.0)
    try:
        base = int(out.get("score", 0))
    except (TypeError, ValueError):
        base = 0
    hits = keyword_hits(job, cfg)
    bonus = min(10, 2 * len(hits))
    out.update(llm_score=base, keyword_hits=hits, keyword_bonus=bonus)
    return max(0, min(100, base + bonus)), out


# ---------------- calibration (QA S9: 13 of the top 14 jobs scored 100, so the queue order meant nothing) ----------
LEVEL_WORDS = {"lead": re.compile(r"\b(lead|head|manager|director|principal|staff|jefe|responsable)\b", re.I),
               "senior": re.compile(r"\b(senior|sr\.?|n3|nivel 3|level 3)\b", re.I)}
LEVELS = ["junior", "mid", "senior", "lead"]


def title_level(title: str) -> str:
    for lvl in ("lead", "senior"):
        if LEVEL_WORDS[lvl].search(title or ""):
            return lvl
    return "unknown"


def calibrate(base: int, bonus: int, coverage: float, gaps: list | None, job_level: str, wanted: list | None) -> int:
    """The fit score from the AI's own score, the share of must-haves your facts cover and the level gap.
    100 is kept for jobs where every must-have is covered and the level is one you ticked."""
    base = max(0, min(100, int(base)))
    cov = max(0.0, min(1.0, float(coverage or 0)))
    s = min(100.0, base * (0.4 + 0.6 * cov) + min(bonus or 0, 5))  # 67% of must-haves: about 85 at most
    s -= min(20, 4 * len(gaps or []))  # each must-have you don't have
    wanted = [w for w in (wanted or []) if w in LEVELS]
    if job_level in LEVELS and wanted and job_level not in wanted:
        gap = min(abs(LEVELS.index(job_level) - LEVELS.index(w)) for w in wanted)
        s -= 15 * gap  # a level above (or below) what you asked for
    if cov < 0.95 or gaps:
        s = min(s, 92)
    return max(0, min(100, round(s)))


# ---------------- the AI's notes: "you", and nothing your facts contradict (QA T9, S10) ----------------
_YOU = [(re.compile(p, re.I), r) for p, r in [
    (r"^(?:the )?candidate'?s\b", "Your"),
    (r"^(?:the )?candidate (?:has|have)\b", "You have"), (r"^(?:the )?candidate (?:is|are)\b", "You are"),
    (r"^(?:the )?candidate (?:was)\b", "You were"),
    (r"^(?:the )?candidate (?:does not|doesn't)\b", "You don't"), (r"^(?:the )?candidate (?:lacks)\b", "You lack"),
    (r"^(?:the )?candidate (?:meets)\b", "You meet"), (r"^(?:the )?candidate (?:matches)\b", "You match"),
    (r"^(?:the )?candidate (?:speaks)\b", "You speak"), (r"^(?:the )?candidate (\w+?)s\b", r"You \1"),
    (r"\bthe candidate'?s\b", "your"), (r"\bcandidate'?s\b", "your"),
    (r"\b(?:the|a) candidate\b", "you"), (r"\bcandidate\b", "you")]]


def you_voice(text: str) -> str:
    """'Candidate has extensive experience' -> 'You have extensive experience' (stored notes too)."""
    if not isinstance(text, str) or "andidate" not in text:
        return text
    for rx, rep in _YOU:
        text = rx.sub(rep, text, count=1) if rx.pattern.startswith("^") else rx.sub(rep, text)
    return text[:1].upper() + text[1:]


LANG_NAMES = {"english": ("english", "inglés", "ingles", "anglais", "englisch"),
              "spanish": ("spanish", "español", "espanol", "castellano", "castilian"),
              "catalan": ("catalan", "català", "catalán"), "french": ("french", "francés", "français"),
              "german": ("german", "alemán", "deutsch"), "portuguese": ("portuguese", "portugués"),
              "italian": ("italian", "italiano"), "dutch": ("dutch", "neerlandés")}
_LOW = re.compile(r"\b(basic|beginner|elementary|a1|a2|b1|básico|basico)\b", re.I)


def languages_spoken(prof) -> set[str]:
    """Languages your profile says you speak well enough for a job that asks for them (not 'basic' or A1-B1)."""
    i = getattr(prof, "identity", None) or {}
    out = set()
    for entry in i.get("languages") or []:
        e = str(entry).lower()
        if _LOW.search(e):
            continue
        for canon, names in LANG_NAMES.items():
            if any(n in e for n in names):
                out.add(canon)
    return out


def language_need(text: str) -> set[str]:
    t = str(text or "").lower()
    if not re.search(r"\b(english|spanish|inglés|ingles|español|catalan|català|french|german|portuguese|italian|"
                     r"dutch|language|idioma|level|nivel|fluent|native|b2|c1|c2)\b", t):
        return set()
    return {canon for canon, names in LANG_NAMES.items() if any(re.search(rf"\b{re.escape(n)}\b", t) for n in names)}


def language_met(text: str, prof) -> bool:
    """A requirement or note about languages you speak (English native and 'High English level' is met)."""
    need = language_need(text)
    return bool(need) and need <= languages_spoken(prof)


_AGAINST = re.compile(
    r"\b(not (directly )?(relevant|required|aligned|related|needed|a match|matching)|irrelevant|unrelated|"
    r"haven'?t|hasn'?t|have not|has not|lack(s|ing)?|no (direct |hands-on )?experience|doesn'?t|does not|don'?t|"
    r"do not|isn'?t|is not|aren'?t|are not|missing|"
    r"no (es|son|est[aá]n?) (directamente )?(relevantes?|necesari[oa]s?|requerid[oa]s?|alinead[oa]s?)|"
    r"no tienes|te falta|sin experiencia|no has)\b", re.I)


def is_against(note: str) -> bool:
    """A 'reason' that argues against the job ("...which are not relevant to the role"): RC2 Q3."""
    return isinstance(note, str) and bool(_AGAINST.search(note))


def sort_notes(reasons: list, red_flags: list) -> tuple[list, list]:
    """Why it fits keeps only points in your favour; drawbacks the AI filed as reasons move to the red flags."""
    keep = [r for r in reasons or [] if not is_against(r)]
    moved = [r for r in reasons or [] if is_against(r)]
    flags = list(red_flags or [])
    return keep, flags + [m for m in moved if m not in flags]


def check_notes(notes: list, prof, kind: str = "reasons") -> list:
    """The AI's fit notes, kept only where your facts back them: reasons that name a tool you've never used are
    dropped (Mondelez: SailPoint), and red flags about a language you speak are dropped (IRIUM: English)."""
    from .lexicon import find_tools
    try:
        have = {t.lower() for t in prof.verified_tools()}
    except Exception:
        have = set()
    out = []
    for n in notes or []:
        if not isinstance(n, str):
            continue
        n = you_voice(n)
        if kind == "reasons" and have and any(t.lower() not in have for t in find_tools(n)):
            continue
        if kind == "red_flags" and prof is not None and language_met(n, prof):
            continue
        out.append(n)
    return out
