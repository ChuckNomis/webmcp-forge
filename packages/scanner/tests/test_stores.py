"""The IndexedDB / Cache Storage fingerprint comparison after a dry run (no browser)."""
from webmcp_forge_scanner.dry_run import _stores_same

CLEAN = {"idb": {"shop": {"version": 1, "stores": {"queue": "0:0"}}}, "caches": None}


def test_equal_fingerprints_are_the_same():
    assert _stores_same(CLEAN, {**CLEAN})


def test_a_changed_store_is_not_the_same():
    assert not _stores_same(CLEAN, {"idb": {"shop": {"version": 1, "stores": {"queue": "1:7"}}}, "caches": None})


def test_unreadable_twice_is_not_the_same():
    # The order may sit in what could not be read: fail closed.
    assert not _stores_same({"idb": "unreadable", "caches": None}, {"idb": "unreadable", "caches": None})
    assert not _stores_same({"idb": {}, "caches": "unreadable"}, {"idb": {}, "caches": "unreadable"})


def test_a_missing_fingerprint_is_not_the_same():
    assert not _stores_same(None, CLEAN)
    assert not _stores_same(CLEAN, None)


def test_a_page_message_is_masked_but_keeps_its_limit():
    from webmcp_forge_scanner.probes import _mask_message
    assert _mask_message("Your one-time code is 123456") == "Your one-time code is [number]"
    assert _mask_message("We sent it to a.b@example.com") == "We sent it to [email]"
    assert _mask_message("Name must be at least 3 characters") == "Name must be at least 3 characters"
    assert _mask_message("At most 1000 characters") == "At most 1000 characters"


# --- which databases to rebuild after a dry run (_idb_to_rebuild) ---------------------------------

def _fp(**dbs):
    return {"idb": {n: {"version": 1, "stores": {"s": h}} for n, h in dbs.items()}, "caches": None}


COPY = {"ok": True, "dbs": [{"name": "orders", "version": 1, "stores": []},
                            {"name": "prefs", "version": 1, "stores": []}]}


def test_only_the_changed_database_is_rebuilt():
    from webmcp_forge_scanner.dry_run import _idb_to_rebuild
    dbs = _idb_to_rebuild(_fp(orders="2:1", prefs="1:9"), _fp(orders="3:5", prefs="1:9"), COPY)
    assert [d["name"] for d in dbs] == ["orders"]


def test_a_database_the_click_deleted_is_rebuilt():
    from webmcp_forge_scanner.dry_run import _idb_to_rebuild
    dbs = _idb_to_rebuild(_fp(orders="2:1", prefs="1:9"), _fp(prefs="1:9"), COPY)
    assert [d["name"] for d in dbs] == ["orders"]


def test_nothing_to_rebuild_when_nothing_changed():
    from webmcp_forge_scanner.dry_run import _idb_to_rebuild
    assert _idb_to_rebuild(_fp(orders="2:1"), _fp(orders="2:1"), COPY) is None


def test_no_rebuild_without_a_good_copy():
    from webmcp_forge_scanner.dry_run import _idb_to_rebuild
    before, after = _fp(orders="2:1"), _fp(orders="3:5")
    assert _idb_to_rebuild(before, after, None) is None
    assert _idb_to_rebuild(before, after, {"ok": False, "dbs": []}) is None
    assert _idb_to_rebuild(before, after, {"ok": True, "dbs": [{"name": "prefs"}]}) is None  # not copied


def test_no_rebuild_when_something_else_differs_or_is_unreadable():
    from webmcp_forge_scanner.dry_run import _idb_to_rebuild
    before = _fp(orders="2:1")
    assert _idb_to_rebuild(before, {**_fp(orders="3:5"), "caches": {"c": ["x"]}}, COPY) is None  # a cache changed
    assert _idb_to_rebuild(before, _fp(orders="3:5", outbox="1:1"), COPY) is None  # a new database is still there
    assert _idb_to_rebuild(before, {"idb": "unreadable", "caches": None}, COPY) is None
    assert _idb_to_rebuild({"idb": "unreadable", "caches": None}, _fp(orders="3:5"), COPY) is None
    assert _idb_to_rebuild(None, _fp(orders="3:5"), COPY) is None


def test_why_a_database_was_not_rebuilt():
    from webmcp_forge_scanner.dry_run import _why_not_rebuilt
    before = _fp(orders="2:1")
    assert "could not be read" in _why_not_rebuilt(before, {"idb": "unreadable", "caches": None}, COPY)
    assert "Cache Storage" in _why_not_rebuilt(before, {**before, "caches": {"c": ["x"]}}, COPY)
    assert "too big" in _why_not_rebuilt(before, _fp(orders="3:5"), {"ok": False, "why": "too big"})
    assert _why_not_rebuilt(before, _fp(orders="3:5"), {"ok": False, "why": "<script>"}) == "the copy failed"
