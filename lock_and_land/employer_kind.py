"""Who hires you and how: employer type (consultancy, temp agency/ETT, recruitment agency) and contract type
(freelance / autónomo, fixed-term) for every job, with the reason, so Job criteria can hide, score down, show or
prefer each one.

Layers, surest first (plan: "Lock & Land: consulting, autónomo and ETT filters", 10 Dec 2026):
  1. the source says so (kind hints a source puts on a job when it is fetched: BA Jobsuche, NAV, remote boards)
  2. legal markers: a Spanish ETT must call itself "empresa de trabajo temporal" in its name and ads (Ley 14/1994,
     arts. 2.1.f and 4.2); Arbeitnehmerüberlassung (DE), intérim (FR), uitzend (NL) work the same way
  3. company lists: your own (always wins) and a small starter list of firms that describe themselves as
     consultancies, staffing agencies or recruiters
  4. phrases in the ad, in the languages job ads use, each with a weight
  5. the local AI's reading of the ad (JobFacts.employer_kind / contract_kind), only when 1 to 4 are not sure

Weights: 3 = sure, 2 = strong, 1 = weak. A tag needs 2 in total. "Sure" (one sure signal, a source hint, your own
list, or 4 in total) or the AI naming the tag itself is the only thing that hides a job. Unknown is never hidden. Pure functions, no network.
"""
from __future__ import annotations

import json
import re
import unicodedata
from functools import lru_cache

KIND_V = 1
EMPLOYER_TAGS = ("ett", "consultancy", "recruiter")      # who hires you (one at most)
CONTRACT_TAGS = ("freelance", "fixed_term")              # how (either, both or neither)
TAGS = (*EMPLOYER_TAGS, *CONTRACT_TAGS)
FILTER_TAGS = ("consultancy", "ett", "recruiter", "freelance")  # fixed_term is a Show-only tag (plan D7)
ACTIONS = ("hide", "down", "show", "prefer")
DEFAULT_POINTS = {"down": 15, "prefer": 10}
FREELANCE_FACTOR = 1.3  # rough: an autónomo pays their own social security, holidays and gaps between projects
LABELS = {"ett": "Temp agency (ETT)", "consultancy": "Consultancy / outsourcing", "recruiter": "Recruitment agency",
          "freelance": "Freelance / autónomo", "fixed_term": "Fixed-term contract"}
BADGES = {"ett": "ETT", "consultancy": "Consultancy", "recruiter": "Recruiter", "freelance": "Freelance",
          "fixed_term": "Fixed-term"}
SURE, TAGGED = 3, 2
AI_KINDS = {"temp_agency": "ett", "consultancy": "consultancy", "recruitment_agency": "recruiter"}

# (pattern, weight). Patterns are matched on the ad folded to lower case without accents (see _fold), except
# CASE_SENSITIVE ones, which are matched on the original text ("ETT" must not match the Swedish word "ett").
PHRASES: dict[str, list[tuple[str, int]]] = {
    "ett": [
        # Spain / Latin America
        (r"empresas? de trabajo temporal", 3), (r"puesta a disposicion", 2), (r"contrato de puesta a disposicion", 3),
        (r"autorizacion (administrativa )?(n|no|num|numero)\b", 1), (r"empresa usuaria", 2),
        # Germany, Austria, Switzerland
        (r"arbeitnehmeruberlassung", 3), (r"\baug\b", 1), (r"zeitarbeit\w*", 2), (r"personaldienstleist\w+", 2),
        (r"personalleasing", 3), (r"\bim rahmen der (arbeitnehmer)?uberlassung", 3), (r"leiharbeit\w*", 3),
        # France, Belgium
        (r"agence (d )?(emploi|interim)", 3), (r"\bmission d interim", 3), (r"\binterimaire", 3), (r"\binterim\b", 1),
        (r"\bentreprise de travail temporaire", 3), (r"travail temporaire", 2),
        # Netherlands, Belgium
        (r"uitzendbureau", 3), (r"uitzendkracht", 3), (r"\bvia (een |het )?uitzend", 3), (r"\buitzendbasis", 3),
        (r"\buitzend\w*", 2),
        # Italy, Portugal, Poland
        (r"\bsomministrazione( di lavoro)?", 3), (r"agenzia per il lavoro", 3), (r"lavoro interinale", 3),
        (r"trabalho temporario", 3), (r"empresa de trabalho temporario", 3), (r"agencja pracy tymczasowej", 3),
        (r"praca tymczasowa", 2),
        # Nordics
        (r"bemanningsforetag\w*", 3), (r"bemanningsbyra\w*", 3), (r"\bbemanning\w*", 1), (r"vikarbureau\w*", 3),
        (r"henkilostovuokra\w*", 3), (r"vuokratyo\w*", 3),
        # English
        (r"\bstaffing (agency|firm|company)", 2), (r"\bagency worker", 3), (r"\btemp(orary)? (worker|staff|assignment)", 2),
        (r"\btemp[- ]to[- ](perm|hire)", 2), (r"\blabou?r hire", 3), (r"\btemping\b", 2),
    ],
    "consultancy": [
        # Spain
        (r"\b(en|para) (las oficinas|las instalaciones|las sedes?|la sede|el centro) (de|del) (nuestro |un |una )?cliente", 2),
        (r"\b(proyecto|posicion) (estable )?(en|para) (un |una |nuestro )?cliente", 2),
        (r"\bdesplazad[oa] (a|en) (las instalaciones del )?cliente", 2), (r"\bconsultora (tecnologica|it|ti|lider|de)", 2),
        (r"\bsomos una consultora", 3), (r"\bbody ?shopping", 2), (r"\boutsourcing\b", 1),
        # Germany
        (r"\bbeim kunden( vor ort)?\b", 1), (r"\bbei unseren kunden\b", 1), (r"\bit[- ]dienstleister", 2),
        (r"\bberatungshaus", 2), (r"\bprojekteinsatz", 1),
        # France
        (r"\ben regie\b", 2), (r"\ben mission chez\b", 2), (r"\bchez (le |nos |un |notre )?clients?\b", 1), (r"\b(esn|ssii)\b", 2),
        # Netherlands, Poland, Sweden
        (r"\bdetachering\w*", 2), (r"\bgedetacheerd", 2), (r"\bbody ?leasing", 3), (r"\bit[- ]?konsult\w*", 1),
        (r"\bkonsultbolag\w*", 2), (r"\buppdrag (hos|pa) (vara )?kund", 2),
        # English
        (r"\bstaff augmentation", 2), (r"\bclient[- ]site\b", 1), (r"\bon[- ]site at (the |our |a )?client", 2),
        (r"\bplaced (with|at) (one of )?our clients?", 2), (r"\bit services (company|firm|provider)", 2),
        (r"\bconsultancy (firm|company)\b", 2), (r"\bconsulting (firm|company)\b", 1), (r"\bnearshore\b", 1),
        (r"\bfor (one of )?our (clients|customers)'? (projects?|sites?)", 2),
    ],
    "recruiter": [
        (r"\b(para|por encargo de) (un |una |nuestro |nuestra |importante |reconocid[ao] |gran |destacad[ao] )+"
         r"(cliente|empresa)\b", 1),
        (r"\bnuestro cliente(,)? (una |un )?(empresa|compania|multinacional|lider|importante|referente)", 2),
        (r"\b(seleccionamos|buscamos) para (nuestro cliente|importante (empresa|cliente)|una? (importante )?"
         r"(empresa|compania|multinacional) (cliente|del sector|lider))", 2),
        (r"\bfur unseren (kunden|mandanten)", 2), (r"\bunser (kunde|mandant)\b", 2), (r"\bpersonalberatung\w*", 2),
        (r"\bpour (le compte de )?(notre|un) client", 2), (r"\bcabinet de recrutement", 2),
        (r"\bvoor (onze|een) opdrachtgever", 2), (r"\bwerving (en|&) selectie", 2),
        (r"\bper (un |una )?(importante |nostro )?(cliente|azienda cliente)", 1),
        (r"\bon behalf of (our|a|one of our) clients?\b", 2), (r"\bfor (a|one of our) clients?\b", 1), (r"\bour client(,)? (a|an|is|who)\b", 2),
        (r"\brecruitment (agency|consultancy|firm)", 2), (r"\bheadhunt\w*", 1),
        (r"\bexecutive search\b", 2), (r"\bacting as an? (employment|recruitment) agency", 3),
    ],
    "freelance": [
        # Spain
        (r"\b(como|en regimen de|dad[oa] de alta como|alta (de|como)) autonom[oa]s?\b", 3),
        (r"\bcontrato mercantil", 3), (r"\bregimen (especial )?de (trabajadores )?autonomos\b", 3), (r"\bcontrato de (prestacion|arrendamiento) de servicios", 3),
        (r"\bfacturacion (como autonomo|mensual)", 2), (r"\btrabajador(a)? autonom[oa]", 2), (r"\bfreelance\w*", 2),
        # Germany, France, Netherlands, Italy, Poland
        (r"\bfreiberuf\w*", 3), (r"\b(auf )?selbststandiger basis", 3), (r"\bselbststandige (tatigkeit|mitarbeit)", 2), (r"\bauf rechnung", 2), (r"\btagessatz", 2),
        (r"\bauto[- ]?entrepreneur", 3), (r"\bmicro[- ]?entrepreneur", 3), (r"\bportage salarial", 2),
        (r"\btjm\b", 2), (r"\bzzp( er|er)?\b", 3), (r"\bpartita iva\b", 3),
        (r"\b(umowa|kontrakt|wspolpraca) b2b\b", 3), (r"\bb2b (contract|agreement)\b", 3),
        # English
        (r"\boutside ir35\b", 3), (r"\binside ir35\b", 3), (r"\bir35\b", 2), (r"\bcorp[- ]to[- ]corp\b", 3),
        (r"\bc2c\b", 2), (r"\b1099\b", 2), (r"\bindependent contractor", 3), (r"\bcontractor (role|position)", 2),
        (r"\b(day|daily) rate\b", 2), (r"\bper day\b", 1), (r"\bcontract role\b", 1), (r"\bself[- ]employed\b", 2),
    ],
    "fixed_term": [
        (r"\bcontrato (temporal|de duracion determinada|de interinidad|por sustitucion|eventual)", 2),
        (r"\b(baja|sustitucion) (de|por) maternidad", 2), (r"\bduracion (del contrato|determinada)", 1),
        (r"\bbefristet\w*", 2), (r"\belternzeitvertretung", 2), (r"\bcdd\b", 2), (r"\bduree determinee", 2),
        (r"\btijdelijk (contract|dienstverband)", 2), (r"\btempo determinato", 2), (r"\bvisstidsanstall\w*", 2),
        (r"\bvikariat\w*", 2), (r"\bmaaraaikai\w*", 2), (r"\bcontrato a termo", 2),
        (r"\bfixed[- ]term\b", 2), (r"\bmaternity (cover|leave cover)", 2), (r"\b\d{1,2}[- ]months? contract\b", 2),
        (r"\btemporary (contract|position|role)\b", 2),
        (r"\bcontrato (de |por )?(\w+ ){0,4}(de |por )\d{1,2} (meses|semanas)\b", 2),
    ],
}
CASE_SENSITIVE: dict[str, list[tuple[str, int]]] = {
    "ett": [(r"\bETTs?\b", 2), (r"\bE\.T\.T\.", 3)],
}
# a phrase right after one of these is not a signal ("no agencies", "sin ETT", "keine Arbeitnehmerüberlassung")
NEGATION = re.compile(r"\b(no|not|non|sin|ni|keine?|pas de|geen|without|never)\s+(\w+\s+){0,2}$")

# the company name itself: a Spanish ETT must carry "empresa de trabajo temporal" (or ETT) in its name
COMPANY_MARKS: dict[str, list[tuple[str, int]]] = {
    "ett": [(r"empresa de trabajo temporal", 3), (r"zeitarbeit", 3), (r"personaldienst\w*", 3),
            (r"personalleasing", 3), (r"\binterim\b", 2), (r"uitzend\w*", 3), (r"bemanning\w*", 3), (r"\bstaffing\b", 2),
            (r"\btemps?\b", 1)],
    "consultancy": [(r"\bconsult(ing|ores|oria|ancy|ants)\b", 2), (r"\boutsourcing\b", 2), (r"\bberatung\b", 1),
                    (r"\bconseil\b", 1), (r"\bdetachering\b", 2)],
    "recruiter": [(r"\brecruit(ment|ing|ers)\b", 2), (r"\bseleccion\b", 2), (r"\bheadhunt\w*", 2),
                  (r"\bpersonalberatung\b", 3), (r"\btalent (search|partners)\b", 1), (r"\bexecutive search\b", 3),
                  (r"\brecrutement\b", 2)],
}
# The same, matched on the company name as written: "ETT" in capitals (Spanish legal form), never the Swedish word "Ett"
COMPANY_MARKS_CS: dict[str, list[tuple[str, int]]] = {"ett": [(r"\bE\.?T\.?T\b", 3)]}
# Starter list: large firms that describe themselves on their own sites as IT/engineering consultancies, temp
# agencies (ETTs) or recruiters. Matched on whole words of the company name. Your own list overrides it.
STARTER: dict[str, tuple[str, ...]] = {
    "consultancy": ("accenture", "capgemini", "sogeti", "ntt data", "everis", "indra", "minsait", "sopra steria",
                    "atos", "eviden", "inetum", "deloitte", "kpmg", "pwc", "ernst young", "ey", "ibm consulting",
                    "tata consultancy services", "tcs", "infosys", "wipro", "cognizant", "hcltech", "hcl technologies",
                    "tech mahindra", "dxc technology", "kyndryl", "cgi", "avanade", "altran", "akkodis", "alten",
                    "ayesa", "viewnext", "hiberus", "seidor", "sngular", "bosonit", "ibermatica", "plexus tech",
                    "grupo oesia", "oesia", "gft", "globant", "epam", "endava", "luxoft", "devoteam", "experis",
                    "adesso", "msg systems", "babel sistemas", "vass", "t systems iberia", "nttdata"),
    "ett": ("randstad", "adecco", "manpower", "manpowergroup", "gi group", "synergie", "eurofirms", "nortempo",
            "kelly services", "trenkwalder", "start people", "tempo team", "proman",
            "crit interim", "orizon", "persona service", "iman temporing", "temporing", "ranstad"),
    "recruiter": ("michael page", "page personnel", "page executive", "pagegroup", "page group", "hays",
                  "robert walters", "robert half", "spring professional", "harvey nash", "walters people",
                  "kforce", "computer futures", "jefferson frank", "nigel frank", "frank recruitment group",
                  "huxley", "progressive recruitment", "sthree", "hamilton barnes"),
}
# Short names: only the whole name or the name followed by more words ("Indra Sistemas"), never inside a name
SHORT_RISKY = {"ey", "cgi", "tcs", "gft", "orizon", "indra", "atos", "vass", "hays", "alten", "ayesa"}


def _fold(t: str) -> str:
    """Lower case, no accents, punctuation as spaces ("Arbeitnehmerüberlassung" -> "arbeitnehmeruberlassung")."""
    t = "".join(c for c in unicodedata.normalize("NFKD", t or "") if not unicodedata.combining(c)).lower()
    t = t.replace("ß", "ss").replace("ø", "o").replace("æ", "ae").replace("œ", "oe").replace("ł", "l")
    return " ".join(re.sub(r"[^a-z0-9]+", " ", t).split())


def _fold_text(t: str) -> str:
    """Like _fold, but sentence ends stay as " | ", so a phrase never runs across two sentences and "No agencies.
    Fixed-term contract" is not read as "no ... fixed-term"."""
    return " | ".join(x for x in (_fold(p) for p in re.split(r"[.!?;:\n•·]+(?:\s|$)", t or "")) if x)


@lru_cache(maxsize=None)
def _compiled() -> dict:
    return {tag: [(re.compile(p), w) for p, w in pats] for tag, pats in PHRASES.items()}


@lru_cache(maxsize=None)
def _compiled_cs() -> dict:
    return {tag: [(re.compile(p), w) for p, w in pats] for tag, pats in CASE_SENSITIVE.items()}


@lru_cache(maxsize=None)
def _compiled_company() -> dict:
    return {tag: [(re.compile(p), w) for p, w in pats] for tag, pats in COMPANY_MARKS.items()}


def _hits(text: str, folded: str, tag: str) -> list[tuple[int, str]]:
    out: list[tuple[int, str]] = []
    for rx, w in _compiled().get(tag, []):
        for m in rx.finditer(folded):
            if _negated(folded[max(0, m.start() - 40):m.start()]):
                continue
            out.append((w, m.group(0).strip()))
            break
    for rx, w in _compiled_cs().get(tag, []):
        m = rx.search(text)
        if m and not _negated(_fold_text(text[max(0, m.start() - 40):m.start()]) + " "):
            out.append((w, m.group(0).strip()))
    return out


def _negated(before: str) -> bool:
    """Is the phrase that follows negated in its own sentence ("no trabajamos con ETT", "keine Zeitarbeit")?"""
    return bool(NEGATION.search(before.rsplit("|", 1)[-1]))


def norm_company(name: str) -> str:
    """Company name for the lists: folded, legal forms dropped ("Randstad Empleo ETT, S.A.U." -> "randstad empleo ett")."""
    n = _fold(name)
    n = re.sub(r"\b(s ?a ?u|s ?l ?u?|s ?a|gmbh( co kg)?|ag|ltd|limited|inc|llc|bv|b v|nv|sas|sarl|spa|srl|ab|as|oy|"
               r"plc|co|kg|se|sp z o ?o)\b", " ", n)
    return " ".join(n.split())


def _starter_hit(company: str) -> tuple[str, str] | None:
    n = norm_company(company)
    if not n:
        return None
    for tag in ("ett", "recruiter", "consultancy"):
        for name in STARTER[tag]:
            if name in SHORT_RISKY:
                if n == name or n.startswith(name + " "):
                    return tag, name
            elif re.search(rf"(^| ){re.escape(name)}( |$)", n):
                return tag, name
    return None


def own_list(cfg: dict | None) -> dict[str, str]:
    """Your corrections for whole companies: {normalised company name: tag or "direct"}."""
    raw = ((cfg or {}).get("preferences") or {}).get("employer_companies") or {}
    return {norm_company(k): str(v) for k, v in raw.items() if norm_company(k) and str(v) in (*EMPLOYER_TAGS, "direct")}


def settings(cfg: dict | None) -> dict:
    """{"actions": {tag: hide|down|show|prefer}, "points": {"down": 15, "prefer": 10}} with defaults (Show)."""
    p = (cfg or {}).get("preferences") or {}
    acts = p.get("employer_types") or {}
    actions = {t: (acts.get(t) if acts.get(t) in ACTIONS else "show") for t in FILTER_TAGS}
    pts = p.get("employer_points") or {}
    points = {}
    for k, d in DEFAULT_POINTS.items():
        try:
            points[k] = max(0, min(50, int(pts.get(k, d))))
        except (TypeError, ValueError):
            points[k] = d
    return {"actions": actions, "points": points}


def freelance_factor(cfg: dict | None) -> float:
    """Invoiced rate / factor = a rough employee-salary equivalent (preferences.freelance_factor, default 1.3)."""
    try:
        f = float(((cfg or {}).get("preferences") or {}).get("freelance_factor", FREELANCE_FACTOR))
    except (TypeError, ValueError):
        return FREELANCE_FACTOR
    return f if 1.0 <= f <= 2.5 else FREELANCE_FACTOR


def _hints(job: dict) -> dict:
    """Source hints stored with the job when it was fetched: {tag: [weight, why]}."""
    h = job.get("kind_hints")
    if h is None:
        raw = job.get("kind_json")
        try:
            h = (json.loads(raw) if isinstance(raw, str) and raw else raw or {}).get("hints") or {}
        except (ValueError, AttributeError):
            h = {}
    return {t: v for t, v in (h or {}).items() if t in TAGS and isinstance(v, (list, tuple)) and len(v) == 2}


def detect(job: dict, cfg: dict | None = None) -> dict:
    """Layers 1 to 4 (no AI). {tag: {"score": int, "sure": bool, "why": [{"src", "text"}]}} for tags with any hit,
    plus "direct": {"why": ...} when your own list says the company hires directly."""
    text = f"{job.get('title') or ''}\n{job.get('description') or ''}"
    folded = _fold_text(text)
    company = str(job.get("company") or "")
    out: dict[str, dict] = {}

    def add(tag: str, w: int, src: str, what: str) -> None:
        d = out.setdefault(tag, {"score": 0, "sure": False, "why": []})
        d["score"] += w
        d["sure"] = d["sure"] or w >= SURE or src in ("source", "yours") or d["score"] >= SURE + 1
        if len(d["why"]) < 3:
            d["why"].append({"src": src, "text": what[:80]})

    mine = own_list(cfg).get(norm_company(company))
    if mine == "direct":
        out["direct"] = {"score": SURE, "sure": True, "why": [{"src": "yours", "text": company[:80]}]}
    elif mine:
        add(mine, SURE, "yours", company)
    for tag, (w, why) in _hints(job).items():
        add(tag, int(w), "source", str(why))
    if not mine:
        fc = _fold(company)
        for tag, pats in _compiled_company().items():
            for rx, w in pats:
                if rx.search(fc):
                    add(tag, w, "company", company)
                    break
        for tag, pats in COMPANY_MARKS_CS.items():
            if tag not in out and any(re.search(p, company) for p, _ in pats):
                add(tag, pats[0][1], "company", company)
        hit = _starter_hit(company)
        if hit and hit[0] not in out:
            add(hit[0], TAGGED, "list", company)
    for tag in TAGS:
        for w, what in _hits(text, folded, tag):
            add(tag, w, "phrase", what)
    return out


def decide(found: dict, ai: dict | None = None) -> dict:
    """The job's tags from detect() and, when given, the AI's reading ({"employer_kind", "contract_kind"}).
    {"employer": tag|None, "freelance": bool, "fixed_term": bool, "sure": {tag: bool}, "why": {tag: [...]}}."""
    ai = ai or {}
    res: dict = {"v": KIND_V, "employer": None, "freelance": False, "fixed_term": False, "sure": {}, "why": {}}
    direct = "direct" in found
    emp = sorted(((t, found[t]) for t in EMPLOYER_TAGS if t in found and found[t]["score"] >= TAGGED),
                 key=lambda x: (x[1]["sure"], x[1]["score"], -EMPLOYER_TAGS.index(x[0])), reverse=True)
    ai_emp = str(ai.get("employer_kind") or "unknown")
    if direct:
        pass
    elif emp and emp[0][1]["sure"]:
        res["employer"] = emp[0][0]
    elif ai_emp in AI_KINDS:
        res["employer"] = AI_KINDS[ai_emp]
        res["why"][res["employer"]] = [{"src": "ai", "text": ""}] + (found.get(res["employer"]) or {}).get("why", [])[:2]
    elif ai_emp == "direct":
        pass  # the AI read a direct employer and nothing sure says otherwise
    elif emp:
        res["employer"] = emp[0][0]
    if res["employer"] and res["employer"] not in res["why"]:
        res["why"][res["employer"]] = found[res["employer"]]["why"]
    if res["employer"]:
        res["sure"][res["employer"]] = bool((found.get(res["employer"]) or {}).get("sure"))
    ai_con = str(ai.get("contract_kind") or "unknown")
    f = found.get("freelance")
    if f and f["sure"]:
        res["freelance"] = True
    elif ai_con == "freelance":
        res["freelance"] = True
        res["why"]["freelance"] = [{"src": "ai", "text": ""}] + (f or {}).get("why", [])[:2]
    elif ai_con != "employee" and f and f["score"] >= TAGGED:
        res["freelance"] = True
    if res["freelance"]:
        res["why"].setdefault("freelance", (f or {}).get("why", []))
        res["sure"]["freelance"] = bool(f and f["sure"])
    ft = found.get("fixed_term")
    if ft and ft["score"] >= TAGGED:
        res["fixed_term"] = True
        res["why"]["fixed_term"] = ft["why"]
    if direct:
        res["direct"] = True
    return res


def tags(kind: dict | None) -> list[str]:
    k = kind or {}
    return [t for t in TAGS if (k.get("employer") == t) or (t in CONTRACT_TAGS and k.get(t))]


def classify(job: dict, cfg: dict | None = None, ai: dict | None = None) -> dict:
    """detect() + decide(), with your per-job correction (kind_json.user) on top."""
    res = decide(detect(job, cfg), ai)
    user = (_stored(job) or {}).get("user")
    if isinstance(user, dict):
        res = apply_user(res, user)
    return res


def apply_user(res: dict, user: dict) -> dict:
    """Your correction of one job: {"employer": tag|"none", "freelance": bool?}."""
    res = {**res, "why": dict(res.get("why") or {}), "sure": dict(res.get("sure") or {}), "user": user}
    if "employer" in user:
        e = user["employer"]
        res["employer"] = e if e in EMPLOYER_TAGS else None
        if res["employer"]:
            res["why"][res["employer"]] = [{"src": "yours", "text": ""}]
            res["sure"][res["employer"]] = True
    if "freelance" in user:
        res["freelance"] = bool(user["freelance"])
        if res["freelance"]:
            res["why"]["freelance"] = [{"src": "yours", "text": ""}]
            res["sure"]["freelance"] = True
    return res


def _stored(job: dict) -> dict | None:
    raw = job.get("kind_json")
    if isinstance(raw, dict):
        return raw
    try:
        return json.loads(raw) if raw else None
    except ValueError:
        return None


def stored_kind(job: dict) -> dict | None:
    """The kind saved with the job (current version only), else None."""
    k = _stored(job)
    return k if k and k.get("v") == KIND_V and "employer" in k else None


def refresh(job: dict, cfg: dict | None, ai: dict | None = None) -> dict:
    """The job's kind now: layers 1 to 4 again (your lists may have changed), the AI's reading (given, else the one
    saved with the job), your correction, and the source hints kept for next time."""
    st = _stored(job) or {}
    if ai is None and isinstance(st.get("ai"), dict):
        ai = st["ai"]
    res = classify(job, cfg, ai)
    if ai is not None:
        res["ai"] = {k: str(ai.get(k) or "unknown") for k in ("employer_kind", "contract_kind")}
    res["hints"] = _hints(job)
    return res


def to_json(kind: dict) -> str:
    return json.dumps(kind, ensure_ascii=False)


def _ai_says(kind: dict, tag: str) -> bool:
    """Did the AI's own reading of the ad name this tag?"""
    a = kind.get("ai") or {}
    return AI_KINDS.get(str(a.get("employer_kind"))) == tag or (tag == "freelance" and a.get("contract_kind") == "freelance")


def hidden_by(kind: dict | None, cfg: dict | None, sure_only: bool | None = None) -> str | None:
    """The first tag your settings hide for this job (None: keep it). Only a tag that is sure (a sure phrase, the
    source, your list or your correction) or that the AI named itself hides a job: a weak hint never does, even when
    the AI read the ad and said "unknown" (it still gets its badge, and Score down still applies).
    sure_only: only sure tags (before the AI has read the ad); by default, while the AI has not read it."""
    acts = settings(cfg)["actions"]
    k = kind or {}
    if (k.get("user") or {}).get("keep"):
        return None  # you brought this job back yourself
    if sure_only is None:
        sure_only = "ai" not in k
    for t in tags(k):
        if acts.get(t) == "hide" and ((k.get("sure") or {}).get(t) or (not sure_only and _ai_says(k, t))):
            return t
    return None


def adjust(kind: dict | None, cfg: dict | None) -> tuple[int, list[str]]:
    """Points to add to the score for Score down / Prefer, and which tags moved it."""
    s = settings(cfg)
    n, moved = 0, []
    for t in tags(kind):
        a = s["actions"].get(t)
        if a == "down":
            n -= s["points"]["down"]
            moved.append(t)
        elif a == "prefer":
            n += s["points"]["prefer"]
            moved.append(t)
    return n, moved


def shown(kind: dict | None) -> list[dict]:
    """The job's tags for the pages: [{"tag", "why"}] (why in English; pages pass it through display.tx)."""
    return [{"tag": t, "why": reason(kind, t)} for t in tags(kind)]


def reason(kind: dict | None, tag: str) -> str:
    """One line, in English (the page translates the parts): "ETT: ad says “empresa de trabajo temporal”"."""
    why = ((kind or {}).get("why") or {}).get(tag) or []
    return f"{BADGES[tag]}: " + "; ".join(describe(w) for w in why[:2]) if why else BADGES[tag]


def describe(w: dict) -> str:
    src, text = w.get("src"), w.get("text") or ""
    return {"phrase": f"ad says “{text}”", "company": f"company name “{text}”", "list": f"known firm “{text}”",
            "source": text or "the job site says so", "ai": "AI read of the ad",
            "yours": "your correction"}.get(src, text)
