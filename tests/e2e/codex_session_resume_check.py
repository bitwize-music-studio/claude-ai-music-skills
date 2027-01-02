#!/usr/bin/env python3
"""Check Codex MCP session state from a music workspace outside the plugin.

The probe uses temporary HOME and CODEX_HOME directories with synthetic config,
albums, and session state. It calls MCP through Codex app-server without model
turns.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from codex_plugin_discovery_check import (
    AppServer,
    ProbeError,
    _call_tool_json,
    _canonical_skill_names,
    _check_skills,
    _install_local_plugin,
    _open_plugin_thread,
)

if sys.platform == "win32":
    import _winapi

ALBUM = "probe-album"
ARTIST = "probeArtist"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ProbeError(message)


def initialize(app: AppServer) -> None:
    app.request(1, "initialize", {
        "clientInfo": {"name": "bitwize-session-probe", "version": "1"},
    })
    app.send({"jsonrpc": "2.0", "method": "initialized", "params": {}})


class SessionProbe:
    def __init__(self, app: AppServer, workspace: Path, *, codex_home: Path) -> None:
        self.app = app
        self.request_id = 10
        self.thread_id, plugin_root = _open_plugin_thread(app, cwd=workspace, codex_home=codex_home)
        for relative_path in (
            "reference/plugin-rules.md",
            "skills/session-start/codex.md",
            "skills/resume/codex.md",
        ):
            guide = plugin_root / relative_path
            require(guide.is_file(), f"Installed plugin is missing {guide}")

    def call(self, tool: str, **arguments: Any) -> dict[str, Any]:
        self.request_id += 1
        return _call_tool_json(self.app, self.request_id, self.thread_id, tool, **arguments)


def make_workspace(home: Path) -> tuple[Path, list[Path]]:
    content = home / "creative content"
    config = {
        "artist": {"name": ARTIST},
        "paths": {
            "content_root": str(content), "audio_root": str(home / "audio"),
            "documents_root": str(home / "documents"),
            "overrides": str(content / "overrides"),
        },
        "generation": {"service": "suno", "suno_mcp_reminder": True},
    }
    # JSON lets the probe write a YAML config with Python's standard library.
    config_file = home / ".bitwize-music" / "config.yaml"
    config_file.parent.mkdir(parents=True)
    config_file.write_text(json.dumps(config, indent=2), encoding="utf-8")
    album = content / "artists" / ARTIST / "albums" / "pop" / ALBUM
    tracks = album / "tracks"
    tracks.mkdir(parents=True)
    readme = album / "README.md"
    readme.write_text(
        '---\ntitle: "Probe Album"\n---\n\n# Probe Album\n\n'
        '## Album Details\n\n| Attribute | Detail |\n|---|---|\n'
        '| **Status** | In Progress |\n| **Artist** | probeArtist |\n| **Tracks** | 2 |\n',
        encoding="utf-8",
    )
    files = [readme]
    for number, status, verified in [(1, "Not Started", "TBD"), (2, "Not Started", "N/A")]:
        track = tracks / f"{number:02d}-probe.md"
        track.write_text(
            f'---\ntitle: "Probe {number}"\ntrack_number: {number}\n---\n\n'
            f'# Probe {number}\n\n## Track Details\n\n| Attribute | Detail |\n|---|---|\n'
            f'| **Status** | {status} |\n| **Sources Verified** | {verified} |\n',
            encoding="utf-8",
        )
        files.append(track)
    return content, files


def check_workflow(probe: SessionProbe, home: Path, *, expected_skill_count: int) -> None:
    rebuilt = probe.call("rebuild_state")
    require(rebuilt["albums"] == 1 and rebuilt["tracks"] == 2, "Wrong fixture state")
    config = probe.call("get_config", require_current=True)["config"]
    require(config["artist_name"] == ARTIST, "Artist casing was lost")
    require(Path(config["content_root"]) == home / "creative content", "Wrong content root")
    health = probe.call("health_check", runtime="codex")
    require(health["status"] != "fail", f"Startup health failed: {health}")
    require(health["skills"]["source_count"] == expected_skill_count, "Wrong source skill count")
    require(health["skills"]["status"] == "not_checked", "Overclaimed host registration")
    require("fix_message" not in health["skills"], "Codex was given a Claude cache repair")
    require(health["suno"]["reminder"] is True, "Missing initial Suno reminder")
    albums = probe.call("list_albums")["albums"]
    require(len(albums) == 1 and albums[0]["slug"] == ALBUM, "Wrong startup album list")
    require(probe.call("get_ideas")["total"] == 0, "Synthetic workspace has unexpected ideas")
    pending = probe.call("get_pending_verifications", summary_only=True)
    require(pending["total_pending_tracks"] == 1 and pending["albums_with_pending_count"] == 1,
            "Wrong pending source-verification counts")
    require(probe.call("get_pending_migrations")["count"] == 0, "Fresh state has pending migrations")
    album = probe.call("find_album", name="Probe Album")
    require(bool(album.get("found")) and album["slug"] == ALBUM, "Album lookup failed")
    progress = probe.call("get_album_progress", album_slug=ALBUM)
    require(progress["track_count"] == 2 and progress["sources_pending"] == 1, "Wrong progress")
    require(progress["phase"] == "Verification", f"Wrong phase: {progress['phase']}")
    tracks = probe.call("list_tracks", album_slug=ALBUM)
    require(tracks["track_count"] == 2, "Wrong track count")
    updated = probe.call("update_session", album=ALBUM, phase=progress["phase"])
    require(updated["session"]["last_album"] == ALBUM, "Session update failed")
    session = probe.call("get_session")["session"]
    require(session["last_album"] == ALBUM and session["last_phase"] == "Verification",
            "Saved session context was lost")
    saved = json.loads((home / ".bitwize-music/cache/state.json").read_text(encoding="utf-8"))["session"]
    require(saved["last_album"] == ALBUM and saved["last_phase"] == "Verification",
            "Album and phase were not persisted")


def check_workspace_switch(probe: SessionProbe, home: Path) -> None:
    """Switch workspaces without restarting the installed MCP server."""
    root = home / "second workspace"
    overrides = root / "overrides"
    overrides.mkdir(parents=True)
    (overrides / "CLAUDE.md").write_text("Second workspace", encoding="utf-8")
    path = home / ".bitwize-music/config.yaml"
    config = json.loads(path.read_text(encoding="utf-8"))
    config["paths"].update(content_root=str(root), overrides=str(overrides))
    config["generation"]["suno_mcp_reminder"] = False
    path.write_text(json.dumps(config), encoding="utf-8")

    try:
        checked = probe.call("get_config", require_current=True)
    except ProbeError as exc:
        if "rebuild_state" not in str(exc):
            raise
        probe.call("rebuild_state")
        checked = probe.call("get_config", require_current=True)
    require(Path(checked["config"]["content_root"]) == root, "Stale workspace config")
    health = probe.call("health_check", runtime="codex")
    require(health["suno"]["reminder"] is False, "Stale Suno reminder")
    override = probe.call("load_override", override_name="CLAUDE.md")
    require(override.get("content") == "Second workspace", "Wrong workspace instructions")
    require(probe.call("list_albums")["albums"] == [], "Previous workspace albums leaked")


def link_venv(source: Path, target: Path) -> None:
    """Reuse dependencies without requiring Windows symlink privileges."""
    source = source.resolve()
    if sys.platform == "win32":
        # Create the junction directly to keep '&', '%' and '^' literal in paths.
        _winapi.CreateJunction(str(source), str(target))
    else:
        target.symlink_to(source, target_is_directory=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--codex", default="codex")
    parser.add_argument("--venv", type=Path, default=Path.home() / ".bitwize-music/venv")
    args = parser.parse_args()
    root = args.root.resolve()
    found = shutil.which(args.codex) or (args.codex if Path(args.codex).is_file() else None)
    if found is None or not args.venv.is_dir():
        print("A Codex executable and an installed dependency venv are required", file=sys.stderr)
        return 2
    codex = os.path.abspath(found)
    try:
        expected_names = _canonical_skill_names(root)
        with tempfile.TemporaryDirectory(prefix="bitwize-session-", ignore_cleanup_errors=True) as tmp:
            home = Path(tmp).resolve()
            workspace, files = make_workspace(home)
            originals = {p: p.read_bytes() for p in files}
            link_venv(args.venv, home / ".bitwize-music/venv")
            env = os.environ.copy()
            env.update(HOME=str(home), USERPROFILE=str(home), CODEX_HOME=str(home / "codex"))
            Path(env["CODEX_HOME"]).mkdir()
            env.pop("CLAUDE_PLUGIN_ROOT", None)
            env.pop("PLUGIN_ROOT", None)
            codex_home = Path(env["CODEX_HOME"])
            version = _install_local_plugin(codex, root=root, cwd=workspace, env=env)
            app = AppServer(codex, cwd=workspace, env=env)
            try:
                initialize(app)
                _check_skills(app, cwd=workspace, codex_home=codex_home, expected_names=expected_names)
                probe = SessionProbe(app, workspace, codex_home=codex_home)
                check_workflow(probe, home, expected_skill_count=len(expected_names))
                check_workspace_switch(probe, home)
            finally:
                app.close()
            require(all(p.read_bytes() == data for p, data in originals.items()), "Creative fixtures were modified")
            print(f"Plugin {version}: Codex config, health, pending source count, verification phase, saved session and workspace switch passed", flush=True)
        return 0
    except (ProbeError, OSError, ValueError, KeyError, subprocess.TimeoutExpired) as exc:
        print(f"Codex session/resume failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
