"""The CSRF token name rule, shared by the scanner and the drafter.

The scanner records WHERE a site keeps its CSRF token (a cookie, a `<meta name>` or a hidden
`<input name>`) by name only, never the value; the agent uses the same rule to read that token
at call time. It lives here so both sides agree on which names count.
"""
from __future__ import annotations

import re

# Django `csrfmiddlewaretoken`, Rails `authenticity_token`, ASP.NET `__RequestVerificationToken`,
# Angular/Axios `XSRF-TOKEN`, Laravel `_token` (only as the whole name: `my_token` is not CSRF).
CSRF_NAME: re.Pattern[str] = re.compile(
    r"csrf|xsrf|authenticity_token|__requestverificationtoken|^_token$", re.IGNORECASE
)
