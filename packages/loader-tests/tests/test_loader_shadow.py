"""#560: a selector that goes into open shadow roots (`promo-widget >>> input[name=coupon]`).

A web component keeps its inside in a shadow root, and a CSS selector stops at that root, so a form or DOM tool could
not name a field inside one (golden's <promo-widget> coupon box answered "is not on the page"). Each `>>>` goes into the
open shadow root of what the part before it found. A closed root stays out of reach.
"""
from __future__ import annotations

import pytest
from test_dom import dom_tool, step
from test_form import form_tool, not_submitted, submits
from test_loader import call_tool, dismiss, manifest

pytestmark = pytest.mark.browser

PAGE = """
<promo-widget id="promo"></promo-widget>
<vip-widget id="vip"></vip-widget>
<order-widget></order-widget>
<cancel-widget></cancel-widget>
<a href="https://outside.invalid/"><span-widget id="away"></span-widget></a>
<a href="#delete-account"><span-widget id="risky"></span-widget></a>
<field-widget id="hidden" aria-hidden="true"></field-widget>
<field-widget id="faded" style="opacity: 0"></field-widget>
<field-widget id="marked" data-poppy-user-step="interaction"></field-widget>
<editor-widget></editor-widget><field-widget id="keep"></field-widget>
<p id="quoted" data-x=">>>">quoted</p>
<p class="c">one</p><p class="c">two</p>
<div id="fade" style="opacity: 0"><input id="later" type="text"></div>
<div style="display: contents; opacity: 0"><input id="boxless" type="text"></div>
<script>
  window.__submits = []; window.__hostEvents = [];
  customElements.define("promo-widget", class extends HTMLElement {
    constructor() {
      super();
      const root = this.attachShadow({ mode: "open" });
      root.innerHTML = '<form><label>Coupon <input type="text" name="coupon"></label> ' +
        '<button type="submit">Apply coupon</button></form><p role="status"></p>';
      root.querySelector("form").addEventListener("submit", (e) => {
        e.preventDefault();
        const code = root.querySelector("input[name=coupon]").value;
        window.__submits.push({ coupon: code });
        root.querySelector("p").textContent = "Coupon " + code + " applied";
      });
    }
  });
  customElements.define("vip-widget", class extends HTMLElement {
    constructor() {
      super();
      const root = this.attachShadow({ mode: "closed" });
      root.innerHTML = '<input type="text" name="vip_code">';
      window.__vipInput = root.querySelector("input");   // the page keeps its own closed root's field
    }
  });
  customElements.define("order-widget", class extends HTMLElement {
    constructor() {
      super();
      const root = this.attachShadow({ mode: "open" });
      root.innerHTML = '<form><input type="text" name="note">' +
        '<input type="image" alt="Send order" data-poppy-user-step="submission"></form>';
      root.querySelector("form").addEventListener("submit", (e) => { e.preventDefault(); window.__submits.push({ order: 1 }); });
    }
  });
  customElements.define("cancel-widget", class extends HTMLElement {
    constructor() {
      super();
      const root = this.attachShadow({ mode: "open" });
      root.innerHTML = '<form><input type="text" name="n"><button type="submit">Cancel my booking</button></form>';
      root.querySelector("form").addEventListener("submit", (e) => { e.preventDefault(); window.__submits.push({ cancel: 1 }); });
    }
  });
  customElements.define("span-widget", class extends HTMLElement {
    constructor() { super(); this.attachShadow({ mode: "open" }).innerHTML = '<span>Go</span>'; }
  });
  customElements.define("field-widget", class extends HTMLElement {
    constructor() { super(); this.attachShadow({ mode: "open" }).innerHTML = '<input type="text" name="f">'; }
  });
  window.__editorEvents = [];
  customElements.define("editor-widget", class extends HTMLElement {
    constructor() { super(); this.attachShadow({ mode: "open" }).innerHTML = '<div contenteditable="true"></div>'; }
  });
  for (const type of ["beforeinput", "input", "keyup"]) {
    document.querySelector("editor-widget").addEventListener(type, () => window.__editorEvents.push(type));
  }
  for (const type of ["focusin", "input", "keyup", "change", "focusout"]) {
    document.getElementById("promo").addEventListener(type, () => window.__hostEvents.push(type));
  }
</script>
"""

FAST = {"fieldWaitMs": 300}
COUPON = "promo-widget >>> input[name=coupon]"


def open_page(loader_page, *tools):
    return loader_page(manifest(*tools), body=PAGE, options=FAST)


def run_steps(loader_page, steps, inputs=None):
    page = open_page(loader_page, dom_tool(steps, "use_widget"))
    return page, call_tool(page, "use_widget", inputs or {})["result"]


def test_a_form_inside_an_open_shadow_root_is_filled_and_sent(loader_page):
    page = open_page(loader_page, form_tool("apply_coupon", "promo-widget >>> form", {"coupon": "input[name=coupon]"}))

    out = call_tool(page, "apply_coupon", {"coupon": "GOLDEN10"})["result"]

    assert out["ok"] is True, out
    page.wait_for_function("window.__submits.length > 0", timeout=3_000)
    assert submits(page) == [{"coupon": "GOLDEN10"}]


def test_a_dom_tool_fills_clicks_and_reads_inside_an_open_shadow_root(loader_page):
    page, out = run_steps(loader_page, [step("fill", COUPON, "{{code}}"), step("click", "promo-widget >>> button[type=submit]"),
                                        step("wait_for", "promo-widget >>> p[role=status]"),
                                        step("extract", "promo-widget >>> p[role=status]")], {"code": "SAVE5"})

    assert out["ok"] is True and "Coupon SAVE5 applied" in str(out), out
    assert submits(page) == [{"coupon": "SAVE5"}]


def test_the_events_of_a_fill_reach_a_listener_outside_the_shadow_root(loader_page):
    """A person's typing sends focusin, input, keyup and focusout composed, so the host hears them; change stays inside.
    (The click leaves the box first, as a person's does: the last box of a call stays entered, #39.)"""
    page, out = run_steps(loader_page, [step("fill", COUPON, "X1"), step("click", "promo-widget >>> button[type=submit]")])

    assert out["ok"] is True, out
    events = page.evaluate("window.__hostEvents")
    assert {"focusin", "input", "keyup", "focusout"} <= set(events) and "change" not in events, events


def test_a_closed_shadow_root_stays_out_of_reach(loader_page):
    _, out = run_steps(loader_page, [step("fill", "vip-widget >>> input[name=vip_code]", "VIP")])

    assert out["ok"] is False and "is not on the page" in out["error"], out


@pytest.mark.parametrize("selector", ["promo-widget >>>", ">>> input", "promo-widget >>> >>> input"])
def test_a_shadow_selector_with_an_empty_part_is_not_valid(loader_page, selector):
    _, out = run_steps(loader_page, [step("fill", selector, "x")])

    assert out["ok"] is False and "has a selector that is not valid" in out["error"], out


def test_three_greater_signs_inside_quotes_are_text(loader_page):
    _, out = run_steps(loader_page, [step("extract", '[data-x=">>>"]')])

    assert out["ok"] is True and "quoted" in str(out), out


def test_a_submit_button_only_the_person_may_press_inside_a_shadow_root_stops_the_form(loader_page):
    """A submit button marked `submission` (#418) inside the root still stops the send. It is an <input type=image>,
    which form.elements leaves out, so it is found only by looking in the form's own root, not in the page."""
    page = open_page(loader_page, form_tool("send_order", "order-widget >>> form", {"note": "input[name=note]"}))

    out = call_tool(page, "send_order", {"note": "hi"})["result"]

    assert out["ok"] is False and "only the person may" in out["error"], out
    assert not_submitted(page)


def test_the_words_on_a_submit_button_inside_a_shadow_root_count_for_the_risk_check(loader_page):
    """The form's default button is looked for in its own shadow root, not in the page, so "Cancel my booking" asks
    "Allow?" (#123) as it does for a form in the page."""
    page = open_page(loader_page, form_tool("cancel_booking", "cancel-widget >>> form", {"n": "input[name=n]"}))
    seen: list[str] = []
    page.on("dialog", lambda dialog: (seen.append(dialog.message), dismiss(dialog)))

    out = call_tool(page, "cancel_booking", {"n": "x"})["result"]

    assert out == {"cancelled": True, "reason": "user declined"} and len(seen) == 1, (out, seen)
    assert not_submitted(page)


# ---- the checks that look around an element cross shadow roots too (Codex review) ----

def test_a_click_inside_a_component_in_a_link_to_another_site_is_blocked(loader_page):
    """A click inside a component that sits in a link follows that link, so the link's address is checked."""
    _, out = run_steps(loader_page, [step("click", "#away >>> span")])

    assert out["ok"] is False and "blocked: this click goes to https://outside.invalid" in out["error"], out


def test_a_click_inside_a_component_in_a_risky_link_asks_first(loader_page):
    page = open_page(loader_page, dom_tool([step("click", "#risky >>> span")], "use_widget"))
    seen: list[str] = []
    page.on("dialog", lambda dialog: (seen.append(dialog.message), dismiss(dialog)))

    out = call_tool(page, "use_widget", {})["result"]

    assert out == {"cancelled": True, "reason": "user declined"} and len(seen) == 1, (out, seen)
    assert page.evaluate("location.hash") == ""


@pytest.mark.parametrize("host", ["#hidden", "#faded"], ids=["aria-hidden host", "transparent host"])
def test_a_field_in_a_hidden_or_transparent_component_is_never_filled(loader_page, host):
    page, out = run_steps(loader_page, [step("fill", f"{host} >>> input", "x")])

    assert out["ok"] is False and "is hidden from people" in out["error"], out
    assert page.evaluate("(h) => document.querySelector(h).shadowRoot.querySelector('input').value", host) == ""


def test_a_mark_on_the_host_holds_when_the_page_changes_the_fields_own_get_root_node(loader_page):
    """The way up is read through the prototypes: a getRootNode put on the field itself does not hide the host's mark."""
    page = open_page(loader_page, dom_tool([step("fill", "#marked >>> input", "x")], "use_widget"))
    page.evaluate("document.querySelector('#marked').shadowRoot.querySelector('input').getRootNode = () => document")

    out = call_tool(page, "use_widget", {})["result"]

    assert out["ok"] is False and "only the person may" in out["error"], out


def test_a_shadow_roots_query_replaced_after_the_loader_started_cannot_choose_the_field(loader_page):
    """The loader keeps its own querySelectorAll (#128): a page that later makes it answer with a field of its closed root
    does not get that field filled."""
    page = open_page(loader_page, dom_tool([step("fill", COUPON, "X")], "use_widget"))
    page.evaluate("DocumentFragment.prototype.querySelectorAll = function () { return [window.__vipInput]; }")

    out = call_tool(page, "use_widget", {})["result"]

    assert out["ok"] is True, out
    assert page.evaluate("window.__vipInput.value") == ""
    assert page.evaluate("document.querySelector('promo-widget').shadowRoot.querySelector('input').value") == "X"


REACH_CLOSED = """
  const roots = new WeakMap(), attach = Element.prototype.attachShadow;
  Element.prototype.attachShadow = function (options) { const root = attach.call(this, options); roots.set(this, root); return root; };
  Object.defineProperty(Element.prototype, "shadowRoot", { configurable: true, get() { return roots.get(this) ?? null; } });
"""


def test_a_shadow_root_getter_replaced_before_the_loader_reaches_no_root(loader_page):
    """A script before the loader made shadowRoot answer with closed roots too: the getter no longer prints as the
    browser's, so ">>>" finds nothing, and a closed root stays closed."""
    page = loader_page(manifest(dom_tool([step("fill", "vip-widget >>> input[name=vip_code]", "VIP")], "use_widget")),
                       body=PAGE, options=FAST, init_script=REACH_CLOSED)

    out = call_tool(page, "use_widget", {})["result"]

    assert out["ok"] is False and "is not on the page" in out["error"], out
    assert page.evaluate("window.__vipInput.value") == ""


def test_a_rich_text_box_in_a_shadow_root_is_heard_outside_and_the_persons_focus_comes_back(loader_page):
    """The editor's own events are composed too, and the person's focus inside another root is put back after it."""
    page = open_page(loader_page, dom_tool([step("fill", "editor-widget >>> [contenteditable]", "Hello")], "use_widget"))
    page.evaluate("document.querySelector('#keep').shadowRoot.querySelector('input').focus()")

    out = call_tool(page, "use_widget", {})["result"]

    assert out["ok"] is True, out
    assert {"beforeinput", "keyup"} <= set(page.evaluate("window.__editorEvents")), page.evaluate("window.__editorEvents")
    assert page.evaluate("document.activeElement.id + ':' + document.activeElement.shadowRoot.activeElement?.name") == "keep:f"


@pytest.mark.parametrize("selector", ["missing-widget >>> :no-such-thing", "missing-widget >>>  "])
def test_a_broken_part_after_a_host_that_is_not_there_is_not_valid(loader_page, selector):
    """Every part is checked first, not only when the part before it found something."""
    _, out = run_steps(loader_page, [step("fill", selector, "x")])

    assert out["ok"] is False and "has a selector that is not valid" in out["error"], out


def test_three_greater_signs_inside_a_css_comment_are_text(loader_page):
    _, out = run_steps(loader_page, [step("extract", "p.c/* >>> */")])

    assert out["ok"] is True and "one" in str(out) and "two" in str(out), out


def test_a_field_in_a_wrapper_that_fades_in_is_waited_for_and_filled(loader_page):
    """Codex review, round 2: a transparent wrapper is waited for (a dialog fades in), not refused at once; one that stays
    transparent is refused as hidden when the wait ends (the transparent host above)."""
    page = loader_page(manifest(dom_tool([step("fill", "#later", "x")], "use_widget")), body=PAGE, options={"fieldWaitMs": 3000})
    page.evaluate("setTimeout(() => { document.getElementById('fade').style.opacity = '1'; }, 400)")

    out = call_tool(page, "use_widget", {})["result"]

    assert out["ok"] is True, out
    assert page.evaluate("document.getElementById('later').value") == "x"


def test_a_wrapper_with_no_box_draws_no_opacity(loader_page):
    """A display: contents wrapper has no box, so its opacity: 0 hides nothing: the field is shown and filled."""
    page, out = run_steps(loader_page, [step("fill", "#boxless", "x")])

    assert out["ok"] is True, out
    assert page.evaluate("document.getElementById('boxless').value") == "x"


def test_a_form_tool_takes_the_scanners_field_selector_from_the_page(loader_page):
    """#690: the scanner records a field in a web component from the page (`promo-widget >>> [name="coupon"]`), and the
    drafter puts exactly that into a form tool. It finds nothing inside the form, so it is read from the page."""
    page = open_page(loader_page, form_tool("apply_coupon", 'promo-widget >>> form:has([name="coupon"])',
                                            {"coupon": 'promo-widget >>> [name="coupon"]'}))

    out = call_tool(page, "apply_coupon", {"coupon": "GOLDEN10"})["result"]

    assert out["ok"] is True, out
    page.wait_for_function("window.__submits.length > 0", timeout=3_000)
    assert submits(page) == [{"coupon": "GOLDEN10"}]


def test_a_field_selector_from_the_page_never_reaches_a_field_of_another_form(loader_page):
    """#690: read from the page, only a field of the tool's own form counts: the note box is in another component's
    form, so it is "not in the form", and nothing is sent."""
    page = open_page(loader_page, form_tool("apply_coupon", "promo-widget >>> form",
                                            {"coupon": "order-widget >>> input[name=note]"}))

    out = call_tool(page, "apply_coupon", {"coupon": "X"})["result"]

    assert out["ok"] is False and "is not in the form" in out["error"], out
    assert not_submitted(page)


PAIRS = """<pair-widget></pair-widget><script>
  window.__pairSubmits = [];
  customElements.define("pair-widget", class extends HTMLElement {
    connectedCallback() {
      if (this.shadowRoot) return;
      const root = this.attachShadow({ mode: "open" });
      if (this.hasAttribute("inner")) {
        // built by hand: in a host inside form f, the HTML parser drops a <form> tag (no form in a form)
        const g = document.createElement("form"), box = document.createElement("input");
        g.id = "g"; box.type = "text"; box.name = "code"; g.append(box); root.append(g);
      } else {
        root.innerHTML = '<form id="f"><input type="text" name="code"><pair-widget inner></pair-widget><button type="submit">Send</button></form>';
      }
      root.querySelector("form").addEventListener("submit", (e) => { e.preventDefault(); window.__pairSubmits.push(e.target.id); });
    }
  });
</script>"""
F_CODE = "document.querySelector('pair-widget').shadowRoot.querySelector('#f input').value"
G_CODE = "document.querySelector('pair-widget').shadowRoot.querySelector('pair-widget').shadowRoot.querySelector('input').value"


def test_a_field_selector_from_the_page_is_not_turned_into_one_of_a_nested_form(loader_page):
    """#690, Codex review round 2: form f holds another pair-widget with form g. `pair-widget >>> [name="code"]` names f's
    box from the page; read inside f it would find g's box, of another form. Only f's own box is filled."""
    page = loader_page(manifest(form_tool("send_code", 'pair-widget >>> form#f', {"code": 'pair-widget >>> [name="code"]'})),
                       body=PAIRS, options=FAST)

    out = call_tool(page, "send_code", {"code": "X1"})["result"]

    assert out["ok"] is True, out
    assert page.evaluate(F_CODE) == "X1" and page.evaluate(G_CODE) == ""


FORM_GETTER_LIES = """
  Object.defineProperty(HTMLInputElement.prototype, "form", { configurable: true,
    get() { const w = document.querySelector("promo-widget"); return w && w.shadowRoot ? w.shadowRoot.querySelector("form") : null; } });
"""


def test_a_form_getter_replaced_before_the_loader_never_reaches_another_forms_field(loader_page):
    """#690, Codex review round 2: a script before the loader made every input say it belongs to the coupon form. The
    getter no longer prints as the browser's, so a field selector is never read from the page: the note box of the
    order form is "not in the form"."""
    page = loader_page(manifest(form_tool("apply_coupon", "promo-widget >>> form", {"coupon": "order-widget >>> input[name=note]"})),
                       body=PAGE, options=FAST, init_script=FORM_GETTER_LIES)

    out = call_tool(page, "apply_coupon", {"coupon": "X"})["result"]

    assert out["ok"] is False and "is not in the form" in out["error"], out
    assert page.evaluate("document.querySelector('order-widget').shadowRoot.querySelector('input').value") == ""


def test_a_fallback_of_a_field_selector_from_the_page_is_used(loader_page):
    """#690, Codex review round 2: the recorded field selector is gone, its fallback (also from the page) finds the
    form's field: the fallback check counts the same way as the field itself."""
    tool = form_tool("apply_coupon", "promo-widget >>> form", {"coupon": "promo-widget >>> #old-coupon"})
    tool["action"]["fallback_selectors"] = {"promo-widget >>> #old-coupon": ['promo-widget >>> [name="coupon"]']}
    page = open_page(loader_page, tool)

    out = call_tool(page, "apply_coupon", {"coupon": "GOLDEN10"})["result"]

    assert out["ok"] is True, out
    assert out["fallbacks_used"] == [{"selector": "promo-widget >>> #old-coupon", "fallback": 'promo-widget >>> [name="coupon"]'}]
    page.wait_for_function("window.__submits.length > 0", timeout=3_000)
    assert submits(page) == [{"coupon": "GOLDEN10"}]


def test_a_field_read_inside_the_form_never_counts_when_another_form_owns_it(loader_page):
    """#690, Codex review round 2: f has no box of its own; read inside f, the selector finds g's box (a nested
    component's form). A box another form owns is never filled: "not in the form"."""
    body = PAIRS.replace('<form id="f"><input type="text" name="code">', '<form id="f">')
    page = loader_page(manifest(form_tool("send_code", 'pair-widget >>> form#f', {"code": 'pair-widget >>> [name="code"]'})),
                       body=body, options=FAST)

    out = call_tool(page, "send_code", {"code": "X1"})["result"]

    assert out["ok"] is False and "is not in the form" in out["error"], out
    assert page.evaluate(G_CODE) == ""
    assert page.evaluate(G_CODE.replace(".value", ".form.id")) == "g"      # the box is g's own
