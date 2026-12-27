"""#464: a request to an analytics host is the page's own ping, not the tool's write. No browser."""
from webmcp_forge_explorer.replay import page_noise, page_ping


def test_the_dynatrace_beacon_and_other_telemetry_hosts_are_the_pages_pings():
    assert page_ping("https://bf12345abc.bf.dynatrace.com/bf?type=js3")
    assert page_ping("https://www.google-analytics.com/g/collect?v=2")
    assert page_ping("https://analytics.tiktok.com/api/v2/pixel/act")
    assert page_ping("https://maps.googleapis.com/$rpc/google.internal.maps.mapsjs.v1.MapsJsInternalService/GetViewportInfo")


def test_the_sites_own_write_and_dynatraces_other_api_are_not():
    assert not page_ping("https://www.lakeside.example.com/api/save")
    assert not page_ping("https://abc123.live.dynatrace.com/api/v2/settings")
    assert not page_ping("https://checkout.stripe.com/pay")
    assert not page_ping("https://www.tiktok.com/api/post/item")
    assert not page_ping("https://maps.googleapis.com/maps/api/place/js/PlaceService.SavePlace")


def test_page_noise_is_what_the_scan_saw_only_on_page_loads():
    """#543: the chat bot's history POST (every page load) and the map's GetViewportInfo POST; not a POST a step or a
    form also sent, not a write, and never a GET (a refused GET stays the tool's)."""
    bot = "https://bot.lakeside.example.com/ChatBot/v1/messages/log"
    site_map = {"requests": [
        {"method": "POST", "url": bot, "path_template": "/ChatBot/v1/messages/log",
         "triggered_by": "page_load:p1", "role": "background"},
        {"method": "POST", "url": "https://maps.googleapis.com/$rpc/x/GetViewportInfo", "path_template": "/$rpc/{id}/GetViewportInfo",
         "triggered_by": "page_load:p2", "role": "blocked"},
        {"method": "POST", "url": "https://www.lakeside.example.com/api/save", "path_template": "/api/save", "triggered_by": "page_load:p1"},
        {"method": "POST", "url": "https://www.lakeside.example.com/api/save", "path_template": "/api/save", "triggered_by": "form:f1"},
        {"method": "POST", "url": "https://www.lakeside.example.com/api/log", "path_template": "/api/log", "triggered_by": "page_load:p1",
         "role": "write"},
        {"method": "GET", "url": "https://www.lakeside.example.com/api/common/he", "path_template": "/api/common/he",
         "triggered_by": "page_load:p1"}]}
    assert page_noise(site_map) == {
        ("POST", "bot.lakeside.example.com", "/ChatBot/v1/messages/log"),
        ("POST", "maps.googleapis.com", "/$rpc/{id}/GetViewportInfo")}
    assert page_noise(None) == set()


def test_a_step_record_the_recorder_proved_a_passive_ping_keeps_the_request_page_noise():
    """#551 (Lakeside run 12): the chat bot's history POST 19 times from page loads and once from step s6 (a search
    click that opened a new page), with passive_ping true: still the page's own. A step's POST with no such verdict
    still takes it out."""
    bot = "https://bot.lakeside.example.com/ChatBot/v1/messages/log"
    tpl = "/ChatBot/v1/messages/log"
    loads = [{"method": "POST", "url": bot, "path_template": tpl, "triggered_by": f"page_load:p{i}", "role": "background",
              "passive_ping": True} for i in range(19)]
    step = {"method": "POST", "url": bot, "path_template": tpl, "triggered_by": "step:s6", "role": "write", "passive_ping": True}
    assert page_noise({"requests": [*loads, step]}) == {("POST", "bot.lakeside.example.com", tpl)}
    assert page_noise({"requests": [*loads, {**step, "passive_ping": None}]}) == set()
    assert page_noise({"requests": [step]}) == set()   # a proven ping that never came from a page load is not noise
    for other in ({"triggered_by": "form:f1"}, {"triggered_by": "action:a1"}, {"triggered_by": "page_load:p2"},
                  {"passive_ping": "yes"}):   # only a step's record, and only a real true (Codex review)
        assert page_noise({"requests": [*loads, {**step, **other}]}) == set(), other
