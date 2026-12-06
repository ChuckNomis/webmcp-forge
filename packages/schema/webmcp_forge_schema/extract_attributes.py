"""#735: an extract step may name attributes to read with the text (`data-*` or `href`, the schema's rule).
A name that says it may hold a secret is refused here (publish check, drafter validator) and by the loader,
which has the same words in `loader/src/11-dom.js` (a test keeps the two the same)."""
from __future__ import annotations

import re
from typing import Any

SECRET_ATTR = re.compile(r"token|secret|passw|passphrase|credential|csrf|xsrf|nonce|session|sessid|authoriz|apikey|cookie|privatekey|signature|jwt")


def secret_attribute_errors(tool: dict[str, Any]) -> list[str]:
    """One line for each attribute of an extract step of `tool` whose name looks like it holds a secret."""
    action = tool.get("action")
    if not isinstance(action, dict) or action.get("type") != "dom_simulation":
        return []
    return [f"{tool.get('name')}: step {i} reads the attribute {name}, whose name says it may hold a secret; "
            f"read another attribute or remove it"
            for i, st in enumerate(action.get("steps") or [], 1) if isinstance(st, dict)
            for name in st.get("attributes") or []
            if isinstance(name, str) and SECRET_ATTR.search(re.sub(r"[-_.:]", "", name.lower()))]
