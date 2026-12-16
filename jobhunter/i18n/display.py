"""Texts the app works out and stores in English (letter checks, tailored-CV notes, work-mode labels, filter
reasons), shown in the chosen language when a page asks for them.

They are stored in English on purpose: the pipeline, tests and logs read them. Each rule matches one English
message shape and rewrites it; anything unknown is shown as stored. The parts inside quotes or brackets are the
user's own words, tools or fact ids and stay as they are.
"""
from __future__ import annotations

import re

from . import lang as _ui_lang

KIND_ES = {"claim": "con dato", "motivation": "de motivación", "logistics": "de logística"}
MODE_ES = {"hybrid": "híbrido", "onsite": "presencial", "remote": "remoto", "unknown": "sin indicar"}

# (English pattern, Spanish replacement). First match wins, so specific shapes come before general ones.
_ES: list[tuple[re.Pattern, object]] = [(re.compile(p, re.S), r) for p, r in [
    # letter checks (validate.py, grounding.py)
    (r"^style: avoid (.+)$", r"estilo: evita \1"),
    (r"^length (\d+) words \(aim (\d+)-(\d+)\)$", r"extensión: \1 palabras (lo ideal, \2-\3)"),
    (r"^checker doubts it: (.*)$", r"el verificador lo duda: \1"),
    (r"^the checker removed (\d+) sentence(?:\(s\)|s)? that the facts don't support$",
     lambda m: f"el verificador quitó {m[1]} frase{'' if m[1] == '1' else 's'} que tus datos no respaldan"),
    (r"^cites unknown fact ids (.+)$", r"cita datos que no existen: \1"),
    (r"^number (.+) is not in the cited facts$", r"el número \1 no está en los datos citados"),
    (r"^(.+) is not in the cited facts$", r"\1 no está en los datos citados"),
    (r'^(".+") claims more ownership than the facts \((.+)\)$',
     r"\1 se atribuye más responsabilidad que los datos (\2)"),
    (r'^(".+") on its own overstates (.+?): say .*$', r'\1 por sí solo exagera \2: di "lideré la ejecución de", como el dato'),
    (r"^(\".+\") is never allowed for (.+)$", r"\1 no se permite nunca para \2"),
    (r"^wording is far from the cited facts \((.+) overlap\)$", r"la redacción se aleja de los datos citados (\1 en común)"),
    (r"^(\w+) sentence contains numbers (.+): results must cite a fact$",
     lambda m: f"una frase {KIND_ES.get(m[1], m[1])} contiene cifras {m[2]}: los resultados deben citar un dato"),
    (r"^(\w+) sentence names (.+): tools must be in a cited claim$",
     lambda m: f"una frase {KIND_ES.get(m[1], m[1])} nombra {m[2]}: las herramientas deben ir en una frase con dato citado"),
    (r'^(\w+) sentence claims a result \((".+")\) without citing a fact$',
     lambda m: f"una frase {KIND_ES.get(m[1], m[1])} afirma un resultado ({m[2]}) sin citar un dato"),
    (r"^(.+) is not in the profile$", r"\1 no está en el perfil"),
    (r"^names a person \((.+)\)$", r"nombra a una persona (\1)"),
    (r'^mentions a certification \((".+")\); the profile has none$', r"menciona una certificación (\1); el perfil no tiene ninguna"),
    (r"^mentions (\".+\")$", r"menciona \1"),
    (r'^states a salary figure \((".+")\)$', r"da una cifra de salario (\1)"),
    (r'^presents a title that is not the official one \((".+")\)$', r"usa un puesto que no es el oficial (\1)"),
    (r"^no claim sentences: the letter must show at least one CV result$",
     "no hay frases con dato: la carta debe mostrar al menos un resultado del CV"),
    # tailored CV notes (tailored_cv.py)
    (r"^summary written from your facts \(local AI not used: (.*)\)$",
     r"resumen escrito con tus datos (sin la IA local: \1)"),
    # work mode and pay (fit.py): labels and filter reasons
    (r"^remote \(your first choice\)$", "remoto (tu primera opción)"),
    (r"^on-site near you$", "presencial cerca de ti"),
    (r"^work mode not stated$", "modalidad sin indicar"),
    (r"^hybrid in (.+)$", r"híbrido en \1"),
    (r"^(\w+) \(you want remote only\)$", lambda m: f"{MODE_ES.get(m[1], m[1])} (solo quieres remoto)"),
    (r"^(\w+): you asked for remote only$", lambda m: f"{MODE_ES.get(m[1], m[1])}: pediste solo remoto"),
    (r"^fully on-site, pay not stated \(needs > (.+)\): no automatic letter$",
     r"totalmente presencial, sueldo sin indicar (necesita > \1): sin carta automática"),
    (r"^fully on-site, pay up to (\S+) \(below (\S+)\)$", r"totalmente presencial, sueldo hasta \1 (por debajo de \2)"),
    (r"^fully on-site, pay up to (\S+)$", r"totalmente presencial, sueldo hasta \1"),
    (r"^fully on-site and pay up to (\S+) is below (\S+)$", r"totalmente presencial y el sueldo hasta \1 está por debajo de \2"),
]]

# who hires you (employer_kind.py): "ETT: ad says “x”; known firm “y”"
BADGE_ES = {"ETT": "ETT", "Consultancy": "Consultora", "Recruiter": "Selección", "Freelance": "Autónomo",
            "Fixed-term": "Temporal"}
_KIND = re.compile(r"^(ETT|Consultancy|Recruiter|Freelance|Fixed-term)(?:: (.*))?$", re.S)
_KIND_PART = [(re.compile(p), r) for p, r in [
    (r"^ad says (“.*”)$", r"el anuncio dice \1"), (r"^company name (“.*”)$", r"nombre de la empresa \1"),
    (r"^known firm (“.*”)$", r"empresa conocida \1"), (r"^AI read of the ad$", "lectura del anuncio por la IA"),
    (r"^your correction$", "tu corrección"), (r"^the job site says so$", "lo dice el portal de empleo"),
    (r"^(.+): freelance$", r"\1: autónomo"), (r"^(.+): contract$", r"\1: contrato por obra"),
    (r"^(.+): temporary$", r"\1: temporal")]]


def _kind_es(m) -> str:
    out = BADGE_ES.get(m[1], m[1])
    if not m[2]:
        return out
    parts = []
    for p in m[2].split("; "):
        for pat, rep in _KIND_PART:
            if pat.match(p):
                p = pat.sub(rep, p, count=1)
                break
        parts.append(p)
    return f"{out}: " + "; ".join(parts)


_SENTENCE = re.compile(r"^sentence (\d+): (.*)$", re.S)
_FREELANCE_PAY = re.compile(r"^(.*); freelance: about (\S+) as an employee \(rough\)$", re.S)
_DROPPED = re.compile(r"^dropped a summary sentence: (.*)$", re.S)


def tx(msg, code: str | None = None):
    """One stored English message in the chosen language (unchanged in English or when no rule knows it)."""
    if not isinstance(msg, str) or (code or _ui_lang()) != "es":
        return msg
    if m := _SENTENCE.match(msg):
        return f"frase {m[1]}: {tx(m[2], 'es')}"
    if m := _DROPPED.match(msg):
        return "se quitó una frase del resumen: " + "; ".join(tx(p, "es") for p in m[1].split("; "))
    if m := _KIND.match(msg):
        return _kind_es(m)
    if m := _FREELANCE_PAY.match(msg):
        return f"{tx(m[1], 'es')}; autónomo: unos {m[2]} como asalariado (aprox.)"
    for pat, rep in _ES:
        if pat.match(msg):
            return pat.sub(rep, msg, count=1)
    return msg


def tx_list(items, code: str | None = None) -> list:
    return [tx(x, code) for x in (items or [])]


def tx_checks(checks, code: str | None = None):
    """A {hard, soft, ...} check report with its messages in the chosen language."""
    if not isinstance(checks, dict):
        return checks
    return {k: tx_list(v, code) if k in ("hard", "soft") and isinstance(v, list) else v for k, v in checks.items()}
