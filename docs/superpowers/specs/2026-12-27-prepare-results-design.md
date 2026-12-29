# Results of a prepare tool, clear input names and no status tool: design

Issue: https://github.com/ChuckNomis/webmcp-forge/issues/3 (the part that PR #7 left open)

## Example

`prepare_ticket_order(quantity: "2")` selects 2 tickets and presses "Continue". Today the agent gets
`{"ok": true, "steps": 2}`. With this change it gets:

```json
{"ok": true, "steps": 2, "source": "site", "untrusted": true,
 "data": {"page_changes": ["Total: 290", "Customer details", "Full name"]}}
```

When the page refuses a phone number:

```json
{"ok": true, "steps": 3, "note": "the steps ran, but the page shows an error: see data.page_errors",
 "source": "site", "untrusted": true,
 "data": {"page_errors": ["The phone number is not valid"]}}
```

## Approaches

1. **The runtime reads what changed on the page (chosen by the owner).** It finds prices, next steps and errors on
   every site, with no new exploration. The result can hold noise, such as a moving banner.
2. The explorer records the price and the next step. The result is clean, but each site needs a new exploration. The
   explorer can not record an error that did not appear during its run.
3. Both. This is the most work.

## The result (runtime)

- It applies to a `dom_simulation` that has a `fill`, `select`, `click` or `open` step and no `extract` step. All other
  tools answer as before. An old manifest gets the new result too, because the manifest does not change.
- `page_changes`: the visible lines that were not on the page before the first step, in page order.
- `page_errors`: for each field that the tool filled or chose and that is not valid, the browser's message, or the
  text that `aria-errormessage` or `aria-describedby` names when the field has `aria-invalid="true"`. Also each new
  line in a `role="alert"` element. A line in `page_errors` is not in `page_changes` too.
- `ok` means only that the steps ran. When there are `page_errors`, `note` says so, next to `ok`.
- The site's words stay in `data`, because only `data` gets the mark `untrusted`. The tools also get
  `untrustedContentHint`. The masks for secrets apply as for every answer.
- Not read: text that a person can not see, scripts, form controls and boxes that a person types in.
- Limits: 40 lines, 300 characters for each line. `truncated: true` tells that lines were left out.
- An empty list is left out. With no change and no error, the answer is the same as today.

## The wait (runtime)

- After a last acting step that is a click or an open: at most 10 seconds (`changeWaitMs`, an option of the page).
- After a last acting step that is a fill or a select: at most 1.5 seconds (`SETTLE_MS`).
- The wait ends when the text changed and then stayed the same for 0.5 seconds. A page that says only "Loading" or has
  a visible `aria-busy="true"` element is not ready.
- The wait never makes a call fail: it stops before the time limit of the call (15 seconds). A cancel still cancels.
- When the click loads a new page, the tool answers at once, as today. Without this rule the agent gets no answer.

## The draft (drafter)

- **Names:** code gives a path input a clear name (`show_history_id`), and the model may rename it. The validator refuses
  only an id name that is a code with no vowel (`kxid`, `kx_id`) and asks for a name such as `show_id`. The first idea,
  to refuse each name that ends in `id` with no `_`, also refused names that code itself made.
- **Page numbers:** code changes a page number or page size in the query to an optional whole number, when each
  recorded value has only digits.
- **Status tool:** the validator refuses a GET tool with no inputs whose path says only "site status", such as
  `/api/status/check`. The draft names it in `skipped`. `/api/orders/status` is not refused: it reads an order.
- The prompt says the same three rules, so that a repair round is rare.

## Not included

- A tool for the customer form after "Continue". The description says that the person fills it.
- New steps in the manifest, and a change in the explorer.
- An error that the page shows only with a color or a class. Its text is in `page_changes`.

## To check on the real site

- The past-shows list must work with no page number. Checked on 2026-12-28: it works with no inputs, with only the page
  number, and with both.
- The noise in `page_changes`. When a moving part of the page fills the list, decide on a filter with the owner.

## Done when

- Tests cover each rule. The READMEs of the drafter and the loader tests are up to date.
- A new draft of the same site has clear id names, optional page numbers and no status tool.
- Each `prepare_...` tool that changes the page returns more than `ok` and the number of steps.
