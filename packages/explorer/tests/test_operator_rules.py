"""--rule and --never-send: the operator's rules reach the agent (plan and briefing), and the CLI checks them."""
from webmcp_forge_explorer.briefing import build_briefing
from webmcp_forge_explorer.cli import _parser, main


def _state():
    return {"identity": {}, "tasks": [], "flows": [], "notes": []}


def test_the_briefing_lists_rules_and_never_send_paths_and_never_cuts_them():
    task = {"id": "t1", "goal": "x", "start_url": "https://shop.test/"}
    text = build_briefing(_state(), task, max_chars=10, rules=("Never send a newsletter form",),
                          never_send=("/contact", "/account"))
    assert "Rules from the person running this scan" in text
    assert "- Never send a newsletter form" in text
    assert "/contact, /account" in text


def test_no_rules_no_section():
    task = {"id": "t1", "goal": "x", "start_url": "https://shop.test/"}
    assert "Rules from the person" not in build_briefing(_state(), task)


def test_the_cli_reads_the_options():
    args = _parser().parse_args(["https://shop.test/", "--site-id", "s", "--never-send", "/contact",
                                 "--never-send", "/account", "--rule", "  never   send a form "])
    assert args.never_send == ["/contact", "/account"] and args.rule == ["never send a form"]


def test_bad_values_are_bad_input(capsys):
    assert main(["https://shop.test/", "--site-id", "s", "--never-send", "contact"]) == 2
    assert main(["https://shop.test/", "--site-id", "s", "--never-send", "/c?x=1"]) == 2
    assert main(["https://shop.test/", "--site-id", "s", "--rule", " "]) == 2
    assert main(["https://shop.test/", "--site-id", "s", *sum((["--rule", f"r{i}"] for i in range(11)), [])]) == 2
