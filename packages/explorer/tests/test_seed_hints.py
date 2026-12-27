"""Fast tests: the plan call learns the seed's small writes per page; the fake identity has an
address."""
from webmcp_forge_explorer.briefing import build_briefing
from webmcp_forge_explorer.identity import make_identity
from webmcp_forge_explorer.mcp import call_refusal
from webmcp_forge_explorer.nodes import _seed_summary
from webmcp_forge_explorer.seed_hints import mutating_buttons
from webmcp_forge_explorer.state import add_task, new_state

PAGES = [
    {"id": "p1", "url": "http://x.test/", "route_template": "/"},
    {"id": "p2", "url": "http://x.test/menu/1-margherita", "route_template": "/menu/{id}-{slug}"},
    {"id": "p3", "url": "http://x.test/menu/2-salad", "route_template": "/menu/{id}-{slug}"},
    {"id": "p4", "url": "http://x.test/order/checkout", "route_template": "/order/checkout"},
    {"id": "p5", "url": "http://x.test/lab/big-table", "route_template": "/lab/big-table"},
    {"id": "p6", "url": "http://x.test/about", "route_template": "/about"},
    {"id": "p7", "url": "http://x.test/faq", "route_template": "/faq"},
]


def _a(page, text, risk="mutating", selector="button"):
    return {"page_id": page, "text": text, "risk": risk, "selector": selector}


SEED = {"pages": PAGES, "forms": [], "actions": [
    _a("p2", "", selector='[data-testid="favorite"]'),
    _a("p3", "", selector='[data-testid="favorite"]'),
    _a("p2", "Report"),
    _a("p4", "Remove"), _a("p4", "Remove"), _a("p4", "+"),
    *[_a("p5", f"Details {i}") for i in range(1, 301)],
    *[_a(p, "Accept all") for p in ("p1", "p4", "p6", "p7")],
    _a("p4", "Pay now", risk="irreversible"),
    _a("p1", "Menu", risk="safe"),
]}


def test_buttons_are_grouped_per_route_with_an_example_url():
    got = dict(mutating_buttons(SEED))
    assert got["http://x.test/menu/1-margherita"] == ['[data-testid="favorite"]', "Report"]
    assert got["http://x.test/order/checkout"] == ["Remove", "+"]


def test_numbered_series_is_merged_and_banners_are_dropped():
    got = dict(mutating_buttons(SEED))
    assert got["http://x.test/lab/big-table"] == ["Details 1"]
    assert all("Accept all" not in labels for labels in got.values())


def test_only_mutating_buttons():
    labels = [l for _, ls in mutating_buttons(SEED) for l in ls]
    assert "Pay now" not in labels and "Menu" not in labels


def test_no_seed_no_buttons():
    assert mutating_buttons(None) == []


def test_lines_are_capped():
    seed = {"pages": [{"id": f"p{i}", "url": f"http://x.test/r{i}", "route_template": f"/r{i}"}
                      for i in range(100)],
            "actions": [_a(f"p{i}", f"Do {chr(65 + i % 26)}{chr(65 + i // 26)}") for i in range(100)]}
    assert len(mutating_buttons(seed, max_routes=30)) == 30


def test_plan_input_lists_small_writes():
    text = _seed_summary(SEED)
    assert "tagged as changing something" in text
    assert "- http://x.test/order/checkout: Remove, +" in text


def test_identity_has_a_fake_address():
    ident = make_identity("t1")
    assert {"street", "city", "zip"} <= set(ident)


def test_zip_passes_the_value_gate_and_is_in_the_briefing():
    ident = make_identity("t1")
    assert call_refusal("fill", {"uid": "1", "value": ident["zip"]}, same_site=lambda u: True,
                        identity=ident) is None
    state = new_state("shop", "http://x.test/", ident)
    add_task(state, "apply", "http://x.test/careers", "plan")
    text = build_briefing(state, state["tasks"][0])
    assert f"- zip: {ident['zip']}" in text and f"- city: {ident['city']}" in text


# -- after the Codex review ------------------------------------------------------------------

def test_a_label_keeps_the_page_where_it_was_seen():
    seed = {"pages": [{"id": "p1", "url": "http://x.test/menu/1-a", "route_template": "/menu/{id}-{slug}"},
                      {"id": "p2", "url": "http://x.test/menu/2-b", "route_template": "/menu/{id}-{slug}"}],
            "actions": [_a("p1", "Add to favorites"), _a("p2", "Report"), _a("p2", "Add to favorites")]}
    assert mutating_buttons(seed) == [("http://x.test/menu/1-a", ["Add to favorites"]),
                                      ("http://x.test/menu/2-b", ["Report"])]


def test_plan_input_does_not_call_them_checked_or_safe():
    text = _seed_summary(SEED)
    assert "pressed" not in text and "safe to try" not in text
    assert "not checked" in text


def test_briefing_says_never_a_made_up_password():
    ident = make_identity("t1")
    state = new_state("shop", "http://x.test/", ident)
    add_task(state, "apply", "http://x.test/careers", "plan")
    assert "never a password" in build_briefing(state, state["tasks"][0])
