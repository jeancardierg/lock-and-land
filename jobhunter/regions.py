"""Countries and the regions job ads use for them.

Used to pick job sources from where you live (sources/select.py) and to decide which remote jobs are open to you
(sources/base.location_ok). Each country has its ISO code, its English name, the other names ads use for it, the
regions it belongs to, and the country settings of the aggregators that cover it (Careerjet locale, Jooble site).

Region words are matched as plain lowercase substrings of an ad's location, padded with spaces, the way
location_ok() always did: "eu " and "(eu" stand for the EU without matching "eur" or "eugene"."""
from __future__ import annotations

import unicodedata
from functools import lru_cache

# region -> words remote ads use for it
REGION_WORDS: dict[str, list[str]] = {
    "worldwide": ["anywhere", "worldwide", "global", "world wide", "any location", "remote (worldwide)"],
    "EU": ["european union", "eu ", "(eu", "eu-", "eu,", "eu/", " eu)"],
    "Europe": ["europe", "european"],
    "EMEA": ["emea"],
    "CET": ["cet", "cest", "utc+1", "utc+01", "gmt+1", "utc+2", "utc+02"],
    "Nordics": ["nordics", "nordic", "scandinavia"],
    "DACH": ["dach"],
    "Benelux": ["benelux"],
    "LATAM": ["latam", "latin america", "latinoamerica", "latinoamérica", "south america", "central america",
              "americas"],
    "North America": ["north america", "americas"],
    "APAC": ["apac", "asia pacific", "asia-pacific"],
    "Asia": ["asia"],
    "Oceania": ["oceania", "anz"],
    "Middle East": ["middle east", "mena", "gcc"],
}

EU = {"AT", "BE", "BG", "HR", "CY", "CZ", "DK", "EE", "FI", "FR", "DE", "GR", "HU", "IE", "IT", "LV", "LT", "LU",
      "MT", "NL", "PL", "PT", "RO", "SK", "SI", "ES", "SE"}
EEA = EU | {"IS", "LI", "NO"}
EUROPE = EEA | {"CH", "GB", "UA", "RS", "AL", "BA", "ME", "MK", "MD", "TR"}
CET = {"AT", "BE", "HR", "CZ", "DK", "FR", "DE", "HU", "IT", "LU", "MT", "NL", "NO", "PL", "SK", "SI", "ES", "SE",
       "CH", "AL", "BA", "ME", "MK", "RS", "LI"}
LATAM = {"AR", "BO", "BR", "CL", "CO", "CR", "CU", "DO", "EC", "SV", "GT", "HN", "MX", "NI", "PA", "PY", "PE", "PR",
         "UY", "VE"}
NORTH_AMERICA = {"US", "CA"}
APAC = {"AU", "NZ", "IN", "SG", "MY", "PH", "ID", "TH", "VN", "JP", "KR", "CN", "HK", "TW", "PK", "BD", "LK"}
OCEANIA = {"AU", "NZ"}
MIDDLE_EAST = {"AE", "SA", "QA", "KW", "OM", "BH", "IL", "JO"}

# ISO code -> English name, other names ads use (lowercase), main languages
COUNTRIES: dict[str, tuple[str, list[str], list[str]]] = {
    # EU / EEA / rest of Europe
    "ES": ("Spain", ["españa", "espana", "spanish"], ["Spanish", "Catalan", "Basque", "Galician"]),
    "PT": ("Portugal", ["portuguese"], ["Portuguese"]),
    "FR": ("France", ["french"], ["French"]),
    "DE": ("Germany", ["deutschland", "german"], ["German"]),
    "AT": ("Austria", ["österreich", "osterreich"], ["German"]),
    "CH": ("Switzerland", ["schweiz", "suisse", "svizzera", "swiss"], ["German", "French", "Italian"]),
    "IT": ("Italy", ["italia", "italian"], ["Italian"]),
    "NL": ("Netherlands", ["nederland", "holland", "the netherlands", "dutch"], ["Dutch"]),
    "BE": ("Belgium", ["belgique", "belgië", "belgie", "belgian"], ["Dutch", "French"]),
    "LU": ("Luxembourg", ["luxemburg"], ["French", "German"]),
    "IE": ("Ireland", ["irish", "éire"], ["English"]),
    "GB": ("United Kingdom", ["uk", "u.k.", "england", "scotland", "wales", "britain", "great britain"], ["English"]),
    "SE": ("Sweden", ["sverige", "swedish"], ["Swedish"]),
    "NO": ("Norway", ["norge", "norwegian"], ["Norwegian"]),
    "DK": ("Denmark", ["danmark", "danish"], ["Danish"]),
    "FI": ("Finland", ["suomi", "finnish"], ["Finnish", "Swedish"]),
    "IS": ("Iceland", ["ísland"], ["Icelandic"]),
    "LI": ("Liechtenstein", [], ["German"]),
    "PL": ("Poland", ["polska", "polish"], ["Polish"]),
    "CZ": ("Czechia", ["czech republic", "česko", "cesko", "czech"], ["Czech"]),
    "SK": ("Slovakia", ["slovensko", "slovak"], ["Slovak"]),
    "HU": ("Hungary", ["magyarország", "hungarian"], ["Hungarian"]),
    "RO": ("Romania", ["românia", "romanian"], ["Romanian"]),
    "BG": ("Bulgaria", ["българия", "bulgarian"], ["Bulgarian"]),
    "HR": ("Croatia", ["hrvatska", "croatian"], ["Croatian"]),
    "SI": ("Slovenia", ["slovenija", "slovenian"], ["Slovenian"]),
    "GR": ("Greece", ["hellas", "ελλάδα", "greek"], ["Greek"]),
    "CY": ("Cyprus", ["cypriot"], ["Greek", "English"]),
    "MT": ("Malta", ["maltese"], ["English", "Maltese"]),
    "EE": ("Estonia", ["eesti", "estonian"], ["Estonian"]),
    "LV": ("Latvia", ["latvija", "latvian"], ["Latvian"]),
    "LT": ("Lithuania", ["lietuva", "lithuanian"], ["Lithuanian"]),
    "UA": ("Ukraine", ["україна", "ukrainian"], ["Ukrainian"]),
    "RS": ("Serbia", ["srbija", "serbian"], ["Serbian"]),
    "TR": ("Turkey", ["türkiye", "turkiye"], ["Turkish"]),
    # Americas
    "US": ("United States", ["usa", "u.s.", "u.s.a", "united states of america", " us ", "(us", "us-", "us only",
                             "us,", "us/"], ["English"]),
    "CA": ("Canada", ["canadian"], ["English", "French"]),
    "MX": ("Mexico", ["méxico", "mexican"], ["Spanish"]),
    "AR": ("Argentina", ["argentine"], ["Spanish"]),
    "BR": ("Brazil", ["brasil", "brazilian"], ["Portuguese"]),
    "CL": ("Chile", ["chilean"], ["Spanish"]),
    "CO": ("Colombia", ["colombian"], ["Spanish"]),
    "PE": ("Peru", ["perú", "peruvian"], ["Spanish"]),
    "UY": ("Uruguay", [], ["Spanish"]),
    "PY": ("Paraguay", [], ["Spanish"]),
    "BO": ("Bolivia", [], ["Spanish"]),
    "EC": ("Ecuador", [], ["Spanish"]),
    "VE": ("Venezuela", [], ["Spanish"]),
    "CR": ("Costa Rica", [], ["Spanish"]),
    "PA": ("Panama", ["panamá"], ["Spanish"]),
    "GT": ("Guatemala", [], ["Spanish"]),
    "SV": ("El Salvador", [], ["Spanish"]),
    "HN": ("Honduras", [], ["Spanish"]),
    "NI": ("Nicaragua", [], ["Spanish"]),
    "DO": ("Dominican Republic", ["república dominicana", "republica dominicana"], ["Spanish"]),
    "PR": ("Puerto Rico", [], ["Spanish", "English"]),
    "CU": ("Cuba", [], ["Spanish"]),
    # Asia-Pacific
    "AU": ("Australia", ["australian"], ["English"]),
    "NZ": ("New Zealand", ["aotearoa"], ["English"]),
    "IN": ("India", ["indian"], ["English", "Hindi"]),
    "SG": ("Singapore", [], ["English"]),
    "MY": ("Malaysia", [], ["English", "Malay"]),
    "PH": ("Philippines", ["filipino", "pilipinas"], ["English", "Filipino"]),
    "ID": ("Indonesia", [], ["Indonesian"]),
    "TH": ("Thailand", ["thai"], ["Thai"]),
    "VN": ("Vietnam", ["viet nam"], ["Vietnamese"]),
    "JP": ("Japan", ["日本", "japanese"], ["Japanese"]),
    "KR": ("South Korea", ["korea", "republic of korea"], ["Korean"]),
    "CN": ("China", ["中国", "chinese"], ["Chinese"]),
    "HK": ("Hong Kong", [], ["English", "Chinese"]),
    "TW": ("Taiwan", [], ["Chinese"]),
    "PK": ("Pakistan", [], ["English", "Urdu"]),
    "BD": ("Bangladesh", [], ["Bengali", "English"]),
    "LK": ("Sri Lanka", [], ["English", "Sinhala", "Tamil"]),
    # others the aggregators cover
    "AE": ("United Arab Emirates", ["uae", "dubai", "abu dhabi"], ["English", "Arabic"]),
    "SA": ("Saudi Arabia", ["ksa"], ["Arabic", "English"]),
    "QA": ("Qatar", [], ["Arabic", "English"]),
    "KW": ("Kuwait", [], ["Arabic", "English"]),
    "OM": ("Oman", [], ["Arabic", "English"]),
    "IL": ("Israel", [], ["Hebrew", "English"]),
    "ZA": ("South Africa", [], ["English"]),
    "MA": ("Morocco", ["maroc"], ["Arabic", "French"]),
}

# Careerjet locale per country (from the API's published locale list)
CAREERJET_LOCALE = {
    "CZ": "cs_CZ", "DK": "da_DK", "AT": "de_AT", "CH": "de_CH", "DE": "de_DE", "AE": "en_AE", "AU": "en_AU",
    "BD": "en_BD", "CA": "en_CA", "CN": "zh_CN", "HK": "en_HK", "IE": "en_IE", "IN": "en_IN", "KW": "en_KW",
    "MY": "en_MY", "NZ": "en_NZ", "OM": "en_OM", "PH": "en_PH", "PK": "en_PK", "QA": "en_QA", "SG": "en_SG",
    "TH": "th_TH", "GB": "en_GB", "US": "en_US", "ZA": "en_ZA", "SA": "en_SA", "TW": "en_TW", "VN": "vi_VN",
    "AR": "es_AR", "BO": "es_BO", "CL": "es_CL", "CO": "es_CO", "CR": "es_CR", "DO": "es_DO", "EC": "es_EC",
    "ES": "es_ES", "GT": "es_GT", "MX": "es_MX", "PA": "es_PA", "PE": "es_PE", "PR": "es_PR", "PY": "es_PY",
    "UY": "es_UY", "VE": "es_VE", "FI": "fi_FI", "FR": "fr_FR", "BE": "fr_BE", "LU": "fr_LU", "MA": "fr_MA",
    "HU": "hu_HU", "IT": "it_IT", "JP": "ja_JP", "KR": "ko_KR", "NL": "nl_NL", "NO": "no_NO", "PL": "pl_PL",
    "PT": "pt_PT", "BR": "pt_BR", "SE": "sv_SE", "SK": "sk_SK", "TR": "tr_TR", "UA": "uk_UA",
}

# Jooble country sites (a key is issued per country site). Confirm a country's site before relying on it.
JOOBLE_SITE = {cc: f"https://{cc.lower()}.jooble.org/api/" for cc in (
    "ES", "PT", "FR", "DE", "AT", "CH", "IT", "NL", "BE", "IE", "PL", "CZ", "SK", "HU", "RO", "BG", "HR", "SI", "GR",
    "SE", "DK", "FI", "NO", "UA", "RS", "TR", "CA", "MX", "AR", "BR", "CL", "CO", "PE", "UY", "VE", "EC", "CR", "AU",
    "NZ", "IN", "SG", "MY", "PH", "ID", "TH", "VN", "JP", "KR", "HK", "AE", "ZA", "KZ")}
JOOBLE_SITE["US"] = "https://jooble.org/api/"
JOOBLE_SITE["GB"] = "https://uk.jooble.org/api/"


def _fold(s: str) -> str:
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode()
    return " ".join(s.lower().replace(".", " ").split())


_BY_NAME: dict[str, str] = {}
for _cc, (_name, _aliases, _langs) in COUNTRIES.items():
    for _n in [_name, _cc, *_aliases]:
        if _n.strip() and _n.strip() not in ("(us", "us-", "us only", "us,", "us/"):
            _BY_NAME.setdefault(_fold(_n), _cc)


def code(value: str | None) -> str:
    """ISO code for a country name, alias or code ("España", "spain", "ES" -> "ES"); "" if unknown."""
    v = _fold(value or "")
    if not v:
        return ""
    if v.upper() in COUNTRIES:
        return v.upper()
    return _BY_NAME.get(v, "")


def name(cc: str) -> str:
    return COUNTRIES.get((cc or "").upper(), ("", [], []))[0]


def languages(cc: str) -> list[str]:
    return COUNTRIES.get((cc or "").upper(), ("", [], []))[2]


def groups(cc: str) -> list[str]:
    """Regions a country belongs to, as remote ads name them."""
    cc, out = (cc or "").upper(), []
    if cc in EU:
        out.append("EU")
    if cc in EUROPE:
        out += ["Europe", "EMEA"]
    if cc in CET:
        out.append("CET")
    if cc in {"SE", "NO", "DK", "FI", "IS"}:
        out.append("Nordics")
    if cc in {"DE", "AT", "CH"}:
        out.append("DACH")
    if cc in {"BE", "NL", "LU"}:
        out.append("Benelux")
    if cc in LATAM:
        out.append("LATAM")
    if cc in NORTH_AMERICA:
        out.append("North America")
    if cc in APAC:
        out.append("APAC")
        if cc not in OCEANIA:
            out.append("Asia")
    if cc in OCEANIA:
        out.append("Oceania")
    if cc in MIDDLE_EAST:
        out += ["Middle East", "EMEA"]
    if cc in {"ZA", "MA"}:
        out.append("EMEA")
    return list(dict.fromkeys(out))


def country_words(cc: str) -> list[str]:
    n, aliases, _ = COUNTRIES.get((cc or "").upper(), ("", [], []))
    return [w for w in dict.fromkeys([n.lower(), *aliases]) if w]


def _region_key(value: str) -> str:
    v = _fold(value)
    for k in REGION_WORDS:
        if _fold(k) == v:
            return k
    return {"anywhere": "worldwide", "global": "worldwide", "latin america": "LATAM", "americas": "LATAM",
            "asia pacific": "APAC", "european union": "EU"}.get(v, "")


def remote_words(country: str | None, extra: list[str] | None = None) -> list[str]:
    """Location words that mean a remote job is open to someone living in `country`, plus the regions or countries
    in `extra` (the setup page's "Remote jobs must be open to"). Always includes worldwide/anywhere."""
    words = list(REGION_WORDS["worldwide"])
    cc = code(country) if country and len(str(country)) != 2 else (country or "").upper()
    if cc in COUNTRIES:
        words += country_words(cc)
        for g in groups(cc):
            words += REGION_WORDS[g]
    for x in extra or []:
        k = _region_key(x)
        if k:
            words += REGION_WORDS[k]
        elif code(x):
            words += country_words(code(x))
        elif str(x).strip():
            words.append(str(x).strip().lower())
    return list(dict.fromkeys(words))


def residence(cfg: dict) -> str:
    """Your country of residence as an ISO code: profile.country, else the first country in "remote jobs open to",
    else the country part of profile.location ("Barcelona, Spain"). "" if none of them names a country."""
    p, t = cfg.get("profile") or {}, cfg.get("targets") or {}
    for v in [p.get("country"), *(t.get("remote_regions") or []),
              *reversed([x.strip() for x in str(p.get("location") or "").split(",")])]:
        cc = code(v) if v else ""
        if cc:
            return cc
    return ""


def relocation(cfg: dict) -> list[str]:
    """Countries you'd move to (targets.relocation_countries), as ISO codes, without your own."""
    home = residence(cfg)
    out = [code(x) for x in (cfg.get("targets") or {}).get("relocation_countries") or []]
    return [c for c in dict.fromkeys(out) if c and c != home]


def remote_words_for(cfg: dict) -> list[str]:
    """remote_words() for this config (cached per country and region list)."""
    from .config import home_city
    extra = list((cfg.get("targets") or {}).get("remote_regions") or [])
    home = residence(cfg)
    if not home and not extra:  # nothing set yet (an older config): the old built-in default, Spain and the EU
        from .sources.base import EU_OK
        return list(EU_OK)
    city = home_city(cfg)
    if city and city != "your city":
        extra.append(city)
    return list(_remote_words_cached(home, tuple(extra)))


@lru_cache(maxsize=64)
def _remote_words_cached(cc: str, extra: tuple) -> tuple:
    return tuple(remote_words(cc, list(extra)))
