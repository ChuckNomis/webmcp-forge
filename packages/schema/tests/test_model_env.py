"""The model error names an old .env name that is still set (#594), and never reads its value."""
from webmcp_forge_schema.model_env import with_old_names


def test_no_old_name_leaves_the_message_as_it_is():
    assert with_old_names("model id required (--model or WEBMCP_FORGE_MODEL)", {}) == "model id required (--model or WEBMCP_FORGE_MODEL)"


def test_each_old_name_that_is_set_is_named_with_its_new_name():
    env = {"MANIFEST_CREATOR_MODEL": "secret-model", "TOOL_CREATOR_PROVIDER": "openai", "OTHER": "x"}
    text = with_old_names("model id required (--model or WEBMCP_FORGE_MODEL)", env)
    assert text == ("model id required (--model or WEBMCP_FORGE_MODEL); your environment has MANIFEST_CREATOR_MODEL, the old "
                    "name: rename it to WEBMCP_FORGE_MODEL; your environment has TOOL_CREATOR_PROVIDER, the old name: rename it "
                    "to WEBMCP_FORGE_PROVIDER (packages/README.md)")
    assert "secret-model" not in text
