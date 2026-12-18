"""Colour themes (review/static/theme/palette.js): every ready-made theme and anything "Fix it for me" returns
passes WCAG AA in light and dark, and a theme is only laid over the page when it passes.

palette.js runs in the page; here node runs the same file, so the checks are the ones the Appearance card shows."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PALETTE = ROOT / "lock_and_land" / "review" / "static" / "theme" / "palette.js"
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(not NODE, reason="node not installed: palette checks skipped")


def run(js: str):
    code = f"const P=require({json.dumps(str(PALETTE))});const out=(()=>{{{js}}})();process.stdout.write(JSON.stringify(out))"
    r = subprocess.run([NODE, "-e", code], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_every_preset_passes_in_both_modes():
    res = run("const o={};for(const k in P.PRESETS)for(const m of ['light','dark'])o[k+'/'+m]=P.check(P.derive(P.PRESETS[k][m]));return o")
    assert set(res) >= {"lockland/light", "lockland/dark", "contrast/light", "contrast/dark"}
    assert all(v == [] for v in res.values()), {k: v for k, v in res.items() if v}


def test_fix_leaves_good_colours_alone():
    res = run("const o=[];for(const k in P.PRESETS)for(const m of ['light','dark']){const b=P.PRESETS[k][m];"
              "if(JSON.stringify(P.fix(b))!==JSON.stringify(b))o.push(k+'/'+m)}return o")
    assert res == []


def test_fix_makes_any_colours_readable():
    # a seeded run of random colours, including light-on-dark mixes no text colour can suit as they are
    res = run("let s=7;const r=()=>{s=(s*1103515245+12345)%2147483648;return '#'+(s%16777216).toString(16).padStart(6,'0')};"
              "const bad=[];for(let i=0;i<1000;i++){const b={bg:r(),card:r(),ink:r(),acc:r()};"
              "for(const m of [undefined,'light','dark'])if(P.check(P.derive(P.fix(b,m))).length)bad.push([b,m])}"
              "bad.push(...[{bg:'#000000',card:'#ffffff',ink:'#808080',acc:'#808080'},{bg:'#ffff00',card:'#ffff00',ink:'#ffff00',acc:'#ffff00'}]"
              ".filter(b=>P.check(P.derive(P.fix(b))).length));return bad")
    assert res == [], res[:3]


def test_fix_keeps_each_mode_on_its_side():
    # a light card picked for dark mode comes back dark, and the other way round
    res = run("const d=P.fix({bg:'#d0d0d0',card:'#d0d0d0',ink:'#333333',acc:'#3366cc'},'dark'),"
              "l=P.fix({bg:'#202020',card:'#262626',ink:'#eeeeee',acc:'#ff8844'},'light');"
              "return [P.check(P.derive(d)).length,P.check(P.derive(l)).length,P.ratio(d.card,'#ffffff')>=4.5,"
              "P.ratio(l.card,'#000000')>=4.5]")
    assert res == [0, 0, True, True]


def test_check_catches_unreadable_accent():
    res = run("return P.check(P.derive({bg:'#ffffff',card:'#ffffff',ink:'#000000',acc:'#ffe066'})).map(x=>x.fg+'/'+x.bg)")
    assert "acc/card" in res


def test_valid_rejects_broken_saved_themes():
    res = run("return [P.valid(null),P.valid({light:{bg:'#fff',card:'#fff',ink:'#000',acc:'#c2410c'}}),"
              "P.valid({light:{bg:'#fff',card:'#fff',ink:'#000',acc:'#c2410c'},dark:{bg:'#000',card:'#111',ink:'#fff',acc:'red'}}),"
              "P.valid(P.PRESETS.ocean)]")
    assert res == [False, False, False, True]


def test_page_uses_palette_safely():
    """theme.js only lays a saved theme over theme.css when it resolves and passes; the Appearance card keeps Apply
    off while anything fails."""
    theme = (PALETTE.parent / "theme.js").read_text(encoding="utf-8")
    assert "P.check(t).length" in theme and "removeProperty" in theme
    page = (ROOT / "lock_and_land" / "review" / "connections.html").read_text(encoding="utf-8")
    assert 'id="apslot"' in page and "iss.length||same?'disabled'" in page


def test_palette_js_is_pasted_before_theme_js():
    from lock_and_land.review.pages import theme_block
    b = theme_block()
    assert b.index("root.LLPalette=API") < b.index("window.llSetPalette")
