"""The loader's risk words: the shared ones must match, and the money words must pick the right words.

The scanner, the validator and the loader all decide "this cannot be undone" from the same verbs. The
loader is JavaScript and cannot import them, so it keeps a copy; the first two tests fail when the copy
drifts. The money words (pay, buy, ... and their Hebrew words, #134) are the loader's own: the last
tests run them through the loader's real `riskyWord` in `node`, on a table of words that must ask and
words that must not. Not browser tests, so they run in the fast suite too (the table is skipped when
`node` is not installed).
"""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from webmcp_forge_schema.get_verbs import IRREVERSIBLE_STEMS, IRREVERSIBLE_VERBS

LOADER = Path(__file__).resolve().parents[3] / "loader" / "webmcp-forge-loader.js"
# The part of the loader that decides: the word lists, the pattern and `riskyWord` (no page needed)
FIRST_LINE = "const RISK_VERBS"
LAST_LINE = "function readable(text)"      # a code line: the built loader has no comment-only lines (#719)


def _js_list(name: str) -> tuple[str, ...]:
    text = LOADER.read_bytes().decode("utf-8")
    found = re.search(rf"const {name} = (\[[^\]]*\]);", text)
    assert found, f"webmcp-forge-loader.js has no `const {name} = [...]`"
    return tuple(json.loads(found.group(1)))


def test_the_loaders_risk_verbs_are_the_shared_ones():
    assert _js_list("RISK_VERBS") == IRREVERSIBLE_VERBS, (
        "RISK_VERBS in webmcp-forge-loader.js differs from IRREVERSIBLE_VERBS in webmcp_forge_schema/get_verbs.py"
    )


def test_the_loaders_hebrew_stems_are_the_shared_ones():
    assert _js_list("RISK_STEMS") == IRREVERSIBLE_STEMS, (
        "RISK_STEMS in webmcp-forge-loader.js differs from IRREVERSIBLE_STEMS in webmcp_forge_schema/get_verbs.py"
    )


# ---- the loader's own money words, through the loader's real JavaScript ----

def test_the_loaders_own_money_lists_do_not_repeat_the_shared_words():
    own = set(_js_list("MONEY_WORDS")) | set(_js_list("MONEY_STEMS"))
    assert own.isdisjoint(IRREVERSIBLE_VERBS + IRREVERSIBLE_STEMS), (
        "a word is in the shared list (get_verbs.py) and in the loader's own money list"
    )


# Text -> the word the question quotes (`it says "..."`): the first risk word in the text, with its prefix
ASKS = {
    # buy / purchase: the noun, the infinitive, "buy!" to one person and to many
    "רכישה": "רכישה", "לרכישה": "לרכישה", "ברכישה": "ברכישה", "רכישות": "רכישות",
    "לרכישת כרטיסים": "לרכישת", "קניית כרטיסים": "קניית",
    "לרכוש": "לרכוש", "ולרכוש": "ולרכוש", "רכשו עכשיו": "רכשו",
    "קנה": "קנה", "קנה עכשיו": "קנה", "קנו עכשיו": "קנו",
    "לקנות": "לקנות", "ולקנות כרטיס": "ולקנות",
    "קנייה": "קנייה", "לקנייה": "לקנייה", "קניה": "קניה", "קניה באתר": "קניה",
    # pay: the noun, in instalments, the infinitive, "pay!" to one person and to many
    "תשלום": "תשלום", "לתשלום": "לתשלום", "המשך לתשלום": "לתשלום", "מתשלום": "מתשלום",
    "תשלומים": "תשלומים", "בתשלומים": "בתשלומים",
    "לשלם": "לשלם", "ולשלם": "ולשלם", "שלם": "שלם", "שלם עכשיו": "שלם", "שלמו": "שלמו",
    # "and pay!", "and buy!": the one prefix the short words may carry
    "בחר ושלם": "ושלם", "בחרו ושלמו": "ושלמו", "וקנה": "וקנה", "וקנו עכשיו": "וקנו",
    # with vowel marks (niqqud): read without them, quoted without them
    "תַּשְׁלוּם": "תשלום", "לִרְכּוֹשׁ": "לרכוש", "שַׁלֵּם": "שלם",
    # in other text, with punctuation, in an address, in a name
    "לרכישה!": "לרכישה", "לתשלום >>": "לתשלום", "(לרכישה)": "לרכישה", "Continue / לתשלום": "לתשלום",
    "/api/order/7/תשלום": "תשלום", "pay_לרכישה": "pay",
    # the English money words and the shared verbs still ask
    "Pay now": "pay", "Buy tickets": "buy", "Checkout": "checkout", "check out": "check out",
    "refund": "refund", "cancelOrder": "cancel",
    # (the quote of a Hebrew delete or cancel stem is the whole word too: "מחיקת", not "מחיק")
    "מחק הכל": "מחק", "ביטול הזמנה": "ביטול", "מחיקת חשבון": "מחיקת", "לביטול ההזמנה": "לביטול",
}
QUIET = [
    # shalom (hello, peace) is not shalem (pay)
    "שלום", "שלום רב", "לשלום", "בשלום", "ושלום", "ירושלים", "שָׁלוֹם",
    # whole, perfect, complete, perfection, his perfection, Solomon, "to perfection"
    "מושלם", "השלם פרטים", "השלמה", "השלמת פרטים", "שלמות", "שלמותו", "שלמה", "לשלמות",
    # looking around a shop is not buying: cart, continue shopping, mall, add to cart, shipping, price, sale
    "סל קניות", "עגלת קניות", "המשך קניות", "קניות", "קניון", "הוסף לסל", "משלוח", "משלוחים", "מחיר", "מבצע",
    # look-alikes of the buy words: property, home insurance, car, component, train, centre, conspiracy, mall
    "רכוש", "ביטוח רכוש", "רכב", "רכיב", "רכבת", "מרכז", "קנוניה", "קניון",
    # ordinary words
    "חיפוש", "תפריט", "שליחה", "הבא", "הרשמה", "פרטים",
    # English: whole words only, as before
    "Payment methods", "Buyer guide", "Purchased items", "payroll", "search",
    # the shared Hebrew stems keep their exceptions: research, by phone, the film
    "מחקר", "בטלפון", "הסרט",
]
# Costs we accept: a word that also means something else, in a place where a person rarely writes it.
# Each one is one extra question that names the word. Change the list on purpose, not by accident.
KNOWN_EXTRA_QUESTIONS = {
    "אמצעי תשלום": "תשלום", "שאלות על תשלומים": "תשלומים",   # "payment methods": Hebrew has no "pay" / "payment" split
    "יום שלם": "שלם", "מחיר שלם": "שלם",                    # "whole" (day, price) is also shalem
    "קנה מידה": "קנה",                                      # "scale" is also kneh
    "הקניית ידע": "הקניית",                                 # "teaching knowledge" starts like kniyyat
    "נזק לרכוש": "לרכוש", "ביטוח לרכוש": "לרכוש",          # "to property" is spelled like "to buy"
    "טיול לקניה": "לקניה",                                  # Kenya is spelled like the short "purchase"
}


def _loader_says(texts: list[str], tmp_path: Path) -> list[str | None]:
    """What the loader's own `riskyWord` makes of each text: the quoted word, or None."""
    source = LOADER.read_bytes().decode("utf-8")
    assert FIRST_LINE in source and LAST_LINE in source, (
        f"webmcp-forge-loader.js lost a marker this test cuts at: {FIRST_LINE!r} or {LAST_LINE!r}"
    )
    code = source[source.index(FIRST_LINE):source.index(LAST_LINE)]
    texts_file = tmp_path / "texts.json"
    texts_file.write_text(json.dumps(texts), encoding="utf-8")
    script = tmp_path / "risk.js"
    script.write_text(
        code + f"\nconst texts = JSON.parse(require('fs').readFileSync({json.dumps(str(texts_file))}, 'utf8'));\n"
        "process.stdout.write(JSON.stringify(texts.map((t) => {\n"
        "  const says = riskyWord([t]);\n"
        "  return says === undefined ? null : (/^it says \"(.*)\"$/s.exec(says)?.[1] ?? says);\n"
        "})));\n",
        encoding="utf-8",
    )
    done = subprocess.run(["node", str(script)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert done.returncode == 0, (
        "node could not run the part of webmcp-forge-loader.js between the two markers (does riskyWord use "
        f"something defined outside it?):\n{done.stderr}"
    )
    return json.loads(done.stdout)


needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")


@needs_node
def test_a_money_word_asks_and_the_question_quotes_it(tmp_path):
    got = dict(zip(ASKS, _loader_says(list(ASKS), tmp_path), strict=True))
    assert {text: word for text, word in got.items() if word != ASKS[text]} == {}


@needs_node
def test_words_that_are_not_about_money_ask_nothing(tmp_path):
    got = dict(zip(QUIET, _loader_says(QUIET, tmp_path), strict=True))
    assert {text: word for text, word in got.items() if word is not None} == {}


@needs_node
def test_the_words_that_ask_once_too_often_are_the_ones_we_chose(tmp_path):
    got = dict(zip(KNOWN_EXTRA_QUESTIONS, _loader_says(list(KNOWN_EXTRA_QUESTIONS), tmp_path), strict=True))
    assert got == KNOWN_EXTRA_QUESTIONS


@needs_node
def test_a_very_long_word_does_not_make_a_very_long_quote(tmp_path):
    """The question is shown to the person: the quoted word must not push "Allow?" out of view."""
    texts = ["לרכישה" + "א" * 5000, "מחק" + "ב" * 5000, "תשלום-" + "ג" * 5000]
    quotes = _loader_says(texts, tmp_path)
    # prefix and stem (ל + רכיש, מחק) and at most 15 more letters; a word that ends (תשלום-) is quoted whole
    assert [len(q) for q in quotes] == [5 + 15, 3 + 15, 5], quotes
