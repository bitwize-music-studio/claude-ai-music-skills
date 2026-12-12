#!/usr/bin/env python3
"""Exercise the local plugin through the Codex app-server.

The check uses a temporary ``CODEX_HOME`` so a developer's installed plugins
cannot shadow the checkout under test.  It installs the local plugin into that
isolated home, asks Codex to enumerate the skills, verifies the MCP server is
attributed to the same plugin, and calls ``health_check`` through Codex's MCP
bridge.  Codex runs from a temporary project directory, never the checkout,
and the probe confirms that both the skills and the running server come from
the copy Codex installed: from the checkout, a broken relative launcher or
``cwd`` would still connect.  No model turn is started and no user
configuration is changed.

This is deliberately stdlib-only.  The CI job installs the pinned Codex CLI;
the script itself only needs the CLI and the Python standard library.

Usage:
    python tests/e2e/codex_plugin_discovery_check.py [--root PATH]
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import queue
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any

EXPECTED_NAME = "bitwize-music"
EXPECTED_MARKETPLACE = "bitwize-music"
EXPECTED_PLUGIN_ID = f"{EXPECTED_NAME}@{EXPECTED_MARKETPLACE}"
EXPECTED_MCP_SERVER = "bitwize-music-mcp"
EXPECTED_TOOL = "health_check"

# Windows has no SIGKILL. There, _signal_process_group maps SIGTERM to
# terminate(), which is the same TerminateProcess call as kill().
_SIGKILL = getattr(signal, "SIGKILL", signal.SIGTERM)

CLI_TIMEOUT_SECONDS = 60
APP_SERVER_TIMEOUT_SECONDS = 30
APP_SERVER_CLOSE_SECONDS = 15


class ProbeError(RuntimeError):
    """A user-facing failure from the Codex host probe."""


def _tail(value: str, limit: int = 4000) -> str:
    """Keep diagnostics bounded when a CLI emits a large response."""

    value = value.strip()
    return value if len(value) <= limit else value[-limit:]


def _run_cli(
    codex: str,
    args: list[str],
    *,
    cwd: Path,
    env: dict[str, str],
) -> subprocess.CompletedProcess[str]:
    """Run a Codex CLI command and convert spawn/time failures to ProbeError."""

    try:
        return subprocess.run(
            [codex, *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            cwd=cwd,
            env=env,
            timeout=CLI_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ProbeError(f"Codex CLI command failed: {args!r}: {exc}") from exc


def _json_stdout(result: subprocess.CompletedProcess[str], description: str) -> dict[str, Any]:
    """Parse a successful Codex JSON response with useful diagnostics."""

    if result.returncode != 0:
        detail = _tail(result.stderr or result.stdout)
        raise ProbeError(f"{description} failed ({result.returncode}): {detail}")
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise ProbeError(
            f"{description} returned invalid JSON: {exc}; output: {_tail(result.stdout)}"
        ) from exc
    if not isinstance(payload, dict):
        raise ProbeError(f"{description} returned a non-object JSON payload")
    return payload


class AppServer:
    """Small line-framed JSON-RPC client for ``codex app-server``.

    The app-server emits notifications while requests are being handled, so a
    reader thread drains stdout and stderr continuously.  This also works on
    Windows, where ``select`` cannot wait on anonymous pipe handles.
    """

    def __init__(self, codex: str, *, cwd: Path, env: dict[str, str]) -> None:
        self._stdout: queue.Queue[str | None] = queue.Queue()
        self._stderr_tail: deque[str] = deque(maxlen=100)
        popen_kwargs: dict[str, Any] = {
            "stdin": subprocess.PIPE,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "bufsize": 1,
            "cwd": cwd,
            "env": env,
        }
        if sys.platform == "win32":
            popen_kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            popen_kwargs["start_new_session"] = True

        try:
            self._process = subprocess.Popen([codex, "app-server"], **popen_kwargs)
        except OSError as exc:
            raise ProbeError(f"Could not start Codex app-server: {exc}") from exc

        assert self._process.stdin is not None
        assert self._process.stdout is not None
        assert self._process.stderr is not None
        self._stdin = self._process.stdin
        self._stdout_thread = threading.Thread(
            target=self._pump_stdout, name="codex-app-server-stdout", daemon=True
        )
        self._stderr_thread = threading.Thread(
            target=self._pump_stderr, name="codex-app-server-stderr", daemon=True
        )
        self._stdout_thread.start()
        self._stderr_thread.start()

    def _pump_stdout(self) -> None:
        assert self._process.stdout is not None
        for line in self._process.stdout:
            self._stdout.put(line)
        self._stdout.put(None)

    def _pump_stderr(self) -> None:
        assert self._process.stderr is not None
        for line in self._process.stderr:
            self._stderr_tail.append(line.rstrip("\r\n"))

    def send(self, message: dict[str, Any]) -> None:
        try:
            self._stdin.write(json.dumps(message, separators=(",", ":")) + "\n")
            self._stdin.flush()
        except (BrokenPipeError, OSError) as exc:
            raise ProbeError(
                f"Codex app-server closed stdin while sending {message.get('method')!r}: {exc}"
            ) from exc

    def request(self, request_id: int, method: str, params: dict[str, Any]) -> dict[str, Any]:
        """Send one JSON-RPC request and return its result object."""

        self.send({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
        deadline = time.monotonic() + APP_SERVER_TIMEOUT_SECONDS
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ProbeError(f"Timed out waiting for Codex app-server method {method!r}")
            try:
                line = self._stdout.get(timeout=remaining)
            except queue.Empty as exc:
                raise ProbeError(
                    f"Timed out waiting for Codex app-server method {method!r}"
                ) from exc
            if line is None:
                raise ProbeError(
                    f"Codex app-server exited before responding to {method!r}; "
                    f"stderr: {_tail(self.stderr)}"
                )
            if not line.strip():
                continue
            try:
                message = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ProbeError(
                    f"Codex app-server emitted non-JSON stdout during {method!r}: "
                    f"{line.strip()!r} ({exc})"
                ) from exc
            if not isinstance(message, dict):
                raise ProbeError(
                    f"Codex app-server emitted a non-object message during {method!r}: {message!r}"
                )
            if message.get("id") != request_id:
                continue
            if "error" in message:
                raise ProbeError(
                    f"Codex app-server method {method!r} failed: {message['error']}"
                )
            result = message.get("result")
            if not isinstance(result, dict):
                raise ProbeError(
                    f"Codex app-server method {method!r} returned no result object: {message!r}"
                )
            return result

    @property
    def stderr(self) -> str:
        return "\n".join(self._stderr_tail)

    def close(self) -> None:
        """Close the app-server and escalate only if it ignores EOF."""

        with contextlib.suppress(OSError):
            self._stdin.close()
        try:
            self._process.wait(timeout=APP_SERVER_CLOSE_SECONDS)
        except subprocess.TimeoutExpired:
            self._signal_process_group(signal.SIGTERM)
            try:
                self._process.wait(timeout=APP_SERVER_CLOSE_SECONDS)
            except subprocess.TimeoutExpired:
                self._signal_process_group(_SIGKILL)
                self._process.wait(timeout=APP_SERVER_CLOSE_SECONDS)
        # MCP children can outlive the app-server and keep writing under
        # CODEX_HOME/plugins, which then fails TemporaryDirectory cleanup.
        self._signal_process_group(_SIGKILL)
        self._stdout_thread.join(timeout=1)
        self._stderr_thread.join(timeout=1)

    def _signal_process_group(self, posix_signal: int) -> None:
        if sys.platform == "win32":
            with contextlib.suppress(OSError):
                if posix_signal == signal.SIGTERM:
                    self._process.terminate()
                else:
                    self._process.kill()
        else:
            with contextlib.suppress(ProcessLookupError, PermissionError, OSError):
                os.killpg(self._process.pid, posix_signal)


def _canonical_skill_names(root: Path) -> set[str]:
    """Return the expected Codex names from the one canonical skills tree."""

    skills_root = root / "skills"
    if not skills_root.is_dir():
        raise ProbeError(f"Canonical skills directory is missing: {skills_root}")
    skill_dirs = sorted(
        path for path in skills_root.iterdir() if path.is_dir() and not path.name.startswith(".")
    )
    missing = [path.name for path in skill_dirs if not (path / "SKILL.md").is_file()]
    if missing or not skill_dirs:
        raise ProbeError(
            f"Canonical skill tree is invalid: {len(skill_dirs)} directories, missing {missing}"
        )
    return {f"{EXPECTED_NAME}:{path.name}" for path in skill_dirs}


def _install_local_plugin(codex: str, *, root: Path, cwd: Path, env: dict[str, str]) -> str:
    """Register and install only the current checkout in the isolated home."""

    marketplace = _json_stdout(
        _run_cli(
            codex,
            ["plugin", "marketplace", "add", str(root), "--json"],
            cwd=cwd,
            env=env,
        ),
        "Codex marketplace add",
    )
    marketplace_name = marketplace.get("marketplaceName")
    if marketplace_name != EXPECTED_MARKETPLACE:
        raise ProbeError(
            f"Codex registered unexpected marketplace {marketplace_name!r}; "
            f"expected {EXPECTED_MARKETPLACE!r}"
        )

    manifest_path = root / ".codex-plugin" / "plugin.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ProbeError(f"Could not read Codex plugin manifest {manifest_path}: {exc}") from exc
    expected_version = manifest.get("version")
    if not isinstance(expected_version, str) or not expected_version:
        raise ProbeError(f"Codex plugin manifest has no valid version: {manifest_path}")

    installed = _json_stdout(
        _run_cli(
            codex,
            ["plugin", "add", EXPECTED_PLUGIN_ID, "--json"],
            cwd=cwd,
            env=env,
        ),
        "Codex plugin add",
    )
    if installed.get("pluginId") != EXPECTED_PLUGIN_ID:
        raise ProbeError(
            f"Codex installed unexpected plugin {installed.get('pluginId')!r}; "
            f"expected {EXPECTED_PLUGIN_ID!r}"
        )
    if installed.get("version") != expected_version:
        raise ProbeError(
            f"Codex installed version {installed.get('version')!r}; expected {expected_version!r}"
        )
    return str(expected_version)


def _path_for_cwd(value: Any) -> Path | None:
    if not isinstance(value, str):
        return None
    try:
        return Path(value).resolve()
    except OSError:
        return None


def _is_under(value: Any, base: Path) -> bool:
    path = _path_for_cwd(value)
    return path is not None and path.is_relative_to(base.resolve())


def _check_skills(
    app: AppServer, *, cwd: Path, codex_home: Path, expected_names: set[str]
) -> int:
    result = app.request(
        3,
        "skills/list",
        {"cwds": [str(cwd)], "forceReload": True},
    )
    entries = result.get("data")
    if not isinstance(entries, list):
        raise ProbeError(f"Codex skills/list returned invalid data: {result!r}")

    entry = next(
        (
            candidate
            for candidate in entries
            if isinstance(candidate, dict) and _path_for_cwd(candidate.get("cwd")) == cwd.resolve()
        ),
        None,
    )
    if entry is None:
        raise ProbeError(f"Codex skills/list returned no entry for {cwd}")
    # Codex also reports skills it finds outside this plugin, such as a
    # developer's personal ~/.agents/skills (resolved from $HOME, not
    # CODEX_HOME). Only errors from this plugin fail the probe.
    markers = (str(codex_home), str(codex_home.resolve()), f"{EXPECTED_NAME}:")
    errors = entry.get("errors") or []
    plugin_errors = [error for error in errors if any(m in json.dumps(error) for m in markers)]
    other_errors = [error for error in errors if error not in plugin_errors]
    if other_errors:
        print(
            f"Ignoring {len(other_errors)} skill loading error(s) outside this plugin: "
            f"{other_errors}",
            file=sys.stderr,
        )
    if plugin_errors:
        raise ProbeError(f"Codex reported skill loading errors: {plugin_errors}")
    skills = entry.get("skills")
    if not isinstance(skills, list):
        raise ProbeError(f"Codex skills/list returned invalid skills data: {entry!r}")

    prefix = f"{EXPECTED_NAME}:"
    target_skills = [
        skill
        for skill in skills
        if isinstance(skill, dict) and str(skill.get("name", "")).startswith(prefix)
    ]
    actual_names = {skill["name"] for skill in target_skills}
    if actual_names != expected_names:
        missing = sorted(expected_names - actual_names)
        extra = sorted(actual_names - expected_names)
        raise ProbeError(f"Codex skill set mismatch: missing={missing}, extra={extra}")

    invalid = []
    for skill in target_skills:
        path_value = skill.get("path")
        path = Path(path_value) if isinstance(path_value, str) else None
        if not skill.get("enabled") or path is None or not path.is_file():
            invalid.append(
                {"name": skill.get("name"), "enabled": skill.get("enabled"), "path": path_value}
            )
            continue
        if skill["name"] == f"{EXPECTED_NAME}:setup":
            guide = path.parents[2] / "reference" / "runtime-compatibility.md"
            if not guide.is_file():
                raise ProbeError(f"Installed plugin is missing the setup guide at {guide}")
    if invalid:
        raise ProbeError(f"Codex returned unloaded skill metadata: {invalid}")
    outside = sorted(
        str(skill.get("name"))
        for skill in target_skills
        if not _is_under(skill.get("path"), codex_home)
    )
    if outside:
        raise ProbeError(
            f"Codex loaded skills from outside the plugin copy it installed: {outside[:5]}"
        )
    return len(target_skills)


def _check_startup_hook(app: AppServer, *, cwd: Path, codex_home: Path) -> None:
    """Inspect discovery in a fresh home without granting the hook trust."""
    result = app.request(6, "hooks/list", {"cwds": [str(cwd)]})
    hooks = [
        hook for entry in result["data"] for hook in entry["hooks"]
        if hook.get("pluginId") == EXPECTED_PLUGIN_ID
    ]
    if len(hooks) != 1 or hooks[0].get("eventName") != "sessionStart":
        raise ProbeError(f"Expected only the plugin's SessionStart hook, got {hooks!r}")
    hook = hooks[0]
    if hook.get("trustStatus") != "untrusted" or not _is_under(hook.get("sourcePath"), codex_home):
        raise ProbeError(f"Expected an untrusted hook from the installed copy, got {hook!r}")


def _call_tool_json(
    app: AppServer, request_id: int, thread_id: str, tool: str, **arguments: Any,
) -> dict[str, Any]:
    """Call one of the plugin's MCP tools through Codex and parse its JSON payload."""

    call = app.request(
        request_id,
        "mcpServer/tool/call",
        {
            "server": EXPECTED_MCP_SERVER,
            "threadId": thread_id,
            "tool": tool,
            "arguments": arguments,
        },
    )
    if call.get("isError") is True:
        raise ProbeError(f"Codex MCP tool call {tool!r} returned an error: {call!r}")
    content = call.get("content")
    if not isinstance(content, list):
        raise ProbeError(f"Codex MCP tool call {tool!r} returned no content: {call!r}")
    text_payload = next(
        (
            block["text"]
            for block in content
            if isinstance(block, dict)
            and block.get("type") == "text"
            and isinstance(block.get("text"), str)
        ),
        None,
    )
    if text_payload is None:
        raise ProbeError(f"Codex MCP tool call {tool!r} returned no text payload: {call!r}")
    try:
        payload = json.loads(text_payload)
    except json.JSONDecodeError as exc:
        raise ProbeError(f"{tool} returned invalid JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise ProbeError(f"{tool} returned a non-object payload: {payload!r}")
    if "error" in payload:
        raise ProbeError(f"{tool}: {payload['error']}")
    return payload


def _open_plugin_thread(app: AppServer, *, cwd: Path, codex_home: Path) -> tuple[str, Path]:
    thread_result = app.request(
        2,
        "thread/start",
        {
            "cwd": str(cwd),
            "ephemeral": True,
            "approvalPolicy": "never",
            "sandbox": "read-only",
        },
    )
    thread = thread_result.get("thread")
    thread_id = thread.get("id") if isinstance(thread, dict) else None
    if not isinstance(thread_id, str) or not thread_id:
        raise ProbeError(f"Codex thread/start returned no thread id: {thread_result!r}")

    try:
        status = app.request(4, "mcpServerStatus/list", {"detail": "full", "threadId": thread_id})
    except ProbeError as exc:
        raise ProbeError(f"{exc}; MCP startup stderr: {app.stderr[-2000:]}") from exc
    servers = status.get("data")
    if not isinstance(servers, list):
        raise ProbeError(f"Codex MCP status returned invalid data: {status!r}")
    server = next(
        (
            candidate
            for candidate in servers
            if isinstance(candidate, dict) and candidate.get("name") == EXPECTED_MCP_SERVER
        ),
        None,
    )
    if server is None:
        raise ProbeError(f"Codex did not discover MCP server {EXPECTED_MCP_SERVER!r}")
    if server.get("pluginId") != EXPECTED_PLUGIN_ID:
        raise ProbeError(
            f"MCP server {EXPECTED_MCP_SERVER!r} belongs to {server.get('pluginId')!r}, "
            f"not {EXPECTED_PLUGIN_ID!r}"
        )
    tools = server.get("tools")
    if not isinstance(tools, dict) or EXPECTED_TOOL not in tools:
        raise ProbeError(
            f"MCP server {EXPECTED_MCP_SERVER!r} has no {EXPECTED_TOOL!r} tool "
            f"(runtimeStatus={server.get('runtimeStatus')!r}, "
            f"toolsError={server.get('toolsError')!r})"
        )

    # Connecting is not enough: a broken relative command or cwd still
    # connects whenever Codex happens to run from the checkout. The server must
    # be running from the copy Codex installed under CODEX_HOME.
    plugin_root = _call_tool_json(app, 6, thread_id, "get_plugin_version").get("plugin_root")
    if not _is_under(plugin_root, codex_home):
        raise ProbeError(
            f"MCP server runs from {plugin_root!r}, not from the plugin copy Codex "
            f"installed under {codex_home}"
        )
    return thread_id, Path(plugin_root)


def _check_mcp(
    app: AppServer, *, cwd: Path, codex_home: Path, expected_skill_count: int
) -> None:
    thread_id, _ = _open_plugin_thread(app, cwd=cwd, codex_home=codex_home)
    health = _call_tool_json(app, 5, thread_id, EXPECTED_TOOL, runtime="codex")
    health_skills = health.get("skills")
    source_count = health_skills.get("source_count") if isinstance(health_skills, dict) else None
    if source_count != expected_skill_count:
        raise ProbeError(
            f"health_check reported source_count={source_count!r}; "
            f"expected {expected_skill_count}"
        )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--root",
        type=Path,
        default=Path(__file__).resolve().parents[2],
        help="repository checkout containing .codex-plugin/plugin.json",
    )
    parser.add_argument(
        "--codex",
        default="codex",
        help="Codex executable or PATH name (default: codex)",
    )
    args = parser.parse_args()
    root = args.root.resolve()

    found = shutil.which(args.codex) or (
        args.codex if Path(args.codex).is_file() else None
    )
    if found is None:
        print("codex CLI not found", file=sys.stderr)
        return 2
    # Absolute: Codex runs from a temporary project directory, and a relative
    # executable path would be resolved against that directory instead.
    codex = os.path.abspath(found)
    if not (root / ".codex-plugin" / "plugin.json").is_file():
        print(f"Codex plugin manifest not found under {root}", file=sys.stderr)
        return 1

    try:
        expected_names = _canonical_skill_names(root)
        # ignore_cleanup_errors: Codex may still be writing under plugins/ after
        # app-server EOF, which otherwise turns a passing probe into
        # OSError: [Errno 39] Directory not empty.
        with tempfile.TemporaryDirectory(
            prefix="bitwize-music-codex-",
            ignore_cleanup_errors=True,
        ) as scratch:
            codex_home = Path(scratch) / "codex-home"
            # Codex runs from a project directory that is not the checkout. From
            # the checkout, a broken relative command or cwd would still connect,
            # which is exactly the failure this probe exists to catch.
            project = Path(scratch) / "project"
            codex_home.mkdir()
            project.mkdir()
            env = os.environ.copy()
            env["CODEX_HOME"] = str(codex_home)
            # The server must derive its root from where Codex actually started it.
            env.pop("CLAUDE_PLUGIN_ROOT", None)
            env.pop("PLUGIN_ROOT", None)
            version = _install_local_plugin(codex, root=root, cwd=project, env=env)
            app = AppServer(codex, cwd=project, env=env)
            try:
                app.request(
                    1,
                    "initialize",
                    {
                        "clientInfo": {
                            "name": "bitwize-music-codex-e2e",
                            "title": "bitwize-music Codex E2E",
                            "version": "1",
                        }
                    },
                )
                app.send({"jsonrpc": "2.0", "method": "initialized", "params": {}})
                loaded_count = _check_skills(
                    app, cwd=project, codex_home=codex_home, expected_names=expected_names
                )
                _check_startup_hook(app, cwd=project, codex_home=codex_home)
                _check_mcp(
                    app,
                    cwd=project,
                    codex_home=codex_home,
                    expected_skill_count=len(expected_names),
                )
            finally:
                app.close()
            print(
                f"Codex installed {EXPECTED_NAME} {version}, loaded {loaded_count} canonical "
                "skills, found one untrusted SessionStart hook, and "
                f"{EXPECTED_MCP_SERVER}/{EXPECTED_TOOL} answered from the installed copy",
                flush=True,
            )
        return 0
    except ProbeError as exc:
        print(f"Codex plugin E2E failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
