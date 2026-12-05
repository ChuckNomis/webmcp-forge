"""webmcp-forge-explorer: scans a site by using it (see README.md)."""


def step_script_path():
    """Path of step_script.js, the script the recorder injects into every page."""
    from pathlib import Path

    return Path(__file__).with_name("step_script.js")


def read_script_path():
    """Path of read_script.js, the reader read_text runs in an isolated world of the page."""
    from pathlib import Path

    return Path(__file__).with_name("read_script.js")
