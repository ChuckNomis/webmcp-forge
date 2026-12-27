"""A POST the owner lists in read_posts is a read in the recording, so a flow that only searches needs no approval.
The verdict comes from the whole body when the request is captured, never from the cut, scrubbed sample."""
from webmcp_forge_explorer.guard import Guard
from webmcp_forge_explorer.recorder import Recorder
from webmcp_forge_scanner.capture import NetworkRecorder
from webmcp_forge_scanner.extract import IdAllocator
from webmcp_forge_schema.permission import is_read_post

SITE = "https://shop.example"
SEARCH = ({"path": "/api/", "body": {"action": "search"}},)
FORM = "application/x-www-form-urlencoded"


def _captured(body: str, ctype: str = FORM, url: str = f"{SITE}/api/") -> dict:
    cap = NetworkRecorder.__new__(NetworkRecorder)   # no browser: _item reads only these
    cap._ids, cap._read_post = IdAllocator(), lambda m, u, b, t: is_read_post(SEARCH, m, u, SITE, b, t)
    return cap._item("POST", url, {"content-type": ctype}, body, ctype, "", 200, "{}", "application/json")


def _role(item: dict) -> str:
    rec = Recorder.__new__(Recorder)   # no browser: _add_request's role needs only these
    rec.guard, rec._background, rec._step_background = Guard(SITE, read_posts=SEARCH), frozenset(), {}
    rec._read_post_ids = set()
    if item.pop("read_post", False):
        rec._read_post_ids.add(item["id"])
    return rec._role(item)


def test_a_listed_read_post_is_a_read():
    item = _captured("action=search&keywords=ultrabook")
    assert item["read_post"] is True and _role(item) == "read"


def test_a_body_whose_cut_sample_looks_like_a_read_stays_a_write():
    # Codex review: the second action is past the 2000-character sample, so only the whole body shows it
    item = _captured("action=search&pad=" + "x" * 2500 + "&action=delete")
    assert "read_post" not in item and _role(item) == "write"


def test_another_post_stays_a_write():
    assert _role(_captured("action=submit&name=Dana")) == "write"
    assert _role(_captured("action=search", url=f"{SITE}/api/other")) == "write"
