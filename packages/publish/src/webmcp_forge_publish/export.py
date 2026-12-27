"""The folder a site owner puts on their own site: the runtime, the tools, and two pages for people.

    export/
      webmcp-forge/                         upload this folder to the site's root
        webmcp-forge.js                     the small first file: loads the runtime only in a browser with WebMCP
        webmcp-forge-loader.v<version>.js   the full runtime (a new version gets a new name, so no cache mixes them)
        tools.json                          the approved tools (the manifest)
      tools.md                              each tool for a person: what it does, its pages, its risk
      DEPLOY.md                             how to put it on: a developer, WordPress, Wix, Shopify; CSP; preview; off
"""
from __future__ import annotations

import base64
import hashlib
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any

from webmcp_forge_publish import loader_build
from webmcp_forge_publish.paths import default_loader, default_loader_src
from webmcp_forge_publish.publish import manifest_text
from webmcp_forge_schema.approval import loader_asks_why

FOLDER = "webmcp-forge"
STUB_NAME = "webmcp-forge.js"
_VERSION_RE = re.compile(r'^\s*const LOADER_VERSION = "([0-9]+\.[0-9]+\.[0-9]+)";', re.M)
_STUB_FILE_LINE = 'const LOADER_FILE = "webmcp-forge-loader.js";'
_STUB_HASH_LINE = 'const LOADER_INTEGRITY = "";'


def _runtime_paths() -> tuple[Path, Path, Path]:
    loader, src = default_loader(), default_loader_src()
    if loader is None or src is None or not loader.is_file():
        raise ValueError("cannot find loader/webmcp-forge-loader.js: run from inside the webmcp-forge checkout")
    return loader, loader.with_name(STUB_NAME), src


def runtime_version(text: str | None = None) -> str:
    """The `const LOADER_VERSION = "X.Y.Z";` of the runtime (the built file when no text is given)."""
    if text is None:
        text = _runtime_paths()[0].read_text("utf-8")
    found = _VERSION_RE.findall(text)
    if len(found) != 1:
        raise ValueError(f"the runtime must have exactly one `const LOADER_VERSION = \"X.Y.Z\";` (found {len(found)})")
    return found[0]


def integrity(body: bytes) -> str:
    """The `integrity` value of a script tag for these exact bytes."""
    return "sha384-" + base64.b64encode(hashlib.sha384(body).digest()).decode("ascii")


def fill_stub(text: str, runtime_file: str, runtime_integrity: str) -> str:
    """The small first file with the full runtime's file name and hash written in."""
    for line in (_STUB_FILE_LINE, _STUB_HASH_LINE):
        if text.count(line) != 1:
            raise ValueError(f"the small first file must have exactly one line `{line}` (found {text.count(line)})")
    text = text.replace(_STUB_FILE_LINE, f'const LOADER_FILE = "{runtime_file}";')
    return text.replace(_STUB_HASH_LINE, f'const LOADER_INTEGRITY = "{runtime_integrity}";')


def write_export(out: Path, manifest: dict[str, Any]) -> list[Path]:
    """Write the whole folder in a new place, then put it where `out` is (an older export there is replaced whole)."""
    loader, stub, src = _runtime_paths()
    runtime = loader.read_bytes()
    if not src.is_dir():
        raise ValueError(f"cannot find {src}: export checks that the runtime is the build of its source")
    if loader_build.build(src) != runtime:
        raise ValueError(f"{loader} is not the build of {src}: run `webmcp-forge-publish build-loader` first")
    if b"\r\n" in runtime:
        raise ValueError(f"{loader} has CRLF line ends: its hash would not match the file a site serves with LF")
    runtime_file = f"webmcp-forge-loader.v{runtime_version(runtime.decode('utf-8'))}.js"
    runtime_hash = integrity(runtime)
    files = {
        f"{FOLDER}/{runtime_file}": runtime,
        f"{FOLDER}/{STUB_NAME}": fill_stub(stub.read_text("utf-8"), runtime_file, runtime_hash).encode("utf-8"),
        f"{FOLDER}/tools.json": manifest_text(manifest).encode("utf-8"),
        "tools.md": tools_md(manifest).encode("utf-8"),
        "DEPLOY.md": deploy_md(manifest, runtime_file, runtime_hash).encode("utf-8"),
    }
    out = out.resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    _restore_backup(out)
    new = Path(tempfile.mkdtemp(dir=out.parent, prefix=f".{out.name}-new-"))
    old = None
    try:
        for rel, data in files.items():
            (new / rel).parent.mkdir(parents=True, exist_ok=True)
            (new / rel).write_bytes(data)
        if out.exists():
            old = Path(tempfile.mkdtemp(dir=out.parent, prefix=f".{out.name}-old-"))
            old.rmdir()                                  # a free, unique name for the backup
            out.rename(old)
        new.rename(out)
    except BaseException:
        if old is not None and old.exists() and not out.exists():
            old.rename(out)                              # put the older export back
        shutil.rmtree(new, ignore_errors=True)
        raise
    if old is not None:
        shutil.rmtree(old, ignore_errors=True)
    return [out / rel for rel in files]


def _restore_backup(out: Path) -> None:
    """A run that stopped between its two renames left no `out`, only its backup: put the newest backup back."""
    if out.exists():
        return
    backups = sorted(out.parent.glob(f".{out.name}-old-*"), key=lambda p: p.stat().st_mtime)
    if backups:
        backups[-1].rename(out)


_MD_SPECIAL = re.compile(r"([\\`*_{}\[\]()#+!|~>-])")


def _text(value: Any) -> str:
    """Words from the site or the model, shown as text: no tag, no link, no emphasis, one line."""
    text = " ".join(str(value).split())
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return _MD_SPECIAL.sub(r"\\\1", text)


def _asks_first(tool: dict[str, Any], origins: list[str]) -> bool:
    """The runtime asks when the manifest says so, or by its own rule (the same `loader_asks_why` as the review page).
    A form or a DOM step can also ask on the page, by what it finds there when it runs."""
    return (tool.get("consequential") is True or tool.get("requires_end_user_approval") is True
            or loader_asks_why(tool.get("action") or {}, origins) is not None)


def _reads_only(tool: dict[str, Any]) -> bool:
    return (tool.get("annotations") or {}).get("readOnlyHint") is True


def tools_md(manifest: dict[str, Any]) -> str:
    tools = manifest["tools"]
    origins = list(manifest.get("origins") or [])
    asks = sum(1 for t in tools if _asks_first(t, origins))
    lines = [f"# The tools of {_text(manifest['site_id'])}", "",
             f"{len(tools)} tools. {asks} of them ask the visitor first (\"Allow?\") before they run.", "",
             "Test each one: open its page in Chrome with WebMCP, ask an AI assistant to do the job in the line",
             "\"What it does\", and check the result on the site.", ""]
    for tool in tools:
        pages = tool.get("available_on")
        where = ", ".join(f"`{_code(p)}`" for p in pages) if pages else "every page"
        risk = "reads only" if _reads_only(tool) else "changes something on the site"
        lines += [f"### `{_code(tool['name'])}`", "",
                  f"- **What it does:** {_text(tool['description'])}",
                  f"- **Pages:** {where}",
                  f"- **Risk:** {risk}; {'asks the visitor first' if _asks_first(tool, origins) else _no_ask(tool)}",
                  f"- **How it runs:** {_text(tool['action']['type'])}",
                  ""]
    return "\n".join(lines)


def _no_ask(tool: dict[str, Any]) -> str:
    kind = (tool.get("action") or {}).get("type")
    return "runs without asking, unless the page shows a risk when it runs" if kind in ("declarative_form", "dom_simulation") else "runs without asking"


def _code(value: Any) -> str:
    return str(value).replace("`", "'").replace("\n", " ")


def _api_origins(manifest: dict[str, Any]) -> list[str]:
    """The other hosts a tool may call (`endpoint_allowlist`): the page's CSP must allow them in `connect-src`."""
    return [o for o in manifest.get("endpoint_allowlist") or [] if isinstance(o, str)]


def deploy_md(manifest: dict[str, Any], runtime_file: str, runtime_hash: str) -> str:
    site_id = manifest["site_id"]
    tag = f'<script src="/{FOLDER}/{STUB_NAME}" data-site-id="{site_id}" data-tools="tools.json" defer></script>'
    full_tag = (f'<script src="/{FOLDER}/{runtime_file}" integrity="{runtime_hash}" crossorigin="anonymous" '
                f'data-site-id="{site_id}" data-tools="tools.json" defer></script>')
    origins = ", ".join(f"`{_code(o)}`" for o in manifest["origins"])
    apis = _api_origins(manifest)
    connect = " ".join(["'self'", *(_code(o) for o in apis)])
    api_line = (f" The tools also call {', '.join(f'`{_code(o)}`' for o in apis)}, so `connect-src` must name "
                "them too." if apis else "")
    return f"""# Put the tools of {_text(site_id)} on your site

This folder has everything. You host it yourself: nothing is loaded from another server.

1. Upload the folder `{FOLDER}/` to the root of your site, so that `https://your-site/{FOLDER}/{STUB_NAME}` opens.
   Upload `{runtime_file}` before `{STUB_NAME}`, and keep an older `webmcp-forge-loader.v*.js` there for a day: a
   visitor's browser may still have the older small file, which asks for the older runtime.
2. Add this one tag to every page (in the `<head>`, or before `</body>`):

```html
{tag}
```

3. Open a page in Chrome with WebMCP (`chrome://flags/#enable-webmcp-testing`) and look in the developer console for
   lines that start with `[webmcp-forge]`. `tools.md` lists each tool, its pages, and how to test it.

The tools work on these addresses only: {origins}. The runtime registers each tool only on its own pages.

## Cache settings

The runtime reads `tools.json` with `cache: no-cache`: the browser asks your server each time, so a change counts from
the next page load. Send these headers if your host lets you (most hosts send good ones for `.js` files already):

| File | `Cache-Control` |
|---|---|
| `{FOLDER}/tools.json`, `{FOLDER}/{STUB_NAME}` | `no-cache` |
| `{FOLDER}/webmcp-forge-loader.v*.js` | `public, max-age=31536000, immutable` (a new runtime gets a new name) |

## Developer

Copy `{FOLDER}/` into the folder your site serves as is (`public/`, `static/`, `wwwroot/`), and put the tag in the
layout that every page uses. Commit both. After a new export, copy the new folder over the old one, and keep an
older `webmcp-forge-loader.v*.js` for a day (see step 1).

## WordPress

1. Upload the files of `{FOLDER}/` with your host's file manager or SFTP, into a new folder `{FOLDER}` at the root of
   your site.
2. Add the tag to every page with a plugin that adds code to the header (for example "WPCode"; use its "header" or
   "site-wide" place). Do not edit your theme's `header.php`: a theme update removes the tag.

## Wix

Wix does not let you upload a `.js` file to your site's own address. Host the folder on a static host you control (for
example GitHub Pages or Cloudflare Pages) and use its address in the tag (`src="https://your-host/{FOLDER}/{STUB_NAME}"`;
`data-tools="tools.json"` then means the file next to it). Add the tag in Settings > Custom Code > Add Code, "Head", "All
pages". The host must send `Access-Control-Allow-Origin` with your Wix site's address for every file of the folder, so
the browser may run the runtime and read `tools.json`.

## Shopify

Shopify gives each uploaded file its own address, so the small file cannot find the runtime next to it. Use the full
runtime's tag instead:

1. Upload `{runtime_file}` and `tools.json` in Content > Files, and copy the address of each from the Files page.
2. Edit `theme.liquid` (Online Store > Themes > Edit code) and add this tag before `</head>`, with the two addresses
   in `src` and `data-tools`:

```html
<script src="RUNTIME-ADDRESS" integrity="{runtime_hash}" crossorigin="anonymous" data-site-id="{site_id}" data-tools="TOOLS-ADDRESS" defer></script>
```

Every visitor then downloads the full runtime, also in a browser without WebMCP. A new export means new files and new
addresses: upload both again and change the tag.

## If your site sends a Content-Security-Policy

With the folder on your own address, the policy needs `script-src 'self'` and `connect-src {connect}`.{api_line} With
a nonce (`script-src 'nonce-...' 'strict-dynamic'`), put your page's nonce on the tag: `<script nonce="..." src=...>`.
Keep the rest of your policy as it is (a form tool sends to the address in its form's `action`, so `form-action` must
allow it).

A site that requires Trusted Types uses the full runtime's tag instead of the small file:

```html
{full_tag}
```

Do not let other sites show your pages in a frame: send the HTTP header `Content-Security-Policy: frame-ancestors 'self'`
(it does nothing in a `<meta>` tag). The runtime offers no tools inside a frame of another site.

## Try it first: preview

Export with `--preview`: then no visitor gets any tool, except one who opens a page with `?webmcp-forge=preview` in its
address (`&webmcp-forge=preview` when it already has a `?`), or has the cookie `webmcp_forge_preview=1`. Export again
without `--preview` for everyone.

## What your visitors see

- **A browser without WebMCP** (almost every browser today): nothing. The small file writes one console line and
  stops; the full runtime is not downloaded.
- **A browser with an AI assistant that uses WebMCP:** the assistant can use the tools. A tool marked "asks the visitor
  first" in `tools.md` opens an "Allow?" box before it runs. A "no" sends nothing.

What the runtime never does: it never fills a field of type `password`, a card field (by its `autocomplete`) or a
hidden field, and it loads no other script. It sends your visitor's login only to your own addresses and to the
hosts in the tools' allow list, and asks first for a host that is not one of your addresses. Mark a part of a page
that only your visitor may use with `data-poppy-user-step="interaction"` (a form or DOM tool never fills or clicks
it), or a form with `data-poppy-user-step="submission"` (filled, never sent). These marks stop form and DOM tools
only: a tool that calls your API directly does not read the page.

## Turn it off

Remove the tag. Or empty the tool list in `{FOLDER}/tools.json` (`"tools": []`). It takes effect at the next page load.
"""
