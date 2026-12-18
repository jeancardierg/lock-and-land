"""AI-written notes follow the app's language: translated once by the local model, cached per language,
reused when you switch back, and never sent to the model when already in the right language."""
import json

import pytest

from lock_and_land import llm
from lock_and_land.i18n import ai_text

from .test_phase2 import cfg_for_tests, client, db, fake, job, ready  # noqa: F401

# notes address you (QA T9, 16 Dec 2026: stored "Candidate has..." is shown as "You have...")
EN = "You have extensive experience with Okta and Entra ID, which matches the role."
ES = "Tienes amplia experiencia con Okta y Entra ID, que encaja con el puesto."


def test_detect():
    assert ai_text.detect(EN) == "en" and ai_text.detect(ES) == "es"
    assert ai_text.detect("Ping Identity") is None
    assert ai_text.needs(EN, "es") and not ai_text.needs(EN, "en") and not ai_text.needs("Okta", "es")


def test_translate_cache_and_both_directions(db, monkeypatch):  # noqa: F811
    calls = []

    def fake(cfg, system, prompt, schema, **kw):
        calls.append((system, prompt))
        return {"items": [ES]} if "Spanish" in system else {"items": [EN]}
    monkeypatch.setattr(llm, "structured", fake)
    shown, busy = ai_text.localize(db, [EN, "Okta"], "es", wait=True)
    assert shown == {EN: ES, "Okta": "Okta"} and not busy and len(calls) == 1
    assert calls[0][1] == f"1. {EN}"                         # a bare name is never sent
    shown, _ = ai_text.localize(db, [EN], "es", wait=True)
    assert shown[EN] == ES and len(calls) == 1             # second time from the cache
    assert ai_text.localize(db, [EN], "en")[0][EN] == EN   # already English: untouched, no call
    shown, _ = ai_text.localize(db, [ES], "en", wait=True)  # a note written in Spanish, app back in English
    assert shown[ES] == EN and len(calls) == 2


def test_bad_model_answer_keeps_original(db, monkeypatch):  # noqa: F811
    monkeypatch.setattr(llm, "structured", lambda *a, **k: {"items": []})
    assert ai_text.localize(db, [EN], "es", wait=True)[0][EN] == EN


def test_background_worker(db, monkeypatch):  # noqa: F811
    monkeypatch.setattr(llm, "structured", lambda *a, **k: {"items": [ES]})
    monkeypatch.setattr("lock_and_land.db.DB", lambda *a, **k: db)
    w = ai_text._Worker()
    monkeypatch.setattr(ai_text, "WORKER", w)
    shown, busy = ai_text.localize(db, [EN], "es")
    assert shown[EN] == EN and busy                        # the page shows the original meanwhile
    w.thread.join(10)
    assert ai_text.cached(db, [EN], "es") == {EN: ES}


def test_doubts_swap():
    msgs = [f"sentence 3: checker doubts it: {EN}", "length 9 words (aim 1-2)"]
    assert ai_text.doubts(msgs) == [EN]
    assert ai_text.swap_doubts(msgs, {EN: ES})[0] == f"sentence 3: checker doubts it: {ES}"


def test_review_card_shows_cached_spanish(client, db, fake, tmp_path, monkeypatch):  # noqa: F811
    c, rv = client
    jid = ready(db, fake, tmp_path)
    db.update_job(jid, score_reasons=json.dumps({"reasons": [EN]}))
    ai_text.store(db, {EN: ES}, "es")
    monkeypatch.setenv("LOCK_AND_LAND_LANG", "es")
    card = c.get("/api/queue").json()["review"][0]
    assert card["reasons"] == [ES] and card["translating"] is False
    monkeypatch.setattr(llm, "structured", lambda *a, **k: {"items": [ES]})
    assert c.get(f"/api/jobs/{jid}/notes").json()["reasons"] == [ES]
