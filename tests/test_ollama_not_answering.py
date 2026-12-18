"""A slow or failed answer from Ollama is "down" (not answering yet), never "every model missing".

Found on the real Windows app after updating to 0.6.4: the first check after start-up timed out while Ollama was busy
starting, llm.available() turned that into an empty model list, and Configuration showed "Models to download" with
all four models listed as Downloaded right under it.
"""
import requests

from lock_and_land import connections as C
from lock_and_land import llm


def _reset():
    C._ollama_cache.clear()


def test_timeout_is_down_not_missing(monkeypatch):
    _reset()

    def slow(*a, **k):
        raise requests.ReadTimeout("busy")
    monkeypatch.setattr(llm.requests, "get", slow)
    out = C._ollama_check({})
    assert out["state"] == "down"
    assert out["missing"] == []


def test_answer_with_models_is_ok(monkeypatch):
    _reset()
    names = {llm.configured_model({}, t) for t in ("writer", "extractor", "checker", "embed")}
    monkeypatch.setattr(llm, "installed", lambda cfg: set(names))
    assert C._ollama_check({})["state"] == "ok"


def test_answer_without_models_is_missing(monkeypatch):
    _reset()
    monkeypatch.setattr(llm, "installed", lambda cfg: set())
    out = C._ollama_check({})
    assert out["state"] == "missing_models" and out["missing"]


def test_down_is_rechecked_soon(monkeypatch):
    _reset()
    names = {llm.configured_model({}, t) for t in ("writer", "extractor", "checker", "embed")}
    answers = iter([None, names, names, names])

    def tags(cfg):
        a = next(answers)
        if a is None:
            raise requests.ConnectionError("starting")
        return set(a)
    monkeypatch.setattr(llm, "installed", tags)
    clock = [1000.0]
    monkeypatch.setattr(C.time, "monotonic", lambda: clock[0])
    started = []

    class Now:  # run the background refresh inline
        def __init__(self, target, **k):
            self.target = target

        def start(self):
            started.append(1)
            self.target()
    monkeypatch.setattr(C.threading, "Thread", Now)
    assert C.ollama_state({})["state"] == "down"
    clock[0] += C._OLLAMA_TTL_DOWN + 0.5   # well inside the normal 15 s
    C.ollama_state({})                     # stale "down": refreshed in the background
    assert started
    assert C.ollama_state({})["state"] == "ok"


def test_check_again_forgets_the_status_check(monkeypatch):
    _reset()
    C._ollama_cache.update(key=("k",), t=1.0, value={"state": "missing_models"}, busy=False)
    C.forget_ollama_state()
    assert C._ollama_cache == {}
