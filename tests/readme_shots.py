"""README screenshots, taken from the real app pages on a fictional demo profile (Alex Example, a data analyst in
Barcelona, with Microsoft's made-up sample company names). Never use real data here: these images are public.

Not part of the normal test run (the file name doesn't start with test_). Needs node with the Playwright package and
its Chromium, like the browser tests in test_regress_ui.py. To refresh docs/readme/ before a release:

    python -m pytest -q tests/readme_shots.py

Each page is shot in English and Spanish, light and dark, at 1280x800 (2x), and saved as a 1600 px wide WebP."""
import json, os
from pathlib import Path
import yaml
import pytest
from lock_and_land.config import HOME, ROOT, load_config
from . import test_regress_ui as T
from .test_regress_ui import AppWindow, app_env, call  # noqa

OUT = Path(os.environ.get("SHOTS_OUT") or Path(__file__).resolve().parents[1] / "docs" / "readme")

FACTS = [
 ("F-DASH-01", "fabrikam", "Built the weekly sales dashboard in Power BI used by 40 store managers, replacing 12 spreadsheets.", ["power bi", "dashboards"]),
 ("F-SQL-01", "fabrikam", "Rewrote the stock-level SQL models in dbt, cutting the nightly refresh from 3 hours to 25 minutes.", ["sql", "dbt"]),
 ("F-AB-01", "tailspin", "Ran 30+ A/B tests on the booking funnel with the product team and reported the results in plain language.", ["experiments", "python"]),
 ("F-PY-01", "tailspin", "Automated the monthly KPI pack with Python and pandas, saving the finance team two days a month.", ["python", "pandas"]),
 ("F-EXP-01", None, "5 years in data analysis for retail and travel companies.", ["summary"]),
]
PROFILE = {
 "version": "2026-12-05", "status": "APPROVED", "_note": "FICTIONAL demo profile for README screenshots.",
 "identity": {"name": "Alex Example", "first_name": "Alex", "location": "Barcelona, Spain",
              "work_mode": "Barcelona hybrid or remote within the EU", "work_authorization": "EU work authorization",
              "languages": ["English (fluent)", "Spanish (native)", "Catalan (good)"],
              "current_title_official": "Data Analyst", "current_scope": "Analytics", "years_corporate_it": 5,
              "certifications": [], "education": "BSc Statistics"},
 "experience": [{"id": "fabrikam", "employer": "Fabrikam Retail", "title": "Data Analyst", "start": "2023-02", "end": None, "it": True},
                {"id": "tailspin", "employer": "Tailspin Travel", "title": "Junior Data Analyst", "start": "2021-01", "end": "2023-01", "it": True}],
 "facts": [{"id": i, "employer": e, "area": "analytics", "verb_level": "led_solo" if "Built" in t else "executed", "text": t, "text_es": t, "tags": g} for i, e, t, g in FACTS],
 "skills_verified": ["SQL", "Python", "pandas", "Power BI", "dbt", "Looker", "A/B testing", "Excel", "BigQuery"],
 "phrasing_rules": {}, "never_mention": {"names": [], "phrases": []}, "fixed_lines": {}, "qa_bank": [],
}
CV = "# Alex Example\nData Analyst · Barcelona, Spain\n\n## Experience\n- Fabrikam Retail, Data Analyst (02/2023 – now)\n- Tailspin Travel, Junior Data Analyst (01/2021 – 01/2023)\n\n## Skills\nSQL, Python, pandas, Power BI, dbt, Looker, BigQuery, A/B testing\n"

JOBS = [  # title, company, location, remote, score, state, track
 ("Senior Data Analyst", "Woodgrove Bank", "Barcelona (hybrid)", False, 91, "needs_review", None),
 ("Analytics Engineer", "Litware", "Remote, EU", True, 88, "needs_review", None),
 ("BI Developer", "Proseware", "Barcelona (hybrid)", False, 82, "needs_review", None),
 ("Product Analyst", "Wide World Importers", "Remote, Europe", True, 79, "approved", None),
 ("Data Analyst, Growth", "Adventure Works", "Barcelona", False, 77, "awaiting_click", None),
 ("Marketing Data Analyst", "Northwind Traders", "Remote, EU", True, 74, "scored", None),
 ("Data Analyst", "Fourth Coffee", "Madrid (hybrid)", False, 66, "scored", None),
 ("Reporting Analyst", "Margie's Travel", "Remote, Spain", True, 70, "submitted", "interview"),
 ("Insights Analyst", "Coho Winery", "Barcelona (hybrid)", False, 72, "submitted", "applied"),
 ("Junior BI Analyst", "Alpine Ski House", "Remote, EU", True, 68, "submitted", "applied"),
 ("Data Analyst", "Blue Yonder Airlines", "Barcelona", False, 80, "submitted", "offer"),
 ("Data Scientist", "Graphic Design Institute", "Remote, EU", True, 61, "submitted", "rejected"),
 ("Senior Data Engineer", "Trey Research", "Berlin", False, 45, "filtered", None),
]
LETTER = {"p1": [{"kind": "claim", "text": "At Fabrikam Retail I built the weekly sales dashboard in Power BI that 40 store managers use, replacing 12 spreadsheets.", "fact_ids": ["F-DASH-01"]},
                 {"kind": "claim", "text": "I also rewrote our stock-level SQL models in dbt, which cut the nightly refresh from 3 hours to 25 minutes.", "fact_ids": ["F-SQL-01"]}],
          "p2": [{"kind": "claim", "text": "Before that, at Tailspin Travel, I ran more than 30 A/B tests on the booking funnel and explained the results to the product team in plain language.", "fact_ids": ["F-AB-01"]}],
          "p3": [{"kind": "logistics", "text": "I live in Barcelona and would be glad to talk about the role.", "fact_ids": []}]}
DESC = ("We are looking for a data analyst who turns SQL and Python into decisions. You will own our Power BI dashboards, "
        "work with product on experiments and model data in dbt and BigQuery. Hybrid in Barcelona, 2 days a week in the office. ")

SAL = ["Salary: 42,000 - 50,000 EUR per year.", "", "Salary: 38,000 - 44,000 EUR per year.", "Salary: 55,000 EUR per year.", ""]


def seed(env):
    home = HOME
    (home / "facts" / "master_profile.json").write_text(json.dumps(PROFILE), encoding="utf-8")
    (home / "cv" / "cv_main.md").write_text(CV, encoding="utf-8")
    cfg = yaml.safe_load((ROOT / "config.example.yaml").read_text(encoding="utf-8"))
    cfg["profile"].update(name="Alex Example", first_name="Alex", email="alex@example.com", location="Barcelona, Spain",
                          country="ES", work_mode="Barcelona hybrid or remote within the EU",
                          languages=["English", "Spanish", "Catalan"], min_salary_eur=38000, current_title="Data Analyst")
    cfg["targets"].update(primary="Data Analyst / Analytics Engineer", secondary="BI Developer",
                          markets="Barcelona (hybrid) or remote EU",
                          keywords=["SQL", "Python", "pandas", "Power BI", "dbt", "Looker", "BigQuery", "A/B testing", "Excel"],
                          avoid=["pure software development"])
    (home / "CV").mkdir(exist_ok=True)
    from fpdf import FPDF
    pdf = FPDF(); pdf.add_page(); pdf.set_font("Helvetica", size=14); pdf.cell(text="Alex Example - Data Analyst"); pdf.output(str(home / "CV" / "Alex_Example_CV.pdf"))
    for v in cfg["profile"]["cv_variants"].values():
        v["attachment"] = "CV/Alex_Example_CV.pdf"
    cfg["rules"]["home_cities"] = ["barcelona", "hospitalet", "badalona", "sant cugat"]
    cfg["search"]["title_any"] = ["analyst", "analytics", "BI", "data", "insights", "reporting"]
    cfg["search"]["queries"] = ["data analyst", "analytics engineer", "BI developer", "product analyst"]
    cfg.setdefault("wizard", {})["template"] = False
    (home / "config.yaml").write_text(yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False), encoding="utf-8")
    env["cfg"].clear(); env["cfg"].update(load_config())
    from lock_and_land import master
    if hasattr(master, "_cache"):
        master._cache = None
    db = env["db"]
    for n, (title, co, loc, rem, score, state, track) in enumerate(JOBS, 1):
        db.upsert_job({"source": "demo", "external_id": str(n), "title": title, "company": co, "location": loc, "remote": rem,
                       "url": f"https://jobs.example.com/{n}", "description": DESC * 2 + SAL[n % len(SAL)], "posted_at": f"2026-12-0{1 + n % 4}"})
        jid = db.conn.execute("SELECT id FROM jobs WHERE source='demo' AND external_id=?", (str(n),)).fetchone()[0]
        db.update_job(jid, score=score, embed_score=0.62 + score / 400,
                      score_reasons={"reasons": ["Strong SQL and Power BI match", "Hybrid in your home city"] if score > 75 else ["SQL match"],
                                     "red_flags": [] if score > 70 else ["Asks for 7+ years"], "gaps": ["Looker"] if n == 2 else []})
        path = {"needs_review": T.PATHS["needs_review"], "approved": T.PATHS["approved"], "awaiting_click": T.PATHS["awaiting_click"],
                "scored": T.PATHS["scored"], "submitted": T.PATHS["approved"] + ["submitted"], "filtered": ["filtered"]}[state]
        for s in path:
            db.move(jid, s, reason="demo")
        if state in ("needs_review", "approved", "awaiting_click", "submitted"):
            text = "Dear Hiring Team,\n\n" + "\n\n".join(" ".join(s["text"] for s in LETTER[k]) for k in ("p1", "p2", "p3")) + "\n\nBest regards,\nAlex Example"
            db.add_application(jid, {"lang": "en", "letter_json": LETTER, "text": text, "subject": f"Application: {title}",
                                     "validation": {"score": 0.97, "hard": [], "soft": []}, "retrieval": {"gaps": []}}, answers=[])
        if track and track != "applied":
            db.set_track_stage(jid, track)
    for n, (who, subj) in enumerate([("Maria Silva", "Data Analyst role at a fintech in Barcelona"), ("Tom Becker", "Analytics Engineer, remote EU")], 1):
        db.upsert_msg({"channel": "gmail", "gmail_id": str(n), "thread_id": f"18c2f0a1b2c3d4e{n}", "sender_name": who,
                       "sender_email": f"recruiter{n}@talent.example", "subject": subj,
                       "body": "Hi Alex, I came across your profile and think you'd be a great fit for a role I'm hiring for. Are you open to a quick call this week?",
                       "link": "", "received_at": f"2026-12-0{n + 2}T10:00:00"})
        db.update_msg(n, is_recruiter=1, status="drafted", fit="good",
                      draft_reply=f"Hi {who.split()[0]}, thanks for reaching out. The role sounds interesting. I'm free on Thursday or Friday afternoon for a call. Best, Alex")


@pytest.fixture
def env(app_env, monkeypatch):  # noqa: F811
    from lock_and_land.review import app as rv
    monkeypatch.setattr(rv, "workers_alive", lambda: True)
    from lock_and_land.review import recruiters as rt
    monkeypatch.setattr(rt, "_db", lambda: app_env["db"].__class__.shared(app_env["tmp"] / "ui.db"))
    monkeypatch.setattr(rt, "load_config", lambda: {**app_env["cfg"], "recruiters": {"enabled": True}})
    seed(app_env)
    return app_env


PAGES = [("review", "/#review"), ("all", "/#all"), ("tracker", "/#tracker"), ("waiting", "/#waiting"),
         ("recruiters", "/#recruiters"), ("add", "/#add"), ("configuration", "/configuration"), ("criteria", "/setup")]


@pytest.mark.parametrize("theme", ["light", "dark"])
@pytest.mark.parametrize("lang", ["en", "es"])
@pytest.mark.parametrize("name,path", PAGES)
def test_shot(env, theme, lang, name, path):
    """One page in one language and theme."""
    T.NODE_RUNNER = T.NODE_RUNNER.replace("deviceScaleFactor: 1", "deviceScaleFactor: 2").replace("height: 860", "height: 800")
    if lang == "es":
        T.set_lang(env, "es")
    OUT.mkdir(parents=True, exist_ok=True)
    w = AppWindow(env)
    w.prefs["ll_theme"] = theme
    w.prefs["ll_lang"] = lang
    try:
        f = OUT / f"{name}-{lang}-{theme}.png"  # PNG from the browser, then a 1600 px WebP next to it
        fix = ("await page.evaluate(([h, r]) => { const w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT); let n;"
               " while ((n = w.nextNode())) if (n.nodeValue.includes(h)) n.nodeValue = n.nodeValue.split(h).join(r); }, "
               + json.dumps([str(HOME), "C:\\Users\\Alex\\AppData\\Local\\lock-and-land"]) + ");")
        out = w.run(path, f"await wait(1800); {fix} await page.screenshot({{path: {json.dumps(str(f))}}}); return {{ok: 1}};")
    finally:
        w.close()
    assert f.exists(), out
    from PIL import Image
    with Image.open(f) as im:
        im.convert("RGB").resize((1600, 1000), Image.LANCZOS).save(f.with_suffix(".webp"), quality=82)
    f.unlink()

