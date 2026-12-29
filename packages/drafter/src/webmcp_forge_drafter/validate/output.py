"""Rules for the `output` of an `api_call` (#4): only a read tool, only fields that the scan saw, never a secret."""
from __future__ import annotations

import json
import unicodedata
from typing import Any

from ..output_fields import branches, is_index, item_shapes, shape_at
from .common import _PAGING_WORDS, _SECRET_WORDS, _key_words, _names

# The keys whose value the loader hides (loader/src/05-secrets.js; a test keeps the two the same): such a field, or a
# new name like that, would reach the agent only as "[secret]".
SECRET_KEYS = {"passwd", "passphrase", "apikey", "xapikey", "apitoken", "accesstoken", "refreshtoken", "idtoken",
               "authtoken", "xauthtoken", "sessionid", "sessid", "phpsessid", "jsessionid", "sessiontoken", "privatekey",
               "authorization", "proxyauthorization"}
SECRET_KEY_ENDS = ("password", "secret", "secretkey", "secretaccesskey", "cookie", "cookies")


def _is_secret(key: str) -> bool:
    key = "".join(c for c in key if unicodedata.category(c) != "Cf" and c not in "\u3164\uffa0")   # the loader removes them
    plain = key.lower().replace("-", "").replace("_", "")
    if plain in SECRET_KEYS or plain.endswith(SECRET_KEY_ENDS):
        return True
    words = set(_key_words(key)) - {""}
    return bool(words & _SECRET_WORDS) and not (words & _PAGING_WORDS and words - _PAGING_WORDS == {"token"})


def _through_a_list(items: list[dict[str, Any]], path: str) -> bool:
    keys = path.split(".")
    return any(not is_index(key) and "items" in branch
               for item in items for i, key in enumerate(keys) if i
               for branch in branches(shape_at(item, ".".join(keys[:i]))))


# #6: the words of page numbers and counts. Not "next" or "cursor": the next call needs that value.
_PAGE_NUMBER_WORDS = {"page", "pages", "limit", "per", "size", "offset", "total", "count", "number", "current", "last",
                      "items", "results", "has", "is", "more"}


def _whole_list_errors(name: str, output: dict[str, Any], items: list[dict[str, Any]],
                       shapes: list[dict[str, Any]]) -> list[str]:
    """#6: {"shows": "items", "page": "page"} keeps every field of each show; `from` can pick them."""
    lists = [(new, path) for new, path in output["fields"].items()
             if any("properties" in b for i in items for s in branches(shape_at(i, path)) for b in branches(s.get("items")))]
    if len(lists) != 1:
        return []
    [(new, path)] = lists
    for other in set(output["fields"].values()) - {path}:
        inner = [b for i in items for b in branches(shape_at(i, other))]   # {"page": {"nextCursor": ...}} is not a number
        if set(_key_words(other.rsplit(".", 1)[-1])) - _PAGE_NUMBER_WORDS or any("properties" in b or "items" in b for b in inner):
            return []
    source = f"{output['from']}.{path}" if "from" in output else path
    if not any(in_list for s in shapes for _, in_list in item_shapes(s, {"from": source})):
        return []   # a list in each item of a list: `from` can not name it
    return [f"{name}: output field {new} ({path}) is a whole list, so each item keeps all its fields and the site's "
            f'names: use "from": "{source}" and pick the fields of one item (leave the page numbers out, and say in '
            "the description that an empty list means there are no more pages)"]


def left_out_list_errors(name: str, action: dict[str, Any], shapes: list[dict[str, Any]], review_notes: list[str]) -> list[str]:
    """#4: `from` names one list, and the answer has another list of objects next to it. Example: a comparison answers
    {"items": [name, price], "rows": [each specification]}; a tool with "from": "items" lost every specification.
    A review note that names the tool and the list says that leaving it out is meant (filters, a menu)."""
    parent, _, key = str((action.get("output") or {}).get("from") or "").rpartition(".")
    if not key or is_index(key):
        return []
    beside = [b for s in shapes for b in branches(shape_at(s, parent) if parent else s)]
    lists = {k for b in beside for k, s in (b.get("properties") or {}).items()
             if any(i.get("properties") for x in branches(s) for i in branches(x.get("items")))}
    if key not in lists:
        return []
    whole = "at " + parent if parent else "of the whole answer (leave from out)"
    return [f"{name}: output reads only the list {key}, and the answer also has the list {other} next to it, so the agent never "
            f'gets it: read both {whole}, for example "fields": {{"{key}": "{key}", "{other}": "{other}"}}, or add a review '
            f"note that names {name} and {other} and says why a visitor does not need it"
            for other in sorted(lists - {key}) if not _is_secret(other)
            and not any(_names(name, note) and _names(other, note) for note in review_notes)]


def output_errors(name: str, action: dict[str, Any], shapes: list[dict[str, Any]], is_read: bool) -> list[str]:
    """`shapes`: the recorded shapes of this call's 2xx answers; a field must be in one of them."""
    output = action.get("output")
    if not output:
        return []
    if not is_read:
        return [f"{name}: only a read tool can have output (a GET, or a POST that the owner lists in read_posts): remove it"]
    if not shapes:
        return [f"{name}: output needs a saved JSON answer of this call, and the scan has none: remove output"]
    if any(_is_secret(k) for k in output.get("from", "").split(".")):
        return [f"{name}: output.from {output['from']} looks like a secret: remove output"]
    items = [item for s in shapes for item, _ in item_shapes(s, output)]
    if not items:
        what = (f"output.from {output['from']} is not a list or an object in the saved answer" if "from" in output
                else "the saved answer itself is not a list or an object")
        return [f"{name}: {what} (with known keys): correct output.from, or remove output"]
    errors = []
    text = json.dumps(items)
    short = '"more_properties"' in text or '"summarized"' in text
    for new, path in output["fields"].items():
        where = f"{name}: output field {new} ({path})"
        if any(_is_secret(k) for k in (new, *path.split("."))):
            errors.append(f"{where} looks like a secret: leave it out")
        elif "html" in new.split("_"):
            errors.append(f"{where}: the tool returns plain text, so leave html out of the new name")
        elif any(shape_at(i, path) is not None for i in items):
            continue
        elif _through_a_list(items, path):
            errors.append(f"{where} goes through a list: pick the list itself, or one place in it (key.0.key)")
        else:
            why = "; the saved shape keeps 40 keys and 6 levels, so a field after that can not be picked" if short else ""
            errors.append(f"{where} is not in the saved answer: use a key of its inferred_schema{why}")
    return errors + _whole_list_errors(name, output, items, shapes)
