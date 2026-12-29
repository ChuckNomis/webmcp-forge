"""Rules for file-upload fields: a form or DOM step that would need a file the loader cannot attach."""
from __future__ import annotations

import json
import re
from collections.abc import Sequence
from typing import Any
from urllib.parse import parse_qsl, urljoin, urlsplit

from webmcp_forge_schema.selectors import is_pure_css
from webmcp_forge_schema.templating import path_template
from ..site_index import is_file_field, link_field, says_optional

from .common import _names, _norm_route, _routes_overlap, _same_element, literal_path, sorted_query
from .css import _SelectorIndex, _css_escape, _css_string, _selector_keys, selector_key
from .forms import ASKED_HINT, _asked_by_page, _unmapped_required_fields
from .steps import _walk_recorded


# The loader never sets an <input type=file>: planField refuses it ("type file is never filled") and
# planClick never clicks one. So a tool cannot send a form with a file field a person can see,
# required or not: a box marked required: false is often checked by the server (the job board's CV
# box), and the tool would send the form without the file. One exception: the page itself says the
# file is optional (site_index.says_optional: "Requirements (optional)"); then the tool may leave it
# out with a review note naming the tool and the field. Decided until the loader supports files.
_FILE_HINT = ("the loader cannot attach a file; skip this form (a skipped entry that names it) until the "
              "loader supports files")
_OPTIONAL_FILE = ("is a file upload; it is not required in the site map, but the page does not say it is "
                  "optional, so the site may still need the file (a CV box is often checked only by the server)")


def _left_out_file_error(name: str, fld: dict[str, Any], review_notes: list[str]) -> str | None:
    """What is wrong with a tool sending a form without the visible, not required file field `fld`,
    as the words after "form field <name> ": always refused, unless the page says the file is
    optional; then only a review note naming the tool and the field is needed (a code note never
    counts, see _names)."""
    if not says_optional(fld):
        return f"{_OPTIONAL_FILE}; {_FILE_HINT}"
    if any(_names(name, note) and _names(fld["name"], note) for note in review_notes):
        return None
    return (f"is a file upload the page calls optional, and the tool leaves it out; add a review note naming "
            f"the tool and {fld['name']} (no file is sent)")


def _shown_files(form: dict[str, Any]) -> list[dict[str, Any]]:
    """The form's file fields a person can see. Only `hidden: true` in the site map says a field is
    not seen; with nothing said (a box in a closed section, a styled box under its label) the field
    counts as seen, the safe guess."""
    return [fld for fld in form["fields"] if is_file_field(fld) and not fld.get("hidden")]


def _required_file(form: dict[str, Any]) -> dict[str, Any] | None:
    return next((fld for fld in _shown_files(form) if fld.get("required")), None)


def _file_form_errors(name: str, fields: dict[str, Any], form: dict[str, Any], review_notes: list[str]) -> list[str]:
    """A declarative_form and the form's file fields: an input mapped to a file field is refused, and
    so is a form with any file field a person can see, required or not (the tool would send it
    without the file), unless the page says that field is optional and a review note names the tool
    and the field (_left_out_file_error). A hidden file field is ignored."""
    by_selector = {fld.get("css_selector"): fld for fld in form["fields"] if fld.get("css_selector")}
    errors: list[str] = []
    mapped: set[int] = set()
    for prop, selector in fields.items():
        fld = by_selector.get(selector)
        if fld is not None and is_file_field(fld):
            mapped.add(id(fld))
            errors.append(f"{name}: input {prop} fills the file upload field {fld['name']}; {_FILE_HINT}")
    for fld in _shown_files(form):
        if id(fld) in mapped:
            continue
        if fld.get("required"):
            errors.append(f"{name}: required form field {fld['name']} is a file upload, so the form cannot be "
                          f"sent; {_FILE_HINT}")
        elif (why := _left_out_file_error(name, fld, review_notes)) is not None:
            errors.append(f"{name}: form field {fld['name']} {why}")
    return errors


def _forms_sent(form_sel: str, form: dict[str, Any], tool: dict[str, Any],
                site_map: dict[str, Any]) -> list[dict[str, Any]]:
    """Every form a declarative_form can send: the loader sends the form `form_sel` finds on the page
    it runs on. So: each form whose selector means the same element (_same_element either way) on a
    route the tool is offered on (available_on; a family route such as /jobs/{slug}/ covers all its
    pages; every page when there is none). The form the tool cites is not the only one: two pages
    can share a selector and field names, and only one of them may call its file optional. When no
    such form is on those routes (a page the map does not know), every form with that selector."""
    same = [f for f in site_map["forms"] if f is form or any(
        _same_element(form_sel, own) or _same_element(own, form_sel)
        for own in (f.get("css_selector"), f.get("selector")) if own and is_pure_css(own))]
    routes = tool.get("available_on")
    if not routes:
        return same
    pages = {p["id"]: p["route_template"] for p in site_map["pages"]}
    offered = [f for f in same if any(_routes_overlap(r, pages.get(f["page_id"], "")) for r in routes)]
    return offered or same


def _declarative_file_errors(name: str, action: dict[str, Any], form: dict[str, Any], tool: dict[str, Any],
                             site_map: dict[str, Any], review_notes: list[str]) -> list[str]:
    """_file_form_errors for every form the declarative_form can send (_forms_sent), each error once."""
    errors: list[str] = []
    for sent in _forms_sent(action["form_selector"], form, tool, site_map):
        errors += _file_form_errors(name, action["fields"], sent, review_notes)
    return list(dict.fromkeys(errors))


_FIELD_TAG ={"file": "input", "select": "select", "textarea": "textarea"}


def _own_selectors(fld: dict[str, Any]) -> list[str]:
    return [own for own in (fld.get("css_selector"), fld.get("selector")) if own and is_pure_css(own)]


def _means_field(selector: str, fld: dict[str, Any], page_fields: Sequence[dict[str, Any]] = ()) -> bool:
    """True when a step selector means this form field, by a strict field identity: its selector
    (_same_element with the field's css_selector or selector: the same id, `input#cv` for `#cv`), or
    a bare `[name="x"]` (a tag in front allowed only when it is the field's own tag, `input` for a
    file box) where x is the field's name.

    The scanner names a field by its id when it has no name attribute, and the record does not say
    which one it did. So the `[name="x"]` guess is dropped when the map shows the field has no
    name="x": its own selector is `#x`, or another field on the same page (`page_fields`: the fields
    of every form on its page) has the own selector `[name="x"]`, exactly (the scanner keeps a
    selector only when it is unique on the page, so no other element there has name="x"), or with
    this field's own tag (`input[name="x"]` for a file box: no other input has it). Not
    `select[name="x"]` or `#form [name="x"]`: those are unique only among selects, or inside one
    form, and say nothing about this field. Otherwise the guess
    stays, to be safe: the scanner tries data-testid before name, so `[data-testid="upload"]` as
    the own selector does not show that the field has no name attribute."""
    if any(_same_element(selector, own) for own in _own_selectors(fld)):
        return True
    key, loose = _selector_keys(selector)
    if not fld.get("name") or loose != f"[name={_css_string(fld['name'])}]":
        return False
    tag = key[: len(key) - len(loose)] if key.endswith(loose) else None
    own_tag = _FIELD_TAG.get(fld.get("type") or "", "input")
    if tag not in ("", own_tag):
        return False
    if any(selector_key(own) == "#" + _css_escape(fld["name"]) for own in _own_selectors(fld)):
        return False
    # Only the bare `[name="x"]`, or with this field's own tag (`input[name="x"]` for a file box),
    # proves it: `select[name="x"]` unique on the page says nothing about an input named x.
    proof = (loose, own_tag + loose)
    return not any(other is not fld and selector_key(own) in proof
                   for other in page_fields for own in _own_selectors(other))


_HAS_TEXT = re.compile(r""":has-text\(\s*(["'])(.*?)\1\s*\)""")
_VALUE_ATTR = re.compile(r"""\[\s*value\s*=\s*(["'])(.*?)\1\s*(?:[iIsS]\s*)?\]""")
_FILE_TYPE = re.compile(r"""\[\s*type\s*=\s*(["']?)file\1\s*(?:[iIsS]\s*)?\]""", re.IGNORECASE)


def _split_scope(selector: str) -> tuple[list[str], str]:
    """(ancestors, last part) of a CSS selector: the text before each descendant or child combinator
    (`main`, `main form#apply` for `main form#apply button`; a part before `+` or `~` is a sibling,
    not an ancestor) and the last compound (`button`). A list (`#a, #b`) is not split."""
    s, cuts, i, depth, quote, last = selector.strip(), [], 0, 0, None, 0
    while i < len(s):
        c = s[i]
        if c == "\\":
            i += 2
            continue
        if quote:
            quote = None if c == quote else quote
        elif c in "\"'":
            quote = c
        elif c in "([":
            depth += 1
        elif c in ")]":
            depth -= 1
        elif c == "," and depth == 0:
            return [], s
        elif depth == 0 and (c.isspace() or c in ">+~"):
            j, comb = i, " "
            while j < len(s) and (s[j].isspace() or s[j] in ">+~"):
                comb = s[j] if s[j] in ">+~" else comb
                j += 1
            if comb in " >":
                cuts.append(s[:i])
            i = last = j
            continue
        i += 1
    return cuts, s[last:]


def _inside_form(selector: str, form: dict[str, Any]) -> str | None:
    """The last part of `selector` when the selector only finds elements inside `form`: one of its
    ancestor parts is the form's own selector, also with more in front (`main form#apply button`,
    `#apply > button` for the form `form#apply`); else None."""
    ancestors, tail = _split_scope(selector)
    owns = [own for own in (form.get("css_selector"), form.get("selector")) if own and is_pure_css(own)]
    for part in ancestors:
        keys = set(_selector_keys(part))
        for own in owns:
            for b in set(_selector_keys(own)) - {""}:
                if any(k == b or k.endswith(" " + b) or k.endswith(" > " + b) for k in keys):
                    return tail
    return None


def _submit_texts(form: dict[str, Any]) -> set[str]:
    """The words on the form's submit control, as the scanner wrote them in its selectors
    (`input:has-text("שליחה")`, `input[value="שליחה"]`), any case."""
    found = set()
    for sel, pattern in ((form.get("submit_selector"), _HAS_TEXT), (form.get("submit_css_selector"), _VALUE_ATTR)):
        found |= {" ".join(m.group(2).split()).casefold() for m in pattern.finditer(sel or "")}
    return found - {""}


def _request_target(method: str | None, url: str, base: str = "") -> tuple[str, str, str, str]:
    """(method, origin, path, query) a request goes to: `url` read against `base` (the page it is
    on), literal_path, sorted_query; only the #fragment is dropped. POST /apply?operation=preview and
    POST https://metrics.example/apply are not POST /apply?operation=send on the site."""
    u = urlsplit(urljoin(base, url))
    return ((method or "GET").upper(), f"{u.scheme}://{u.netloc}".lower(), literal_path(u.path),
            sorted_query(u.query))


_Target = tuple[str, str, str, str]


def _form_endpoints(form: dict[str, Any], requests: list[dict[str, Any]],
                    page_url: str = "") -> tuple[set[_Target], set[_Target]]:
    """Where a submit of the form sends (_request_target), as (declared, recorded): `declared` is its
    own method and action and the picked button's ones (both read against the form's page,
    `page_url`); `recorded` is every request the scanner saw it send (`triggered_by: form:<id>`).
    DIALOG sends nothing."""
    declared = {_request_target(method, action, page_url)
                for method, action in ((form.get("own_method"), form.get("own_action")),
                                       (form.get("method"), form.get("action"))) if action}
    recorded = {_request_target(r["method"], r["url"]) for r in requests
                if r.get("triggered_by") == f"form:{form['id']}"}
    return ({ep for ep in declared if ep[0] != "DIALOG"}, {ep for ep in recorded if ep[0] != "DIALOG"})


def _sends_form(sent: _Target, form: dict[str, Any], declared: set[_Target], recorded: set[_Target]) -> bool:
    """`sent` (a recorded request, _request_target) is a submit of `form` (_form_endpoints).

    A request the scanner saw the form send (`recorded`) counts when it is the very same one (method,
    origin, path and query). POST (any method but GET) also counts when it is the very same as a
    declared action. GET is different: the browser drops the action's own query and puts the form's
    fields there (`/apply?operation=send` becomes `/apply?your-name=Alice&cv-file=`), so the declared
    query says nothing. This guard only cares about a form with a file box a person can see
    (_shown_files), and a browser that sends such a form by GET always puts the file box's name in
    the query (`cv-file=`, empty or with the file's name). So a GET counts when it goes to the origin
    and path of a declared GET action and its query has the name of one of those file boxes.
    `GET /apply` (a link to the action's URL) and `GET /apply?page=2` are not the form;
    `GET /apply?cv-file=` (the name field disabled, so not sent) is."""
    if sent in recorded:
        return True
    if sent[0] != "GET":
        return sent in declared
    files = {fld["name"] for fld in _shown_files(form) if fld.get("name")}
    keys = {k for k, _ in parse_qsl(sent[3], keep_blank_values=True)}
    return bool(keys & files) and any(ep[0] == "GET" and ep[1:3] == sent[1:3] for ep in declared)


def _form_key(form: dict[str, Any]) -> tuple[Any, Any] | None:
    """What the copies of one form on different pages share: its selector and its submit selector. None without both."""
    if not (form.get("css_selector") and form.get("submit_css_selector")):
        return None
    return selector_key(form["css_selector"]), selector_key(form["submit_css_selector"])


def _same_form(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """Two copies of one form on different pages: the same selector and the same submit selector."""
    return _form_key(a) is not None and _form_key(a) == _form_key(b)


def _required_hint(fld: dict[str, Any], form: dict[str, Any]) -> str:
    """How to fill a required field the tool leaves empty. A checkbox in a group of the form (the scanner's
    checkbox_groups: its selector may match each copy of the form) takes a list, as _checkbox_boolean_errors says."""
    if fld.get("type") != "checkbox":
        return "with an input for it"
    group = next((g for g in form.get("checkbox_groups") or [] if g.get("name") == fld.get("name")), None)
    if group and group.get("css_selector") and group.get("values"):
        return (f"select {group['css_selector']} with an input of type array of strings, items enum "
                f"{json.dumps(group['values'], ensure_ascii=False)}, for example {json.dumps(group['values'][:1], ensure_ascii=False)}")
    return "a checkbox: select it with a boolean input, or click it"


def _loaded_by_page(fld: dict[str, Any], copies: list[dict[str, Any]]) -> dict[str, Any]:
    """The field's `loaded_by_page`, or the one it has in a copy of its form: the scanner tries the choices of a form
    that is on many pages once."""
    return fld.get("loaded_by_page") or next(
        (f["loaded_by_page"] for form in copies for f in form["fields"] if f.get("loaded_by_page")
         and (f["name"], f.get("css_selector")) == (fld["name"], fld.get("css_selector"))), {})


def _radio_value_errors(step: str, selector: str, value: Any, fld: dict[str, Any]) -> list[str]:
    """A fixed value for a radio group must be the value of a radio that the selector finds: the loader answers
    `has no option "false"`. The scan keeps the first radio's id, or a selector of the whole group (`[name="x"]`)."""
    options = fld.get("options") or []
    if fld.get("type") != "radio" or not options or (isinstance(value, str) and "{{" in value):
        return []
    first = re.search(r"#[\w-]+$", fld.get("css_selector") or "")
    allowed = options[:1] if first and selector.rstrip().endswith(first[0]) else options
    if value in allowed:
        return []
    use = (f'the value "{options[0]}", or a click step on it' if len(allowed) == 1
           else "one of the values " + ", ".join(f'"{o}"' for o in allowed))
    labels = ", ".join(f'"{o}" = {label}' for o, label in zip(options, fld.get("option_labels") or []))
    return [f'{step} sets the radio group {fld["name"]} to "{value}"; a radio is not a checkbox: use {use}'
            + (f" (the radios are {labels})" if labels else "")]


def _other_choice_errors(step: str, fld: dict[str, Any], form: dict[str, Any], copies: list[dict[str, Any]],
                         taken: dict[str, str]) -> list[str]:
    """A field that is on the page for one choice only (`loaded_by_page.when`), filled by a tool that takes another
    choice: a waitlist's log-in email after "No account". The page took the field away, so the step always fails."""
    for driver, value in (_loaded_by_page(fld, copies).get("when") or {}).items():
        # with three options the field can be there for another one too: `when` is only the first one it was seen for
        # (a list's empty option is "choose one"; a radio's is a choice)
        options = {o for g in copies for f in g["fields"] if f["name"] == driver
                   for o in f.get("options") or [] if o or f["type"] == "radio"}
        if taken.get(driver, value) != value and len(options) == 2:
            own = {f"{f['name']} ({f.get('css_selector') or f.get('selector')})": None for g in copies for f in g["fields"]
                   if ((f.get("loaded_by_page") or {}).get("when") or {}).get(driver) == taken[driver]}
            return [f"{step} fills {fld['name']} of form {form['id']}, which is on the page only when {driver} is {value}, "
                    f"and the tool chooses {taken[driver]}; "
                    + (f"use the fields of that choice instead: {', '.join(own)}" if own else "leave it out")]
    return []


def _covers_page(route: str, page_route: str, exact: set[str] | None) -> bool:
    """The tool's route reaches the page. The own route of a scanned page is that page only: /ride-school/ is not a page
    of /{id}-{slug}/."""
    if "{" not in route and _norm_route(route) in (exact or ()):
        return _norm_route(route) == _norm_route(page_route)
    return _routes_overlap(route, page_route)


def _file_step_errors(name: str, tool: dict[str, Any], ev: dict[str, Any], site_map: dict[str, Any],
                      steps_index: _SelectorIndex, page_routes: dict[str, str], review_notes: list[str],
                      known_exact_routes: set[str] | None = None) -> list[str]:
    """A dom_simulation step and the forms' file fields, step by step where it runs (_walk_recorded:
    the routes the page may be on at that step; every page when the tool has no available_on; a
    family route such as /jobs/{slug}/ stays after a click, as in _recorded_step_errors).

    A fill, select or click on a file field is refused: a field of a form on those routes that the
    step's selector means (_means_field), or a field that a recorded step with that selector on those
    routes was linked to (link_field). When some of these fields are in forms the tool cites, only
    those count. A click on the submit control of a form on those routes is refused when ANY such form
    has a file field a person can see, required or not (one good form never hides another; the tool
    would send it without the file), as for a declarative_form: a not required one that the page
    calls optional needs only a review note (_left_out_file_error). A hidden file field is ignored. A
    selector that nothing on those routes has (no field, submit or recorded step)
    is matched against every form and recording instead, so an unknown page is never a way out.

    "The submit control" is the element, not one spelling of it: the step's selector, and every
    recorded step or scanner action with that selector on the form's own page, is checked
    (by_spelling, submits_form). A recorded request says a click sent the form only when it is one of
    the form's own (_form_endpoints, _sends_form: the same method, origin, path and query; a GET to
    the form's action path counts when its query has the name of the form's file box). A recorded click is
    linked to a file box too. When it is not sure that a click inside a form is not its submit, it
    counts as the submit."""
    errors: list[str] = []
    forms = site_map["forms"]
    requests = site_map.get("requests") or []
    cited = set(ev.get("form_ids") or [])
    flagged: set[int] = set()  # file fields a step already touches (no second error for the submit)
    # (a required file field is reported for the submit even so: a fill never sends the file)
    submits: list[tuple[str, dict[str, Any]]] = []
    filled: dict[str, set[str]] = {}  # form id -> the names of the fields the tool's steps fill
    chosen: dict[str, dict[str, str]] = {}  # form id -> the fixed option a step takes in a radio group or list
    by_id = {f["id"]: f for f in forms}
    by_page: dict[Any, list[dict[str, Any]]] = {}
    for f in forms:
        by_page.setdefault(f["page_id"], []).extend(f["fields"])
    page_urls = {p["id"]: p.get("url") or "" for p in site_map["pages"]}
    # a page is named by its route and by its own address (an old map: /{slug} for /about-us)
    own_routes = {i: {page_routes.get(i, ""), path_template(url)} if url else {page_routes.get(i, "")} for i, url in page_urls.items()}
    endpoints = {id(f): _form_endpoints(f, requests, page_urls.get(f["page_id"], "")) for f in forms}
    sent_by: dict[str, set[tuple[str, str, str, str]]] = {}  # recorded step or action id -> what it sent
    for r in requests:
        sent_by.setdefault(r.get("triggered_by", "").partition(":")[2], set()).add(
            _request_target(r["method"], r["url"]))

    tried: dict[Any, list[dict[str, Any]]] = {}  # _form_key -> the forms whose choices the scanner tried
    for f in forms:
        if any((x.get("loaded_by_page") or {}).get("when") for x in f["fields"]):
            tried.setdefault(_form_key(f), []).append(f)

    def copies(form: dict[str, Any]) -> list[dict[str, Any]]:
        """The form and its copies whose choices the scanner tried."""
        key = _form_key(form) if tried else None
        return [form, *(f for f in tried.get(key, []) if key is not None and f is not form)]

    def by_spelling(spelling: str, f: dict[str, Any], pairs: list, submitted: list) -> None:
        """What the selector `spelling` is in form f, by the selector alone: the form's submit (the
        same element, either way round), or, inside the form's own selector (_inside_form), one of
        its fields (a file box also by `[type=file]`), else maybe its submit (not sure: so it is)."""
        if _same_element(spelling, f.get("submit_css_selector")) or (
                f.get("submit_css_selector") and _same_element(f["submit_css_selector"], spelling)):
            submitted.append(f)
            return
        tail = _inside_form(spelling, f)
        if tail is None:
            return
        means = [fld for fld in f["fields"] if _means_field(tail, fld, by_page[f["page_id"]])
                 or (_FILE_TYPE.search(tail) and is_file_field(fld))]
        if means:
            pairs.extend(({f["id"]}, fld) for fld in means)
        else:
            submitted.append(f)

    def submits_form(item: dict[str, Any], f: dict[str, Any]) -> bool:
        """A recorded step or action on f's page is f's submit by what was recorded: its words are the
        submit's words (a click), or it sent one of the form's own requests (_form_endpoints,
        _sends_form: the same method, origin, path and query; for GET, the action's origin and path
        and the name of the form's file box in the query)."""
        if item.get("page_id") != f["page_id"]:
            return False
        words = item.get("label") if "kind" in item else item.get("text")
        if (item.get("kind", "click") == "click" and words
                and " ".join(words.split()).casefold() in _submit_texts(f)):
            return True
        return any(_sends_form(sent, f, *endpoints[id(f)]) for sent in sent_by.get(item["id"], set()))

    def one_per_page(ids: set[str], selector: str) -> set[str]:
        """One element is in one form, but two forms of a page may have the same labels: on each page, the form the
        recorded selector is inside of, else the ones the tool cites, else all."""
        kept: set[str] = set()
        for page in {by_id[i]["page_id"] for i in ids}:
            here = {i for i in ids if by_id[i]["page_id"] == page}
            kept |= {i for i in here if _inside_form(selector, by_id[i]) is not None} or here & cited or here
        return kept

    def find(sel: str, scope: list[dict[str, Any]], recorded: list[dict[str, Any]]):
        pairs = [({f["id"]}, fld) for f in scope for fld in f["fields"]
                 if _means_field(sel, fld, by_page[f["page_id"]])]
        for s in recorded:
            # A recorded click is linked too (selector, name or label), but only to a file box.
            link = link_field(s if s["kind"] in ("fill", "select") else {**s, "kind": "fill"}, forms)
            if link is not None and (s["kind"] in ("fill", "select") or is_file_field(link["field"])):
                pairs.append((one_per_page({link["form"]["id"], *link["same_in"]}, s.get("css_selector") or ""), link["field"]))
        submitted: list[dict[str, Any]] = []
        controls = recorded + [a for a in site_map["actions"] if _same_element(sel, a.get("css_selector"))
                               or (a.get("css_selector") and _same_element(a["css_selector"], sel))]
        for f in scope:
            # Only what was recorded on f's own page says where the element is there: on another
            # page `form#apply #info` may sit inside the form, on this one #info is outside it.
            on_page = [c for c in controls if c.get("page_id") == f["page_id"]]
            for spelling in dict.fromkeys([sel] + [c["css_selector"] for c in on_page if c.get("css_selector")]):
                by_spelling(spelling, f, pairs, submitted)
            if any(submits_form(c, f) for c in on_page):
                submitted.append(f)
                # the same form on the other pages (a job form on every job page) is sent by it too
                submitted += [g for g in scope if g is not f and _same_form(g, f)]
        return pairs, list({id(f): f for f in submitted}.values())

    for st, routes, recorded, here in _walk_recorded(tool, steps_index, page_routes, known_exact_routes):
        sel = st.get("selector")
        if not sel or st["op"] not in ("fill", "select", "click"):
            continue
        on_routes = forms if routes is None else [
            f for f in forms if any(_covers_page(r, own, known_exact_routes) for r in routes for own in own_routes.get(f["page_id"], {""}))]
        pairs, submitted = find(sel, on_routes, recorded if routes is None else here)
        if routes is not None and not (pairs or submitted or here):
            pairs, submitted = find(sel, forms, recorded)
        # what the step fills, before the cited-forms preference below (a sibling form must be complete too); by
        # the field's name, so any radio of a group and the same field of another copy of the form count; a click
        # fills only a checkbox or a radio (a click on a text box only focuses it)
        for ids, fld in pairs:
            if st["op"] != "click" or fld.get("type") in ("checkbox", "radio"):
                for form_id in ids:
                    filled.setdefault(form_id, set()).add(fld.get("name"))
            # a click takes the radio group's first option (the group's css_selector is its first radio's)
            option = (st.get("value") if st["op"] == "select" else (fld.get("options") or [None])[0]
                      if st["op"] == "click" and fld.get("type") == "radio" else None)
            wrong_value = _radio_value_errors(f"{name}: step {st['op']} {sel}", sel, st.get("value"), fld) if st["op"] == "select" else []
            errors += wrong_value   # one clear message: the fields of a choice that is none are not judged
            if fld.get("type") in ("radio", "select") and isinstance(option, str) and "{{" not in option and not wrong_value:
                for form_id in ids:
                    chosen.setdefault(form_id, {})[fld["name"]] = option
            if st["op"] != "click" or fld.get("type") in ("checkbox", "radio"):
                wrong = (_other_choice_errors(f"{name}: step {st['op']} {sel}", fld, by_id[i], copies(by_id[i]), chosen.get(i, {}))
                         for i in sorted(ids))
                errors += next((e for e in wrong if e), [])
        if any(ids & cited for ids, _ in pairs):
            pairs = [(ids, fld) for ids, fld in pairs if ids & cited]
        files = [fld for _, fld in pairs if is_file_field(fld)]
        if files:
            flagged.update(id(fld) for fld in files)
            errors.append(f"{name}: step {st['op']} {sel} is the file upload field {files[0]['name']}; {_FILE_HINT}")
            continue
        if st["op"] == "click":
            submits += [(sel, f) for f in submitted]
    # A tool that gets a form ready to send (consequential, two fields or more) fills each required field a
    # person sees too: else the form is filled and its Send still fails (a required consent box left empty).
    # A read that uses a form's date boxes only (check the free dates) is not held to it.
    left: dict[tuple[str, str], list[str]] = {}  # (field name, selector) -> the forms that miss it, one error each
    hints: dict[tuple[str, str], str] = {}
    for form_id, done in filled.items() if tool.get("consequential") else ():
        form = by_id.get(form_id)
        if form is None or len(done) < 2:
            continue
        same = [f for f in forms if _same_form(f, form)]
        for fld in _unmapped_required_fields(form, set(), lambda x: _asked_by_page(name, x, same, review_notes)):
            # a card field is the person's to type (sensitive), and no tool may fill a password (account_skips.py: a
            # waitlist asks for one from customers only); a field the page shows for some choices only
            # (loaded_by_page.what "field") may not be there for the tool's choice, unless its `when` is that choice
            loaded = _loaded_by_page(fld, copies(form))
            when = (loaded.get("when") or {}).items()
            if (fld.get("name") not in done and not fld.get("sensitive") and fld.get("type") != "password"
                    and (loaded.get("what") != "field" or (when and when <= chosen.get(form_id, {}).items()))):
                key = (fld["name"], fld.get("css_selector") or fld.get("selector") or "")
                left.setdefault(key, []).append(form_id)
                hints.setdefault(key, _required_hint(fld, form) + ("" if fld.get("required") else f"; {ASKED_HINT}"))
    for (field, sel), ids in left.items():
        where = f"form {ids[0]}" + (f" (and {len(ids) - 1} more copies)" if len(ids) > 1 else "")
        errors.append(f"{name}: fills {where} but not its required field {field} ({sel}); fill it too "
                      f"({hints[(field, sel)]}), so the form can be sent")
    for sel, form in submits:
        need = _required_file(form)
        if need is not None:
            errors.append(f"{name}: step click {sel} submits form {form['id']}, whose required field "
                          f"{need['name']} is a file upload; {_FILE_HINT}")
            continue
        for fld in _shown_files(form):
            if id(fld) not in flagged and (why := _left_out_file_error(name, fld, review_notes)) is not None:
                errors.append(f"{name}: step click {sel} submits form {form['id']}, whose form field {fld['name']} "
                              f"{why}")
    return list(dict.fromkeys(errors))
