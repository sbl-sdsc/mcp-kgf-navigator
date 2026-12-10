"""Build the Claude Desktop extension (dist/mcp-kgf-navigator-<version>.mcpb).

Copies only what the extension needs into a clean folder (no .env, .venv, tests or git files),
sets the manifest's version from pyproject.toml, then validates and packs it with the MCPB CLI:

    uv run python packaging/build_mcpb.py

Each build needs a new version, so that Claude Desktop shows which one is installed: raise it in
pyproject.toml and run `uv lock` first. An existing bundle is never overwritten.

Needs Node.js (npx) for the MCPB CLI. Claude Desktop installs the Python dependencies itself
(server type "uv", from uv.lock). No knowledge graph data is bundled: it is all read from
the KGF service (the groups of the KG menu are in kg_groups.py).
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MCPB = "@anthropic-ai/mcpb@2.1.2"
FILES = ["pyproject.toml", "uv.lock", ".python-version", "README.md", "LICENSE"]
TREES = ["src/mcp_kgf_navigator"]
NEVER = {".env", ".venv", ".git"}  # a last check: none of these may end up in the bundle


def main() -> None:
    version = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    missing = [f for f in FILES if not (ROOT / f).is_file()]
    if missing:
        sys.exit(f"Missing {', '.join(missing)}")
    out = ROOT / "dist" / f"mcp-kgf-navigator-{version}.mcpb"
    if out.exists():
        sys.exit(f"{out.name} already exists. Give each build a new version: raise it in pyproject.toml, then run uv lock")
    out.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp) / "mcp-kgf-navigator"
        for f in FILES:
            (stage / f).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / f, stage / f)
        for t in TREES:
            shutil.copytree(ROOT / t, stage / t, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store"))
        manifest = json.loads((ROOT / "packaging" / "manifest.json").read_text())
        manifest["version"] = version
        (stage / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
        bad = [p for p in stage.rglob("*") if p.name in NEVER]
        if bad:
            sys.exit(f"Refusing to pack: {bad}")
        for args in (["validate", str(stage / "manifest.json")], ["pack", str(stage), str(out)]):
            subprocess.run(["npx", "--yes", MCPB, *args], check=True)
    print(f"Built {out} ({out.stat().st_size / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
