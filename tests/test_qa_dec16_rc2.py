"""Regression tests for the Phoenix QA run of 0.7.0 RC2 (build 06fc2ca, 16 Dec 2026).

Q1: with the data folder at a drive root (F:\\) the app made "its" folder owner-only with icacls /T, which ran over the
whole drive, and "Move my data there" would have copied the whole drive. A drive root, the home folder or a folder
with other files now gets its own "Lock and Land" subfolder, and nothing app-wide runs on such a folder.
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest

from lock_and_land import connections, folder_access, home_folder
from lock_and_land.desktop import move
from tests.test_phase2 import client, db, fake  # noqa: F401 (fixtures for the Q5 card test)

ROOT = Path(__file__).resolve().parent.parent


def _drive(tmp_path: Path) -> Path:
    """A folder that looks like a drive full of other things, with old Lock & Land data at its top."""
    d = tmp_path / "F"
    (d / "SteamLibrary").mkdir(parents=True)
    (d / "SteamLibrary" / "game.bin").write_bytes(b"g" * 100)
    (d / "data").mkdir()
    (d / "data" / "lock-and-land.db").write_bytes(b"db" * 50)
    (d / "data" / "workers.heartbeat").write_text("1")
    (d / "cv").mkdir()
    (d / "cv" / "cv.pdf").write_bytes(b"pdf")
    (d / "config.yaml").write_text("a: 1", encoding="utf-8")
    (d / "config.yaml.bak-20261216-145146").write_text("a: 0", encoding="utf-8")
    return d


def test_q1_drive_root_is_never_the_data_folder():
    root = Path(Path.cwd().anchor)
    assert home_folder.is_root(root)
    assert not home_folder.is_dedicated(root)
    assert home_folder.own_folder(root) == root / "Lock and Land"


def test_q1_home_folder_is_never_the_data_folder():
    assert not home_folder.is_dedicated(Path.home())
    assert home_folder.own_folder(Path.home()) == Path.home() / "Lock and Land"


def test_q1_folder_with_other_files_gets_a_subfolder(tmp_path):
    shared = tmp_path / "Documents"
    shared.mkdir()
    (shared / "taxes.pdf").write_bytes(b"x")
    assert home_folder.own_folder(shared) == shared / "Lock and Land"
    empty, missing = tmp_path / "empty", tmp_path / "missing"
    empty.mkdir()
    assert home_folder.own_folder(empty) == empty and home_folder.own_folder(missing) == missing
    made = tmp_path / "made"  # only what ensure_home creates on a first start
    for d in ("data", "cv", "facts"):
        (made / d).mkdir(parents=True)
    assert home_folder.is_dedicated(made)
    existing = tmp_path / "existing"  # a real data folder (with Windows' desktop.ini) stays the data folder
    (existing / "data").mkdir(parents=True)
    (existing / "config.yaml").write_text("a: 1")
    (existing / "desktop.ini").write_text("[x]")
    assert home_folder.own_folder(existing) == existing


def test_q1_restrict_leaves_a_shared_folder_alone(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(folder_access.sys, "platform", "win32")
    monkeypatch.setattr(folder_access, "_user_sid", lambda: "S-1-5-21-1-2-3-1001")
    monkeypatch.setattr(folder_access.subprocess, "run",
                        lambda cmd, **kw: calls.append(cmd) or subprocess.CompletedProcess(cmd, 0, "", ""))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "profile"))
    drive = _drive(tmp_path)
    assert folder_access.restrict(drive) == "skipped: not a folder of its own"
    assert calls == []  # icacls /T never ran over the games and the rest of the "drive"
    own = drive / "Lock and Land"
    own.mkdir()
    assert folder_access.restrict(own) == "changed" and calls[0][1] == str(own)


def test_q1_set_home_on_a_shared_folder_uses_a_subfolder(tmp_path, monkeypatch):
    monkeypatch.setattr(connections, "app_config_dir", lambda: tmp_path / "cfg")
    drive = _drive(tmp_path)
    (drive / "config.yaml").unlink()
    (drive / "data" / "lock-and-land.db").unlink()  # a drive with other things and no Lock & Land data
    got = connections.set_home(drive)
    assert got == drive / "Lock and Land" and got.is_dir()
    assert (tmp_path / "cfg" / "home.txt").read_text(encoding="utf-8") == str(got)


def test_q1_use_that_folder_refuses_a_drive_root(tmp_path, monkeypatch):
    monkeypatch.setattr(move, "cfg_dir", lambda: tmp_path / "cfg")
    src = tmp_path / "old"
    (src / "data").mkdir(parents=True)
    (src / "config.yaml").write_text("a: 1")
    with pytest.raises(ValueError, match="of its own"):
        move.request(src, Path(Path.cwd().anchor), "use")


def test_q1_move_from_a_drive_root_lifts_only_the_apps_files(tmp_path, monkeypatch):
    monkeypatch.setattr(move, "cfg_dir", lambda: tmp_path / "cfg")
    monkeypatch.delenv("LOCK_AND_LAND_HOME", raising=False)
    monkeypatch.setenv("LOCK_AND_LAND_APP", "1")
    drive = _drive(tmp_path)
    monkeypatch.setattr(move, "current_home", lambda: drive)
    job = move.request_lift()
    assert job and Path(job["dst"]) == (drive / "Lock and Land").resolve()
    res = move.run_pending()
    assert res["ok"], res
    own = drive / "Lock and Land"
    assert (own / "data" / "lock-and-land.db").read_bytes() == b"db" * 50
    assert (own / "config.yaml").is_file() and (own / "config.yaml.bak-20261216-145146").is_file()
    assert (own / "cv" / "cv.pdf").is_file() and not (own / "data" / "workers.heartbeat").exists()
    assert not (own / "SteamLibrary").exists()  # the rest of the drive is never copied
    assert (drive / "SteamLibrary" / "game.bin").is_file() and drive.is_dir()  # nor moved or renamed
    kept = Path(res["old_folder_kept_as"])  # the old copy is tidied into one backup folder, not left at the root
    assert kept.parent == drive and (kept / "data" / "lock-and-land.db").is_file() and not (drive / "config.yaml").exists()
    assert sorted(e.name for e in drive.iterdir()) == sorted(["Lock and Land", kept.name, "SteamLibrary"])
    assert (tmp_path / "cfg" / "home.txt").read_text(encoding="utf-8") == str(own.resolve())


def test_q1_lift_never_touches_a_source_checkout_or_a_dedicated_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(move, "cfg_dir", lambda: tmp_path / "cfg")
    drive = _drive(tmp_path)
    monkeypatch.setattr(move, "current_home", lambda: drive)
    monkeypatch.delenv("LOCK_AND_LAND_APP", raising=False)
    monkeypatch.delenv("LOCK_AND_LAND_HOME", raising=False)
    assert move.request_lift() is None  # running from source
    monkeypatch.setenv("LOCK_AND_LAND_APP", "1")
    own = tmp_path / "own"
    (own / "data").mkdir(parents=True)
    (own / "config.yaml").write_text("a: 1")
    monkeypatch.setattr(move, "current_home", lambda: own)
    assert move.request_lift() is None  # already a folder of its own


def test_q1_installer_gives_a_drive_root_its_own_subfolder():
    iss = (ROOT / "packaging" / "lock-and-land.iss").read_text(encoding="utf-8")
    assert "function OwnFolder(Dir: String): String;" in iss
    assert re.search(r"Length\(D\) <= 3", iss) and "'Lock and Land'" in iss and "{%USERPROFILE}" in iss
    post = iss[iss.index("CurStep = ssPostInstall"):]
    assert post.index("OwnFolder(DataPage.Values[0])") < post.index("SaveStringToFile(PointerFile()")


# ---------------------------------------------------------------- Q2: doubted sentences never reach review

def _letter3():
    from lock_and_land.schemas import Letter
    return Letter.model_validate({"subject": "s", "p1": [{"kind": "motivation", "text": "I would like to apply for this role.", "fact_ids": []}],
        "p2": [{"kind": "claim", "text": "I led delivery of the Microsoft Intune and Windows Autopilot rollout for ~90 Windows devices.", "fact_ids": ["F-INTUNE-01"]},
               {"kind": "claim", "text": "I rolled out Okta SSO and MFA company-wide.", "fact_ids": ["F-OKTA-01"]}],
        "p3": [{"kind": "logistics", "text": "I am in Barcelona.", "fact_ids": []}]})


def test_q2_short_letter_still_loses_the_doubted_sentence():
    """RC2: a 108-word letter kept two doubted sentences because removing them left it under 80% of 150 words."""
    from lock_and_land import grounding, master, validate
    p = master.load()
    letter = _letter3()
    rep = validate.validate_letter(letter.sentences(), p, "en", (150, 240))
    rep.soft.append("sentence 3: checker doubts it: company-wide is not in the fact")
    got = grounding.drop_doubted(letter, rep, p, "en", (150, 240), "")
    assert got, "a short letter must still lose the doubted sentence"
    new, r = got
    assert "Okta" not in " ".join(x.text for x in new.sentences())
    assert any("checker removed 1 sentence that" in x for x in r.soft)


def test_q2_doubted_sentences_stay_only_when_nothing_cited_is_left():
    from lock_and_land import grounding, master, validate
    p = master.load()
    letter = _letter3()
    rep = validate.validate_letter(letter.sentences(), p, "en", (0, 999))
    rep.soft += ["sentence 2: checker doubts it: x", "sentence 3: checker doubts it: y"]
    assert grounding.drop_doubted(letter, rep, p, "en", (0, 999), "") is None  # marked; Approve asks first


def test_q2_deferred_check_takes_the_doubted_sentence_out(monkeypatch):
    """The batch path (letters written first, checked later) never removed doubted sentences at all."""
    from lock_and_land import grounding, master, validate
    p = master.load()
    letter = _letter3()
    v = validate.validate_letter(letter.sentences(), p, "en", (150, 240)).as_dict()
    v["checker"] = "pending"
    monkeypatch.setattr(grounding.llm, "structured",
                        lambda *a, **k: {"results": [{"i": 2, "supported": False, "why": "company-wide is not in the fact"}]})
    out = grounding.check_later({}, p, letter.model_dump(), v, {"title": "IT", "company": "Acme"}, "en")
    assert "checker" not in out
    upd = out["letter_update"]
    assert "Okta" not in upd["text"] and "Intune" in upd["text"]
    assert any("checker removed 1 sentence" in x for x in out["soft"])


def test_q2_check_pending_stores_the_shorter_letter(monkeypatch, tmp_path):
    from lock_and_land import grounding, master, pipeline, validate
    from lock_and_land.db import DB
    from tests.test_regress_ui import add_job
    db = DB(tmp_path / "t.db")
    p = master.load()
    letter = _letter3()
    jid = add_job(db, 1)
    v = validate.validate_letter(letter.sentences(), p, "en", (150, 240)).as_dict()
    v["checker"] = "pending"
    db.conn.execute("UPDATE applications SET letter_json=?, letter_text=?, validation_json=? WHERE job_id=?",
                    (json.dumps(letter.model_dump()), grounding.compose(letter, "X", "en"), json.dumps(v), jid))
    db.conn.commit()
    monkeypatch.setattr(pipeline.llm, "reachable", lambda cfg: True)
    monkeypatch.setattr(grounding.llm, "structured",
                        lambda *a, **k: {"results": [{"i": 2, "supported": False, "why": "x"}]})
    assert pipeline.check_pending(db, {}, p) == 1
    app = db.application(jid)
    assert "Okta" not in app["letter_text"] and "Okta" not in app["letter_json"]
    assert "pending" not in app["validation_json"]


# ---------------------------------------------------------------- Q1b: Delete everything at a drive root

def test_q1_delete_everything_in_a_shared_folder_removes_only_the_apps_files(tmp_path, monkeypatch):
    """Jean, 16 Dec: with the data at F:\\ Delete everything only said it refused. It now removes the app's own
    entries there (config.yaml and backups, cv, facts, data, cache) and leaves the games alone."""
    drive = _drive(tmp_path)
    (drive / "cache").mkdir()
    monkeypatch.setattr(connections, "HOME", drive)
    monkeypatch.setattr(connections, "QUIT_HOOK", None)
    monkeypatch.setattr(connections, "app_config_dir", lambda: tmp_path / "cfg")
    monkeypatch.setattr(connections, "keychain_names", lambda: [])
    from lock_and_land import accounts
    from lock_and_land.desktop import autostart
    monkeypatch.setattr(accounts, "forget_all", lambda: None)
    monkeypatch.setattr(autostart, "disable", lambda: None)
    assert connections._erase_targets(drive) == sorted(drive / n for n in
                                                        ("cache", "config.yaml", "config.yaml.bak-20261216-145146", "cv", "data"))
    out = connections.erase_everything()
    assert out["ok"]
    assert sorted(e.name for e in drive.iterdir()) == ["SteamLibrary"]
    assert (drive / "SteamLibrary" / "game.bin").read_bytes() == b"g" * 100


def test_q1_delete_everything_helper_gets_only_the_apps_entries(tmp_path):
    drive = _drive(tmp_path)
    targets = connections._erase_targets(drive)
    cmd = " ".join(connections.erase_command(targets, 4242))
    assert "SteamLibrary" not in cmd and str(drive / "data") in cmd and "4242" in cmd


def test_q1_delete_everything_refusal_comes_before_the_yes_no_box(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from lock_and_land.desktop import confirm
    from lock_and_land.review.app import app
    asked = []
    monkeypatch.setattr(confirm, "ask", lambda q, d="": asked.append(q) or True)
    monkeypatch.setattr(connections, "HOME", tmp_path / "not-lock-and-land")
    (tmp_path / "not-lock-and-land").mkdir()
    c = TestClient(app, base_url="http://localhost")
    r = c.post("/api/connections/erase", json={"confirm": "erase"}, headers={"X-Lock-And-Land": "1"})
    assert r.status_code == 400 and "Refusing" in r.text and asked == []


# ---------------------------------------------------------------- Q3: Why it fits only argues for the job

RC2_REASONS = [
    "You have experience in managing web developers and negotiating contracts, which are not directly relevant to the System Administrator role.",
    "You have technical skills in AWS, Docker, Linux, and Python, which are not required for this job.",
    "You have experience in business development and technical certification processes, which are not aligned with the helpdesk and system administration responsibilities.",
    "You have a strong background in DevOps and AdTech integrations, which are not relevant to the job description.",
]


def test_q3_drawbacks_filed_as_reasons_move_to_red_flags():
    from lock_and_land import scoring
    keep, flags = scoring.sort_notes(RC2_REASONS + ["You have managed teams of up to 20 engineers."], ["Pay not stated"])
    assert keep == ["You have managed teams of up to 20 engineers."]
    assert flags[0] == "Pay not stated" and all(r in flags for r in RC2_REASONS)
    es_keep, es_flags = scoring.sort_notes(["Tienes experiencia en AWS, que no es relevante para el puesto."], [])
    assert es_keep == [] and es_flags


def test_q3_stored_notes_are_sorted_when_shown():
    from lock_and_land.review.app import _voiced
    d = _voiced({"reasons": list(RC2_REASONS), "red_flags": []})
    assert d["reasons"] == [] and len(d["red_flags"]) == 4


def test_q3_review_card_never_shows_a_bare_dash():
    html = (ROOT / "lock_and_land" / "review" / "index.html").read_text(encoding="utf-8")
    assert "'<li class=\"muted\">—</li>'" not in html
    assert "No clear match with your facts" in html and "<b>Against it</b>" in html
    from lock_and_land.i18n import catalog
    es = catalog("es")
    assert "<b>Against it</b>" in es and "No clear match with your facts: see Checks and the ad." in es


def test_q3_scoring_prompt_keeps_drawbacks_out_of_reasons():
    from lock_and_land import scoring
    assert "every drawback" in scoring.system_prompt({})


# ---- Q4: criteria and facts read from the CV are specific, whole and skill-like --------------------------------

def test_q4_title_words_keep_phrases_not_generic_single_words():
    from lock_and_land.cv_criteria import _title_words
    out = [w.lower() for w in _title_words(["Business Development Manager", "Assistant to Chief Technical Officer",
                                            "Junior Developer", "Intune Engineer", "Systems Administrator"])]
    assert "business development manager" in out and "intune engineer" in out
    for generic in ("business", "development", "technical", "chief", "developer", "assistant", "junior"):
        assert generic not in out
    assert "intune" in out  # a tool is specific enough on its own


def test_q4_pdf_wrapped_lines_become_one_fact():
    from lock_and_land import profile_setup
    text = ("EXPERIENCE\n- Led the rollout of Bitdefender EDR across 220 endpoints, working with\n"
            "the regional teams and\nvendors to finish on time.\n- Ran the yearly laptop refresh for all three offices.\n")
    facts = profile_setup.parse_cv(text)["facts"]
    assert facts[0] == ("Led the rollout of Bitdefender EDR across 220 endpoints, working with the regional teams "
                        "and vendors to finish on time.")
    assert len(facts) == 2 and not any(f.startswith(("the regional", "vendors")) for f in facts)


def test_q4_unwrap_keeps_bullets_headings_and_finished_sentences_apart():
    from lock_and_land import profile_setup
    text = "SKILLS\nIntune, Okta\n- One finished line.\nNext sentence starts here."
    assert profile_setup.unwrap(text).splitlines() == text.splitlines()


def test_q4_duty_sentences_are_not_skills():
    from lock_and_land import profile_setup
    text = "SKILLS\nIntune, Okta SSO, Managing the onboarding of all new staff across three offices, ITIL\n"
    assert profile_setup.parse_cv(text)["skills"] == ["Intune", "Okta SSO", "ITIL"]
    assert profile_setup.skill_like("Microsoft Intune Autopilot") and not profile_setup.skill_like(
        "Handled the onboarding of new staff.")
    prof = profile_setup.build("- Did one long enough thing at work.\n- Did a second long enough thing.\n"
                               "- Did a third long enough thing here.\n", {},
                               ["Jamf", "Coordinating vendors and contractors for every office move"])
    assert prof["skills_verified"] == ["Jamf"]


def test_q4_criteria_skills_drop_duty_sentences():
    from lock_and_land import cv_criteria
    cv = ("Alex Example\nalex@example.com\nSystems Administrator\nSKILLS\nIntune, Okta, "
          "Onboarding all new staff in three offices\nEXPERIENCE\n"
          "- Systems Administrator, Example Co, 2020 - 2024\n- Ran Intune and Okta for 200 users.\n")
    skills = [s.lower() for s in cv_criteria.extract(cv, {}, use_ai=False)["values"]["skills"]]
    assert "intune" in skills and not any(len(s.split()) > 5 for s in skills)


# ---- Q5: a tailored CV with a red check is repaired or held back; screening answers stay within the facts ------

def _tcv_setup(monkeypatch, tmp_path):
    from lock_and_land import llm, master
    from tests.fakellm import Script, fake_embed
    sc = Script()
    monkeypatch.setattr(llm, "structured", sc.structured)
    monkeypatch.setattr(llm, "embed", fake_embed)
    monkeypatch.setattr("lock_and_land.vectors.DATA", tmp_path, raising=False)
    return sc, master.load(ROOT / "tests" / "fixtures" / "facts" / "master_profile.json")


def test_q5_fact_bullet_naming_a_certification_is_left_out_of_the_tailored_cv(monkeypatch, tmp_path):
    from lock_and_land import tailored_cv
    from tests.test_tailored_cv import JF, ad_job, cfg
    sc, prof = _tcv_setup(monkeypatch, tmp_path)
    prof.identity.pop("certifications", None)
    fact = prof.facts[0]
    fact.text = fact.text.rstrip(".") + " after getting certified in Intune."
    cv = tailored_cv.build(cfg(tmp_path), prof, ad_job(), JF)
    assert not cv["checks"]["hard"] and not cv["blocked"]
    assert not any("certified" in b for r in cv["roles"] for b in r["bullets"])


def test_q5_cv_with_a_red_check_is_never_attached_or_offered(monkeypatch, tmp_path):
    from lock_and_land import tailored_cv
    from lock_and_land.review import app as rapp
    t = {"pdf": str(tmp_path / "x.pdf"), "checks": {"hard": ["mentions a certification (\"certified\")"]}}
    assert tailored_cv.blocked(t) and not tailored_cv.blocked({"checks": {"hard": []}})
    src = (ROOT / "lock_and_land" / "review" / "app.py").read_text(encoding="utf-8")
    assert "not blocked(tcv)" in src and '"tailored_cv_blocked": blocked(tcv)' in src
    html = (ROOT / "lock_and_land" / "review" / "index.html").read_text(encoding="utf-8")
    assert "c.tailored_cv_blocked?'disabled':''" in html and "c.tailored_cv&&!c.tailored_cv_blocked" in html
    assert rapp is not None


def test_q5_blocked_cv_card_falls_back_and_choice_is_refused(client, db, fake, tmp_path, monkeypatch):
    from lock_and_land import tailored_cv
    from tests.test_tailored_cv import ready_cv
    c, rv = client
    monkeypatch.setattr(tailored_cv, "DATA", tmp_path)
    jid = ready_cv(db, fake, tmp_path, apply_email="jobs@acme.example")
    notes = json.loads(db.job(jid)["notes"])
    notes["tailored_cv"]["checks"] = {"hard": ["mentions a certification (\"certified\"); the profile has none"],
                                      "soft": []}
    db.update_job(jid, notes=json.dumps(notes))
    card = c.get(f"/api/jobs/{jid}/card").json()
    assert card["tailored_cv_blocked"] and card["attachment_kind"] == "standard"
    assert c.post(f"/api/jobs/{jid}/cv/choice", json={"use": "tailored"}).status_code == 409


def test_q5_screening_answer_drops_the_claim_the_checker_doubts(monkeypatch, tmp_path):
    from lock_and_land import llm, master
    from lock_and_land.screening import Screener
    from lock_and_land.vectors import Store
    from tests.fakellm import Script, fake_embed
    from tests.test_grounding import CFG, PROF
    sc = Script()
    monkeypatch.setattr(llm, "structured", sc.structured)
    monkeypatch.setattr(llm, "embed", fake_embed)
    f1, f2 = PROF.facts[0], PROF.facts[1]
    sc.push("cv_summary", {"sentences": [
        {"text": f1.text, "kind": "claim", "fact_ids": [f1.id]},
        {"text": f2.text, "kind": "claim", "fact_ids": [f2.id]}]})
    sc.push("checker", {"results": [{"i": 1, "supported": False, "why": "the fact is about endpoints only"}]})
    a = Screener(CFG, PROF, Store(CFG, tmp_path / "v.db")).written("Describe your Windows experience", "en", {})
    assert a is not None and f2.text not in a.answer and f1.text in a.answer
    sc.push("cv_summary", {"sentences": [
        {"text": f2.text, "kind": "claim", "fact_ids": [f2.id]}]})
    sc.push("checker", {"results": [{"i": 0, "supported": False, "why": "not in the fact"}]})
    assert Screener(CFG, PROF, Store(CFG, tmp_path / "v2.db")).written("Describe your Windows experience", "en", {}) is None
    assert master is not None


# ---- Q6: the native confirmation boxes follow the app's language ------------------------------------------------

def test_q6_recovery_key_box_is_in_spanish_when_the_app_is(monkeypatch):
    from lock_and_land import i18n
    from lock_and_land.desktop import confirm
    seen = []
    monkeypatch.setattr(confirm, "ask", lambda q, d="", timeout_s=180: seen.append((q, d)) or True)
    monkeypatch.setattr(i18n, "lang", lambda: "es")
    confirm.require("Show the database recovery key on screen?",
                    "Only say Yes if you just pressed 'Show recovery key' yourself.")
    assert seen[-1] == ("¿Mostrar en pantalla la clave de recuperación de la base de datos?",
                        "Di Sí solo si acabas de pulsar 'Mostrar clave de recuperación' tú.")
    confirm.require("Send this application by email to {recipient}?", "Job: {job} at {company}\nAttachment: "
                    "{attachment}\nLetter: {letter}", recipient="a@b.example", job="IT", company="Acme",
                    attachment="cv.pdf", letter="Hola")
    assert seen[-1][0] == "¿Enviar esta candidatura por correo a a@b.example?" and "Adjunto: cv.pdf" in seen[-1][1]


def test_q6_refusal_message_is_translated(monkeypatch):
    from fastapi import HTTPException
    from lock_and_land import i18n
    from lock_and_land.desktop import confirm
    monkeypatch.setattr(confirm, "ask", lambda *a, **k: False)
    monkeypatch.setattr(i18n, "lang", lambda: "es")
    with pytest.raises(HTTPException) as e:
        confirm.require("Make a new access key?")
    assert e.value.detail == "No se ha confirmado en este ordenador. No se ha cambiado nada."


def test_q6_every_native_box_text_has_a_spanish_translation():
    import ast
    from lock_and_land.desktop import confirm
    from lock_and_land.i18n import catalog
    es = catalog("es")
    texts = {confirm.TIMED_OUT, confirm.NO_DIALOG, "Not confirmed on this computer. Nothing was changed."}
    for p in (ROOT / "lock_and_land").rglob("*.py"):
        for n in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
            if isinstance(n, ast.Call) and getattr(n.func, "id", getattr(n.func, "attr", None)) == "require":
                for a in n.args[:2]:
                    assert not isinstance(a, ast.JoinedStr), f"{p.name}:{n.lineno} builds its question with an f-string"
                    if isinstance(a, ast.Constant) and isinstance(a.value, str):
                        texts.add(a.value)
    from lock_and_land.review.connections import CONFIRM_CHANGE
    texts |= set(CONFIRM_CHANGE.values())
    missing = sorted(x for x in texts if x not in es)
    assert not missing, missing


# ---- Delete everything, then opening the app again at once: a clean first start, no reinstall (16 Dec) -----------

def _erase_env(tmp_path, monkeypatch, hook=True):
    from lock_and_land import accounts, secrets
    from lock_and_land.desktop import autostart
    home = tmp_path / "Local" / "lock-and-land"
    for d in ("data", "cv", "facts", "cache"):
        (home / d).mkdir(parents=True)
    (home / "config.yaml").write_text("x: 1\n", encoding="utf-8")
    (home / "data" / "queue_main.db").write_bytes(b"old encrypted queue")
    (home / "data" / "lock-and-land.db").write_bytes(b"old encrypted db")
    cfg = tmp_path / "Roaming" / "lock-and-land"
    cfg.mkdir(parents=True)
    (cfg / "home.txt").write_text(str(home), encoding="utf-8")
    (cfg / "last_move.json").write_text("{}", encoding="utf-8")
    store: dict = {"DB_KEY": "old-key"}
    monkeypatch.setattr(secrets, "delete", lambda n: store.pop(n, None))
    monkeypatch.setattr(connections, "keychain_names", lambda: ["DB_KEY"])
    monkeypatch.setattr(connections, "HOME", home)
    monkeypatch.setattr(connections, "app_config_dir", lambda: cfg)
    monkeypatch.setattr(accounts, "forget_all", lambda: None)
    off = []
    monkeypatch.setattr(autostart, "disable", lambda: off.append(1))
    spawned = []
    monkeypatch.setattr(connections.subprocess, "Popen", lambda cmd, **kw: spawned.append(cmd))
    monkeypatch.setattr(connections, "QUIT_HOOK", (lambda **kw: None) if hook else None)
    monkeypatch.setattr(connections.threading, "Timer", lambda s, f: type("T", (), {"start": lambda self: None})())
    return home, cfg, store, off, spawned


def test_delete_everything_leaves_a_note_the_next_start_finishes(tmp_path, monkeypatch):
    home, cfg, store, off, spawned = _erase_env(tmp_path, monkeypatch)
    out = connections.erase_everything()
    assert out["closing"] and home.exists()  # the helper would delete it after exit; the app is opened again first
    note = json.loads((cfg / connections.ERASE_PENDING).read_text(encoding="utf-8"))
    assert note["targets"] == [str(home.resolve())] and not (cfg / "home.txt").exists()
    assert not (cfg / "last_move.json").exists()
    store["DB_KEY"] = "written-back-while-closing"
    alive = iter([True, True, False])
    monkeypatch.setattr(connections.time, "sleep", lambda s: None)
    assert connections.finish_pending_erase(wait_s=5, pid_alive=lambda pid: next(alive, False))
    assert not home.exists() and not (cfg / connections.ERASE_PENDING).exists()
    assert "DB_KEY" not in store and len(off) == 2  # keychain and start at login cleared again: setup starts fresh


def test_start_after_delete_everything_never_opens_old_files(tmp_path, monkeypatch):
    """The 16 Dec failure: the app reopened 6 s after Delete everything, made a new database key and then found the
    old encrypted queue_main.db. Finishing the erase first means the next start sees an empty folder."""
    home, cfg, store, off, spawned = _erase_env(tmp_path, monkeypatch)
    connections.erase_everything()
    monkeypatch.setattr(connections, "_pid_alive", lambda pid: False)
    assert connections.finish_pending_erase(wait_s=1)
    assert not (home / "data" / "queue_main.db").exists() and not (home / "data" / "lock-and-land.db").exists()


def test_pending_erase_waits_while_files_are_in_use(tmp_path, monkeypatch):
    home, cfg, store, off, spawned = _erase_env(tmp_path, monkeypatch)
    connections.erase_everything()
    monkeypatch.setattr(connections, "_pid_alive", lambda pid: False)
    monkeypatch.setattr(connections, "_remove", lambda p: None)  # still locked
    monkeypatch.setattr(connections.time, "sleep", lambda s: None)
    assert not connections.finish_pending_erase(wait_s=0)
    assert home.exists() and (cfg / connections.ERASE_PENDING).exists()
    src = (ROOT / "lock_and_land" / "desktop" / "app.py").read_text(encoding="utf-8")
    assert src.index("finish_pending_erase()") < src.index("connections.ensure_home()")


def test_pending_erase_note_never_deletes_foreign_files(tmp_path, monkeypatch):
    home, cfg, store, off, spawned = _erase_env(tmp_path, monkeypatch, hook=False)
    other = tmp_path / "Games"
    (other / "save").mkdir(parents=True)
    (other / "save" / "slot1").write_bytes(b"s")
    (cfg / connections.ERASE_PENDING).write_text(json.dumps({"pid": 0, "targets": [str(other)]}), encoding="utf-8")
    connections.finish_pending_erase(wait_s=0)
    assert (other / "save" / "slot1").exists()
    assert not connections._erasable(Path(tmp_path.anchor)) and not connections._erasable(Path.home())


def test_delete_everything_without_the_desktop_app_leaves_no_note(tmp_path, monkeypatch):
    home, cfg, store, off, spawned = _erase_env(tmp_path, monkeypatch, hook=False)
    assert not connections.erase_everything()["closing"]
    assert not home.exists() and not (cfg / connections.ERASE_PENDING).exists()


def test_erase_helper_retries_and_removes_the_note(tmp_path):
    cmd = " ".join(connections.erase_command([tmp_path / "ll"], 4242, tmp_path / "erase_pending.json"))
    assert "erase_pending.json" in cmd and ("Start-Sleep 1" in cmd or "sleep 1" in cmd) and "60" in cmd


def test_pause_toggle_outlasts_a_long_delete_pending(tmp_path, monkeypatch):
    """CI on Windows (16 Dec): parallel tray clicks still hit "Access is denied" after the 20 quick tries (0.4 s) of
    PR 46, while the paused file was delete pending. The toggle now backs off and keeps trying for several seconds."""
    from lock_and_land.desktop import app
    f = tmp_path / "paused"
    fails = {"n": 30}
    real = Path.write_text

    def flaky(self, *a, **k):
        if self == f and fails["n"] > 0:
            fails["n"] -= 1
            raise PermissionError(13, "Access is denied")
        return real(self, *a, **k)
    monkeypatch.setattr(Path, "write_text", flaky)
    monkeypatch.setattr(app.time, "sleep", lambda s: None)
    assert app.toggle_pause_file(f, f.exists) is True and f.exists()
