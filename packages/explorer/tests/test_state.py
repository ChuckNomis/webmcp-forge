import time

from webmcp_forge_explorer.state import add_task, budget_left, new_state, next_open_task

ID = {"full_name": "Sample Name", "email": "a@b.c", "phone": "050", "id_number": "1"}


def _state():
    return new_state("shop", "http://x.test/", ID)


def test_add_task_ids_increase():
    s = _state()
    assert add_task(s, "buy a ticket", "http://x.test/a", "plan") == "t1"
    assert add_task(s, "sign up", "http://x.test/b", "plan") == "t2"
    assert [t["id"] for t in s["tasks"]] == ["t1", "t2"]
    assert s["tasks"][0]["status"] == "open" and s["tasks"][0]["result"] is None


def test_add_task_refuses_open_duplicate():
    s = _state()
    first = add_task(s, "buy", "http://x.test/a", "plan")
    assert add_task(s, "buy", "http://x.test/a", "check") == first
    assert len(s["tasks"]) == 1
    s["tasks"][0]["status"] = "done"
    assert add_task(s, "buy", "http://x.test/a", "check") == "t2"


def test_next_open_task_in_order():
    s = _state()
    assert next_open_task(s) is None
    add_task(s, "a", "http://x.test/a", "plan")
    add_task(s, "b", "http://x.test/b", "plan")
    s["tasks"][0]["status"] = "done"
    assert next_open_task(s)["id"] == "t2"


def test_budget_stops_on_tokens_and_minutes():
    s = _state()
    s["budget"] = {"tokens": 50, "started_at": 100.0}
    limits = {"max_tokens": 100, "max_minutes": 2}
    assert budget_left(s, limits, now=150.0) is None
    s["budget"]["tokens"] = 100
    assert budget_left(s, limits, now=150.0) == "token budget spent"
    s["budget"]["tokens"] = 1
    assert budget_left(s, limits, now=100.0 + 120) == "time budget spent"
    assert budget_left(s, {}, now=10**9) is None


def test_budget_fresh_state_has_no_time_stop():
    s = _state()
    assert budget_left(s, {"max_minutes": 1}, now=time.time()) is None
    s["budget"]["started_at"] = None
    assert budget_left(s, {"max_minutes": 1}, now=time.time()) is None


def test_add_task_returns_a_skipped_task_and_never_opens_it_again():   # #249
    s = new_state("shop", "http://x.test/", {})
    tid = add_task(s, "add to cart", "http://x.test/p/1", "plan")
    s["tasks"][0]["status"] = "skipped"
    assert add_task(s, "add to cart", "http://x.test/p/1", "agent") == tid
    assert [t["status"] for t in s["tasks"]] == ["skipped"]
