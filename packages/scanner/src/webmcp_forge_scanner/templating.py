"""Path templating lives in webmcp_forge_schema so the agent's validator uses the exact same rules."""

from webmcp_forge_schema.templating import dedupe_key, path_template, split_query

__all__ = ["dedupe_key", "path_template", "split_query"]
