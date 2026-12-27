"""State-changing-by-GET verb rules, shared by the scanner and the agent's validator.

A GET is supposed to only read, but some sites log you out or delete things on a plain GET
(`/logout`, `/cart/delete?id=3`). The scanner uses these rules to never follow such a link; the
webmcp-forge-draft's validator uses the same rules so a GET tool on such a path needs approval
(or, for logout, is skipped). They live here so both sides agree.
"""
from __future__ import annotations

import re
from typing import Literal

_HE_PREFIX = "[והבלמכש]{0,2}"  # attached ו ה ב ל מ כ ש


def _verbs(latin: tuple[str, ...], hebrew_stems: tuple[str, ...]) -> re.Pattern[str]:
    """Latin verbs match as whole words; Hebrew verbs match as stems (optional
    attached prefix letters, any ending: התנתק -> התנתקות, מחיק -> מחיקת)."""
    words = "|".join(re.escape(w).replace(r"\ ", " ?") for w in latin)
    stems = "|".join(hebrew_stems)
    return re.compile(rf"(?<!\w)(?:(?:{words})(?!\w)|{_HE_PREFIX}(?:{stems}))")


_GET_AUTH = _verbs(("log out", "log off", "sign out", "sign off"), ("התנתק", "ניתוק"))
# The loader keeps a copy of these two lists (RISK_VERBS, RISK_STEMS in webmcp-forge-loader.js) to decide
# when to ask the person itself; loader-tests/tests/test_risk_words.py keeps them the same.
IRREVERSIBLE_VERBS = ("delete", "remove", "cancel", "unsubscribe", "deactivate", "destroy", "close account")
# stems; lookaheads keep common unrelated words out: מחקר (research),
# בטלפון (by phone), הסרט (the film)
IRREVERSIBLE_STEMS = ("מחק(?!ר)", "מחוק", "מחיק", "ביטול", "בטל(?!פ)", "הסר(?!ט)")
_GET_IRREVERSIBLE = _verbs(IRREVERSIBLE_VERBS, IRREVERSIBLE_STEMS)
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")


def get_verb_risk(text: str) -> Literal["auth", "irreversible"] | None:
    """`auth` for a logout verb, `irreversible` for a delete/cancel verb, else None.

    `text` is a link's text or a URL path (camelCase is split, punctuation is a space):
    `/logout` -> auth, `/cart/remove-item` -> irreversible, `/about` -> None.
    """
    words = " ".join(re.sub(r"[\W_]+", " ", _CAMEL.sub(" ", text)).casefold().split())
    if _GET_AUTH.search(words):
        return "auth"
    if _GET_IRREVERSIBLE.search(words):
        return "irreversible"
    return None
