"""Builds the self-contained HTML for the MCP Apps node-search UI."""

from __future__ import annotations

import re
from functools import cache
from importlib.resources import files

EXT_APPS_BUNDLE = "vendor/ext-apps-2.0.4.js"  # @modelcontextprotocol/ext-apps app-with-deps build
BUNDLE_PLACEHOLDER = "/*__EXT_APPS_BUNDLE__*/"
_EXPORT_STATEMENT = re.compile(r"export\s*\{([^}]*)\}\s*;?\s*$")


def inline_esm_bundle(js: str, namespace: str = "ExtApps") -> str:
    """Turn an ES module's trailing `export {a as B, ...}` into
    `const namespace = (() => { ...bundle...; return {B: a, ...}; })();`, so the bundle can share
    one inline <script type="module"> with the app code without its minified top-level names
    colliding with the app's."""
    js = js.rstrip()
    match = _EXPORT_STATEMENT.search(js)
    if not match:
        raise ValueError("bundle does not end with an export statement")
    entries = []
    for part in match.group(1).split(","):
        local, _, exported = part.strip().partition(" as ")
        if local:
            entries.append(f"{(exported or local).strip()}: {local.strip()}")
    body = js[: match.start()]
    wrapped = f"const {namespace} = (() => {{\n{body}\nreturn {{{', '.join(entries)}}};\n}})();\n"
    return wrapped.replace("</script", "<\\/script")


@cache
def node_search_html() -> str:
    """The node-search page, with the ext-apps bundle inlined."""
    ui = files("mcp_kgf_navigator") / "ui"
    html = (ui / "node-search.html").read_text(encoding="utf-8")
    if html.count(BUNDLE_PLACEHOLDER) != 1:
        raise ValueError(f"node-search.html must contain {BUNDLE_PLACEHOLDER} exactly once")
    bundle = inline_esm_bundle((ui / EXT_APPS_BUNDLE).read_text(encoding="utf-8"))
    return html.replace(BUNDLE_PLACEHOLDER, bundle)
