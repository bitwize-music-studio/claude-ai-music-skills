#!/usr/bin/env python3
"""SessionStart hook: give every session the plugin's standing rules.

Claude Code never loads a ``CLAUDE.md`` from a plugin's folder, so a user who
installs the plugin from a marketplace never sees the repo's ``CLAUDE.md``. This
hook is how the rules reach them: Claude Code adds a SessionStart hook's plain
stdout to the session's context, on startup and again after ``/clear`` and
compaction.

The plugin is usually installed at user scope, so this hook runs in *every*
session on the machine, in every repository. It therefore prints the full rules
(``reference/plugin-rules.md``) only when the session's working directory is
inside the music workspace named in ``~/.bitwize-music/config.yaml``
(``content_root``, ``audio_root`` or ``documents_root``). Anywhere else it
prints a one-line pointer to the rules file instead, and when there is no
config (or it names no workspace) a one-line note that the plugin is not set
up yet, pointing to ``/bitwize-music:configure``.

Claude Code keeps SessionStart output whole only below 10,000 characters;
anything longer is replaced by a 2 KB preview and a file path. The rules are
printed only while they fit under ``LIMIT``, and the pointer is printed
otherwise, so an oversized rules file degrades to a pointer rather than to a
truncated rulebook. ``tests/unit/hooks/test_session_rules.py`` keeps the file
under the limit.

Codex registers this same script separately with ``--codex``. It supplies the
installed root in PLUGIN_ROOT and consumes plain stdout after hook approval.
Codex pointers also explain how to invoke skills in the shared rules.
Claude's edit hooks stay Claude-only.

Like the other hooks, this runs on the system ``python3``, not the plugin's
venv: standard library only, and it must import on Python 3.9. It never fails
the session: any error prints nothing and exits 0.
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

# Claude Code's cap is 10,000 characters; leave room for the path substitution.
LIMIT = 9000

RULES_RELPATH = "reference/plugin-rules.md"
CONFIG_PATH = Path.home() / ".bitwize-music" / "config.yaml"
ROOT_KEYS = ("content_root", "audio_root", "documents_root")

POINTER = (
    "The bitwize-music plugin is installed (AI music: albums, lyrics, Suno, "
    "mastering, release). This session is outside the music workspace set in "
    "~/.bitwize-music/config.yaml, so the plugin's rules are not loaded. Before "
    "doing any music work here, read {rules} and follow it."
)

# No config, or a config that names no workspace folder: the plugin was
# installed but never set up, so there is no workspace to be outside of.
SETUP_POINTER = (
    "The bitwize-music plugin is installed (AI music: albums, lyrics, Suno, "
    "mastering, release) but not set up yet: ~/.bitwize-music/config.yaml is "
    "missing or names no workspace folder. If the user wants music work, suggest "
    "/bitwize-music:configure (and /bitwize-music:setup for dependencies), and "
    "read {rules} first."
)

_KEY_LINE = re.compile(
    r"^(?P<indent>\s+)(?P<key>" + "|".join(ROOT_KEYS) + r")\s*:\s*(?P<value>.*?)\s*$"
)


def plugin_root() -> Path:
    """The plugin's folder: ``CLAUDE_PLUGIN_ROOT``, else this file's parent's parent."""
    env = os.environ.get("CLAUDE_PLUGIN_ROOT")
    if env:
        return Path(env)
    return Path(__file__).resolve().parent.parent


def _json_escape(match: re.Match[str]) -> str:
    """Translate PyYAML's hex escapes without changing escaped backslashes."""
    escape = match[0]
    if escape == r"\\":
        return escape
    return json.dumps(chr(int(escape[2:], 16)))[1:-1]


def _clean_value(raw: str) -> str:
    """Read a complete path scalar. A partial path could select another folder."""
    value = raw.strip()
    if value.startswith("'"):
        match = re.fullmatch(r"'((?:[^']|'')*)'(?:\s+#.*)?", value)
        if not match:
            raise ValueError("Incomplete single-quoted path")
        return match[1].replace("''", "'")
    if value.startswith('"'):
        value = re.sub(r"\\\\|\\x[\da-fA-F]{2}|\\U[\da-fA-F]{8}", _json_escape, value)
        decoded, end = json.JSONDecoder().raw_decode(value)
        if not re.fullmatch(r"(?:\s+#.*)?", value[end:]):
            raise ValueError("Unexpected text after quoted path")
        return decoded
    return value.split(" #", 1)[0].strip()


def _path_values(config_text: str) -> list[str]:
    """System Python has no PyYAML dependency. Accept JSON and block YAML."""
    if config_text.lstrip().startswith("{"):
        paths = json.loads(config_text).get("paths", {})
        if not isinstance(paths, dict):
            raise ValueError("Expected a paths mapping")
        return [paths[key] for key in ROOT_KEYS if key in paths]

    values = []
    in_paths = False
    indent = None
    for line in config_text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if not line[:1].isspace():
            header = line.split("#", 1)[0].strip()
            in_paths = header == "paths:"
            indent = None
            if header.startswith("paths:") and not in_paths:
                raise ValueError("Expected a block of workspace paths")
            continue
        if not in_paths:
            continue
        # A wrapped path's first line alone may name a different directory.
        width = len(line) - len(line.lstrip())
        if indent is not None and width != indent:
            raise ValueError("Expected one workspace path per line")
        indent = width
        match = _KEY_LINE.match(line)
        if match:
            values.append(_clean_value(match.group("value")))
    return values


def workspace_roots(config_text: str) -> list[Path]:
    """Expand the configured content, audio and documents folders."""
    roots: list[Path] = []
    for value in _path_values(config_text):
        if not isinstance(value, str):
            raise ValueError("Expected a workspace path")
        if not value:
            continue
        expanded = os.path.expandvars(os.path.expanduser(value))
        roots.append(Path(expanded))
    return roots


def _resolve(path: Path) -> Path:
    try:
        return path.resolve()
    except (OSError, RuntimeError):
        return path.absolute()


def in_workspace(cwd: Path, roots: list[Path]) -> bool:
    """Whether *cwd* is one of *roots* or inside one."""
    here = _resolve(cwd)
    for root in roots:
        top = _resolve(root)
        if here == top or top in here.parents:
            return True
    return False


def session_cwd(stdin_text: str) -> Path:
    """The session's working directory from the hook input, else the process's."""
    try:
        data = json.loads(stdin_text) if stdin_text.strip() else {}
        cwd = data.get("cwd") if isinstance(data, dict) else None
        if isinstance(cwd, str) and cwd:
            return Path(cwd)
    except ValueError:
        pass
    return Path.cwd()


def render(rules_text: str, root: Path) -> str:
    """The rules with ``{plugin_root}`` replaced by the plugin's real folder."""
    return rules_text.replace("{plugin_root}", root.as_posix())


def build_output(cwd: Path, config_text: str | None, root: Path, *, codex: bool = False) -> str:
    """What the hook prints for a session in *cwd*."""
    rules_path = root / RULES_RELPATH
    try:
        roots = workspace_roots(config_text) if config_text is not None else []
    except ValueError:
        return (
            "The bitwize-music hook could not determine the workspace from "
            f"~/.bitwize-music/config.yaml. Before music work, read {rules_path.as_posix()}."
        )
    if not roots:
        return SETUP_POINTER.format(rules=rules_path.as_posix())
    pointer = POINTER.format(rules=rules_path.as_posix())
    if not in_workspace(cwd, roots):
        return pointer
    try:
        rules = render(rules_path.read_text(encoding="utf-8"), root)
    except OSError:
        return pointer
    if codex:
        rules = (
            "If the requested skill links to a direct-entry guide, follow that guide "
            "in place of the Session start section below.\n\n" + rules
        )
    if len(rules) > LIMIT:
        return pointer
    return rules


def main() -> int:
    try:
        stdin_text = sys.stdin.read() if not sys.stdin.isatty() else ""
        try:
            config_text: str | None = CONFIG_PATH.read_text(encoding="utf-8")
        except OSError:
            config_text = None
        codex = sys.argv[1:] == ["--codex"]
        root = Path(__file__).resolve().parent.parent if codex else plugin_root()
        output = build_output(session_cwd(stdin_text), config_text, root, codex=codex)
        if codex:
            output = output.replace("/bitwize-music:", "$bitwize-music:")
            # A pointer leads to the shared file, whose examples use Claude syntax.
            if "\n" not in output:
                output += (
                    " For music work, use $bitwize-music:<name> for skill calls and "
                    f"see {root.as_posix()}/reference/runtime-compatibility.md for plugin paths."
                )
        sys.stdout.write(output)
        if not output.endswith("\n"):
            sys.stdout.write("\n")
    except Exception:  # a hook must never break the session
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
