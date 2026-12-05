"""The scanner's own sessionStorage keys (guard.py) must be the keys that dry_run.py leaves out of a snapshot and keeps on
restore. A rename that changes one side only lets a restore delete the dry-run flag before the real page loads."""
import re

from webmcp_forge_scanner import dry_run, guard

KEYS = set(re.findall(r"__webmcp_forge_[a-z]+", guard.__doc__ or "") +
           re.findall(r"""["'](__[a-z_]+)["']""", open(guard.__file__, encoding="utf-8").read()))


def test_every_reserved_key_is_skipped_by_the_snapshot_and_kept_by_restore():
    prefixes = re.findall(r"""startsWith\(["'](__[^"']+)["']\)""", open(dry_run.__file__, encoding="utf-8").read())
    assert len(prefixes) == 3 and len(set(prefixes)) == 1
    assert {"__webmcp_forge_dry", "__webmcp_forge_blocked"} <= KEYS
    assert all(key.startswith(prefixes[0]) for key in KEYS)
