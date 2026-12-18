"""Automatic job-source selection from the country you live in, your work mode, relocation and languages."""
import pytest
import yaml

from lock_and_land import regions
from lock_and_land.sources import base, careerjet, jooble, select


def cfg(country="", reloc=(), mode="remote_or_hybrid", langs=("English",), regions_=(), sources=None, **extra):
    c = {"profile": {"country": country, "languages": list(langs)}, "preferences": {"work_mode": mode},
         "targets": {"relocation_countries": list(reloc), "remote_regions": list(regions_)},
         "search": {"queries": ["nurse"]}, "sources": sources or {}, **extra}
    return c




def on(c, has_key=lambda n: False):
    return {k for k, v in select.suggest(c, has_key).items() if v["on"]}


def test_country_lookup_and_groups():
    assert regions.code("España") == regions.code("spain") == regions.code("ES") == "ES"
    assert regions.code("USA") == "US" and regions.code("Brasil") == "BR" and regions.code("Atlantis") == ""
    assert "EU" in regions.groups("DE") and "LATAM" in regions.groups("MX") and "APAC" in regions.groups("JP")
    assert regions.residence({"profile": {"location": "Toronto, Canada"}}) == "CA"
    assert regions.residence({"targets": {"remote_regions": ["EU", "Portugal"]}}) == "PT"


@pytest.mark.parametrize("cc,remote_ok,remote_no", [
    ("ES", ["Europe", "Spain only", "EMEA", "Remote (EU)", "Worldwide"], ["USA only", "LATAM"]),
    ("MX", ["LATAM", "Mexico", "Americas", "Anywhere"], ["Europe only", "Spain"]),
    ("US", ["USA", "North America", "US only"], ["Europe", "India"]),
    ("JP", ["APAC", "Japan", "Asia"], ["Europe", "USA"]),
    ("CA", ["Canada", "North America"], ["Europe"]),
])
def test_remote_boards_follow_where_you_live(cc, remote_ok, remote_no):
    words = regions.remote_words_for(cfg(cc))
    assert all(base.location_ok(x, words) for x in remote_ok), cc
    assert not any(base.location_ok(x, words) for x in remote_no), cc


def test_no_country_keeps_the_old_spain_eu_default():
    words = regions.remote_words_for({"profile": {}})
    assert base.location_ok("Europe", words) and not base.location_ok("USA", words)


def test_every_region_gets_sources_without_any_key():
    for cc in ("ES", "DE", "FR", "SE", "NO", "PL", "MX", "BR", "AR", "CL", "CO", "US", "CA", "AU", "IN", "SG", "JP"):
        picked = on(cfg(cc))
        assert {"himalayas", "remotive", "weworkremotely", "remoteok"} <= picked, cc
        assert "adzuna" not in picked and "jooble" not in picked  # paid / needs a key


def test_national_sources_by_country():
    assert "jobtech" in on(cfg("SE")) and "jobtech" not in on(cfg("ES"))
    assert "arbeitnow" in on(cfg("DE")) and "arbeitnow" in on(cfg("ES"))  # Germany + remote EU
    assert "arbeitnow" not in on(cfg("MX"))
    assert "themuse" in on(cfg("US"))


def test_key_sources_need_their_key_and_coverage():
    s = select.suggest(cfg("ES"), lambda n: False)
    assert s["jooble"]["relevant"] and not s["jooble"]["on"] and "free key" in s["jooble"]["why"]
    assert {"jooble", "careerjet", "findwork"} <= on(cfg("ES"), lambda n: True)
    assert "jooble" not in on(cfg("CU"), lambda n: True)  # no Jooble site for Cuba


def test_relocation_adds_countries_and_respects_languages():
    s = select.suggest(cfg("ES", reloc=["Sweden"], langs=["Spanish", "English"]), lambda n: False)
    assert not s["jobtech"]["on"] and "Swedish" in s["jobtech"]["why"]
    s = select.suggest(cfg("ES", reloc=["Sweden"], langs=["Swedish (fluent)"]), lambda n: False)
    assert s["jobtech"]["on"] and "moving to Sweden" in s["jobtech"]["why"]


def test_remote_only_drops_onsite_national_boards():
    assert "jobtech" not in on(cfg("SE", mode="remote_only"))


def test_your_choice_wins_and_old_installs_keep_theirs():
    c = cfg("ES", sources={"hnhiring": {"enabled": False, "user_set": True}, "jobtech": {"enabled": True}})
    e = select.effective(c, lambda n: False)
    assert e["hnhiring"]["enabled"] is False and e["hnhiring"]["user_set"]
    assert e["jobtech"]["enabled"] is True  # older config: differs from the example, so it was the user's choice
    c["source_selection"] = {"version": select.VERSION}
    assert select.effective(c, lambda n: False)["jobtech"]["enabled"] is False  # now unmarked = suggestion
    raw = cfg("ES", sources={"jobtech": {"enabled": True}, "remotive": {"enabled": True}})
    select.migrate(raw)
    assert raw["sources"]["jobtech"]["user_set"] and "user_set" not in raw["sources"]["remotive"]


def test_unmanaged_sources_keep_their_setting():
    e = select.effective(cfg("ES", sources={"adzuna": {"enabled": True}, "watchlist": {"enabled": True}}))
    assert e["adzuna"]["enabled"] and e["watchlist"]["enabled"] and e["linkedin_alerts"]["enabled"] is False


def test_jooble_plan_per_country():
    keys = {"JOOBLE_API_KEY": "k-home", "JOOBLE_API_KEY_DE": "k-de"}
    c = cfg("PT", reloc=["Germany", "France"], rules={"home_cities": ["porto"]})
    plan = jooble.plan(c, lambda n: keys.get(n, ""))
    assert plan[0] == ("PT", "https://pt.jooble.org/api/", "k-home", ["Porto", "Portugal"])
    assert plan[1] == ("DE", "https://de.jooble.org/api/", "k-de", ["Germany"]) and len(plan) == 2  # no FR key
    old = cfg("MX", sources={"jooble": {"locations": ["Barcelona", "España"]}})
    assert jooble.plan(old, lambda n: keys.get(n, ""))[0][3] == ["Mexico"]  # old Spain example ignored


def test_careerjet_plan_uses_locales():
    c = cfg("BR", reloc=["Canada"], rules={"home_cities": ["recife"]},
            sources={"careerjet": {"locale_code": "es_ES"}})  # the old example's Spain default
    assert careerjet.plan(c) == [("pt_BR", "Recife"), ("en_CA", "")]
    assert careerjet.plan({"sources": {"careerjet": {}}, "profile": {}})[0][0] == "es_ES"


def test_toggle_marks_your_choice_and_reset_clears_it(tmp_path, monkeypatch):
    from lock_and_land import connections as C, criteria
    p = tmp_path / "config.yaml"
    p.write_text(yaml.safe_dump({"profile": {"country": "ES"}, "sources": {"jobtech": {"enabled": True}}}))
    monkeypatch.setattr(criteria, "config_path", lambda: p)
    C.set_source("hnhiring", False)
    raw = yaml.safe_load(p.read_text())
    assert raw["sources"]["hnhiring"] == {"enabled": False, "user_set": True}
    assert raw["sources"]["jobtech"]["user_set"]  # the older install's own choice, now explicit
    C.set_source("jooble", True, user=False)  # saving a key
    assert "user_set" not in yaml.safe_load(p.read_text())["sources"]["jooble"]
    assert C.reset_sources()["cleared"] == 2
    raw = yaml.safe_load(p.read_text())
    assert not any(v.get("user_set") for v in raw["sources"].values())


def test_wizard_saves_country_and_relocation(tmp_path):
    from lock_and_land import criteria
    p = tmp_path / "config.yaml"
    p.write_text(yaml.safe_dump({"profile": {"name": "X"}, "sources": {"himalayas": {"country": "Spain"}}}))
    criteria.apply({"roles": "nurse", "home_city": "Lyon", "country": "France",
                    "relocation_countries": "Belgium, Canada, France, Atlantis"}, p)
    raw = yaml.safe_load(p.read_text())
    assert raw["profile"]["country"] == "FR" and raw["targets"]["relocation_countries"] == ["BE", "CA"]
    assert "country" not in raw["sources"]["himalayas"]
    assert raw["sources"]["jooble"]["locations"] == ["Lyon", "France"]
    pre = criteria.from_config(raw)
    assert pre["country"] == "France" and pre["relocation_countries"] == ["Belgium", "Canada"]
