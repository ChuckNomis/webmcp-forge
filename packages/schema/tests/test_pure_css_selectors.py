import pytest

from webmcp_forge_schema.selectors import is_position_path, is_pure_css


@pytest.mark.parametrize(
    "selector, expected",
    [
        ('[name="email"]', True),
        ("#contact", True),
        ('a[href="/cart"]', True),
        ('button:has([alt="Cart"])', True),
        ('button:has-text("Go")', False),
        ('[name="q"] >> nth=1', False),
        ("html > body:nth-child(2) > div", False),
        ("li:nth-of-type(2)", False),
        ('li:nth-match(2)', False),
    ],
)
def test_is_pure_css(selector, expected):
    assert is_pure_css(selector) is expected


@pytest.mark.parametrize(
    "selector",
    [
        'text="Add to cart"', 'text=Add', 'button:text("Go")', 'button:text-is("Go")',
        'button:text-matches("Go.*")', 'div:has-not-text("x")', 'button:visible', 'div:light',
        'li:nth-last-child(2)', 'li:nth-last-of-type(1)', 'li:nth-child(odd)', 'li:nth-foo(1)',
        'li >> nth=0', 'nth=1', '[name="q"]:nth=2',
        'li:right-of(.a)', 'li:left-of(.a)', 'li:above(.a)', 'li:below(.a)', 'li:near(.a)',
        'css=button', 'xpath=//a', 'id=main', 'role=button', '//a[@href]', '..', '../div',
        'button:Has-Text("Go")', 'BUTTON:VISIBLE',
    ],
)
def test_rejects_playwright_only_forms(selector):
    assert is_pure_css(selector) is False


@pytest.mark.parametrize(
    "selector",
    [
        '[name="q"]', 'a[href="/cart"]', 'button:has([alt="Cart"])', '#contact',
        'input[type="submit"]', '[aria-label="Show text= here"]',
        '[aria-label="Make it :visible"]', "[title='nth=1 :text(x)']", '[data-x="css=a"]',
        '[aria-label="say \\"text=\\" now"]', 'a[href="//example.com/x"]', '[data-id="a >> b"]',
    ],
)
def test_accepts_valid_css_with_odd_values(selector):
    assert is_pure_css(selector) is True


@pytest.mark.parametrize(
    "selector, expected",
    [
        # #530: the explorer's last resort (Springfield run10-dry): only tag names and positions
        ("div > div:nth-of-type(2) > div > div > div > div:nth-of-type(1) > button", True),
        ("section > ul > li:nth-of-type(3) > a", True),
        ("li:nth-of-type(2)", True),
        ("body:nth-child(2)  div > span:nth-child(1)", True),
        ("DIV > BUTTON:NTH-CHILD(2)", True),
        ("ul > li:nth-child(odd)", True),
        ("ul > li:nth-of-type( 2n+1 )", True),
        ("app-rg-option-box-button:nth-of-type(3) > button", True),
        ("li:nth-child(odd):nth-of-type(2)", True),
        ("li:nth-child(-n + 3)", True),
        ("li:nth-child(1 of #checkout)", False),
        ("li:nth-child()", False),
        # a name, a class, an id or an attribute anchors it
        ("button.load-more", False),
        ("#main > div:nth-of-type(2)", False),
        ("div:nth-of-type(2) > button.x", False),
        ('form > button[type="submit"]', False),
        # no position at all
        ("div > button", False),
        ("button", False),
        ("", False),
    ],
)
def test_is_position_path(selector, expected):
    assert is_position_path(selector) is expected


@pytest.mark.parametrize(
    "selector, expected",
    [
        # #690: ">>>" goes into the open shadow root of what the part before it found (the loader, #560)
        ('promo-widget >>> [name="coupon"]', True),
        ("outer-box >>> inner-box >>> form:has([name=deep])", True),
        ("x-box>>>button", True),
        ('[aria-label=">>> next"]', True),                    # inside quotes it is text
        ('x-box >>> [aria-label="a >>> b"]', True),
        # every part must be plain CSS that is not positional
        ("promo-widget >>> ", False),
        (">>> form", False),
        ("a >>> >>> b", False),
        ("x-box >>> li:nth-child(2)", False),
        ('x-box >>> button:has-text("Go")', False),
        ("x-box >>> b >> c", False),
        ("x-box >>>> b", False),                              # a part that starts with ">" is Playwright's chain
        ("html > body > x-box >>> form", False),
        ("x-box >>> html > form", False),
        ("p/* >>> */", False),                                # ">>" in a comment: still refused, as before
    ],
)
def test_is_pure_css_with_shadow_parts(selector, expected):
    assert is_pure_css(selector) is expected


@pytest.mark.parametrize(
    "selector, expected",
    [
        # #690: the scanner's path of an element in a shadow root: the host's path, ">>>", the path inside the root
        ("html > body:nth-child(2) > x-box:nth-child(1) >>> form:nth-child(1) > input:nth-child(2)", True),
        ("x-box >>> form:nth-child(1)", True),
        ("x-box:nth-of-type(2) >>> form", True),
        ("x-box >>> form", False),                            # no position at all
        ('x-box >>> [name="q"]', False),
        ("#main >>> div:nth-child(2)", False),
        ("x-box >>> ", False),
    ],
)
def test_is_position_path_with_shadow_parts(selector, expected):
    assert is_position_path(selector) is expected
