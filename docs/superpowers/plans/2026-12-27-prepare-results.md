# Prepare Results Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A tool that fills or clicks tells the agent what changed on the page, and a draft has clear id names, optional page numbers and no site status tool.

**Architecture:** The runtime compares the visible lines before the first step and after the last one (new source part `loader/src/11a-page-changes.js`, called from `runDomSimulation`). The drafter gets one code fix (page numbers) and two validator rules (id names, status tool). The manifest schema does not change.

**Tech Stack:** Plain browser JavaScript, Python 3.14, pytest, Playwright.

**Spec:** `docs/superpowers/specs/2026-12-27-prepare-results-design.md`

## Global Constraints

- Never write the name, URL or paths of a real site in this repo. Use `tickets.example.com` and invented names.
- Change `loader/src/`, then run `uv run webmcp-forge-publish build-loader`. Commit the source and the built file together.
- The gzipped runtime stays at or below 43,000 bytes (`GZIP_BUDGET`).
- Site text goes only in `data`. The limits are 40 lines, 300 characters a line, 10000 ms, 1500 ms (`SETTLE_MS`) and 500 ms quiet.
- A README changes in the same commit as its feature. Write it in Simplified Technical English.
- Run all commands from `packages/`.

## Review Focus

- A click that loads a new page: the agent gets an answer, not silence (Task 1).
- A spinner that says "Loading" before the form opens: the tool returns the form, not the spinner (Task 1).
- Text that changes all the time (a clock): the call ends at the limit with `ok: true` (Task 1).
- Text that a person can not see, with an instruction in it: it is not in the result (Task 1).
- A useful status read, such as `/api/orders/status`: it stays (Task 3).

---

### Task 1: The runtime returns the page changes and errors

**Files:**
- Create: `loader/src/11a-page-changes.js`
- Modify: `loader/src/00-start.js`, `loader/src/11-dom.js` (`runDomSimulation`), `loader/src/12-input-check.js` (`returnsSiteText`), `loader/webmcp-forge-loader.js` (built)
- Modify: `packages/loader-tests/tests/conftest.py`, `packages/loader-tests/README.md`, `packages/publish/README.md` if its list of page options names `settleMs`
- Test: `packages/loader-tests/tests/test_page_changes.py`

**Interfaces:**
- Produces, in the shared scope of the runtime:
  - `CHANGE_WAIT_MS`: option `changeWaitMs`, default 10000, read the same way as `WAIT_FOR_MS`.
  - `reportsChanges(tool) -> boolean`: a `dom_simulation` with a fill, select, click or open step and no extract step.
  - `pageLines() -> [{ text, alert }]`: visible lines in page order; `alert` is true inside `role="alert"`.
  - `waitForChange(waitMs, startText, stopped) -> Promise<void>`: `startText` is `document.body.innerText` from before the last acting step. It returns early on `beforeunload`. It throws `StepStop` only for `"cancelled"`.
  - `pageReport(before, fields) -> { data?, truncated?, note? }`: `before` is the first `pageLines()`, `fields` are the elements that the tool filled or chose in.

- [ ] **Step 1: Write the failing tests** in `test_page_changes.py` (marker `browser`). Use `dom_tool`, `step`, `run` and `open_dom` from `test_dom`; give each test its own `body` and `options={"changeWaitMs": 3000, "settleMs": 300}`.

| Test | Page | Assertion |
|---|---|---|
| `test_a_new_total_comes_back` | a select writes `Total: <b>290</b>` in a `<p>` | `out["data"] == {"page_changes": ["Total: 290"]}`, `out["untrusted"] is True` |
| `test_a_slow_next_step_is_waited_for` | a click shows `Loading...`, and after 1500 ms `Customer details` in its place | `page_changes == ["Customer details"]` |
| `test_a_busy_page_is_waited_for` | as above, with `aria-busy="true"` and the text `One moment` | `page_changes == ["Customer details"]` |
| `test_an_invalid_field_is_an_error` | `<input type="email" required>` filled with `x` | `out["ok"] is True`, one text in `page_errors`, `note` holds `page_errors` |
| `test_the_pages_own_error_text_comes_back` | on blur: `aria-invalid="true"` and `aria-describedby` to `The phone number is not valid` | `out["data"] == {"page_errors": ["The phone number is not valid"]}` |
| `test_a_new_alert_is_an_error` | a click adds `<p role="alert">Sold out</p>` | `page_errors == ["Sold out"]`, no `page_changes` |
| `test_no_change_answers_as_before` | a click that does nothing | `out == {"ok": True, "steps": 1}` |
| `test_hidden_text_is_not_read` | a click adds a line with `display:none`, one with `opacity:0`, one off screen, and `Shown` | `page_changes == ["Shown"]` |
| `test_typed_text_is_not_a_change` | fill of a `textarea` and of a `contenteditable` | no `data` |
| `test_a_page_that_never_rests_still_answers` | a click starts a counter that changes each 100 ms | `out["ok"] is True`, call time below 5 s |
| `test_a_click_that_loads_a_page_answers_at_once` | a link to `/next`, which the site serves after 2 s | `out["ok"] is True`, answer in less than 1.5 s |
| `test_the_lines_have_a_limit` | a click adds 60 lines, the first with 400 characters | 40 lines, `len(lines[0]) == 300`, `out["truncated"] is True` |
| `test_a_secret_is_masked` | a click adds a line with a JWT | the JWT is not in `json.dumps(out)` |
| `test_a_tool_with_an_extract_is_unchanged` | a click, then an `extract` | `data` is the list of the extract |
| `test_the_tool_says_its_text_is_untrusted` | a click tool | `annotations["untrustedContentHint"] is True` |

- [ ] **Step 2:** Run `uv run pytest loader-tests/tests/test_page_changes.py -q`. Expected: the tests with new results fail; the "unchanged" tests can pass.

- [ ] **Step 3: Write `11a-page-changes.js`.**
  - `pageLines`: walk the text nodes of `document.body` and of open shadow roots. Group them by their nearest ancestor that is not `display: inline` or `contents`. Join, apply `visible`, and squeeze the spaces. Leave out a node whose parent has `hiding(parent, true)`, or that is in `script, style, noscript, template, select, textarea, [contenteditable]`.
  - `pageReport`: a changed line is one whose text is not in the set of `before`. Read a field's error with `field.validity` and `field.validationMessage`, never `checkValidity()`: it fires an event on the page.
  - `waitForChange`: look at `document.body.innerText` each 100 ms, not at `pageLines`, which is slow on a large page. Add the `beforeunload` listener only during the wait.
  - Loading text: a new line that matches `/^(?:loading|please wait|טוען|אנא המתינו?)\b.{0,20}$/iu` in full; test the Hebrew words, because `\b` does not work after a Hebrew letter in JavaScript. Use `(?![\p{L}])` in place of `\b`.

- [ ] **Step 4: Call it in `runDomSimulation`.** Take `pageLines()` after the person said yes and before the first step. After the last step, wait at most `CHANGE_WAIT_MS` (click, open) or `SETTLE_MS` (fill, select), and never past 14 seconds from the start of the call signal. Leave the filled box (`leaveEntered()`) before the wait, so that the page checks the field. Merge `pageReport` into the result. When no step ran because all were skipped, do not wait.

- [ ] **Step 5:** Make `returnsSiteText` true for `reportsChanges(tool)`. Run `grep -rn "untrustedContentHint" */src` and change each Python copy of this rule.

- [ ] **Step 6:** In `conftest.py`, give `open_page` the default option `changeWaitMs: 300`, so that the old tests stay fast. An option of the test wins.

- [ ] **Step 7:** Run `uv run webmcp-forge-publish build-loader`, `node --check ../loader/webmcp-forge-loader.js`, and `uv run pytest loader-tests/tests/test_page_changes.py loader-tests/tests/test_loader_size.py -q`. Expected: PASS.

- [ ] **Step 8:** Run `uv run pytest loader-tests -m browser -q` (about 12 minutes). An old test that compares the whole answer can now see `data`. Change its expected answer only when the page of that test really changed or has an error; else the code is wrong.

- [ ] **Step 9:** Change "18 parts" to "19 parts" in `CLAUDE.md`, and add the new part to each README that lists the parts (`grep -rn "11-dom.js" --include=*.md ..`). Add "What changed on the page (#3)" to `loader-tests/README.md`: the example, the limits, the wait and the test table. Commit: `Runtime: a tool that fills or clicks returns what changed on the page (#3)`.

### Task 2: Replay, try and drift accept the new answer

**Files:**
- Modify: `packages/drift/src/webmcp_forge_drift/try_run.py` (`short_answer`), `packages/drift/README.md`
- Modify if a test fails: `packages/explorer/src/webmcp_forge_explorer/replay.py`
- Test: `packages/drift/tests/test_try_units.py`

**Interfaces:**
- Consumes: `data.page_errors` and `data.page_changes` from Task 1.

- [ ] **Step 1: Write the failing test.**

```python
def test_a_page_error_is_shown_first():
    out = {"ok": True, "steps": 2, "data": {"page_changes": ["Total: 290"], "page_errors": ["The phone number is not valid"]}}
    assert short_answer(out) == (True, "ok, but the page shows an error: The phone number is not valid")
```

- [ ] **Step 2:** Run `uv run pytest drift/tests/test_try_units.py -q`. Expected: the new test fails.
- [ ] **Step 3:** Add the case to `short_answer`, only when `data` is a dict with `page_errors`. Keep the 300 character limit.
- [ ] **Step 4:** Run `uv run pytest drift -q` and `uv run pytest explorer -q`. Expected: PASS. `dom_check` compares no `data`, so a page that moves must not fail a replay. A click with no change now takes 10 seconds; correct a time limit that is shorter.
- [ ] **Step 5:** Add one line to `drift/README.md`. Commit: `Try: show the error text of the page (#3)`.

### Task 3: Two validator rules, id names and the status tool

**Files:**
- Modify: `packages/drafter/src/webmcp_forge_drafter/validate/api.py` (called from `api_call_errors`), `packages/drafter/src/webmcp_forge_drafter/prompts.py`, `packages/drafter/README.md`
- Test: `packages/drafter/tests/test_plain_api_tools.py`

**Interfaces:**
- Produces: `id_name_errors(name: str, request: dict[str, Any]) -> list[str]` and `site_status_errors(name: str, request: dict[str, Any], props: dict[str, Any]) -> list[str]`.

- [ ] **Step 1: Write the failing tests.**

```python
@pytest.mark.parametrize("key", ["kxid", "show_archiveid", "showid"])
def test_a_code_as_an_id_name_is_refused(key):
    [error] = id_name_errors("get_show", {"path": f"/api/v2/shows/{{{{{key}}}}}"})
    assert key in error and "show_id" in error

@pytest.mark.parametrize("key", ["id", "show_id", "uuid", "guid", "bid", "grid", "slug"])
def test_a_clear_name_is_kept(key):
    assert id_name_errors("get_show", {"path": f"/api/v2/shows/{{{{{key}}}}}"}) == []

@pytest.mark.parametrize("path", ["/api/status/check", "/status", "/api/v1/health", "/api/site-status", "/api/maintenance"])
def test_a_site_status_tool_is_refused(path):
    [error] = site_status_errors("get_site_status", {"method": "GET", "path": path}, {})
    assert "skipped" in error

@pytest.mark.parametrize("path, props", [("/api/orders/status", {}), ("/api/status/{{order_id}}", {"order_id": {}}), ("/api/shows", {})])
def test_a_useful_read_is_kept(path, props):
    assert site_status_errors("read", {"method": "GET", "path": path}, props) == []
```

  Add one test with `example_result` and `site_map`: a tool on `/api/status/check` gives the error in `validate_scan_result`, and the same draft with the tool in `skipped` gives no coverage error for that request.

- [ ] **Step 2:** Run `uv run pytest drafter/tests/test_plain_api_tools.py -q`. Expected: FAIL (import error).
- [ ] **Step 3:** Write the two functions.
  - Id names: only `{{placeholders}}` in the path count. The rule is: the lower-case name ends in `id`, is not `id`, does not end in `_id`, and is not in `{"uuid", "guid", "bid", "grid"}`.
  - Status: a GET with no inputs. Split the path into words with `_key_words`. At least one word is in `{"status", "health", "healthcheck", "healthz", "heartbeat", "ping", "maintenance", "uptime"}`, and each other word is in `{"api", "check", "site", "system", "server", "app", "service", "get", "is", "rest"}` or matches `v\d+`.
- [ ] **Step 4:** Add one line for each rule to the section of `prompts.py` that has the API rules.
- [ ] **Step 5:** Run `uv run pytest drafter publish schema -m "not browser" -q`. Expected: PASS. Rename an input in a test or an example only when the new rule refuses it.
- [ ] **Step 6:** Add both rules to `drafter/README.md` ("The validator" and "Where each rule is"). Commit: `Validator: clear id names and no site status tool (#3)`.

### Task 4: Code makes page numbers optional whole numbers

**Files:**
- Create: `packages/drafter/src/webmcp_forge_drafter/paging_inputs.py`
- Modify: `packages/drafter/src/webmcp_forge_drafter/agent.py` (`fix_draft`, after `fix_answer`), `packages/drafter/src/webmcp_forge_drafter/prompts.py`, `packages/drafter/README.md`
- Test: `packages/drafter/tests/test_paging_inputs.py`

**Interfaces:**
- Produces: `fix_paging_inputs(doc: dict[str, Any], site_map: dict[str, Any]) -> None` (changes `doc` in place) and `fix_answer_paging(answer: Answer, site_map: dict[str, Any]) -> Answer`, with the same shape as `select_options.fix_answer`.

- [ ] **Step 1: Write the failing tests** for a tool `list_past_shows` on `GET /api/v2/shows/history` with the query `{"page": "{{page}}", "limit": "{{limit}}"}`, both required strings, and the recorded query `{"page": ["1"], "limit": ["24"]}`:

| Test | Assertion |
|---|---|
| `test_page_and_size_become_optional_numbers` | `page` and `limit` have `type: "integer"`, `minimum: 1`, and no `pattern`, `minLength` or `maxLength`; `required` is gone; the descriptions are the same |
| `test_offset_starts_at_zero` | the key `offset` gets `minimum: 0` |
| `test_a_required_filter_stays_required` | with a third input `year`, `required == ["year"]` |
| `test_a_page_code_stays_text` | recorded `page` value `"abc"`: nothing changes |
| `test_an_enum_or_a_second_use_is_left_alone` | an `enum`, or `{{page}}` also in the path: nothing changes |
| `test_the_fixed_draft_is_valid` | `validate_scan_result` gives no new error |

- [ ] **Step 2:** Run `uv run pytest drafter/tests/test_paging_inputs.py -q`. Expected: FAIL (import error).
- [ ] **Step 3:** Write the module. The query keys, in lower case with no `_` or `-`, are `page`, `pageno`, `pagenumber`, `perpage`, `pagesize`, `limit` and `offset`. Find the recorded requests with `recorded_requests` from `validate/api.py`. Use the whole-value test `_WHOLE_PLACEHOLDER`.
- [ ] **Step 4:** Call it in `fix_draft`, and name it in the docstring. Add one line to `prompts.py`.
- [ ] **Step 5:** Run `uv run pytest -m "not browser" -q`. Expected: PASS.
- [ ] **Step 6:** Add "Page numbers are optional whole numbers, by code (#3)" to `drafter/README.md`, and the file to its `src/` table. Commit: `Drafter: page numbers are optional whole numbers (#3)`.

### Task 5: Check the whole change

- [ ] **Step 1:** Run `uv run pytest -m "not browser" -q`, then `uv run pytest loader-tests publish drift explorer -m browser -q`. Expected: PASS.
- [ ] **Step 2:** Ask Codex for a review of the diff with the `codex-review` skill (`--model gpt-6.1-sol --effort high`). Check each finding against the code. Tell the owner which findings you accepted and which you rejected.
- [ ] **Step 3:** From the private repo, make a new draft of the ticket site from a saved exploration. Then run `webmcp-forge-try` in the browser on the past-shows list with no inputs, and on each `prepare_...` tool that the permission file allows. Never send a form.
- [ ] **Step 4:** Compare the draft with "Done when" in the design. If the past-shows list fails with no page number, keep `required` in `fix_paging_inputs` and correct its test, the README and the design. If a moving part of the page fills `page_changes`, stop and ask the owner.
- [ ] **Step 5:** Write the result in the ticket with no site name. Open a pull request only when the owner asks for it.
