"""`webmcp-forge-publish upload-loader` (#40, #570): put the loader and its small first file on the CDN as files that never
change, with their integrity hashes.

A fake S3 here, never AWS. The real loader files are not uploaded: each test writes a small loader source with its own
version in `src/`, the loader built from it (#719), and a small first file next to it.
"""
import base64
import hashlib
import re
from pathlib import Path

import pytest
from s3_fakes import FakeBucket

from webmcp_forge_publish import cdn, loader_build
from webmcp_forge_publish.cli import main

BUCKET = "webmcp-forge-test-cdn-123456789012"
CDN_URL = "https://d111.cloudfront.net"
PINNED = "loader/webmcp-forge-loader.v1.2.3.js"
LATEST = "loader/webmcp-forge-loader.js"
STUB_PINNED = "loader/webmcp-forge.v1.2.3.js"
STUB_LATEST = "loader/webmcp-forge.js"
STUB = '(() => {\n  const LOADER_FILE = "webmcp-forge-loader.js";\n  const LOADER_INTEGRITY = "";\n  load();\n})();\n'


def source_text(version: str = "1.2.3", body: str = "console.log(1);") -> bytes:
    """A small loader source, as one part in src/."""
    return f'(() => {{\n  "use strict";\n  // a comment the build removes\n  const LOADER_VERSION = "{version}";\n  {body}\n}})();\n'.encode()


def loader_text(version: str = "1.2.3", body: str = "console.log(1);") -> bytes:
    """The loader built from source_text(): what goes up."""
    return loader_build.build_text([source_text(version, body).decode()]).encode()


def put_loader(path: Path, source: bytes) -> None:
    """Write `source` as the loader's one source part in src/ next to `path`, and the loader built from it at `path`."""
    src = path.parent / "src"
    src.mkdir(exist_ok=True)
    (src / "webmcp-forge-loader.js").write_bytes(source)
    path.write_bytes(loader_build.build(src))


def sri(data: bytes) -> str:
    return "sha384-" + base64.b64encode(hashlib.sha384(data).digest()).decode()


def filled_stub(version: str = "1.2.3", loader: bytes | None = None) -> bytes:
    """The small first file as it must go up: the full loader's versioned name and hash written in."""
    loader = loader_text(version) if loader is None else loader
    return (STUB.replace('"webmcp-forge-loader.js"', f'"webmcp-forge-loader.v{version}.js"')
            .replace('LOADER_INTEGRITY = ""', f'LOADER_INTEGRITY = "{sri(loader)}"').encode())


def tag(key: str, data: bytes) -> str:
    return f'<script async src="{CDN_URL}/{key}" integrity="{sri(data)}" crossorigin="anonymous" data-site-id="YOUR-SITE-ID"></script>'


class NoAws:
    """Stands in for a client in a test that must never reach S3: any call fails the test."""

    def __getattr__(self, name):
        raise AssertionError(f"S3 was called ({name}) but this case must stop before that")


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in ("WEBMCP_FORGE_CDN_BUCKET", "WEBMCP_FORGE_CDN_URL"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def loader(tmp_path):
    path = tmp_path / "webmcp-forge-loader.js"
    put_loader(path, source_text())
    (tmp_path / "webmcp-forge.js").write_bytes(STUB.encode())
    return path


def upload_loader(path, *extra, client=None):
    return main(["upload-loader", "--loader", str(path), "--bucket", BUCKET, "--cdn-url", CDN_URL, *extra], s3_client=client)


def test_both_files_go_up_as_files_that_never_change_and_as_the_newest(loader, capsys):
    bucket = FakeBucket(BUCKET)

    assert upload_loader(loader, client=bucket) == 0

    out = capsys.readouterr().out
    body, stub = loader_text(), filled_stub()
    for key, data in ((PINNED, body), (STUB_PINNED, stub)):
        assert bucket.history[key][-1]["body"] == data
        assert bucket.history[key][-1]["headers"] == {"ContentType": cdn.LOADER_CONTENT_TYPE,
                                                      "CacheControl": "public, max-age=31536000, immutable"}
    for key, data in ((LATEST, body), (STUB_LATEST, stub)):
        assert bucket.history[key][-1]["body"] == data
        assert bucket.history[key][-1]["headers"] == {"ContentType": cdn.LOADER_CONTENT_TYPE, "CacheControl": "public, max-age=300"}
    assert out.index(tag(STUB_PINNED, stub)) < out.index(tag(PINNED, body))     # the small file's tag first (#570)
    assert "Trusted Types" in out and "version 1.2.3" in out


def test_the_small_file_names_the_full_loaders_versioned_file_and_hash(loader):
    bucket = FakeBucket(BUCKET)
    upload_loader(loader, client=bucket)

    stub = bucket.live_body(STUB_PINNED).decode()
    assert 'const LOADER_FILE = "webmcp-forge-loader.v1.2.3.js";' in stub
    assert f'const LOADER_INTEGRITY = "{sri(loader_text())}";' in stub


def test_a_second_run_with_the_same_files_changes_nothing(loader, capsys):
    bucket = FakeBucket(BUCKET)
    upload_loader(loader, client=bucket)
    capsys.readouterr()

    assert upload_loader(loader, client=bucket) == 0

    out = capsys.readouterr().out
    assert all(len(bucket.history[key]) == 1 for key in (PINNED, LATEST, STUB_PINNED, STUB_LATEST))
    assert out.count("Already on the CDN (this exact file, nothing was put)") == 4


def test_an_old_version_number_with_other_content_is_refused_and_nothing_changes(loader, capsys):
    """A pinned tag holds the file's hash: a changed file under the same name would stop the loader on those sites."""
    bucket = FakeBucket(BUCKET)
    upload_loader(loader, client=bucket)
    put_loader(loader, source_text(body="console.log(2);"))      # a change, but the version was not raised
    capsys.readouterr()

    assert upload_loader(loader, client=bucket) == 3

    err = capsys.readouterr().err
    assert "1.2.3" in err and "LOADER_VERSION" in err
    assert "src" in err and "build-loader" in err             # #719: the version is raised in the source, then built
    assert bucket.live_body(PINNED) == loader_text() and bucket.live_body(LATEST) == loader_text()
    assert bucket.live_body(STUB_LATEST) == filled_stub()
    assert all(len(bucket.history[key]) == 1 for key in (PINNED, LATEST, STUB_PINNED, STUB_LATEST))


def test_a_changed_small_file_under_an_old_version_is_refused_and_no_newest_key_changes(loader, capsys):
    bucket = FakeBucket(BUCKET)
    upload_loader(loader, client=bucket)
    loader.with_name("webmcp-forge.js").write_bytes(STUB.replace("load();", "load(); load();").encode())

    assert upload_loader(loader, client=bucket) == 3

    assert bucket.live_body(STUB_PINNED) == filled_stub() and bucket.live_body(STUB_LATEST) == filled_stub()
    assert len(bucket.history[STUB_LATEST]) == 1


def test_a_new_version_goes_up_next_to_the_old_one(loader):
    bucket = FakeBucket(BUCKET)
    upload_loader(loader, client=bucket)
    put_loader(loader, source_text(version="1.2.4", body="console.log(2);"))
    new = loader_text(version="1.2.4", body="console.log(2);")

    assert upload_loader(loader, client=bucket) == 0

    assert bucket.live_body(PINNED) == loader_text() and bucket.live_body(STUB_PINNED) == filled_stub()   # the old ones stay
    assert bucket.live_body("loader/webmcp-forge-loader.v1.2.4.js") == new and bucket.live_body(LATEST) == new
    assert bucket.live_body("loader/webmcp-forge.v1.2.4.js") == filled_stub("1.2.4", new) == bucket.live_body(STUB_LATEST)


def test_a_dry_run_prints_the_names_the_hashes_and_the_tags_and_calls_no_aws(loader, capsys):
    assert upload_loader(loader, "--dry-run", client=NoAws()) == 0

    out = capsys.readouterr().out
    assert all(f"s3://{BUCKET}/{key}" in out for key in (PINNED, LATEST, STUB_PINNED, STUB_LATEST))
    assert tag(STUB_PINNED, filled_stub()) in out and tag(PINNED, loader_text()) in out
    assert "Dry run" in out


@pytest.mark.parametrize("source, why", [
    (source_text(), "CRLF"),
    (b'(() => { console.log(1); })();\n', "LOADER_VERSION"),
    (source_text(version="1.2"), "LOADER_VERSION"),
    (source_text() + b'const LOADER_VERSION = "9.9.9";\n', "LOADER_VERSION"),
], ids=["windows line ends", "no version", "not x.y.z", "two versions"])
def test_a_loader_file_that_cannot_give_one_stable_versioned_file_is_bad_input(tmp_path, capsys, source, why):
    path = tmp_path / "webmcp-forge-loader.js"
    put_loader(path, source)
    if why == "CRLF":
        path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))     # a checkout with Windows line ends
    (tmp_path / "webmcp-forge.js").write_bytes(STUB.encode())

    assert upload_loader(path, client=NoAws()) == 2

    assert why in capsys.readouterr().err


@pytest.mark.parametrize("stub, why", [
    (None, "was not found"),
    (STUB.replace("\n", "\r\n"), "CRLF"),
    (STUB.replace('const LOADER_INTEGRITY = "";', ""), "LOADER_INTEGRITY"),
    (STUB.replace('"webmcp-forge-loader.js"', '"other.js"'), "LOADER_FILE"),
], ids=["missing", "windows line ends", "no hash line", "no file line"])
def test_a_small_first_file_that_cannot_be_filled_in_is_bad_input(tmp_path, capsys, stub, why):
    path = tmp_path / "webmcp-forge-loader.js"
    put_loader(path, source_text())
    if stub is not None:
        (tmp_path / "webmcp-forge.js").write_bytes(stub.encode())

    assert upload_loader(path, client=NoAws()) == 2

    assert why in capsys.readouterr().err


def test_a_loader_changed_by_hand_is_refused_before_any_aws_call(loader, capsys):
    """#719: only the build of loader/src/ goes up. A change made to the built file is lost at the next build, and a
    change to the source that was not built is not what the tests ran."""
    loader.write_bytes(loader.read_bytes().replace(b"console.log(1);", b"console.log(2);"))

    assert upload_loader(loader, "--dry-run", client=NoAws()) == 2

    err = capsys.readouterr().err
    assert "not the build of" in err and "webmcp-forge-publish build-loader" in err


def test_a_loader_with_no_source_folder_next_to_it_is_refused(tmp_path, capsys):
    path = tmp_path / "webmcp-forge-loader.js"
    path.write_bytes(loader_text())
    (tmp_path / "webmcp-forge.js").write_bytes(STUB.encode())

    assert upload_loader(path, client=NoAws()) == 2

    assert "source folder" in capsys.readouterr().err


def test_the_repos_loader_has_a_version_and_its_small_file_can_be_filled_in():
    """The real files carry the lines the command reads and fills."""
    from webmcp_forge_publish.paths import default_loader

    full = default_loader()
    version = cdn.loader_version(full.read_text("utf-8"))
    assert cdn.fill_stub(full.with_name("webmcp-forge.js").read_text("utf-8"), version, "sha384-x")


def test_an_unreadable_loader_file_is_bad_input(loader, capsys, monkeypatch):
    def refuse(self):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(Path, "read_bytes", refuse)

    assert upload_loader(loader, client=NoAws()) == 2

    assert "cannot read" in capsys.readouterr().err
