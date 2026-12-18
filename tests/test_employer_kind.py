"""Who hires you (consultancy, temp agency/ETT, recruiter) and how (freelance, fixed-term): the detector on invented
sample ads in 11 languages, the settings (Hide / Score down / Show / Prefer), the pipeline, the pages and the API."""
from __future__ import annotations

import json

import pytest

from lock_and_land import employer_kind as ek
from lock_and_land import fit, pipeline
from lock_and_land.i18n.display import tx
from lock_and_land.schemas import JobFacts, Salary

from .fixtures.employer_kinds import ADS
from .test_phase2 import EXTRACTED, cfg_for_tests, client, db, fake, job  # noqa: F401


def got(row):
    _id, title, company, text, *_ = row
    r = ek.classify({"title": title, "company": company, "description": text})
    return r["employer"], r["freelance"], r["fixed_term"]


# ---------------- the detector on the sample ads ----------------

def test_no_direct_employer_is_tagged():
    """Plan target: no direct-employer job wrongly tagged (Spanish "trabajo autónomo", Swedish "ett", "no ETT"...)."""
    wrong = [r[0] for r in ADS if r[4] is None and got(r)[0] is not None]
    assert not wrong


def test_sample_ads_accuracy():
    """Plan target: at least 90% of ETT and freelance ads tagged right; the whole set, 95%."""
    ett = [r for r in ADS if r[4] == "ett"]
    free = [r for r in ADS if r[5]]
    assert len(ADS) >= 100 and len(ett) >= 25 and len(free) >= 20
    assert sum(got(r)[0] == "ett" for r in ett) / len(ett) >= 0.9
    assert sum(got(r)[1] for r in free) / len(free) >= 0.9
    exact = sum(got(r) == (r[4], r[5], r[6]) for r in ADS)
    assert exact / len(ADS) >= 0.95, [r[0] for r in ADS if got(r) != (r[4], r[5], r[6])]


def test_spanish_ett_legal_marker_is_sure():
    r = ek.classify({"title": "Soporte", "company": "Acme Personas", "description":
                     "Acme Personas, empresa de trabajo temporal con autorización nº 08/0001."})
    assert r["employer"] == "ett" and r["sure"]["ett"]
    assert ek.reason(r, "ett") == "ETT: ad says “empresa de trabajo temporal”; ad says “autorizacion no”"


def test_negation_stays_in_its_sentence():
    r = ek.classify({"title": "IT", "company": "Acme", "description": "No agencies please. Fixed-term contract."})
    assert r["fixed_term"]
    r = ek.classify({"title": "IT", "company": "Acme", "description": "Direktvermittlung, keine Zeitarbeit."})
    assert r["employer"] is None


def test_company_lists_and_short_names():
    assert ek.classify({"company": "Randstad Empleo ETT, S.A.U."})["employer"] == "ett"
    assert ek.classify({"company": "Indra Sistemas"})["employer"] == "consultancy"
    assert ek.classify({"company": "Hindra Foods"})["employer"] is None       # short names: never inside a word
    assert ek.classify({"company": "Keys Hotel"})["employer"] is None
    cfg = {"preferences": {"employer_companies": {"Randstad": "direct", "Acme Labs": "consultancy"}}}
    assert ek.classify({"company": "Randstad"}, cfg)["employer"] is None     # your list wins
    r = ek.classify({"company": "Acme Labs S.L."}, cfg)
    assert r["employer"] == "consultancy" and r["sure"]["consultancy"]


def test_source_hints_and_ai():
    job = {"title": "Admin", "company": "Quiet", "description": "",
           "kind_hints": {"freelance": [3, "Remotive: freelance"], "fixed_term": [3, "NAV: Vikariat"]}}
    r = ek.classify(job)
    assert r["freelance"] and r["sure"]["freelance"] and r["fixed_term"]
    # the AI decides what layers 1-4 are unsure about, never what they are sure of
    weak = {"title": "Consultor", "company": "Orbital", "description": "Proyecto en cliente del sector banca."}
    assert ek.classify(weak)["employer"] == "consultancy"
    assert ek.classify(weak, ai={"employer_kind": "direct"})["employer"] is None
    assert ek.classify({"company": "Talentwerk Zeitarbeit GmbH"}, ai={"employer_kind": "direct"})["employer"] == "ett"
    assert ek.classify({"company": "Acme"}, ai={"employer_kind": "recruitment_agency"})["employer"] == "recruiter"
    assert ek.classify({"company": "Acme"}, ai={"contract_kind": "freelance"})["freelance"]


def test_type_hints_from_job_sites():
    from lock_and_land.sources.base import type_hints
    from lock_and_land.sources.jobtech import _hints
    from lock_and_land.sources.nav import engagement_hints
    assert type_hints("Contract", "Himalayas") == {"freelance": [2, "Himalayas: contract"]}
    assert type_hints(["Full-Time", "Freelance"], "Jobicy") == {"freelance": [3, "Jobicy: freelance"]}
    assert type_hints("full_time", "Remotive") == {}
    assert type_hints("Temporary", "Jooble") == {"fixed_term": [3, "Jooble: temporary"]}
    assert engagement_hints("Selvstendig næringsdrivende") == {"freelance": [3, "NAV: Selvstendig næringsdrivende"]}
    assert engagement_hints("Fast") == {}
    assert _hints({"duration": {"label": "3 - 6 månader"}})["fixed_term"][0] == 3
    assert _hints({"duration": {"label": "Tills vidare"}}) == {}


def test_ba_jobsuche_temp_agency_hint(monkeypatch):
    from lock_and_land.sources import ba_jobsuche
    a = {"stellenangebotsTitel": "Admin", "firma": "Nordwerk GmbH", "referenznummer": "1",
         "datumErsteVeroeffentlichung": "2026-12-09"}
    b = dict(a, firma="Flex Personal GmbH", referenznummer="2")

    def fake_get(url, params=None, headers=None):
        return {"ergebnisliste": [a] if params.get("zeitarbeit") == "false" else [a, b]}
    monkeypatch.setattr(ba_jobsuche, "get_json", fake_get)
    monkeypatch.setattr(ba_jobsuche, "throttled", lambda *x: False)
    monkeypatch.setattr(ba_jobsuche, "fetched", lambda *x: None)
    cfg = {"sources": {"ba_jobsuche": {"min_hours_between": 0, "queries": ["Admin"]}},
           "search": {"max_age_days": 30, "queries": ["Admin"]}, "profile": {"country": "ES"}, "rules": {}}
    monkeypatch.setattr(ba_jobsuche, "title_ok", lambda t, c: True)
    monkeypatch.setattr(ba_jobsuche, "is_recent", lambda d, n: True)
    jobs = {j["external_id"]: j for j in ba_jobsuche.fetch(cfg)}
    assert "kind_hints" not in jobs["1"] and jobs["2"]["kind_hints"] == {"ett": [2, "BA Jobsuche: Zeitarbeit"]}


# ---------------- settings, scoring and pay ----------------

def test_settings_default_to_show_and_clamp_points():
    s = ek.settings({})
    assert set(s["actions"].values()) == {"show"} and s["points"] == {"down": 15, "prefer": 10}
    s = ek.settings({"preferences": {"employer_types": {"ett": "hide", "freelance": "nope"},
                                     "employer_points": {"down": 999, "prefer": "x"}}})
    assert s["actions"]["ett"] == "hide" and s["actions"]["freelance"] == "show"
    assert s["points"] == {"down": 50, "prefer": 10}


def test_hide_waits_for_the_ai_unless_sure():
    cfg = {"preferences": {"employer_types": {"consultancy": "hide"}}}
    weak = ek.decide({"consultancy": {"score": 2, "sure": False, "why": []}})
    assert ek.hidden_by(weak, cfg) is None                    # no AI reading yet: only sure tags hide
    assert ek.hidden_by({**weak, "ai": {}}, cfg) is None          # the AI read it and wasn't sure: still only a hint
    named = {**weak, "ai": {"employer_kind": "consultancy", "contract_kind": "unknown"}}
    assert ek.hidden_by(named, cfg) == "consultancy"               # the AI named it itself
    assert ek.hidden_by({**named, "user": {"keep": True}}, cfg) is None   # you brought it back


@pytest.mark.parametrize("company, text", [
    ("Hospital Clinic", "Permanent role. You will supervise temporary staff during the summer."),
    ("Seat SA", "Contrato indefinido. Darás soporte a la empresa usuaria del ERP."),
    ("Acme Robotics", "Permanent contract. You will work with freelance designers and our in-house team."),
    ("Stripe", "Permanent role. Salary up to 1099 EUR per week bonus."),
    ("Hays Travel", "Join Hays Travel, the UK's largest independent travel agent, as a permanent sysadmin."),
    ("Ett Hem AB", "Fast anställning som systemadministratör."),
])
def test_weak_hints_never_hide_a_job(company, text):
    """Review 10 Dec 2026, finding 2: one weak phrase plus an AI "unknown" used to hide these."""
    cfg = {"preferences": {"employer_types": {t: "hide" for t in ek.FILTER_TAGS}}}
    job = {"title": "Systems engineer", "company": company, "description": text}
    kind = ek.refresh(job, cfg, ai={"employer_kind": "unknown", "contract_kind": "unknown"})
    assert ek.hidden_by(kind, cfg) is None
    assert ek.hidden_by(ek.refresh(job, cfg), cfg, sure_only=True) is None


def test_fit_applies_score_down_prefer_and_hide():
    kind = {"v": ek.KIND_V, "employer": "consultancy", "freelance": True, "fixed_term": False,
            "ai": {"employer_kind": "consultancy", "contract_kind": "unknown"},
            "sure": {}, "why": {"consultancy": [{"src": "phrase", "text": "en cliente"}]}}
    job = {"kind_json": json.dumps(kind)}
    cfg = {"preferences": {"employer_types": {"consultancy": "down", "freelance": "prefer"},
                           "employer_points": {"down": 20, "prefer": 5}}}
    a = fit.assess(JobFacts(work_mode="hybrid"), job, cfg)
    assert a["adjust"] == -15 and a["kind"] == ["consultancy", "freelance"] and not a["filter"]
    cfg["preferences"]["employer_types"]["consultancy"] = "hide"
    a = fit.assess(JobFacts(work_mode="remote"), job, cfg)
    assert a["filter"] == "Consultancy: ad says “en cliente”" and a["kind_hidden"] == "consultancy"
    assert tx(a["filter"], "es") == "Consultora: el anuncio dice “en cliente”"


def test_freelance_day_rate_is_compared_as_an_employee_equivalent():
    assert fit.salary_from_text("Tarifa 350 €/día") == 77000
    assert fit.salary_from_text("Tagessatz 600 EUR") == 132000
    kind = {"v": ek.KIND_V, "employer": None, "freelance": True, "fixed_term": False, "sure": {}, "why": {}}
    cfg = {"preferences": {"onsite_min_salary_eur": 45000}}
    a = fit.assess(JobFacts(work_mode="onsite", salary=Salary(min_eur=250, period="day")),
                   {"kind_json": json.dumps(kind)}, cfg)
    assert a["salary"] == 55000 and a["salary_equiv"] == 42307 and a["filter"]   # 55k invoiced ≈ 42k employed
    a = fit.assess(JobFacts(work_mode="hybrid", salary=Salary(min_eur=300, period="day")),
                   {"kind_json": json.dumps(kind)}, cfg)
    assert a["label"].endswith("; freelance: about €51k as an employee (rough)")
    assert tx(a["label"], "es").endswith("; autónomo: unos €51k como asalariado (aprox.)")


# ---------------- pipeline ----------------

ETT_AD = dict(company="Brückner Personaldienstleistungen GmbH",
              description="Im Rahmen der Arbeitnehmerüberlassung suchen wir Microsoft Intune and Autopilot, "
                          "Okta SSO and MFA. English. Hybrid Barcelona.")


def test_sure_ett_is_hidden_before_the_ai_reads_it(db, fake, tmp_path):  # noqa: F811
    db.upsert_job(job(**ETT_AD))
    jid = db.jobs()[0]["id"]
    cfg = cfg_for_tests(tmp_path)
    cfg["preferences"] = {"employer_types": {"ett": "hide"}}
    assert pipeline.prepare(db, cfg, jid) == "filtered"
    assert not fake.calls                                        # no AI time spent on it
    row = db.job(jid)
    assert row["notes"].startswith("ETT: company name") and json.loads(row["score_reasons"])["excluded_kind"] == "ett"
    # Show again: it comes back to the queue
    cfg["preferences"] = {"employer_types": {"ett": "show"}}
    out = pipeline.apply_kinds(db, cfg)
    assert out["restored"] == 1 and db.job(jid)["state"] == "queued"


def test_ai_reading_is_saved_and_scored_down(db, fake, tmp_path):  # noqa: F811
    fake.push("extractor", {**EXTRACTED, "employer_kind": "consultancy", "contract_kind": "employee"})
    db.upsert_job(job(kind_hints={"fixed_term": [3, "Jooble: temporary"]}))
    jid = db.jobs()[0]["id"]
    cfg = cfg_for_tests(tmp_path)
    cfg["preferences"] = {"employer_types": {"consultancy": "down"}}
    pipeline.prepare(db, cfg, jid)
    kind = json.loads(db.job(jid)["kind_json"])
    assert kind["employer"] == "consultancy" and kind["fixed_term"] and kind["ai"]["employer_kind"] == "consultancy"
    assert kind["hints"] == {"fixed_term": [3, "Jooble: temporary"]}
    pipeline.score(db, cfg, jid)
    d = json.loads(db.job(jid)["score_reasons"])
    assert db.job(jid)["score"] == fit.apply(d["base_score"], {"adjust": -15, "cap": None})
    # Hide after scoring: refit filters it; Show: it comes back as scored with its score
    cfg["preferences"] = {"employer_types": {"consultancy": "hide"}}
    pipeline.apply_kinds(db, cfg)
    assert db.job(jid)["state"] == "filtered"
    cfg["preferences"] = {}
    assert pipeline.apply_kinds(db, cfg)["restored"] == 1
    assert db.job(jid)["state"] == "scored" and db.job(jid)["score"] == d["base_score"]


def test_older_jobs_are_tagged_once_without_ai(db, tmp_path):  # noqa: F811
    db.upsert_job(job(**ETT_AD))
    db.upsert_job(job(external_id="2", title="Other", company="Acme"))
    cfg = cfg_for_tests(tmp_path)
    assert pipeline.tag_kinds(db, cfg) == {"kind_tagged": 2}
    assert pipeline.tag_kinds(db, cfg) == {"kind_tagged": 0}
    kinds = {r["company"]: json.loads(r["kind_json"]) for r in db.jobs()}
    assert kinds[ETT_AD["company"]]["employer"] == "ett" and kinds["Acme"]["employer"] is None


# ---------------- pages and API ----------------

def test_all_jobs_shows_badges_and_corrections_work(client, db, fake, tmp_path, monkeypatch):  # noqa: F811
    c, rv = client
    from lock_and_land.review import connections
    calls = []
    monkeypatch.setattr(connections, "reapply_employer_settings", lambda company=None: calls.append(company))
    db.upsert_job(job(**ETT_AD))
    jid = db.jobs()[0]["id"]
    pipeline.tag_kinds(db, cfg_for_tests(tmp_path))
    row = c.get("/api/jobs", headers={"X-Lock-And-Land": "1"}).json()["jobs"][0]
    assert row["kinds"][0]["tag"] == "ett" and row["kinds"][0]["why"].startswith("ETT: company name")
    r = c.post(f"/api/jobs/{jid}/kind", json={"employer": "none", "freelance": True, "scope": "job"},
               headers={"X-Lock-And-Land": "1"})
    assert r.status_code == 200 and [k["tag"] for k in r.json()["kinds"]] == ["freelance"] and calls == [""]
    kind = json.loads(db.job(jid)["kind_json"])
    assert kind["user"] == {"employer": "none", "freelance": True} and kind["employer"] is None
    assert c.post(f"/api/jobs/{jid}/kind", json={"employer": "boss"}, headers={"X-Lock-And-Land": "1"}).status_code == 400


def test_criteria_page_saves_employer_settings(tmp_path):
    from lock_and_land import criteria
    from lock_and_land.config import load_config
    path = tmp_path / "config.yaml"
    criteria.apply({"roles": "Sysadmin", "employer_types": {"ett": "hide", "consultancy": "down", "bad": "hide",
                                                             "freelance": "nuke"},
                    "employer_points": {"down": "20", "prefer": 5},
                    "employer_companies": {"Acme": "consultancy", "Evil": "owner", " ": "ett"}}, path)
    import yaml
    pr = yaml.safe_load(path.read_text(encoding="utf-8"))["preferences"]
    assert pr["employer_types"] == {"ett": "hide", "consultancy": "down"}
    assert pr["employer_points"] == {"down": 20, "prefer": 5} and pr["employer_companies"] == {"Acme": "consultancy"}
    v = criteria.from_config(yaml.safe_load(path.read_text(encoding="utf-8")) | {"wizard": {"completed_at": "x"}})
    assert v["employer_types"]["ett"] == "hide" and [t["key"] for t in v["employer_tags"]] == list(ek.FILTER_TAGS)
    assert load_config  # imported for the side effect of the test home


@pytest.mark.parametrize("page", ["index.html", "setup.html"])
def test_pages_carry_the_new_controls(page):
    from pathlib import Path
    s = (Path(__file__).resolve().parents[1] / "lock_and_land" / "review" / page).read_text(encoding="utf-8")
    if page == "index.html":
        assert "kindOk(j)" in s and "/api/jobs/${id}/kind" in s and "kindForm,kindSave" in s
    else:
        assert "employer_types:" in s and "⟦5. Who hires you⟧" in s and "removeCo" in s


def test_apply_kinds_leaves_a_job_that_moved_meanwhile(db, fake, tmp_path, monkeypatch):  # noqa: F811
    from lock_and_land.states import IllegalTransition
    db.upsert_job(job(**ETT_AD))
    db.upsert_job(job(external_id="2", title="Other", **{k: v for k, v in ETT_AD.items()}))
    cfg = cfg_for_tests(tmp_path)
    cfg["preferences"] = {"employer_types": {"ett": "hide"}}
    ids = [r["id"] for r in db.jobs()]
    for jid in ids:
        assert pipeline.prepare(db, cfg, jid) == "filtered"
    cfg["preferences"] = {}
    real = db.move

    def racy(jid, to, *a, **kw):
        if jid == ids[0]:
            raise IllegalTransition("moved by a worker")
        return real(jid, to, *a, **kw)
    monkeypatch.setattr(db, "move", racy)
    assert pipeline.apply_kinds(db, cfg)["restored"] == 1   # the other job still comes back
