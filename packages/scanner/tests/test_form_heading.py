"""#608: a form gets the heading above it, and a field with no unique CSS gets one inside its form.

tickets.example.com: on a sold-out show the waitlist form has a "no account / existing customer" radio,
email, password and a ticket-quantity select with no name. Its field ids say login
(wait-login-email, wait-login-password), but the heading above it says waitlist.
"""
import pytest

from webmcp_forge_scanner.extract import IdAllocator, extract_page

WAITLIST = (
    '<main><h2>נורית בגלריה</h2><p>הכרטיסים אזלו.</p>'
    '<div><h3>רשימת המתנה לנורית בגלריה</h3><div><form>'
    '<input type="radio" name="group1" id="wait-radio-new" value="0"><label for="wait-radio-new">ללא משתמש רשום</label>'
    '<input type="radio" name="group1" id="wait-radio-old" value="1"><label for="wait-radio-old">לקוח קיים</label>'
    '<input type="email" id="wait-login-email" name="wait-login-email" required>'
    '<input type="password" id="wait-login-password" name="wait-login-password">'
    '<select><option value="0">כמות כרטיסים</option><option value="1">1</option><option value="2">2</option></select>'
    '<button type="submit">התחבר</button></form></div></div></main>')


@pytest.mark.browser
def test_a_waitlist_form_is_not_a_login_form(page):
    page.set_content(WAITLIST)
    form, = extract_page(page, IdAllocator()).forms
    assert form["heading"] == "רשימת המתנה לנורית בגלריה"
    assert form["kind_hint"] == "unknown"
    assert form["risk"] == "auth"  # it still has a password field: a tool on it is consequential


@pytest.mark.browser
def test_a_field_with_no_unique_css_gets_one_inside_its_form(page):
    page.set_content(WAITLIST)
    form, = extract_page(page, IdAllocator()).forms
    select = next(f for f in form["fields"] if f["type"] == "select")
    assert select["css_selector"] == 'form:has(#wait-radio-new) select'
    assert page.locator(select["css_selector"]).count() == 1


@pytest.mark.parametrize("html, heading", [
    ('<h2>התחברות</h2><form><input name="user"><input type="password" name="pw"><button>כניסה</button></form>',
     "התחברות"),
    ('<form><input name="user"><input type="password" name="pw"><button>Log in</button></form>', ""),
    ('<h2>Our shows</h2><form><fieldset><legend>Sign in to your account</legend><input name="user">'
     '<input type="password" name="pw"></fieldset><button>Go</button></form>', "Sign in to your account"),
    ('<h2>My account</h2><form><input name="user"><input type="password" name="pw"><button>Go</button></form>',
     "My account"),
    ('<h2>Welcome back</h2><form><input name="user"><input type="password" name="pw"><button>Go</button></form>',
     "Welcome back"),                                    # a heading with no log-in word is no proof
    ('<h2>רשימת המתנה</h2><form><input name="user"><input type="password" name="pw"><button>Go</button></form>',
     "רשימת המתנה"),                                     # no option for people with no account
])
@pytest.mark.browser
def test_a_login_form_stays_a_login_form(page, html, heading):
    page.set_content(html)
    form, = extract_page(page, IdAllocator()).forms
    assert form["kind_hint"] == "login"
    assert form.get("heading", "") == heading


@pytest.mark.parametrize("html, heading", [
    ('<h2>Log in</h2><form><h3 hidden>Promotions</h3><input name="user"><input type="password" name="pw"></form>',
     "Log in"),                                         # a hidden heading is not read
    ('<h2>Join the waitlist</h2><form><input name="email"><h3>My account</h3><input type="password" name="pw">'
     '</form>', "Join the waitlist"),                  # a heading after the first field is part of the form
])
@pytest.mark.browser
def test_the_heading_is_one_a_person_reads_before_the_form(page, html, heading):
    page.set_content(html)
    form, = extract_page(page, IdAllocator()).forms
    assert form["heading"] == heading


@pytest.mark.browser
def test_a_field_read_again_gets_its_scoped_selector_again(page):
    """live_fields (the fill loop's reading) makes the same scoped selector, from the page as it is now."""
    from webmcp_forge_scanner.extract import live_fields
    page.set_content(WAITLIST)
    fields, _ = live_fields(page, page.locator("form"))
    assert next(f for f in fields if f["type"] == "select")["css_selector"] == 'form:has(#wait-radio-new) select'


@pytest.mark.parametrize("html, kind", [
    ('<form><select name="mode"><option>Guest checkout</option><option>Create account</option></select>'
     '<input name="email"><input type="password" name="pw"><button>Continue</button></form>', "unknown"),
    ('<form><input type="radio" name="m" id="a" value="old"><label for="a">משתמש קיים</label>'
     '<input type="radio" name="m" id="b" value="new"><label for="b">למשתמש חדש</label>'
     '<input name="email"><input type="password" name="pw"><button>המשך</button></form>', "login"),
])
@pytest.mark.browser
def test_only_a_no_account_option_makes_a_password_form_not_a_login(page, html, kind):
    """Option labels equal to their values still count; 'new user' is a sign-up, not a guest."""
    page.set_content(html)
    form, = extract_page(page, IdAllocator()).forms
    assert form["kind_hint"] == kind


@pytest.mark.browser
def test_the_second_list_of_a_form_gets_a_selector_by_its_name(page):
    """The contact form of a chain-store site: the branch list is the form's second list, and a popup on the page has one
    of the same name. With no selector no tool could fill it, so the send always failed."""
    page.set_content('<form name="contact"><input name="email" type="email"><select name="subject"><option>Sales</option></select>'
                     '<input type="hidden" name="branch"><select name="branch"><option value="">Choose</option></select><button>Send</button></form>'
                     '<form name="popup"><input name="tel" type="tel"><select name="branch"><option>1</option></select><button>Send</button></form>')
    form = extract_page(page, IdAllocator()).forms[0]
    branch = next(f for f in form["fields"] if f["name"] == "branch" and f["type"] == "select")
    assert branch["css_selector"] == '[name="contact"] select[name="branch"]'
    assert page.locator(branch["css_selector"]).count() == 1


@pytest.mark.browser
def test_a_name_that_looks_like_a_secret_never_becomes_a_selector(page):
    from webmcp_forge_scanner.payloads import looks_secret
    token = "sk_live_AbCdEf1234567890abcd"
    assert looks_secret(token)
    page.set_content('<form name="contact"><input name="email" type="email"><select name="subject"><option>Sales</option></select>'
                     f'<select name="{token}"><option>1</option></select><button>Send</button></form>')
    form = extract_page(page, IdAllocator()).forms[0]
    assert not any(token in (f["css_selector"] or "") for f in form["fields"])
