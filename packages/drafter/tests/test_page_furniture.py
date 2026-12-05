"""A call that almost every page sends when it loads is page furniture, not a tool (page_furniture.py, #373).

Springfield run 5: each page loads /api/shared/language, /api/Users/authenticated, the chat bot's
config... and the draft had a tool for each. Code now skips such a unit before the model sees it.
"""

import copy

from fakes import ScriptedChatModel
from webmcp_forge_drafter.page_furniture import furniture_skips, furniture_units
from webmcp_forge_drafter.unit_flow import run_units_agent
from webmcp_forge_drafter.validate import CODE_NOTE, CODE_RULE_SKIP, coverage_errors
from webmcp_forge_schema.units import build_units
from test_unit_flow import script, unit_answers


def with_furniture(site_map, pages=6, on=None, trigger=None):
    """`pages` pages in all; GET /api/language sent on page load by the first `on` of them."""
    site_map = copy.deepcopy(site_map)
    for n in range(len(site_map["pages"]) + 1, pages + 1):
        site_map["pages"].append({**copy.deepcopy(site_map["pages"][0]), "id": f"p{n}",
                                  "url": f"http://localhost:3003/page{n}"})
    base = site_map["requests"][0]
    for n in range(1, (pages if on is None else on) + 1):
        site_map["requests"].append({**copy.deepcopy(base), "id": f"r{100 + n}", "url": "http://localhost:3003/api/language",
                                     "path_template": "/api/language", "triggered_by": f"page_load:p{n}"})
    if trigger:
        site_map["requests"][-1]["triggered_by"] = trigger
    return site_map


def _labels(site_map):
    return [u.label for u in furniture_units(build_units(site_map), site_map)]


def test_a_call_on_80_percent_of_5_pages_or_more_is_furniture(site_map):
    assert _labels(with_furniture(site_map, pages=6)) == ["GET /api/language"]
    assert _labels(with_furniture(site_map, pages=15, on=12)) == ["GET /api/language"]  # 80%
    assert _labels(with_furniture(site_map, pages=15, on=11)) == []                     # 73%
    assert _labels(with_furniture(site_map, pages=6, on=4)) == []                       # 67%
    assert _labels(with_furniture(site_map, pages=4)) == []                             # under 5 pages
    assert _labels(site_map) == []


def test_a_call_a_form_a_click_or_an_explorer_step_also_sends_is_not_furniture(site_map):
    for trigger in ("form:f1", "action:a1", "step:s1"):
        assert _labels(with_furniture(site_map, pages=7, trigger=trigger)) == [], trigger


def test_an_endpoint_family_is_never_furniture(site_map):
    site_map = with_furniture(site_map, pages=6)
    family = next(u for u in build_units(site_map) if u.label == "GET /api/language")
    family.path_values = ["he", "en", "ar"]   # its route reaches members seen on fewer pages
    assert furniture_units([family], site_map) == []


def test_the_skip_is_a_code_rule_that_covers_its_unit(site_map):
    site_map = with_furniture(site_map, pages=6)
    [skip] = furniture_skips(site_map)
    assert skip["target"] == "r101, r102, r103 (u5, page furniture)"   # ids only, not the route
    assert "GET /api/language" in skip["reason"]
    assert skip["reason"].startswith(CODE_NOTE) and skip["reason"].endswith(CODE_RULE_SKIP)
    assert "6 of 6" in skip["reason"]
    unit = furniture_units(build_units(site_map), site_map)
    draft = {"manifest": {"tools": []}, "evidence": {}, "skipped": [skip]}
    assert coverage_errors(draft, site_map, unit) == []


def test_the_skip_never_covers_a_post_on_the_same_route(site_map):
    site_map = with_furniture(site_map, pages=6)
    post = {**copy.deepcopy(site_map["requests"][0]), "id": "r200", "method": "POST",
            "url": "http://localhost:3003/api/language", "path_template": "/api/language"}
    site_map["requests"].append(post)
    draft = {"manifest": {"tools": []}, "evidence": {}, "skipped": furniture_skips(site_map)}
    [unit] = [u for u in build_units(site_map) if u.label == "POST /api/language"]
    assert len(coverage_errors(draft, site_map, [unit])) == 1


def test_a_page_the_site_map_does_not_have_does_not_count(site_map):
    site_map = with_furniture(site_map, pages=6)
    for r in site_map["requests"]:
        if r["path_template"] == "/api/language":
            r["triggered_by"] = r["triggered_by"].replace(":p", ":p10")   # p101..p106: no such pages
    assert _labels(site_map) == []


def test_the_unit_flow_never_asks_the_model_about_furniture(site_map, example_result):
    site_map = with_furniture(site_map, pages=6)
    [unit] = furniture_units(build_units(site_map), site_map)
    answers = unit_answers(site_map, example_result)
    del answers[unit.id]   # no call for it: a scripted call too many would be left over
    llm = ScriptedChatModel(responses=script(answers))
    run = run_units_agent(site_map, llm, model_name="m", parallel=1)
    assert run.errors == []
    assert unit.id not in run.sections
    assert "/api/language" not in str(run.sections["understand"][0].content)
    assert [s.target for s in run.result.skipped if s.reason.endswith(CODE_RULE_SKIP)] == [
        furniture_skips(site_map)[0]["target"]]
