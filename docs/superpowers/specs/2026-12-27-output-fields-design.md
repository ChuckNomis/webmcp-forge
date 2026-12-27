# Output fields: design

Issue: https://github.com/ChuckNomis/webmcp-forge/issues/4

A read tool returns only the useful fields of an answer, with clear names and no HTML.

## Example

The site answers (more than 40,000 characters for the full list):

```json
{"data": {"shows": [{"id": 5001, "title": "<p>Sample band</p>", "img": "a.jpg", "schedule": {"date": "2027-01-04"}}]}}
```

The manifest says which fields to keep:

```json
"action": {
  "type": "api_call",
  "request": { "method": "GET", "path": "/api/shows" },
  "output": {
    "from": "data.shows",
    "fields": { "show_id": "id", "name": "title", "date": "schedule.date" }
  }
}
```

The agent gets:

```json
{"ok": true, "status": 200, "source": "site", "untrusted": true,
 "data": [{"show_id": 5001, "name": "Sample band", "date": "2027-01-04"}]}
```

## Goals

- The list tool of a real ticket site returns less than half of today's characters.
- A manifest without `output` gives the same answers as before.
- The masks for secrets and the `untrusted` mark stay.
- `drift` reports a field that the site renamed.

## Not included

- Calculated values. The tool returns `tickets_total` and `tickets_sold`, not `sold_out`.
- Filters for a list that the site always returns whole.
- Other tool types (`declarative_form`, `dom_simulation`, `bridge_call`).
- New names inside a nested list or object. A field can point to one, but its inner names stay the site's names.

The first two need their own tickets.

## Approaches

| Way | Good | Bad |
|---|---|---|
| **A. Flat list: new name -> path (picked by the user)** | Easy to read, check and review | No new names inside a nested list |
| B. A template with the shape of the new answer | New names at all levels | More runtime code; harder for the model |
| C. A query language (JMESPath) | Can calculate and filter | A new dependency in the runtime; hard to review |

The user also picked what a missing field does: leave it out and name it in `missing_fields`. The other choices were
`null` (the agent can read it as "no price") and the full answer (the long text and the HTML come back).

## Schema

`api_call` gets an optional `output`:

- `from` (optional): a dotted path (`json_path`, which exists) to a list or an object. Without it, the answer itself.
- `fields` (required): 1 to 40 entries. The key is the new name (`^[a-z][a-z0-9_]*$`, 64 characters maximum). The
  value is a `json_path` from the item.

The pydantic mirror in `drafter/models.py` gets the same rule. `schema_version` does not change. An old runtime ignores
`output` and returns the full answer.

## Runtime

The step is in `08-api-call.js`, after the masks and before the answer goes back.

1. **Mask first, then pick.** `scrubShapes` hides a value because of its key (`db_password`). A new name would hide that
   reason, so the pick must read only the masked data.
2. **When it runs:** the answer is successful (`res.ok`), it is not a web page, and it was not cut. All other answers
   stay as today. An answer of more than 100,000 characters is still cut and not picked.
3. **Pick:** `from` gives a list or an object. A list gives a list with one new object for each item. An object gives
   one new object. The path reader uses own properties only. It is the walk of `jsonAt` (`07-auth.js`), moved to a
   shared function.
4. **HTML to text:** each picked string that has an HTML tag or comment goes through `cleanPageText`. This also applies
   to strings inside a picked list or object. `cleanPageText` masks the secrets again after it decodes the text. A
   string with no tag does not change, so `a < b` stays.
5. **`missing_fields`:** a list of new names, next to `ok` and `status`, outside `data`. The names come from the manifest,
   not from the site.

| Case | Result |
|---|---|
| Some items do not have the field | The field is left out of those items. No report. |
| No item of a non-empty list has it, or the one object does not have it | The name is in `missing_fields` |
| The value, or an object on its path, is `null` | The field is `null`. Not missing. |
| The list is empty | `data` is `[]`. No report. |
| `from` finds `null` | `data` is `null`. No report. |
| `from` finds nothing, or a text or a number | `data` is `null`, and `missing_fields` has all names |

`outputSchema` (`14-tool.js`) gets `missing_fields`.

## Drafter

- The prompt tells the model to write `output` for a read tool with a JSON answer. It must keep each id that another
  tool needs, and the status and count fields. It must prefer fields that all items have. `finish` (agent mode) uses the
  same prompt and model classes.
- `output_schemas.py` writes `output_schema` from the picked fields: the saved shape, read through each path, with
  today's `loose` rules.
- Three parts read the site's key names today. They must use the picked fields and their new names:
  - `id_sources.py`: "Use the show_id from list_shows", never a field that the tool does not return.
  - `_status_field_errors` (`validate/api.py`): the description must name the new name.
  - `same_data.py`: a value that the tool drops does not count as data that it returns.

## Validator

It refuses an `output` when:

- the tool is not a read: a GET, or a POST that the permission file lists in `read_posts`;
- no saved answer of this call has a JSON shape;
- `from` or a field path is not in the saved shape;
- a field path goes through a list without an index;
- a new name, or a key on a path, looks like a secret.

It reads the saved *shape* (`inferred_schema.response`), because `response_sample` stops at 2,000 characters. The shape
keeps 40 keys for each object and 6 levels. A field after these limits can not be picked. The error message says so.

## Review page, replay, drift and try

- **Review page:** a table "new name <- site field" in the action of the tool.
- **`replay`:** a check fails when `missing_fields` is present, or when the answer was cut. Two inputs can give equal
  picked fields although the full answers differ. In that case the replay calls the two inputs again without `output`
  and compares the full answers.
- **`drift`:** a tool with `missing_fields`, or with a cut answer, is `broken`. The reason names the fields and their
  site paths.
- **`try`:** the report shows the new answer. A tool with `missing_fields` fails.

## Tests

- **Loader (browser):** each row of the table above; HTML to text; a masked value stays masked under a new name; error,
  web-page and cut answers do not change; a manifest without `output` gives the same answer as before.
- **Loader size check:** an invented list of shows gives less than half of the characters.
- **Fast tests:** schema, each validator rule, `output_schema`, the three name changes, and the review table.
- **`replay`, `drift`, `try`:** a renamed site field fails each one.
- **By hand:** a scan of a real ticket site for the "less than half" goal. The user must name the site and give
  permission. No real name goes in this repo.

The READMEs of the schema, drafter, publisher, explorer (`replay`), drift check and loader tests change in the same
commit as the code. The loader is built again with `build-loader`.

## Known limits

- A field that is missing from all items of one small answer is reported, although the site did not rename it.
- HTML to text drops link addresses. It also decodes only the common entities of `pageText`.
- The private testbed loads this repo. Its scorer can need a change for the new `output` key. Not checked.
