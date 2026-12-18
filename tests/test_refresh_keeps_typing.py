"""A model download refreshes Configuration every few seconds. Those background refreshes must patch the page in
place (morph), never rebuild it, or the box the person is typing in loses its focus, caret and text (Mac tester,
Dec 2026)."""
import re
from pathlib import Path

PAGE = (Path(__file__).resolve().parents[1] / "lock_and_land" / "review" / "connections.html").read_text(encoding="utf-8")


def test_background_polls_are_soft():
    timers = re.findall(r"setTimeout\(\(\)=>(load|loadAI)\(([^)]*)\)", PAGE)
    assert timers, "the download/sign-in polls moved: update this test"
    for fn, args in timers:
        assert args.replace(" ", "") == "false,true", f"{fn}({args}) rebuilds the page on a timer"
    assert "if(up&&aiWasDown)load(false,true)" in PAGE


def test_soft_refresh_patches_instead_of_rebuilding():
    assert "if(soft)morph($('#main'),h);else $('#main').innerHTML=h;" in PAGE
    assert "if(soft)morph(c,aiHtml());else c.innerHTML=aiHtml()" in PAGE
    # folds the person opened or closed stay that way, and the theme editor is left alone
    assert "keepOpen&&name==='open'" in PAGE and "o.id==='appearance'" in PAGE
