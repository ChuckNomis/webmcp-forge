"""The drafter asks the explorer to use the site's own search when the scan never used it (chain-store site b26: the search
sat behind a header icon button, the explorer used it in b23 and not in b26, and the one tool that reads any model's
page came and went)."""

import copy

from webmcp_forge_drafter.agent import search_experiments


def _search_site(site_map, jobs=("search models by name",), pages=("p1", "p2")):
    site_map = copy.deepcopy(site_map)
    site_map["scan"]["main_jobs"] = list(jobs)
    base = site_map["actions"][0]
    site_map["actions"] += [{**copy.deepcopy(base), "id": f"as{i}", "page_id": pid, "role": "button", "text": "",
                             "css_selector": '[aria-label="Search button"]', "risk": "mutating"}
                            for i, pid in enumerate(pages)]
    return site_map


def test_a_header_search_button_the_scan_never_used_gets_an_experiment(example_result, site_map):
    asks = search_experiments(example_result, _search_site(site_map))
    assert len(asks) == 1 and asks[0]["kind"] == "explore" and asks[0]["evidence"] == [{"page": "/"}]
    assert '[aria-label="Search button"]' in asks[0]["reason"] and "Never send a form" in asks[0]["reason"]


def test_no_experiment_without_a_search_job_or_on_one_page_only(example_result, site_map):
    assert search_experiments(example_result, _search_site(site_map, jobs=("contact us",))) == []
    assert search_experiments(example_result, _search_site(site_map, pages=("p1", "p1"))) == []


def test_no_experiment_once_a_search_field_fill_sent_a_request(example_result, site_map):
    site_map = _search_site(site_map)
    step = {"id": "s90", "page_id": "p1", "kind": "fill", "css_selector": "input#search_input", "label": "Search",
            "value": "", "request_ids": [], "navigated_to": None}
    site_map["steps"] = list(site_map.get("steps") or []) + [step]
    assert search_experiments(example_result, site_map)          # a fill that sent nothing proves nothing
    other = {**step, "id": "s91", "css_selector": "form#contact input", "label": "Name", "request_ids": ["r1"]}
    site_map["steps"].append(other)
    assert search_experiments(example_result, site_map)          # a contact field's request is no search
    site_map["requests"] = list(site_map.get("requests") or []) + [
        {**copy.deepcopy(site_map["requests"][0]), "id": "rx1", "url": "https://www.google.com/recaptcha/api2/anchor"}]
    step["request_ids"] = ["rx1"]
    assert search_experiments(example_result, site_map)          # a reCAPTCHA ping on another host is no search
    step["request_ids"] = ["rx1", "r1"]
    assert search_experiments(example_result, site_map) == []


def test_search_words_are_whole_words_and_take_hebrew_prefixes():
    from webmcp_forge_drafter.agent import _SEARCH_WORDS
    for text in ("Search models", "find a outlet", "input#search_input", "לחפש דגמים", "לחיפוש דגמים", "כפתור חיפוש"):
        assert _SEARCH_WORDS.search(text), text
    for text in ("Findings of the test", "searchlight tours", "שלום"):
        assert not _SEARCH_WORDS.search(text), text


def test_the_job_experiment_joins_the_search_one_at_the_start_page(example_result, site_map):
    # the scan target has no final slash and the page has one: one request for both, not two
    from webmcp_forge_drafter.agent import _with_scan
    from webmcp_forge_drafter.models import DraftResult, TokenUsage
    site_map = _search_site(site_map)
    site_map["scan"]["target_url"] = site_map["scan"]["target_url"].rstrip("/")
    example_result["job_coverage"] = [{"job": "search models by name", "skip": "no search tool yet"}]
    draft = DraftResult.model_validate({k: v for k, v in example_result.items() if k != "scan"})
    doc = _with_scan(draft, site_map, "m", TokenUsage(input_tokens=0, output_tokens=0))
    explore = [r for r in doc["rescan_requests"] if r["kind"] == "explore"]
    assert len(explore) == 1, explore
    assert "Use the site's own search" in explore[0]["reason"] and "Also: Do these jobs" in explore[0]["reason"]


def test_only_the_scans_own_origin_or_site_counts(monkeypatch):
    import webmcp_forge_drafter.agent as agent
    monkeypatch.setattr(agent, "_page_keys", lambda sm: {"/"})
    from webmcp_forge_drafter.agent import search_experiments
    def mk(start, url):
        return {"scan": {"target_url": start, "main_jobs": ["search"]}, "pages": [], "actions": [],
                "requests": [{"id": "r1", "url": url}],
                "steps": [{"kind": "fill", "css_selector": "input#search", "label": "", "request_ids": ["r1"]}]}
    # [] = the fill's request counts as the site's own search, so no experiment (the button is on 2 pages)
    for start, url, own in [("http://localhost:3003/", "https://localhost:3003/s", False),
                            ("http://127.0.0.1/", "http://127.0.0.1:80/s", True),
                            ("https://www.shop.example.com/", "https://api.shop.example.com/s", True),
                            ("https://www.shop.example.com/", "https://www.google.com/recaptcha", False)]:
        m = mk(start, url)
        m["pages"] = [{"id": "p1", "url": start}, {"id": "p2", "url": start + "x/"}]
        m["actions"] = [{"id": f"a{i}", "page_id": p, "role": "button", "text": "search", "css_selector": "#s",
                         "risk": "safe"} for i, p in enumerate(("p1", "p2"))]
        assert (search_experiments({}, m) == []) is own, (start, url)
