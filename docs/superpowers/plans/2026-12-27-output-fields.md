# Output Fields Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** a read tool returns only the picked fields of an answer, with clear names and no HTML.

**Architecture:** an optional `output` in an `api_call` maps new names to paths. The runtime picks after it masks the secrets. One new Python file, `output_fields.py`, reads the saved shape and the saved sample through `output`; the validator, `output_schemas`, `id_sources` and `same_data` all use it.

**Tech Stack:** Python 3.14, pydantic, pytest, plain JavaScript, Playwright. No new dependency.

**Spec:** `docs/superpowers/specs/2026-12-27-output-fields-design.md`

## Global Constraints

- A manifest without `output` gives the same answers as before.
- Mask first, then pick. The `untrusted` mark stays.
- `fields`: 1 to 40 entries; new name `^[a-z][a-z0-9_]*$`, 64 characters maximum; paths are `json_path`.
- `missing_fields` holds only new names, is outside `data`, and is absent when nothing is missing.
- No calculated values and no filters.
- Gzipped loader: 43,000 bytes maximum (41,187 now). Do not raise the budget without a reason in `loader-tests/README.md`.
- Never write a real site name or a real answer. Use `example.com`.
- All text is ASD-STE100. Each task updates the README of the part that it changes, in the same commit.
- Run all commands from `packages/`. End each commit message with `Co-Authored-By: Claude Opus 5.6 <noreply@anthropic.com>`.

## Review Focus

1. **A tag split by a hidden character** (`<\u200bp>`): it must not come back as a tag. Task 2.
2. **A list with items that are not objects** (`[null, "x", {...}]`): no throw; such an item gives `{}`. Task 2.
3. **A path with a built-in name** (`constructor`, `__proto__`): own properties only, so it is missing. Task 2.
4. **The same key at two places in a cut sample** (`id` and `venue.id`): only the picked one is a source of ids. Task 3.
5. **A picked list that drops all "sold" fields**: the validator refuses it, so the agent can still see that a show is sold out. Task 4.

## Files

| File | Change |
|---|---|
| `schema/webmcp_forge_schema/manifest.schema.json` | `api_call.output` |
| `../loader/src/00-start.js`, `06-site-text.js`, `07-auth.js`, `08-api-call.js`, `14-tool.js` | version, pick, path reader, call, `outputSchema` |
| `drafter/src/webmcp_forge_drafter/output_fields.py` (new) | reads a shape and a sample through `output`; the validator's rules for it |
| `drafter/src/webmcp_forge_drafter/{models,output_schemas,id_sources,same_data,prompts,repair}.py`, `validate/api.py` | use it |
| `publish/src/webmcp_forge_publish/dashboard.py` | the table |
| `explorer/src/webmcp_forge_explorer/replay.py`, `drift/src/webmcp_forge_drift/{check,try_run}.py` | the checks |

---

### Task 1: The contract

**Files:**
- Modify: `schema/webmcp_forge_schema/manifest.schema.json`, `drafter/src/webmcp_forge_drafter/models.py`, `schema/README.md`
- Test: `schema/tests/test_scan_result_schema.py`, `drafter/tests/test_models.py`

**Interfaces:**
- Produces: `action["output"] = {"from"?: str, "fields": {new_name: path}}`; pydantic `OutputFields` with `from_` (alias `from`, uses `_ALIASED`) and `fields`; `ApiCallAction.output: OutputFields | None = None`.

- [ ] **Step 1: Write the failing tests**

```python
OUTPUT = {"from": "data.shows", "fields": {"show_id": "id", "date": "schedule.date"}}

@pytest.mark.parametrize("output", [OUTPUT, {"fields": {"name": "title"}}])
def test_output_fields_are_accepted(output): ...      # tools[1]["action"]["output"] = output -> no errors

@pytest.mark.parametrize("output", [
    {}, {"fields": {}}, {"fields": {"Bad Name": "id"}}, {"fields": {"a" * 65: "id"}}, {"fields": {"id": "a..b"}},
    {"fields": {"id": 3}}, {"fields": {f"f{i}": "id" for i in range(41)}}, {"from": "", "fields": {"id": "id"}},
    {"fields": {"id": "id"}, "extra": 1}])
def test_bad_output_fields_are_rejected(output): ...  # validate_doc gives an error
```

In `test_models.py`: `test_round_trip_with_output_fields` (same form as `test_round_trip_with_navigate_to`; the JSON key stays `from`), and a test that `ScanResult.model_validate` raises `ValidationError` for the same bad list.

- [ ] **Step 2:** Run `uv run pytest schema/tests/test_scan_result_schema.py drafter/tests/test_models.py -q`. Expected: the new tests FAIL.
- [ ] **Step 3:** Add `$defs/output_fields` (`additionalProperties: false`, `propertyNames` for the new name, `$ref` to `json_path` for each value) and the pydantic mirror.
- [ ] **Step 4:** Run the command of step 2 again. Expected: PASS.
- [ ] **Step 5:** Add "Output fields" to `schema/README.md`: the example of the spec, the table of cases, and "an old runtime ignores it".
- [ ] **Step 6:** Commit: `Schema: an api_call can say which fields to return (#4)`.

---

### Task 2: The runtime

**Files:**
- Modify: the five loader parts above, `../loader/webmcp-forge-loader.js` (built), `loader-tests/README.md`
- Create: `loader-tests/tests/test_output_fields.py` (browser)

**Interfaces:**
- Consumes: `action.output` (Task 1).
- Produces: the answer key `missing_fields: string[]`. In the loader: `valueAt(value, path)` in `07-auth.js` (`undefined` = not there, `null` = the path ends at or goes through `null`; `jsonAt` uses it) and `pickFields(result, output, seen)` in `06-site-text.js`, which changes `result` in place.

- [ ] **Step 1: Write the failing tests.** Import `api_tool`, `call_tool`, `manifest` from `test_loader`. The tool is `GET /api/shows` with the `output` of the spec.

| Test | Answer of the site | Assertion |
|---|---|---|
| `test_only_the_picked_fields_come_back` | the example of the spec | `result == {"ok": True, "status": 200, "source": "site", "untrusted": True, "data": [{"show_id": 5001, "name": "Sample band", "date": "2027-01-04"}]}` |
| `test_no_from_and_one_object` | `{"phone": "1", "x": 2}`, `fields {"phone": "phone"}` | `data == {"phone": "1"}` |
| `test_a_field_that_some_items_lack` | two items, one without `title` | the name is only in the other item; no `missing_fields` |
| `test_a_field_that_no_item_has` | `title` renamed to `heading` | `missing_fields == ["name"]`; the other fields are there |
| `test_null_is_not_missing` | `"schedule": null` | `date` is `None`; no `missing_fields` |
| `test_an_empty_list`, `test_from_is_null` | `[]`; `"shows": null` | `data == []`; `data is None`; no `missing_fields` |
| `test_from_finds_nothing` | `{"other": 1}`; `{"data": {"shows": "x"}}` | `data is None`; `missing_fields == ["show_id", "name", "date"]` |
| `test_html_becomes_text` | `"<p>Rock &amp; roll</p><!-- x -->"`, `"a < b"`, a picked list `["<b>x</b>"]` | `"Rock & roll"`, `"a < b"`, `["x"]` |
| `test_a_tag_split_by_a_hidden_character` | `"<\u200bp>Hi</p>"` | `"Hi"` |
| `test_a_masked_value_stays_masked_under_a_new_name` | `{"db_password": "hunter22"}`, `fields {"code": "db_password"}` | `data == {"code": "[secret]"}` |
| `test_a_secret_that_the_markup_hid` | `"<p>Bearer&nbsp;abc12345678</p>"` as `title` | `"Bearer [secret]"` |
| `test_items_that_are_not_objects` | `[null, "x", {"id": 1}]` | `data == [{}, {}, {"show_id": 1}]` |
| `test_built_in_names_are_not_fields` | `{"id": 1}`, paths `constructor`, `__proto__` | both in `missing_fields` |
| `test_error_web_page_and_cut_answers_stay` | HTTP 404 JSON; an HTML page; JSON of more than 100,000 characters | equal to the answer of the same tool without `output` |
| `test_the_answer_is_less_than_half` | 100 invented shows, each with an `img`, `internal_code` and `"<p></p>"` text of 100 characters | `len(json.dumps(picked)) < len(json.dumps(full)) / 2` |

`call_tool` checks each answer against `outputSchema`. The existing suites prove that a manifest without `output` does not change.

- [ ] **Step 2:** Run `uv run pytest loader-tests/tests/test_output_fields.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement.** In `runApiCall`, after `asPageText`: call `pickFields` only when `output` is an object, `res.ok` is true, and `result` has no `truncated` and no `web_page`. `result.data` is already masked there. A string goes through `cleanPageText(visible(text), seen)` only when `visible(text)` matches `/<!--|<\/?[a-z][^<>]*>/i` (`[^<>]` keeps the time linear). Walk a picked list or object to `MAX_SHAPE_DEPTH`. Add `missing_fields` (array of strings) to `outputSchema`. Set `LOADER_VERSION` to `1.2.0`.
- [ ] **Step 4:** Run `uv run webmcp-forge-publish build-loader`, then `node --check ../loader/webmcp-forge-loader.js`, then step 2 again and `uv run pytest loader-tests -m "not browser" -q`. Expected: PASS, and the size is in the budget.
- [ ] **Step 5:** Run the loader's browser suite in 4 parts at the same time (Task 7 has the command form). Expected: PASS.
- [ ] **Step 6:** Update `loader-tests/README.md`: the answer, `outputSchema`, the order "mask, then pick", the limits (link addresses, common entities), the test table.
- [ ] **Step 7:** Commit: `Loader: return only the picked fields, as plain text (#4)`.

---

### Task 3: Read shapes and samples through `output`

**Files:**
- Create: `drafter/src/webmcp_forge_drafter/output_fields.py`, `drafter/tests/test_output_fields.py`
- Modify: `output_schemas.py`, `id_sources.py`, `same_data.py`, `validate/api.py` (only `answer_shapes`), `drafter/README.md`
- Test: also `test_output_schemas.py`, `test_id_sources.py`, `test_same_data.py`

**Interfaces:**
- Consumes: `action["output"]` (Task 1).
- Produces, in `output_fields.py` (it must not import `validate`, which imports it):
  - `shape_at(shape: dict, path: str) -> dict | None`: the shape at a dotted path. It goes into `anyOf`/`oneOf` branches, and into `items` only for a numeric key.
  - `picked_shape(shape: dict, output: dict) -> dict | None`: the shape of the picked answer with the new names; `None` when `from` is not a list of objects or an object there.
  - `kept_sample(sample: str, action: dict) -> str`: the saved sample as the tool returns it, as JSON text. The same text when there is no `output`; `""` when it can not be read.
- Produces, in `validate/api.py`: `answer_shapes(request, site_map, families) -> list[dict]`: the raw 2xx shapes of this very call. It is the loop that `fill_output_schemas` has now, moved.

- [ ] **Step 1: Write the failing tests**

```python
SHAPE = {"type": "object", "properties": {"data": {"type": "object", "properties": {"shows": {"type": "array", "items": {
    "type": "object", "properties": {"id": {"type": "integer"}, "title": {"type": "string"},
    "venue": {"type": "object", "properties": {"id": {"type": "integer"}}}}}}}}}}
ACTION = {"type": "api_call", "output": {"from": "data.shows", "fields": {"show_id": "id"}}}

def test_shape_at():
    assert shape_at(SHAPE, "data.shows.0.venue.id") == {"type": "integer"}
    assert shape_at(SHAPE, "data.shows.id") is None and shape_at(SHAPE, "data.gone") is None

def test_a_cut_sample_keeps_only_the_picked_place():
    full = '{"data": {"shows": [{"id": 4100, "venue": {"id": 77}}, {"id": 4200, "venue": {"id": 88}}]}}'
    for cut in (full, full[:-3], full[:-12]):
        assert json.loads(kept_sample(cut, ACTION)) == [{"show_id": 4100}, {"show_id": 4200}]
    assert kept_sample("not json", ACTION) == ""
    assert kept_sample("not json", {"type": "api_call"}) == "not json"
```

  - `test_output_schemas.py`: the output schema of that tool is `{"type": ["array", "null"], "items": {"type": ["object", "null"], "properties": {"show_id": {"type": ["number", "null"]}}}}`.
  - `test_id_sources.py`: `list_events` with `output {"from": "result.show", "fields": {"show_id": "eventId"}}` gives "Use the show_id from list_events"; with only `{"name": "eventName"}` it is not a source.
  - `test_same_data.py`: `get_show` that picks one field is no longer named in a hint for `get_show_seat_price`.

- [ ] **Step 2:** Run the four test files. Expected: the new tests FAIL.
- [ ] **Step 3: Implement.** For a cut sample, go through the text once, keep the stack of open brackets, and remember the last place where a value was complete. Cut there, close the open brackets, then parse. Do not keep a half value. `id_sources._answer_keys` and `same_data._answers` read `kept_sample(...)`; `fill_output_schemas` uses `loose(picked_shape(...))` when there is an `output`.
- [ ] **Step 4:** Run the four test files again. Expected: PASS.
- [ ] **Step 5:** Update the `output_schemas.py`, `id_sources.py` and `same_data.py` sections of `drafter/README.md`, and add `output_fields.py`.
- [ ] **Step 6:** Commit: `Drafter: output schema, id hints and same-data hints use the picked fields (#4)`.

---

### Task 4: The validator and the prompt

**Files:**
- Modify: `output_fields.py`, `validate/api.py`, `prompts.py`, `repair.py` (`HINTS`), `drafter/README.md`
- Test: `drafter/tests/test_output_fields.py`, `test_status_fields.py`, `test_prompt_sections.py`

**Interfaces:**
- Consumes: `answer_shapes`, `shape_at`, `picked_shape`, `kept_sample` (Task 3).
- Produces: `output_errors(name: str, action: dict, shapes: list[dict], is_read: bool) -> list[str]` in `output_fields.py`. `api_call_errors` calls it with `is_read = method == "GET" or read_post_call(req, *site_read_posts(site_map))`.

- [ ] **Step 1: Write the failing tests.** One case for each rule, with the start of the message:

| Case | Message |
|---|---|
| a POST that is not a listed read | `X: only a read tool can have output` |
| no 2xx JSON shape | `X: output needs a saved JSON answer` |
| `from` is not there, or is a text | `X: output.from data.gone is not a list or an object in the saved answer` |
| a field is not there | `X: output field price (cost) is not in the saved answer` |
| the same, and the object has `more_properties` or `summarized` | the message also says `the saved shape keeps 40 keys and 6 levels` |
| a path through a list with no index | `X: output field d (dates.day) goes through a list` |
| new name or path key `api_key`, `password`, `sessionid`, `set-cookie` | `X: output field ... looks like a secret` |

  Also: a listed read POST passes; a field in only one of two shapes passes; `next_token` and `sessions` pass.
  A parity test reads `../loader/src/05-secrets.js` and asserts that `SECRET_KEYS` and `SECRET_KEY_ENDS` there equal the Python copies (as `schema/tests/test_extract_attributes.py` does).
  `test_status_fields.py`: with `output {"from": "result.show", "fields": {"tickets_sold": "seatsSold"}}` the description must name `tickets_sold`; with only `{"name": "eventName"}` the error is `X: its answer has status or count fields (seatsSold, seatsSoldLimit); add one to output.fields`.
  `test_prompt_sections.py`: `API_RULES` has `"fields": {"show_id": "id"`.

- [ ] **Step 2:** Run the three files. Expected: the new tests FAIL.
- [ ] **Step 3: Implement** the rules. Add this text to `API_RULES`:

```text
- output: a read tool with a JSON answer returns only the fields that you pick. Without output the agent gets
  the site's whole answer, with internal names and HTML. Example:
  "output": {"from": "data.shows", "fields": {"show_id": "id", "name": "title", "date": "schedule.date"}}
  from is the path to the list (or the one object); leave it out when the answer itself is that. Each entry of
  fields is a clear new name in snake_case, and the path from the item. Use only keys of the answer's
  inferred_schema, and prefer keys that are in `required` (each item has them). Keep every id that another tool
  takes, and every status or count field (sold, stock, capacity); name the new names in the description. Leave
  out image files, internal codes and layout text. A write tool has no output.
```

  Add to `HINTS` in `repair.py`: `"the answer has no field": the site does not send that field. Correct its path in output, or remove it.`
- [ ] **Step 4:** Run `uv run pytest drafter -q`. Expected: PASS.
- [ ] **Step 5:** Update the validator rules and the prompt section of `drafter/README.md`. Run `uv run webmcp-forge-draft prompt schema/examples/site-map.restful-booker.json` and check that the new rule is in the text. This proves agent mode too, so `SKILL.md` does not change.
- [ ] **Step 6:** Commit: `Drafter: the model picks output fields and the validator checks them (#4)`.

---

### Task 5: The review page

**Files:**
- Modify: `publish/src/webmcp_forge_publish/dashboard.py` (`_action`), `publish/README.md`
- Test: `publish/tests/test_review.py`

- [ ] **Step 1: Write the failing test** `test_the_page_shows_the_fields_that_a_tool_returns`: give `search_rooms` an `output` with `from` `rooms` and `fields {"room_id": "roomid"}`. The page has `Returns only these fields of`, `<code>rooms</code>`, `room_id` and `roomid`. A path with `<b>` comes back escaped. A tool without `output` has no such line.
- [ ] **Step 2:** Run `uv run pytest publish/tests/test_review.py -q`. Expected: FAIL.
- [ ] **Step 3:** Add the table with the `pairs` class and `_code`, as for a form. The headings are `New name` and `Site field`.
- [ ] **Step 4:** Run step 2 again. Expected: PASS.
- [ ] **Step 5:** Update `publish/README.md` and commit: `Review page: show the picked fields (#4)`.

---

### Task 6: Replay, drift and try

**Files:**
- Modify: `explorer/src/webmcp_forge_explorer/replay.py` (`api_check`), `drift/src/webmcp_forge_drift/check.py` (`_call_read`), `drift/src/webmcp_forge_drift/try_run.py` (`short_answer`), `explorer/README.md`, `drift/README.md`
- Test: `explorer/tests/test_tool_checks_browser.py`, `drift/tests/test_drift_check.py`, `drift/tests/test_try_units.py`, `drift/tests/test_drift_browser.py`

**Interfaces:**
- Consumes: `missing_fields` and `truncated` in the answer (Task 2).

- [ ] **Step 1: Write the failing tests**
  - `replay`: a tool on `/api/menu` that picks `gone` fails with `the call with {} got an answer that has no field dish (gone)`. A tool on `/api/events` that picks only a new constant key `kind` of the test site passes, because the full answers differ. A tool on `/api/same` that picks `all` still fails with `got the same answer`.
  - `drift` (unit): `missing_fields: ["date"]` gives `BROKEN` and `GET /api/menu answered, but it has no field date (schedule.date): did the site rename it?`. A cut answer of a tool with `output` gives `BROKEN` and `is too large to pick fields from`. A cut answer of a tool without `output` stays `OK`.
  - `drift` (browser): a site that renames a field gives exit code 1, through the real loader.
  - `try`: `short_answer({"ok": True, "status": 200, "missing_fields": ["date"], "data": []}) == (False, "error: the answer has no field date (HTTP 200)")`.
- [ ] **Step 2:** Run the four files. Expected: the new tests FAIL.
- [ ] **Step 3: Implement.** In `api_check`, move the loop that makes the calls into an inner function that takes the tool. When both picked answers are equal and the tool has `output`, call it once more with a copy of the tool without `output`, and compare those answers.
- [ ] **Step 4:** Run the four files again. Expected: PASS.
- [ ] **Step 5:** Update the two READMEs. Include the known limit: a small answer in which no item has an optional field is reported as broken.
- [ ] **Step 6:** Commit: `Replay, drift and try: report a picked field that is gone (#4)`.

---

### Task 7: The whole check

**Files:** Modify `README.md` (packages) only if its flow text is no longer true.

- [ ] **Step 1: Fast tests in 4 parts at the same time.** The parts do not share files. Expected: 4 lines with `exit 0`, about 5,180 tests plus the new ones.

```bash
T=$(mktemp -d); i=0
for part in "drafter" "explorer schema run" "scanner" "publish drift loader-tests wrapper-tests repo-tests"; do
  i=$((i+1)); (uv run --no-sync pytest $part -m "not browser" -q -p no:cacheprovider > "$T/$i.log" 2>&1; echo "$part: exit $? $(tail -1 "$T/$i.log")") &
done; wait
```

- [ ] **Step 2: Browser tests in 4 parts at the same time**, in the background, with the same command form and `-m browser`: `loader-tests`, `scanner`, `explorer`, `publish drift`. If a test fails, run that test again alone before you call it a failure: a full computer can make a timeout test fail.
- [ ] **Step 3:** Run `node --check ../loader/webmcp-forge-loader.js` and `uv run webmcp-forge-publish build-loader --check`. Expected: exit 0 for each.
- [ ] **Step 4:** Ask Codex for a review of the branch with the `codex-review` skill (`--model gpt-6.1-sol --effort high`). Check each finding against the code. Tell the user what you accepted and what you rejected.
- [ ] **Step 5:** Ask the user for a real ticket site and its permission file. Then scan, draft, replay, and compare the length of the list tool's answer with and without `output`. The goal is less than half. Without a site, report this goal as not checked.
