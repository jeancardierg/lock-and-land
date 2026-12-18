"""Stored English messages (letter checks, CV notes, work-mode labels) shown in Spanish on screen.
The texts stay English in the database; i18n/display.py rewrites them when a page asks."""
from lock_and_land.i18n.display import tx, tx_checks

CASES = {
    'style: avoid "extensive experience"': 'estilo: evita "extensive experience"',
    "length 136 words (aim 150-240)": "extensión: 136 palabras (lo ideal, 150-240)",
    "sentence 3: checker doubts it: The facts only mention X.": "frase 3: el verificador lo duda: The facts only mention X.",
    "sentence 2: number 40 is not in the cited facts": "frase 2: el número 40 no está en los datos citados",
    "sentence 1: Okta is not in the cited facts": "frase 1: Okta no está en los datos citados",
    "sentence 4: claim sentence names ['Intune']: tools must be in a cited claim":
        "frase 4: una frase con dato nombra ['Intune']: las herramientas deben ir en una frase con dato citado",
    "sentence 2: wording is far from the cited facts (12% overlap)":
        "frase 2: la redacción se aleja de los datos citados (12% en común)",
    "no claim sentences: the letter must show at least one CV result":
        "no hay frases con dato: la carta debe mostrar al menos un resultado del CV",
    "dropped a summary sentence: Jamf is not in the cited facts":
        "se quitó una frase del resumen: Jamf no está en los datos citados",
    "remote (your first choice)": "remoto (tu primera opción)",
    "hybrid in Barcelona": "híbrido en Barcelona",
    "fully on-site, pay up to €40k (below €45k)": "totalmente presencial, sueldo hasta €40k (por debajo de €45k)",
    "onsite: you asked for remote only": "presencial: pediste solo remoto",
}


def test_spanish_rewrites():
    for en, es in CASES.items():
        assert tx(en, "es") == es, en


def test_english_and_unknown_stay_as_stored():
    assert tx('style: avoid "x"', "en") == 'style: avoid "x"'
    assert tx("something new the app said", "es") == "something new the app said"
    assert tx(None, "es") is None


def test_check_reports():
    rep = {"ok": False, "score": 55, "hard": ["sentence 1: Okta is not in the cited facts"], "soft": ["length 9 words (aim 1-2)"]}
    out = tx_checks(rep, "es")
    assert out["score"] == 55 and out["hard"][0].startswith("frase 1:") and out["soft"][0].startswith("extensión")


def test_ai_note_only_in_spanish():
    from lock_and_land.i18n import ai_note
    assert ai_note(code="en") == ""
    assert "Spanish" in ai_note(code="es")
