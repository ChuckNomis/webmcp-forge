"""#497: a selector that finds nothing, but whose fallback still fits, is a warning ("works on a fallback"), not a
break, on a tool the loader would use the fallback for (one that needs no approval)."""
from __future__ import annotations

from webmcp_forge_drift import classify
from webmcp_forge_drift.browser import Probe
from webmcp_forge_drift.check import _look_at_selectors
from webmcp_forge_drift.report import BROKEN, OK, WARNING, Report, ToolResult


class ProbeView:
    """A page where each (selector, within) finds what `found` says; anything else finds nothing."""

    def __init__(self, found):
        self.found = found
        self.looked: list[tuple[str, str | None]] = []

    def probe(self, selector, within=None, *, wait_ms=0, good=None):
        self.looked.append((selector, within))
        if within is not None and (within, None) not in self.found:
            return Probe(no_root=0)
        return self.found.get((selector, within), Probe())


ONE = Probe(count=1, shown=1)
FORM = Probe(count=1, shown=1, is_form=True)


def _form_tool(consequential=False):
    return {"name": "search", "consequential": consequential,
            "action": {"type": "declarative_form", "form_selector": "#old-form", "fields": {"q": "#old-q"},
                       "fallback_selectors": {"#old-form": ["#form"], "#old-q": ["#gone", "[name=q]"]}}}


def _look(tool, found):
    result = ToolResult(tool["name"], tool["action"]["type"], "not_checked", "")
    view = ProbeView(found)
    _look_at_selectors(view, classify.selector_checks(tool), 0, result)
    return result, view


def test_a_form_and_field_found_only_by_their_fallbacks_are_warnings_and_the_tool_stays_ok():
    result, view = _look(_form_tool(), {("#form", None): FORM, ("[name=q]", "#form"): ONE})

    assert result.status == OK
    assert [c.status for c in result.checks] == [WARNING, WARNING]
    assert "works on a fallback: #form" in result.checks[0].detail
    assert "works on a fallback: [name=q]" in result.checks[1].detail
    assert "2 only on a fallback (warning)" in result.reason
    assert ("[name=q]", "#form") in view.looked            # the field is looked for in the form the fallback found


def test_a_tool_that_needs_approval_gets_no_fallback_and_breaks():
    result, _ = _look(_form_tool(consequential=True), {("#form", None): FORM})

    assert result.status == BROKEN and result.checks[0].status == BROKEN


def test_a_selector_that_still_fits_needs_no_fallback():
    result, view = _look(_form_tool(), {("#old-form", None): FORM, ("#old-q", "#old-form"): ONE})

    assert [c.status for c in result.checks] == [OK, OK] and ("#form", None) not in view.looked


def test_the_summary_counts_the_tools_that_work_on_a_fallback():
    result, _ = _look(_form_tool(), {("#form", None): FORM, ("[name=q]", "#form"): ONE})
    report = Report(site_id="s", site="http://localhost", checked_at="now", manifest_source="m", manifest_sha256="x",
                    loader_source="l", loader_sha256="y", tools=[result]).finish()

    assert report.exit_code == 0
    assert "1 tool works only on a fallback selector" in report.to_text()


def test_the_first_fallback_that_finds_something_is_judged_like_the_loader_uses_it():
    tool = _form_tool()
    tool["action"]["fallback_selectors"]["#old-q"] = ["[name=twin]", "[name=q]"]
    two = Probe(count=2, shown=2)
    result, _ = _look(tool, {("#form", None): FORM, ("[name=twin]", "#form"): two, ("[name=q]", "#form"): ONE})

    assert result.status == BROKEN and result.checks[1].status == BROKEN and "[name=twin]" in result.checks[1].detail


def test_a_broken_tool_is_not_listed_as_working_on_a_fallback():
    tool = _form_tool()
    tool["action"]["fields"]["city"] = "#city"
    result, _ = _look(tool, {("#form", None): FORM, ("[name=q]", "#form"): ONE})
    report = Report(site_id="s", site="http://localhost", checked_at="now", tools=[result]).finish()

    assert result.status == BROKEN and "only on a fallback" not in report.to_text()
