"""Guard decisions (pure, no browser)."""
import gc
import weakref

import pytest

from webmcp_forge_explorer import guard as guard_module

from webmcp_forge_explorer.guard import Guard, is_payment_url


def test_payment_urls():
    assert is_payment_url("https://secure.payplus.co.il/x")
    assert is_payment_url("https://payplus.co.il/x")
    assert not is_payment_url("https://notpayplus.co.il")
    assert not is_payment_url("https://tickets.example.com/pay")
    assert not is_payment_url("not a url")


def test_get_to_own_api_is_allowed():
    g = Guard("https://tickets.example.com")
    assert g.decide("GET", "https://tickets.example.com/api/events", False) == "allow"


def test_other_origin_navigation_blocked_but_subresource_allowed():
    g = Guard("https://tickets.example.com")
    assert g.decide("GET", "https://other.com/", True) == "block_origin"
    assert g.decide("GET", "https://other.com/lib.js", False) == "allow"


def test_payment_blocked_even_as_subresource():
    g = Guard("https://tickets.example.com")
    assert g.decide("GET", "https://secure.payplus.co.il/x.js", False) == "block_payment"
    assert g.blocked[0]["reason"] == "block_payment"
    assert g.blocked[0]["navigation"] is False
    # A payment script on an ordinary page is blocked, but it is not a stop.
    assert g.stopped_by is None
    assert not Guard.is_stop(g.blocked[0])


def test_payment_navigation_is_a_stop():
    g = Guard("https://tickets.example.com")
    assert g.decide("GET", "https://secure.payplus.co.il/pay", True) == "block_payment"
    assert g.stopped_by == "blocked secure.payplus.co.il"
    assert g.blocked[0]["navigation"] is True and Guard.is_stop(g.blocked[0])


def test_other_origin_navigation_is_not_a_stop():
    g = Guard("https://tickets.example.com")
    g.decide("GET", "https://other.com/", True)
    assert g.stopped_by is None and not Guard.is_stop(g.blocked[0])


class _FakePage:
    def __init__(self):
        self.handlers = []
        self.frames = []

    def on(self, event, fn):
        self.handlers.append(event)


def test_watch_keys_by_object_not_by_id(monkeypatch):
    """A page that is garbage collected may leave its id() to a new page. The new page must
    still get the framenavigated hook (it catches a 302 into a payment host). We force every
    object to share one id() so the test does not depend on when CPython reuses one."""
    monkeypatch.setattr(guard_module, "id", lambda _o: 1, raising=False)
    g = Guard("https://tickets.example.com")
    first, second = _FakePage(), _FakePage()
    g._watch(first)
    g._watch(second)
    g._watch(second)            # the same page twice is still watched once
    assert first.handlers == ["framenavigated", "close"]
    assert second.handlers == ["framenavigated", "close"]


class _FakeFrame:
    def __init__(self, url):
        self.url = url
        self.parent_frame = None
        self.went = []

    def goto(self, url):
        self.went.append(url)


def test_last_good_url_is_kept_per_frame_object(monkeypatch):
    monkeypatch.setattr(guard_module, "id", lambda _o: 1, raising=False)
    g = Guard("https://tickets.example.com")
    g._landed(_FakeFrame("https://tickets.example.com/a"))
    fresh = _FakeFrame("chrome-error://chromewebdata/")
    g._landed(fresh)            # never showed a page itself (a popup): back to blank
    assert fresh.went == ["about:blank"]


def test_watched_objects_are_not_kept_alive():
    g = Guard("https://tickets.example.com")
    page, frame = _FakePage(), _FakeFrame("https://tickets.example.com/a")
    g._watch(page)
    g._landed(frame)
    ref_p, ref_f = weakref.ref(page), weakref.ref(frame)
    del page, frame
    gc.collect()
    assert ref_p() is None and ref_f() is None


# -- same site: scheme and effective port (finding 6) -----------------------------------------
def test_http_downgrade_from_https_site_is_another_site():
    g = Guard("https://tickets.example.com")
    assert g.decide("GET", "http://tickets.example.com/x", True) == "block_origin"


def test_explicit_default_port_is_the_same_site():
    assert Guard("https://tickets.example.com").decide("GET", "https://tickets.example.com:443/x", True) == "allow"
    assert Guard("https://tickets.example.com:443").decide("GET", "https://www.tickets.example.com/x", True) == "allow"
    assert Guard("http://127.0.0.1:80").decide("GET", "http://127.0.0.1/x", True) == "allow"


def test_other_port_is_another_site():
    assert Guard("https://tickets.example.com").decide("GET", "https://tickets.example.com:8443/x", True) == "block_origin"


def test_https_upgrade_of_an_http_site_is_allowed():
    """http://site -> https://site (default ports) is the usual forced upgrade, not another site."""
    assert Guard("http://tickets.example.com").decide("GET", "https://tickets.example.com/", True) == "allow"
    assert Guard("http://tickets.example.com:8080").decide("GET", "https://tickets.example.com/", True) == "block_origin"


# -- landing on another site (finding 1b) ------------------------------------------------------
def test_main_frame_landing_on_another_site_goes_back():
    g = Guard("https://tickets.example.com")
    frame = _FakeFrame("https://tickets.example.com/a")
    g._landed(frame)
    frame.url = "https://evil.example/landing"        # e.g. after a 302
    g._landed(frame)
    assert frame.went == ["https://tickets.example.com/a"]
    entry = g.blocked[-1]
    assert entry["reason"] == "block_origin" and entry["how"] == "landed"
    assert not Guard.is_stop(entry) and g.stopped_by is None


def test_iframe_on_another_site_is_left_alone():
    g = Guard("https://tickets.example.com")
    frame = _FakeFrame("https://www.youtube.com/embed/x")
    frame.parent_frame = object()
    g._landed(frame)
    assert frame.went == [] and g.blocked == []


def test_foreign_popup_with_no_good_page_goes_blank():
    g = Guard("https://tickets.example.com")
    frame = _FakeFrame("https://evil.example/")
    g._landed(frame)
    assert frame.went == ["about:blank"]


# -- trigger stamped when the block happens (finding 8) ---------------------------------------
def test_entry_records_the_trigger_at_block_time():
    now = {"t": "step:s1"}
    g = Guard("https://tickets.example.com", trigger_provider=lambda: now["t"])
    g.decide("GET", "https://secure.payplus.co.il/pay", True)
    now["t"] = "step:s2"
    assert g.blocked[0]["trigger"] == "step:s1"


def test_a_failing_trigger_provider_does_not_break_the_guard():
    def boom():
        raise RuntimeError("x")
    g = Guard("https://tickets.example.com", trigger_provider=boom)
    assert g.decide("GET", "https://secure.payplus.co.il/pay", True) == "block_payment"
    assert g.blocked[0]["trigger"] is None


# -- host resolver rules (finding 1a) ----------------------------------------------------------
def test_blocked_host_rules_cover_every_payment_host_and_subdomains():
    from webmcp_forge_explorer.guard import PAYMENT_HOSTS, blocked_host_rules
    rules = blocked_host_rules(("pay.test",))
    for h in PAYMENT_HOSTS + ("pay.test",):
        assert f"MAP {h} ~NOTFOUND" in rules and f"MAP *.{h} ~NOTFOUND" in rules
    assert blocked_host_rules().count("MAP ") == 2 * len(PAYMENT_HOSTS)


def test_blocked_host_rules_reject_odd_host_names():
    import pytest
    from webmcp_forge_explorer.guard import blocked_host_rules
    for bad in ("a,b", "x y", "", "*.x", "evil.com ~NOTFOUND, MAP *"):
        with pytest.raises(ValueError):
            blocked_host_rules((bad,))


# -- round 1: a last good page that itself redirects off-site must not loop --------------------
def test_bounces_are_capped_then_blank_and_a_stop():
    g = Guard("https://tickets.example.com")
    frame = _FakeFrame("https://tickets.example.com/account")
    g._landed(frame)
    for _ in range(Guard.MAX_BOUNCES + 1):
        frame.url = "https://sso.example/login"     # /account redirects to SSO every time
        g._landed(frame)
    assert frame.went == ["https://tickets.example.com/account"] * Guard.MAX_BOUNCES + ["about:blank"]
    assert g.stopped_by == "blocked sso.example" and Guard.is_stop(g.blocked[-1])
    frame.url = "https://sso.example/login"
    g._landed(frame)                                 # no last good page any more: stays blank
    assert frame.went[-1] == "about:blank"


# -- redirect hops (CDP Fetch): _on_paused answers every paused request exactly once -------------
class _FakeSession:
    """The browser-wide CDP session. Target.getTargets lists one page target, MAIN."""
    def __init__(self, fail_on=()):
        self.sent, self.fail_on = [], set(fail_on)

    def send(self, method, params=None):
        self.sent.append((method, (params or {}).get("requestId")))
        if method in self.fail_on:
            raise RuntimeError("Target closed")
        if method == "Target.getTargets":
            return {"targetInfos": [{"targetId": "MAIN", "type": "page"},
                                    {"targetId": "SW", "type": "service_worker"}]}
        return {}

    def answers(self):
        return [x for x in self.sent if x[0].startswith("Fetch.")]


def _paused(rid, method, url, hop=True, frame="MAIN", rtype="Document"):
    ev = {"requestId": rid, "request": {"method": method, "url": url}, "frameId": frame,
          "resourceType": rtype}
    if hop:
        ev["redirectedRequestId"] = "interception-job-1.0"
    return ev


def _hop_guard():
    return Guard("http://x.test", irreversible_forms=(("POST", "/reserve"),))


def test_a_request_that_is_not_a_hop_or_is_a_read_hop_goes_on():
    g, s = _hop_guard(), _FakeSession()
    assert g.decide("POST", "http://x.test/save", False, count=False) == "allow"   # the route
    g._on_paused(s, _paused("1", "POST", "http://x.test/save", hop=False))
    g._on_paused(s, _paused("2", "GET", "http://x.test/reserve"))   # a 303 turned GET
    assert s.sent == [("Fetch.continueRequest", "1"), ("Fetch.continueRequest", "2")]
    assert g.blocked == [] and g.writes_seen == 1      # counted once, by the browser-wide session


def test_a_write_hop_into_a_tagged_form_fails_and_is_marked_not_sent():
    g, s = _hop_guard(), _FakeSession()
    g._on_paused(s, _paused("3", "POST", "http://x.test/reserve"))
    assert s.answers() == [("Fetch.failRequest", "3")]
    assert [(b["reason"], b["how"], b.get("not_sent")) for b in g.blocked] == [
        ("block_irreversible", "redirect", True)]
    assert g._aborted_hop_targets == {"MAIN"}          # its main-frame error page goes back


@pytest.mark.parametrize("frame", ["CHILD", "SW", None])   # an iframe, a worker, no frame
def test_a_refused_hop_outside_a_main_frame_does_not_mark_a_page(frame):
    g, s = _hop_guard(), _FakeSession()
    g._on_paused(s, _paused("4", "POST", "http://x.test/reserve", frame=frame))
    assert s.answers() == [("Fetch.failRequest", "4")]
    assert g._aborted_hop_targets == set()


def test_a_hop_we_cannot_decide_is_not_sent():
    g, s = _hop_guard(), _FakeSession()
    g.write_counts = lambda *a: 1 / 0
    g._on_paused(s, _paused("5", "POST", "http://x.test/save"))
    assert s.answers() == [("Fetch.failRequest", "5")]


def test_a_refused_hop_is_still_failed_when_the_target_list_cannot_be_read():
    g, s = _hop_guard(), _FakeSession(fail_on={"Target.getTargets"})
    g._on_paused(s, _paused("7", "POST", "http://x.test/reserve"))
    assert s.answers() == [("Fetch.failRequest", "7")]


def test_not_sent_is_claimed_only_when_the_fail_command_worked():
    g, s = _hop_guard(), _FakeSession(fail_on={"Fetch.failRequest"})
    g._on_paused(s, _paused("6", "POST", "http://x.test/reserve"))
    assert "not_sent" not in g.blocked[0]


def test_a_main_frame_hop_we_cannot_decide_still_goes_back():
    g, s = _hop_guard(), _FakeSession()
    g.write_counts = lambda *a: 1 / 0
    g._on_paused(s, _paused("8", "POST", "http://x.test/save"))
    assert s.answers() == [("Fetch.failRequest", "8")]
    assert g._aborted_hop_targets == {"MAIN"}


class _PagedFrame(_FakeFrame):
    def __init__(self, url, page):
        super().__init__(url)
        self.page = page


def _marked(g):
    page = _FakePage()
    g._target_ids[page] = "MAIN"          # as if _target_id had asked Chrome
    g._aborted_hop_targets.add("MAIN")
    return page


def test_a_normal_landing_clears_a_stale_hop_mark():
    g = _hop_guard()
    page = _marked(g)
    g._landed(_PagedFrame("http://x.test/next", page))   # the page went on normally
    assert g._aborted_hop_targets == set()
    err = _PagedFrame("chrome-error://chromewebdata/", page)
    g._last_good[err] = "http://x.test/a"
    g._landed(err)                                         # a later, unrelated error page
    assert err.went == []                                  # is not sent back


def test_a_closed_page_clears_its_hop_mark():
    g = _hop_guard()
    g._closed(_marked(g))
    assert g._aborted_hop_targets == set()


def test_a_marked_error_page_goes_back():
    g = _hop_guard()
    page = _marked(g)
    err = _PagedFrame("chrome-error://chromewebdata/", page)
    g._last_good[err] = "http://x.test/a"
    g._landed(err)
    assert err.went == ["http://x.test/a"] and g._aborted_hop_targets == set()


class _UnwatchableBrowser:
    def new_browser_cdp_session(self):
        raise RuntimeError("Protocol error")


class _UnwatchableContext:
    browser = _UnwatchableBrowser()

    def __init__(self):
        self.routed = False

    def route(self, *a):
        self.routed = True


def test_install_refuses_to_run_without_the_hop_watch():
    g, ctx = _hop_guard(), _UnwatchableContext()
    with pytest.raises(RuntimeError, match="redirect-hop watch could not start"):
        g.install(ctx)
    assert not ctx.routed                               # nothing half-installed


# -- keep_login (after --login-user): a request that would end the login is blocked -------------
@pytest.mark.parametrize("method, url", [
    ("GET", "http://x.test/logout"),
    ("POST", "http://x.test/api/auth/sign-out"),
    ("DELETE", "http://x.test/api/sessions"),
])
def test_a_logout_is_blocked_while_logged_in(method, url):
    g = _hop_guard()
    g.keep_login = True
    assert g.decide(method, url, method == "GET") == "block_logout"
    assert g.blocked[-1]["reason"] == "block_logout" and g.stopped_by is None   # not a run stop
    assert g.writes_seen == 0


def test_a_logout_is_allowed_without_a_login_and_on_other_hosts():
    g = _hop_guard()
    assert g.decide("GET", "http://x.test/logout", True) == "allow"          # not logged in
    g.keep_login = True
    assert g.decide("GET", "http://cdn.test/logout.js", False) == "allow"   # another host
    assert g.decide("GET", "http://x.test/blog/logout-tips", True) == "allow"   # a longer slug
    assert g.decide("DELETE", "http://x.test/api/tickets/3", False) == "allow"


def test_a_redirect_hop_to_a_logout_is_refused():
    g, s = _hop_guard(), _FakeSession()
    g.keep_login = True
    g._on_paused(s, _paused("9", "POST", "http://x.test/logout"))
    assert s.answers() == [("Fetch.failRequest", "9")]
    assert g.blocked[-1]["reason"] == "block_logout"


@pytest.mark.parametrize("method", ["GET", "POST"])   # a 302/303 to /logout, a 307 POST
def test_a_read_or_write_redirect_hop_into_a_logout_is_refused_while_logged_in(method):
    g, s = _hop_guard(), _FakeSession()
    g.keep_login = True
    g._on_paused(s, _paused("10", method, "http://x.test/logout"))
    assert s.answers() == [("Fetch.failRequest", "10")]
    assert g.blocked[-1]["reason"] == "block_logout" and g.blocked[-1]["how"] == "redirect"


def test_a_get_hop_into_a_logout_goes_on_without_a_login():
    g, s = _hop_guard(), _FakeSession()
    g._on_paused(s, _paused("11", "GET", "http://x.test/logout"))
    assert s.answers() == [("Fetch.continueRequest", "11")]


# -- checkout writes (a shop's checkout on its own address, e.g. Shopify's /checkouts/...) --

@pytest.mark.parametrize("url", [
    "https://shop.test/checkouts/unstable/graphql?operationName=SubmitForCompletion",
    "https://shop.test/checkouts/cn/abc123/information",
    "https://shop.test/12345/checkouts/abc",
    "https://shop.test/checkout",
    "https://shop.test/Checkout/",
    "https://shop.test/%63heckout",
    "https://other-shop.myshopify.test/checkouts/x",           # another host: not a navigation, still blocked
])
def test_a_write_to_a_checkout_path_is_blocked(url):
    g = Guard("https://shop.test", max_writes=30)
    g.write_counts = lambda *_: False                           # even when it looks like a passive ping
    assert g.decide("POST", url, False) == "block_irreversible"
    assert g.writes_seen == 0 and g.blocked[0]["reason"] == "block_irreversible"
    assert g.stopped_by is None                                 # not a run stop: the agent goes on


def test_reading_a_checkout_page_and_adding_to_cart_are_allowed():
    g = Guard("https://shop.test")
    assert g.decide("GET", "https://shop.test/checkouts/cn/abc123/information", True) == "allow"
    assert g.decide("GET", "https://shop.test/checkout", True) == "allow"
    assert g.decide("POST", "https://shop.test/cart/add", False) == "allow"
    assert g.decide("POST", "https://shop.test/api/checkout-banner-views", False) == "allow"   # a segment, not a word part
    assert g.decide("POST", "https://shop.test/search?q=checkout", False) == "allow"          # the query is not the path


def test_shopify_payment_hosts_are_payment_hosts():
    assert is_payment_url("https://checkout.pci.shopifyinc.com/build/abc/card-fields.html")
    assert is_payment_url("https://deposit.shopifycs.com/sessions")
    assert is_payment_url("https://shop.app/pay/session")
    assert is_payment_url("https://pay.shopify.com/x")
    assert not is_payment_url("https://cdn.shopify.com/s/files/x.js")


def test_never_send_paths_refuse_writes_there_and_below():
    g = Guard("https://shop.test", never_send=("/contact", "/Account/"))
    g.write_counts = lambda *_: False                           # also when it looks like a passive ping
    assert g.decide("POST", "https://shop.test/contact", False) == "block_irreversible"
    assert g.decide("POST", "https://shop.test/contact/", True) == "block_irreversible"
    assert g.decide("POST", "https://shop.test/account/register", False) == "block_irreversible"
    assert g.decide("POST", "https://cdn.other.test/%41ccount", False) == "block_irreversible"
    assert g.decide("GET", "https://shop.test/contact", True) == "allow"            # reading is fine
    assert g.decide("POST", "https://shop.test/contacts-list", False) == "allow"    # not below /contact
    assert g.decide("POST", "https://shop.test/cart/add", False) == "allow"


# -- one path rule: a path is read the way many servers read it --------------------------------

@pytest.mark.parametrize("path", [
    "/checkout;x/complete",          # ;params of a segment (Java servers drop them)
    "/checkout%3Bx/complete",        # the same, %-encoded
    "//checkouts//x",                # repeated slashes (nginx merges them)
    "/a/%2e%2e/checkout",            # an encoded dot-dot segment
    "/%5Ccheckout",                  # an encoded backslash (IIS reads it as a slash)
])
def test_a_checkout_write_spelled_another_way_is_still_blocked(path):
    g = Guard("https://shop.test")
    assert g.decide("POST", "https://shop.test" + path, False) == "block_irreversible"


@pytest.mark.parametrize("path", ["//contact", "/contact;x/send", "/contact%3Bx", "/x/%2e%2e/contact",
                                  "/%5Ccontact/send"])
def test_a_never_send_path_spelled_another_way_is_still_blocked(path):
    g = Guard("https://shop.test", never_send=("/contact",))
    assert g.decide("POST", "https://shop.test" + path, False) == "block_irreversible"


@pytest.mark.parametrize("configured", ["/%63ontact", "//contact/", "/contact;x"])
def test_a_never_send_path_given_another_way_matches_the_plain_path(configured):
    g = Guard("https://shop.test", never_send=(configured,))
    assert g.decide("POST", "https://shop.test/contact/send", False) == "block_irreversible"
    assert g.decide("POST", "https://shop.test/contacts", False) == "allow"


def test_a_never_send_root_refuses_every_write():
    g = Guard("https://shop.test", never_send=("/",))
    assert g.decide("POST", "https://shop.test/", False) == "block_irreversible"
    assert g.decide("POST", "https://shop.test/cart/add", False) == "block_irreversible"


def test_each_block_says_which_rule_refused_it():
    g = Guard("https://shop.test", irreversible_forms=(("POST", "/reserve"),), never_send=("/contact",))
    for path in ("/reserve", "/checkout/x", "/contact"):
        g.decide("POST", "https://shop.test" + path, False)
    assert [b["cause"] for b in g.blocked] == ["seed", "checkout", "never_send"]


# -- a request that is not a hop: the second check refuses the same writes -----------------------
# A request sent while a page closes (sendBeacon, fetch keepalive) is never seen by Playwright's
# route, only by the browser-wide Fetch session (test_irreversible_browser.py shows it on Chrome).

@pytest.mark.parametrize("url,cause", [
    ("http://x.test/checkout/x", "checkout"),
    ("http://x.test/contact/keep", "never_send"),
    ("http://x.test/reserve", "seed"),
])
def test_a_first_request_to_a_refused_path_is_failed_too(url, cause):
    g = Guard("http://x.test", irreversible_forms=(("POST", "/reserve"),), never_send=("/contact",))
    s = _FakeSession()
    g._on_paused(s, _paused("9", "POST", url, hop=False, rtype="Ping"))
    assert s.answers() == [("Fetch.failRequest", "9")]
    assert [(b["reason"], b["cause"], b["how"], b["not_sent"]) for b in g.blocked] == [
        ("block_irreversible", cause, "request", True)]
    assert g.writes_seen == 0


def test_a_first_request_that_reads_or_goes_to_a_free_path_still_goes_on():
    g = Guard("http://x.test", never_send=("/contact",))
    s = _FakeSession()
    g.decide("POST", "http://x.test/cart/add#top", False, count=False)   # the route: no count
    g._on_paused(s, _paused("1", "GET", "http://x.test/checkout/x", hop=False))
    g._on_paused(s, _paused("2", "POST", "http://x.test/cart/add", hop=False, rtype="Fetch"))
    assert s.answers() == [("Fetch.continueRequest", "1"), ("Fetch.continueRequest", "2")]
    assert g.blocked == [] and g.writes_seen == 1      # once: the browser-wide session counts it


@pytest.mark.parametrize("path", ["/checkout%2f..%2fsafe", "/checkout/..;x/safe", "/checkouts/%2e%2e/x"])
def test_a_dot_dot_after_a_checkout_segment_does_not_hide_it(path):
    # A router that does not resolve "..", such as Starlette's /checkout/{rest:path}, reads checkout
    g = Guard("https://shop.test")
    assert g.decide("POST", "https://shop.test" + path, False) == "block_irreversible"


@pytest.mark.parametrize("path", ["/contact%2f..%2fsafe", "/contact/..;x/safe", "/%2563ontact", "/%25252563ontact"])
def test_a_never_send_path_hidden_by_dot_dot_or_double_encoding_is_still_blocked(path):
    g = Guard("https://shop.test", never_send=("/contact",))
    assert g.decide("POST", "https://shop.test" + path, False) == "block_irreversible"



# -- a write the route never saw (a beacon sent as a page closes) is decided here in full -------

def test_a_write_the_route_never_saw_counts_toward_the_cap():
    g, s = Guard("http://x.test", max_writes=1), _FakeSession()
    g._on_paused(s, _paused("1", "POST", "http://x.test/ping", hop=False, rtype="Ping"))
    g._on_paused(s, _paused("2", "POST", "http://x.test/ping2", hop=False, rtype="Ping"))
    assert s.answers() == [("Fetch.continueRequest", "1"), ("Fetch.failRequest", "2")]
    assert g.writes_seen == 1
    assert [(b["reason"], b["how"], b["not_sent"]) for b in g.blocked] == [("block_writes", "request", True)]


def test_the_route_refuses_but_never_counts_so_no_route_decision_can_let_another_write_through():
    g, s = Guard("http://x.test", max_writes=0), _FakeSession()
    assert g.decide("POST", "http://x.test/ping", False, count=False) == "allow"   # e.g. later cancelled
    assert g.decide("POST", "http://x.test/checkout/x", False, count=False) == "block_irreversible"
    assert g.writes_seen == 0 and g.writes == []
    g._on_paused(s, _paused("1", "POST", "http://x.test/ping", hop=False))   # another request, same URL
    assert s.answers() == [("Fetch.failRequest", "1")]
    assert [b["reason"] for b in g.blocked] == ["block_irreversible", "block_writes"]


def test_a_logout_read_the_route_never_saw_is_refused_after_a_login():
    g, s = Guard("http://x.test"), _FakeSession()
    g.keep_login = True
    g._on_paused(s, _paused("1", "GET", "http://x.test/logout", hop=False, rtype="Ping"))
    assert s.answers() == [("Fetch.failRequest", "1")]
    assert [b["reason"] for b in g.blocked] == ["block_logout"]



def test_a_path_still_changing_after_every_decode_is_refused():
    deep = "/" + "r"
    for _ in range(7):   # %72 -> %2572 -> ...: a server stack that decodes seven times reads /reserve
        deep = deep.replace("%", "%25") if "%" in deep else "/%72"
    g = Guard("https://shop.test", never_send=("/reserve",))
    assert g.decide("POST", "https://shop.test" + deep + "eserve", False) == "block_irreversible"
    assert Guard("https://shop.test").decide("POST", "https://shop.test" + deep + "eserve", False) == (
        "block_irreversible")                     # unreadable: refused also without --never-send


def test_never_touch_refuses_reads_and_writes():
    g = Guard("https://shop.test", never_touch=("/admin",))
    assert g.decide("GET", "https://shop.test/Admin/users", True) == "block_irreversible"
    assert g.decide("POST", "https://shop.test/admin", False) == "block_irreversible"
    assert {b["cause"] for b in g.blocked} == {"never_touch"}
    assert g.decide("GET", "https://shop.test/shop", True) == "allow"


def test_never_touch_applies_to_redirect_hops():
    g = Guard("https://shop.test", never_touch=("/admin",))
    assert g.decide("GET", "https://shop.test/admin", False, how="redirect") == "block_irreversible"


def test_login_write_is_allowed_with_zero_writes_but_never_touch_still_applies():
    g = Guard("https://shop.test", max_writes=0, never_touch=("/admin",))
    assert g.decide("POST", "https://shop.test/login", False) == "block_writes"
    g.logging_in = True
    assert g.decide("POST", "https://shop.test/login", False) == "allow"
    assert g.decide("POST", "https://shop.test/admin", False) == "block_irreversible"


def test_a_probe_load_sends_no_write_and_counts_none():
    """#487: while the recorder loads a page again, a write is refused, not counted, not noted."""
    g = Guard("https://shop.test", max_writes=5)
    g.probing = True
    assert g.decide("POST", "https://shop.test/api/track", False) == "block_probe"
    assert g.decide("GET", "https://shop.test/api/items", False) == "allow"
    assert g.writes_seen == 0 and g.writes == [] and g.blocked == []
    g.probing = False
    assert g.decide("POST", "https://shop.test/api/track", False) == "allow" and g.writes_seen == 1


# -- a sister host is the same site for fetch, XHR and beacons, not for pages (#334) ------------
def test_a_write_to_a_sister_host_is_allowed_and_counted():
    g = Guard("https://www.lakeside.example.com/", max_writes=1)
    assert g.decide("POST", "https://api2.lakeside.example.com/api/search", False) == "allow"
    assert g.writes_seen == 1
    assert g.decide("POST", "https://api2.lakeside.example.com/api/search", False) == "block_writes"


def test_read_scope_still_refuses_a_sister_host_write_and_keeps_what_it_sent():
    g = Guard("https://www.lakeside.example.com/", max_writes=0)
    assert g.decide("POST", "https://api2.lakeside.example.com/api/search", False,
                    headers={"content-type": "application/json"}, body='{"q": 1}') == "block_writes"
    assert g.blocked[0]["body"] == '{"q": 1}' and g.blocked[0]["headers"] == {"content-type": "application/json"}


def test_read_scope_lets_a_post_the_site_record_names_as_a_read_through():
    """#339: the Lakeside event search is POST /api/EventBoard/he/search on api2."""
    g = Guard("https://www.lakeside.example.com/", max_writes=0, read_posts=("/api/EventBoard/he/search",),
              never_touch=())
    assert g.decide("POST", "https://api2.lakeside.example.com/api/EventBoard/he/search", False) == "allow"
    assert g.writes_seen == 0 and g.blocked == []
    assert g.decide("POST", "https://api2.lakeside.example.com/api/EventBoard/he/search/x", False) == "block_writes"
    assert g.decide("PUT", "https://api2.lakeside.example.com/api/EventBoard/he/search", False) == "block_writes"
    assert g.decide("POST", "https://api.example.org/api/EventBoard/he/search", False) == "block_origin"
    touch = Guard("https://www.lakeside.example.com/", max_writes=0, read_posts=("/api/s",), never_touch=("/api",))
    assert touch.decide("POST", "https://www.lakeside.example.com/api/s", False) == "block_irreversible"  # never_touch wins


def test_a_body_entry_lets_the_read_through_and_not_the_write_on_one_path():
    """#712: the laptop shop's admin-ajax.php compares laptops (action=shop_compare) and fills the cart (add_item_to_cart)."""
    entry = {"path": "/wp-admin/admin-ajax.php", "body": {"action": "shop_compare"}}
    url = "https://www.laptops.example.com/wp-admin/admin-ajax.php"
    form = {"content-type": "application/x-www-form-urlencoded"}
    multi = {"content-type": "multipart/form-data; boundary=b"}
    compare = '--b\r\nContent-Disposition: form-data; name="action"\r\n\r\nshop_compare\r\n--b--\r\n'
    g = Guard("https://www.laptops.example.com/", max_writes=0, read_posts=(entry,))
    assert g.decide("POST", url, False, headers=form, body="action=shop_compare&ids=1") == "allow"
    assert g.decide("POST", url, False, headers=multi, body=compare) == "allow"
    assert g.writes_seen == 0 and g.blocked == []
    assert g.decide("POST", url, False, headers=form, body="action=add_item_to_cart") == "block_writes"
    assert g.decide("POST", url, False, headers=form, body=None) == "block_writes"
    assert g.decide("POST", url, False, body="action=shop_compare") == "block_writes"   # no content type: not read
    # body entry wins over --never-send (the user's choice): closing the path keeps the compare open
    closed = Guard("https://www.laptops.example.com/", max_writes=5, read_posts=(entry,), never_send=("/wp-admin",))
    assert closed.decide("POST", url, False, headers=form, body="action=shop_compare") == "allow"
    assert closed.decide("POST", url, False, headers=form, body="action=add_item_to_cart") == "block_irreversible"
    assert closed.writes_seen == 0
    # a plain path entry does not open a --never-send path, and never_touch still wins over a body entry
    plain = Guard("https://www.laptops.example.com/", max_writes=5, read_posts=("/wp-admin/admin-ajax.php",),
                  never_send=("/wp-admin",))
    assert plain.decide("POST", url, False, headers=form, body="action=shop_compare") == "block_irreversible"
    touch = Guard("https://www.laptops.example.com/", max_writes=5, read_posts=(entry,), never_touch=("/wp-admin",))
    assert touch.decide("POST", url, False, headers=form, body="action=shop_compare") == "block_irreversible"
    # Codex review: a redirect hop (a 307 or 308 keeps the body) never matches a body entry
    assert g.decide("POST", url, False, how="redirect", headers=form, body="action=shop_compare") == "block_writes"
    assert closed.decide("POST", url, False, how="redirect", headers=form,
                         body="action=shop_compare") == "block_irreversible"


def test_another_town_under_the_same_public_suffix_is_another_site():
    assert Guard("https://www.town-a.gov.uk/").decide("POST", "https://api.town-b.gov.uk/x", False) == "block_origin"
    assert Guard("https://www.town-a.gov.uk/").decide("POST", "https://api2.town-a.gov.uk/x", False) == "allow"


@pytest.mark.parametrize("url", [
    "https://api2.lakeside.example.com.evil.com/x",
    "http://api2.lakeside.example.com/x",         # http and https stay different
    "https://127.0.0.1/x",
])
def test_a_write_to_another_site_is_still_block_origin(url):
    assert Guard("https://www.lakeside.example.com/").decide("POST", url, False) == "block_origin"


def test_localhost_has_no_sister_hosts():
    assert Guard("http://localhost:8090").decide("POST", "http://api.localhost:8090/x", False) == "block_origin"


def test_a_page_load_on_a_sister_host_is_still_refused():
    g = Guard("https://www.lakeside.example.com/")
    assert g.decide("GET", "https://api2.lakeside.example.com/", True) == "block_origin"


def test_a_sister_host_checkout_write_is_still_refused_and_a_payment_body_is_not_kept():
    g = Guard("https://www.lakeside.example.com/")
    assert g.decide("POST", "https://api2.lakeside.example.com/checkout/pay", False, body="x") == "block_irreversible"
    assert g.decide("POST", "https://secure.payplus.co.il/p", False, body="card=4111") == "block_payment"
    assert "body" not in g.blocked[-1]


def test_a_sister_host_on_another_port_is_another_site():
    assert Guard("https://www.lakeside.example.com/").decide("POST", "https://api2.lakeside.example.com:8443/x", False) == "block_origin"


def test_the_cdp_session_keeps_mixed_case_headers_and_post_data_of_a_refused_write():
    g = Guard("https://www.lakeside.example.com/", max_writes=0)
    ev = _paused("9", "POST", "https://api2.lakeside.example.com/api/search", hop=False, rtype="Fetch")
    ev["request"].update(headers={"Content-Type": "application/json"}, postData='{"q": 1}')
    g._on_paused(_FakeSession(), ev)
    assert g.blocked[0]["headers"] == {"content-type": "application/json"} and g.blocked[0]["body"] == '{"q": 1}'


def test_a_sister_host_logout_is_refused_after_a_login():
    g = Guard("https://www.lakeside.example.com/")
    g.keep_login = True
    assert g.decide("DELETE", "https://api2.lakeside.example.com/api/sessions", False) == "block_logout"


def test_a_body_that_cannot_be_read_keeps_the_headers():
    g = Guard("https://www.lakeside.example.com/", max_writes=0)

    class Req:
        method, url, headers = "POST", "https://other.test/x", {"content-type": "application/octet-stream"}
        post_data = property(lambda self: (_ for _ in ()).throw(UnicodeDecodeError("utf-8", b"", 0, 1, "bad")))

        def is_navigation_request(self):
            return False

    class Ctx:
        browser = None
        pages = []
        handler = None

        def route(self, pattern, fn):
            Ctx.handler = fn

        def on(self, *a):
            pass

    class Route:
        def abort(self): pass
        def continue_(self): pass

    g._watch_hops = lambda browser: None
    g.install(Ctx())
    Ctx.handler(Route(), Req())
    assert g.blocked[0]["headers"] == {"content-type": "application/octet-stream"} and "body" not in g.blocked[0]
