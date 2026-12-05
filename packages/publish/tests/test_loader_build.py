"""`webmcp-forge-publish build-loader` (#719): the loader's source is in `loader/src/`, and the file that goes to the CDN is
built from it with no comment-only lines.

Short story. The loader was 67.8 KB gzipped on 2026-12-01, and a fifth of its lines were comments that every visitor
with WebMCP downloaded on every page. The comments stay in `loader/src/`; the build joins the parts in name order,
drops the lines that are only a comment, and writes `loader/webmcp-forge-loader.js`, the one file every other part uses.
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from webmcp_forge_publish import loader_build
from webmcp_forge_publish.cli import main
from webmcp_forge_publish.paths import find_repo_root

HEADER = loader_build.HEADER


def parts(tmp_path: Path, **files: str) -> Path:
    """A source folder with these parts (name -> text)."""
    src = tmp_path / "src"
    src.mkdir()
    for name, text in files.items():
        (src / name).write_bytes(text.encode())
    return src


def test_comment_only_lines_go_and_code_stays():
    text = ('(() => {\n'
            '  // a comment line\n'
            '  const a = 1;   // a comment after code stays\n'
            '\n'
            '    // an indented comment line\n'
            '  const url = "https://example.com/x";\n'
            '})();\n')

    assert loader_build.build_text([text]) == (HEADER + '(() => {\n  const a = 1;   // a comment after code stays\n\n'
                                               '  const url = "https://example.com/x";\n})();\n')


def test_the_parts_are_joined_in_name_order(tmp_path):
    src = parts(tmp_path, **{"01-b.js": "b();\n", "00-a.js": "a();\n// gone\n", "notes.md": "not a part\n"})

    assert loader_build.build(src) == (HEADER + "a();\nb();\n").encode()


def test_the_built_file_says_where_its_source_is():
    assert HEADER.startswith("// ") and "loader/src/" in HEADER and "build-loader" in HEADER and HEADER.endswith("\n")


@pytest.mark.parametrize("files, why", [
    ({}, "no source part"),
    ({"00-a.js": "a();\r\nb();\r\n"}, "CRLF"),
    ({"00-a.js": "a();"}, "does not end with a line end"),
    ({"00-a.js": "const t = `two\n// lines`;\n"}, "template"),
    ({"00-a.js": "/* a block comment\n// over lines */\n"}, "block comment"),
    ({"00-a.js": 'const s = "a \\\n// b";\n'}, "backslash"),
], ids=["no parts", "windows line ends", "no last line end", "multi-line template", "multi-line block comment",
        "string over lines"])
def test_a_source_the_build_cannot_strip_safely_is_refused(tmp_path, files, why):
    src = parts(tmp_path, **files)

    with pytest.raises(ValueError, match=why):
        loader_build.build(src)


def test_a_refusal_names_the_part_and_the_line(tmp_path):
    src = parts(tmp_path, **{"00-a.js": "a();\nconst t = `x\n"})

    with pytest.raises(ValueError, match=r"00-a\.js:2"):
        loader_build.build(src)


def test_a_backtick_in_a_comment_line_or_in_the_known_regex_is_not_a_template():
    text = ("// one ` backtick in a comment line\n"
            "const HEADER_NAME = /^[A-Za-z0-9!#$&'*+.^_`|~-]+$/;\n")

    assert loader_build.build_text([text]) == HEADER + "const HEADER_NAME = /^[A-Za-z0-9!#$&'*+.^_`|~-]+$/;\n"


@pytest.mark.parametrize("text, why", [
    ('const prefix = "`"; const t = `first\n// keep me\nlast`;\n', "template"),
    ("const t = `a ${\n// keep me\n1}`;\n", "template"),
    ("const t = `a \\`${1}\n// keep me\n`;\n", "template"),
    ("const a = 1; /*/\n// */ console.log(a);\n/* harmless */\n", "block comment"),
    ("let x = 0;\n// comment\u2028x = 1;\n", "U\\+2028"),
    ("let x = 0;\n// comment\u2029x = 1;\n", "U\\+2029"),
    ("const r = /a\n", "regular expression"),
    ('const s = "a\n', "not closed"),
    ("const t = `a${`b\n", "template"),
], ids=["backtick in a string first", "a ${ part over lines", "an escaped backtick", "overlapping /*/", "U+2028",
        "U+2029", "an open regular expression", "an open string", "a template in a ${ part"])
def test_what_only_a_reader_of_javascript_sees_is_refused(text, why):
    """#719 review (Codex): each of these hides a comment line inside text, and counting backticks or looking for */
    on a line did not see it."""
    with pytest.raises(ValueError, match=why):
        loader_build.build_text([text])


@pytest.mark.parametrize("before", ["(4)", "[4][0]", "x++", "4", "o.return", "of", "{}", "'4'", "`4`", "/4/", "1.",
                                    ".5", "1e-5", "0x1E", "o?.return"],
                         ids=["a )", "a ]", "x++", "a number", "a property named return", "a name of", "a }", "a string",
                         "a template", "a regular expression", "a number with a dot at its end", "a number with a dot "
                         "first", "an exponent", "a hex number", "optional chaining"])
def test_a_slash_after_a_value_is_division_so_a_template_after_it_is_seen(before):
    """Read as a regular expression, `/ 2, t = `x /` would hide the backtick: the two lines after it would read as
    comment lines and be removed, and the build would pass. Read as division (as JavaScript does), the template string
    that goes on over the line end is seen and refused. (In JavaScript the last line ends the template string.)"""
    text = f"let x = 4, of = 4; const o = {{ return: 4 }}; const a = {before} / 2, t = `x / ${{1}}\n// keep me\n// `\n"

    with pytest.raises(ValueError, match="template"):
        loader_build.build_text([text])


@pytest.mark.parametrize("text, why", [
    ("class C { #return = 4; f() { const a = this.#return / 2, t = `x /\n// keep me\n// `; } }\n", "template"),
    ("const r = /[[]/, t = `x ]/\n// keep me\n// `;\n", "template"),
    ("#!/usr/bin/env node\nconsole.log(1);\n", "#!"),
], ids=["a private name like a keyword", "a [ inside a class", "a #! line"])
def test_the_cases_of_the_second_review_are_refused(text, why):
    """#719 review round 2 (Codex, and the same kind of hole looked for by hand): a private name `#return` is a name;
    a `[` inside a class is a plain character, so the class and the expression end where JavaScript ends them (a
    reader that counted nested classes would hide the backtick after it); a `#!` line is no longer first after the
    header."""
    with pytest.raises(ValueError, match=why):
        loader_build.build_text([text])


# Valid sources with comment lines next to the shapes that look like strings or comments: each builds, and node
# prints the same before and after the build
SAME_IN_NODE = {
    "a backtick in a regular expression": "const r = /`/;\n// gone\nconsole.log(r.test('`'));\n",
    "/* in a string": 'const u = "https://example.com/*";\n// gone\nconsole.log(u);\n',
    "a backtick in a comment after code": "const a = 1; // a ` here\n// gone\nconsole.log(a);\n",
    "// in a string and in a template": 'const a = "x // y", b = `p // q`;\n// gone\nconsole.log(a, b);\n',
    "nested templates": "const n = 2;\nconst t = `${n === 1 ? 'one' : `${n} two`} three`;\n// gone\nconsole.log(t);\n",
    "an object in a ${ part": "const t = `${JSON.stringify({ a: { b: 1 } })}`;\n// gone\nconsole.log(t);\n",
    "a slash in a class": "const s = 'a/b\\\\c'.split(/[/\\\\]/);\n// gone\nconsole.log(s.length);\n",
    "division after a value": "let x = 6;\nconst a = (x) / 2 / 1, b = x++ / 3, c = [x][0] / 7;\n// gone\nconsole.log(a, b, c);\n",
    "a regex after return": "function f(s) { return /^a/.test(s); }\n  // gone\nconsole.log(f('ab'));\n",
    "a property named like a keyword": "const o = { return: 8 };\nconst q = o.return / 2 / 1;\n// gone\nconsole.log(q);\n",
}


@pytest.mark.parametrize("text", SAME_IN_NODE.values(), ids=SAME_IN_NODE.keys())
def test_a_valid_source_builds_and_does_the_same_in_node(text):
    built = loader_build.build_text([text])
    assert "// gone" not in built

    if shutil.which("node") is None:
        pytest.skip("node is not installed")
    run = [subprocess.run(["node", "-e", code], capture_output=True, text=True, encoding="utf-8", timeout=60)
           for code in (text, built)]
    assert run[0].returncode == 0, run[0].stderr
    assert (run[1].returncode, run[1].stdout) == (0, run[0].stdout)


def test_a_missing_source_folder_is_bad_input(tmp_path):
    with pytest.raises(ValueError, match="source folder"):
        loader_build.build(tmp_path / "nope")


# --- the command ------------------------------------------------------------------------------------------------------

def build_loader(src: Path, out: Path, *extra: str) -> int:
    return main(["build-loader", "--src", str(src), "--out", str(out), *extra])


def test_the_command_writes_the_built_file_and_says_its_size(tmp_path, capsys):
    src = parts(tmp_path, **{"00-a.js": "// gone\na();\n"})
    out = tmp_path / "webmcp-forge-loader.js"

    assert build_loader(src, out) == 0

    assert out.read_bytes() == (HEADER + "a();\n").encode()
    said = capsys.readouterr().out
    assert "wrote" in said and "gzipped" in said and "1 part" in said


def test_a_second_build_changes_nothing(tmp_path, capsys):
    src = parts(tmp_path, **{"00-a.js": "a();\n"})
    out = tmp_path / "webmcp-forge-loader.js"
    build_loader(src, out)
    capsys.readouterr()

    assert build_loader(src, out) == 0

    assert "up to date" in capsys.readouterr().out


def test_check_passes_for_a_fresh_build_and_writes_nothing(tmp_path, capsys):
    src = parts(tmp_path, **{"00-a.js": "a();\n"})
    out = tmp_path / "webmcp-forge-loader.js"
    build_loader(src, out)
    before = out.stat().st_mtime_ns

    assert build_loader(src, out, "--check") == 0

    assert out.stat().st_mtime_ns == before
    assert "up to date" in capsys.readouterr().out


@pytest.mark.parametrize("built", [None, "a();\n", (HEADER + "a(); b();\n")], ids=["missing", "no header", "changed by hand"])
def test_check_fails_when_the_built_file_is_not_the_build_of_the_source(tmp_path, capsys, built):
    src = parts(tmp_path, **{"00-a.js": "a();\n"})
    out = tmp_path / "webmcp-forge-loader.js"
    if built is not None:
        out.write_bytes(built.encode())

    assert build_loader(src, out, "--check") == 1

    err = capsys.readouterr().err
    assert "not the build of" in err and "webmcp-forge-publish build-loader" in err
    assert out.exists() == (built is not None)            # --check writes nothing


def test_a_source_the_build_refuses_is_bad_input_for_the_command(tmp_path, capsys):
    src = parts(tmp_path, **{"00-a.js": "const t = `x\n"})

    assert build_loader(src, tmp_path / "webmcp-forge-loader.js") == 2

    assert "template" in capsys.readouterr().err


def test_the_repos_loader_is_the_build_of_its_source():
    """The guard for the real files: a change to loader/src/ that was not built, or a change made by hand to
    loader/webmcp-forge-loader.js, fails here, in the fast tests."""
    root = find_repo_root()
    if root is None:
        pytest.skip("not inside the repo")

    built = loader_build.build(root / "loader" / "src")

    assert (root / "loader" / "webmcp-forge-loader.js").read_bytes() == built, (
        "loader/webmcp-forge-loader.js is not the build of loader/src/: run `uv run webmcp-forge-publish build-loader` "
        "(change the files in loader/src/, never the built file)")
