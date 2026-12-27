"""A run outside a git checkout (a pip install) stamps nulls; the draft must keep them (the schema requires both keys)."""
from webmcp_forge_drafter.models import CodeStamp


def test_a_null_stamp_keeps_both_keys_when_nones_are_dropped():
    assert CodeStamp(commit=None, dirty=None).model_dump(mode="json", exclude_none=True) == {"commit": None, "dirty": None}
