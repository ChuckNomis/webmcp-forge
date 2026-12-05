"""The crawl's options (`CrawlOptions`) and its result (`CrawlResult`).
"""

from __future__ import annotations

from dataclasses import dataclass, field


from .login import Login


# Trying other options (branch_out): the defaults of CrawlOptions.branch_lists (driving lists or
# dates per form) and branch_options (options per list, the first one included).
_BRANCH_LISTS = 3
_BRANCH_OPTIONS = 5


@dataclass
class CrawlOptions:
    max_pages: int = 50
    max_depth: int = 3
    max_actions_per_page: int = 20
    # Pause before every page after the first, so a site that rate-limits (Shopify) is not hit in a burst.
    page_delay_ms: int = 500
    allow_mutations: bool = False
    settle_timeout_ms: int = 5000
    # Most a page may take to draw itself (see `_Crawler.wait_drawn`, #331).
    drawn_timeout_ms: int = 15000
    # Click irreversible BUTTONS (Place order, Pay) with every write refused by the guard, only to
    # record the request the page tries to make (it is marked `not_sent`). Off by default.
    dry_run_irreversible: bool = False
    # Safe mode only (#367): press a `mutating` plain button with every write refused and the page put
    # back after (a dry press), to see what it does. Its refused writes are kept as `not_sent`. Off by default.
    dry_press: bool = False
    # #459: press log-in, get-code and sign-up controls and send their forms with fake values while
    # EVERY request they cause is refused (GET too) and kept as `not_sent`. Never a log-out. Off by default.
    dry_auth: bool = False
    # After a form was accepted, submit it ONCE more with a one-character text to make the site say
    # its minimum length (the rejection is recorded). Needs allow_mutations. A form the scan does
    # not send (mutating without allow_mutations; irreversible with dry_run_irreversible) gets the
    # same short text as a dry run instead (`dry_probe`, nothing sent). Off by default.
    probe_limits: bool = False
    # When a submitted form is rejected (400 or 422) and the answer names exactly one of its
    # fields, send it ONCE more with another value for that field from a fixed list per type
    # (`retry.RETRY_VALUES`). Needs allow_mutations. Off by default.
    retry_rejected: bool = False
    # Fill a form, look at it again, fill what the page added (options of a select, a field that
    # appeared), and repeat until nothing changes. Also done, with every write refused and without
    # submitting, for forms the scan does not submit (Book now, or without allow_mutations). Off by default.
    fill_dependent: bool = False
    # With fill_dependent: after the fill, try the other options of at most `branch_lists` lists
    # (or dates) per form, and at most `branch_options` options of each, the first one included.
    branch_lists: int = _BRANCH_LISTS
    branch_options: int = _BRANCH_OPTIONS
    # Log in once before the crawl with this username and password (see login.py). None: no login,
    # and pages behind a login stay unseen.
    login: Login | None = None
    # Paths from the site record (webmcp_forge_schema.permission): never visited and never requested,
    # also everything below them.
    never_touch: tuple[str, ...] = ()
    # POST paths the site record names as reads (#339): let through in read scope, also to another
    # host of the site, and recorded as any read.
    read_posts: tuple[str, ...] = ()
    # Visit pages the robots.txt `User-agent: *` rules refuse (#387). The CLI allows it only with a
    # permission file (the owner's sign-off).
    ignore_robots: bool = False
    # Rescans (#56, rescan.py). inspect_only: only look. No form is submitted (not even a GET
    # form), no dry run or probe, no action clicked, and every write is refused, the page's own
    # start-up POST too. With fill_dependent a form is still filled to read its lists (writes refused).
    inspect_only: bool = False
    # Rescans: the selector of the one form to touch. Every other form is left alone, and no action
    # is clicked.
    only_form: str | None = None


@dataclass
class CrawlResult:
    pages: list[dict] = field(default_factory=list)
    forms: list[dict] = field(default_factory=list)
    actions: list[dict] = field(default_factory=list)
    requests: list[dict] = field(default_factory=list)
    bundle_endpoints: list[dict] = field(default_factory=list)
    bundle_routes: list[dict] = field(default_factory=list)
    bundle_templates: list[dict] = field(default_factory=list)
    # The WebMCP tools the site registers itself (#320): name, description, input_schema, page_id.
    # None when no page could be read (the browser has a modelContext of its own): not "none seen".
    site_tools: list[dict] | None = field(default_factory=list)
    not_explored: list[dict] = field(default_factory=list)
    # One {"from", "name", "page_id"} per CSRF token source seen on a page (names only);
    # sitemap.build_site_map merges them into `csrf_sources`.
    csrf_sightings: list[dict] = field(default_factory=list)
    # Which secret headers the requests sent and where the page got each value (names only);
    # built by the recorder's AuthTracker when the crawl ends. See authfacts.py.
    auth_facts: list[dict] = field(default_factory=list)
    # True when the scan logged in and the login ended during the scan: the crawl stopped early.
    login_lost: bool = False
