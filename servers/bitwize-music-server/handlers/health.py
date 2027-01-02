"""Plugin version, venv health check, and diagnostic tools."""

from __future__ import annotations

import importlib.metadata
import json
import logging
import shutil
from pathlib import Path
from typing import Any, Literal

from handlers import _shared
from handlers._shared import _safe_json
from handlers._shared import get_plugin_version as _read_plugin_version
from tools.shared import mcp_registrations as _mcp_registrations
from tools.shared.venv import venv_python
from tools.state import indexer

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _parse_requirements(path: Path) -> dict[str, str]:
    """Parse requirements.txt into {package_name: version} dict.

    Handles ``==`` pins only (our format), skips comments and blank lines.
    Strips extras markers (e.g., ``mcp[cli]==1.23.0`` → ``mcp: 1.23.0``).
    Lowercases package names for consistent comparison.

    Returns:
        dict mapping lowercased package names to pinned version strings.
        Empty dict on missing or unreadable file.
    """
    result: dict[str, str] = {}
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return result

    for line in text.splitlines():
        line = line.strip()
        # Strip inline comments
        if "#" in line:
            line = line[:line.index("#")].strip()
        if not line or line.startswith("#"):
            continue
        if "==" not in line:
            continue
        name, _, version = line.partition("==")
        # Strip extras: mcp[cli] → mcp
        if "[" in name:
            name = name[:name.index("[")]
        name = name.strip().lower()
        version = version.strip()
        if name and version:
            result[name] = version
    return result


def _find_plugin_cache_dir() -> Path | None:
    """Locate the Claude Code plugin cache directory for bitwize-music.

    Scans ``~/.claude/plugins/cache/bitwize-music/`` for versioned
    subdirectories and returns the one with the highest version number.
    Returns ``None`` if no cache directory exists.
    """
    cache_base = Path.home() / ".claude" / "plugins" / "cache" / "bitwize-music"
    if not cache_base.is_dir():
        return None

    # Walk one level: each child may be an org/name dir containing version dirs
    candidates: list[Path] = []
    for org_or_name in cache_base.iterdir():
        if not org_or_name.is_dir():
            continue
        for version_dir in org_or_name.iterdir():
            if version_dir.is_dir() and (version_dir / "skills").is_dir():
                candidates.append(version_dir)

    if not candidates:
        return None

    # Sort by directory name descending (version-ish sort) and pick latest
    candidates.sort(key=lambda p: p.name, reverse=True)
    return candidates[0]


# Suno's official MCP server. The plugin does not ship it; the user adds it once.
SUNO_MCP_HOST = "api.suno.com"
SUNO_MCP_URL = "https://api.suno.com/mcp"
SUNO_MCP_FIX: dict[str, str] = {
    "add": f"claude mcp add --transport http suno {SUNO_MCP_URL}",
    "then": "Run /mcp and sign in to Suno",
    "everywhere": "Add --scope user to the command to have it in every project",
    "other_assistants": "https://help.suno.com/en/articles/14551425",
}


def _check_suno_mcp(runtime: Literal["claude", "codex"], reminder: bool | None) -> dict[str, Any]:
    """Report optional Suno registration and the current reminder preference."""
    if runtime == "codex":
        # The MCP process cannot see the host's effective profile and workspace settings.
        return {
            "status": "not_checked",
            "reminder": reminder,
            "message": ("Check Suno in the active Codex session or run codex mcp list "
                        "in the same workspace and profile."),
        }

    servers = _mcp_registrations.find_servers(SUNO_MCP_HOST, include_codex=False)
    result: dict[str, Any] = {
        "status": "configured" if servers else "missing",
        "servers": servers,
        "reminder": reminder,
    }
    if not servers:
        result["fix"] = dict(SUNO_MCP_FIX)
    return result


def _directory_marketplace_root() -> Path | None:
    """The folder Claude Code loads bitwize-music from directly, if it does.

    A marketplace added from a local folder (``claude plugin marketplace add
    <path>``) is recorded in ``~/.claude/plugins/known_marketplaces.json`` with
    a ``directory`` source. Claude Code then loads the plugin's skills and MCP
    server from that folder, not from the plugin cache. Returns None for any
    other source, or when the file is missing or unreadable.
    """
    path = Path.home() / ".claude" / "plugins" / "known_marketplaces.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    entry = data.get("bitwize-music") if isinstance(data, dict) else None
    source = entry.get("source") if isinstance(entry, dict) else None
    if not isinstance(source, dict) or source.get("source") != "directory":
        return None
    folder = source.get("path")
    return Path(folder).expanduser() if isinstance(folder, str) and folder else None


def _same_folder(a: Path, b: Path) -> bool:
    try:
        return a.resolve() == b.resolve()
    except OSError:
        return False


def _check_skill_registration(runtime: Literal["claude", "codex"] = "claude") -> dict[str, Any]:
    """Inspect the plugin's installed skill files.

    Claude Code directory installs use the skills in that directory. Other
    installs compare skill names with the Claude Code cache to find missing
    or extra entries. If the cache is unavailable, return "no_cache".

    Codex gets the installed skill count with "not_checked", or "error" if the
    plugin has no skill files. Use Codex's skills/list API to check registration.
    """
    assert _shared.PLUGIN_ROOT is not None

    # Canonical skills from the plugin source
    source_skills = {
        p.parent.name
        for p in (_shared.PLUGIN_ROOT / "skills").glob("*/SKILL.md")
    }

    if runtime == "codex":
        return {
            "status": "not_checked" if source_skills else "error",
            "source_count": len(source_skills),
            "message": (
                "Canonical skill files are present. Codex host registration is "
                "not checked by MCP; verify the installed skills in Codex's "
                "skill picker or skills/list API."
                if source_skills else "No canonical skill files found in the plugin."
            ),
        }

    # Installed from a local folder: Claude Code loads the skills from that
    # folder, so there is no cached copy to fall behind. The copy that may sit
    # in the cache is a leftover from the first install, and comparing against
    # it reported a maintainer's newest skills as missing at every session start.
    local_root = _directory_marketplace_root()
    if local_root is not None and _same_folder(local_root, _shared.PLUGIN_ROOT):
        return {
            "status": "ok",
            "source": "directory",
            "source_count": len(source_skills),
            "ok_count": len(source_skills),
            "missing": [],
            "ghost": [],
            "message": (
                f"Claude Code loads bitwize-music straight from {local_root}, so its "
                "skills are the ones in that folder; a restart picks up new ones."
            ),
        }

    # Find the plugin cache
    cache_dir = _find_plugin_cache_dir()
    if cache_dir is None:
        return {
            "status": "no_cache",
            "message": "No Claude Code plugin cache found for bitwize-music",
            "source_count": len(source_skills),
            "fix_message": (
                "Install or update the plugin: claude plugin update bitwize-music "
                "— or use --plugin-dir for local development"
            ),
        }

    cached_skills = {
        p.parent.name
        for p in (cache_dir / "skills").glob("*/SKILL.md")
    }

    missing = sorted(source_skills - cached_skills)
    ghost = sorted(cached_skills - source_skills)
    ok_count = len(source_skills & cached_skills)

    # Read cached version from plugin.json
    cached_version = None
    cached_plugin_json = cache_dir / ".claude-plugin" / "plugin.json"
    try:
        if cached_plugin_json.exists():
            data = json.loads(cached_plugin_json.read_text(encoding="utf-8"))
            cached_version = data.get("version")
    except (json.JSONDecodeError, OSError):
        pass

    status = "ok" if not missing and not ghost else "stale"

    result: dict[str, Any] = {
        "status": status,
        "source_count": len(source_skills),
        "cached_count": len(cached_skills),
        "ok_count": ok_count,
        "missing": missing,
        "ghost": ghost,
        "cached_version": cached_version,
        "cache_path": str(cache_dir),
    }

    if status == "stale":
        result["fix_message"] = (
            "Plugin cache is stale — run: claude plugin update bitwize-music "
            "— or use --plugin-dir for local development"
        )

    return result


# ---------------------------------------------------------------------------
# Tool functions
# ---------------------------------------------------------------------------


async def get_plugin_version() -> str:
    """Get the current and stored plugin version.

    Compares the installed plugin version (.claude-plugin/plugin.json) with
    the last version whose migrations were processed
    (state.last_migrated_version). ``needs_upgrade`` is true when migration
    notes are still pending — see ``get_pending_migrations``.

    Returns:
        JSON with stored_version, current_version, last_migrated_version,
        pending_migration_count, and needs_upgrade flag
    """
    state = _shared.cache.get_state()
    stored = state.get("plugin_version")

    # Read current version via shared helper (handles missing file / bad JSON).
    current_raw = _read_plugin_version()
    current = None if current_raw == "unknown" else current_raw

    pending = indexer.get_pending_migrations(state, _shared.PLUGIN_ROOT)

    return _safe_json({
        "stored_version": stored,
        "current_version": current,
        "last_migrated_version": pending["last_migrated_version"],
        "pending_migration_count": len(pending["pending"]),
        "needs_upgrade": bool(pending["pending"]),
        "plugin_root": str(_shared.PLUGIN_ROOT),
    })


async def get_pending_migrations() -> str:
    """List plugin migration notes not yet processed since the last upgrade.

    Compares the installed plugin version against the last version whose
    migrations were acknowledged (``state.last_migrated_version``) and returns
    the pending migration notes (frontmatter + body), sorted ascending by
    version. A pre-tracking state (``last_migrated_version`` null) surfaces the
    full backlog once. Call this at session start (Step 4.5); after processing
    the notes, call ``acknowledge_migrations`` so they stop surfacing.

    Returns:
        JSON with installed_version, last_migrated_version, reason
        ("untracked" | "upgrade" | "current" | "unknown"), count,
        pending[] (each with version, summary, categories, actions, body, file),
        and malformed[] — notes in the pending range that could not be parsed,
        each with file, path and reason, so session start can show them
        instead of skipping their upgrade actions silently (#676).
    """
    state = _shared.cache.get_state()
    result = indexer.get_pending_migrations(state, _shared.PLUGIN_ROOT)
    result["count"] = len(result["pending"])
    return _safe_json(result)


async def acknowledge_migrations(version: str = "") -> str:
    """Record that plugin migrations up to a version have been processed.

    Advances ``state.last_migrated_version`` so already-seen migration notes
    stop surfacing on subsequent session starts. Call after processing the
    notes from ``get_pending_migrations``. With no version, acknowledges
    everything up to the currently-installed plugin version.

    Args:
        version: Version through which migrations are acknowledged. Empty
            string acknowledges up to the currently-installed version.

    Returns:
        JSON with the new last_migrated_version (or an error).
    """
    result = _shared.cache.acknowledge_migrations(version or None)
    return _safe_json(result)


async def check_venv_health() -> str:
    """Check if venv packages match requirements.txt pinned versions.

    Compares installed package versions in the plugin venv against
    the pinned versions in requirements.txt. Useful for detecting
    version drift after plugin upgrades.

    Returns:
        JSON with status ("ok", "stale", "no_venv", "error"),
        mismatches, missing packages, counts, and fix command.
    """
    venv_python_path = venv_python()
    if not venv_python_path.exists():
        return _safe_json({
            "status": "no_venv",
            "message": "Venv not found at ~/.bitwize-music/venv",
        })

    assert _shared.PLUGIN_ROOT is not None
    req_path = _shared.PLUGIN_ROOT / "requirements.txt"
    requirements = _parse_requirements(req_path)
    if not requirements:
        return _safe_json({
            "status": "error",
            "message": f"Cannot read or parse {req_path}",
        })

    mismatches = []
    missing = []
    ok_count = 0

    for pkg, required_version in sorted(requirements.items()):
        try:
            installed_version = importlib.metadata.version(pkg)
            if installed_version == required_version:
                ok_count += 1
            else:
                mismatches.append({
                    "package": pkg,
                    "required": required_version,
                    "installed": installed_version,
                })
        except importlib.metadata.PackageNotFoundError:
            missing.append({
                "package": pkg,
                "required": required_version,
            })

    checked = len(requirements)
    status = "ok" if not mismatches and not missing else "stale"

    result = {
        "status": status,
        "checked": checked,
        "ok_count": ok_count,
        "mismatches": mismatches,
        "missing": missing,
    }

    if status == "stale":
        result["fix_command"] = (
            f'"{venv_python_path}" -m pip install -r "{req_path}"'
        )

    return _safe_json(result)


async def health_check(runtime: Literal["claude", "codex"] = "claude") -> str:
    """Check dependencies, skills, and album slug collisions at session startup.

    Args:
        runtime: Calling host. "claude" (default) uses Claude Code's skill
            diagnostics. "codex" counts the installed skill files. Check
            Codex registration in the skill picker or with skills/list.

    Returns:
        JSON with overall status ("ok", "warn", "fail"), per-check
        summaries, raw results for venv and skills, an album slug
        collision section ("not_checked" if the workspace cannot be verified),
        and a suno section with the reminder setting (null when unknown).
        Claude Code gets registration details or setup instructions.
        Codex checks registration in the active host.
        The Suno check's "info" status leaves the overall status unchanged.
    """
    checks: list[dict[str, Any]] = []

    # --- Venv check ---
    venv_raw = json.loads(await check_venv_health())
    venv_status = venv_raw.get("status", "error")
    if venv_status == "ok":
        checks.append({"name": "venv", "status": "ok",
                        "detail": f"{venv_raw.get('checked', 0)} packages verified"})
    elif venv_status == "stale":
        parts = []
        if venv_raw.get("mismatches"):
            parts.append(f"{len(venv_raw['mismatches'])} outdated")
        if venv_raw.get("missing"):
            parts.append(f"{len(venv_raw['missing'])} missing")
        checks.append({"name": "venv", "status": "warn",
                        "detail": ", ".join(parts),
                        "fix": venv_raw.get("fix_command")})
    elif venv_status == "no_venv":
        checks.append({"name": "venv", "status": "fail",
                        "detail": "Venv not found at ~/.bitwize-music/venv"})
    else:
        checks.append({"name": "venv", "status": "fail",
                        "detail": venv_raw.get("message", venv_status)})

    # --- Skill check ---
    skills_raw = _check_skill_registration(runtime)
    skills_status = skills_raw.get("status", "error")
    if skills_status == "ok":
        checks.append({"name": "skills", "status": "ok",
                        "detail": f"{skills_raw.get('ok_count', 0)} skills registered"})
    elif skills_status == "stale":
        parts = []
        if skills_raw.get("missing"):
            parts.append(f"{len(skills_raw['missing'])} missing: {', '.join(skills_raw['missing'])}")
        if skills_raw.get("ghost"):
            parts.append(f"{len(skills_raw['ghost'])} ghost: {', '.join(skills_raw['ghost'])}")
        checks.append({"name": "skills", "status": "warn",
                        "detail": "; ".join(parts),
                        "fix": skills_raw.get("fix_message")})
    elif skills_status == "no_cache":
        checks.append({"name": "skills", "status": "warn",
                        "detail": "No plugin cache found",
                        "fix": skills_raw.get("fix_message")})
    elif skills_status == "not_checked":
        checks.append({"name": "skills", "status": "info",
                        "detail": skills_raw["message"]})
    else:
        checks.append({"name": "skills", "status": "fail",
                        "detail": skills_raw.get("message", skills_status)})

    # --- Album slug collision check (#392) ---
    raw = indexer.read_config()
    error = (_shared.workspace_config_error(raw) if raw is not None
             else "Cannot read or parse ~/.bitwize-music/config.yaml.")
    current = indexer.build_config_section(raw or {})
    # Reading the cache can refresh it. Never do that with a partial config.
    state = _shared.cache.get_state() if not error and _shared.cache is not None else {}
    reminder = current["generation"]["suno_mcp_reminder"]
    # Setup supports an explicit preference even before the workspace is complete.
    generation = (raw or {}).get("generation")
    if error and _shared.cache is not None and not (
        isinstance(generation, dict) and "suno_mcp_reminder" in generation
    ):
        reminder = None
    if not error and state.get("config") != current:
        error = "Cached settings differ from config.yaml. Run rebuild_state first."

    album_collisions = state.get("album_collisions", [])
    if error:
        collisions_raw: dict[str, Any] = {"status": "not_checked", "fix": error}
        checks.append({"name": "collisions", "status": "warn",
                       "detail": "Album slug collisions not checked", "fix": error})
    elif album_collisions:
        slugs = ", ".join(c.get("slug", "?") for c in album_collisions)
        rename = "$bitwize-music:rename" if runtime == "codex" else "/bitwize-music:rename"
        fix = (f"Rename one album with {rename} or move its "
               "directory, then run rebuild_state.")
        collisions_raw = {
            "status": "collision",
            "collisions": album_collisions,
            "fix": fix,
        }
        checks.append({"name": "collisions", "status": "warn",
                        "detail": (f"{len(album_collisions)} album slug "
                                   f"collision(s): {slugs}"),
                        "fix": fix})
    else:
        collisions_raw = {"status": "ok"}
        checks.append({"name": "collisions", "status": "ok",
                        "detail": "No album slug collisions"})

    # --- Suno MCP server (optional, so "info" rather than "warn" when missing) ---
    suno_raw = _check_suno_mcp(runtime, reminder)
    if suno_raw["status"] == "configured":
        first = suno_raw["servers"][0]
        checks.append({"name": "suno", "status": "ok",
                        "detail": (f"Suno MCP server configured as "
                                   f"'{first['name']}' ({first['scope']})")})
    elif suno_raw["status"] == "not_checked":
        checks.append({"name": "suno", "status": "info", "detail": suno_raw["message"]})
    else:
        checks.append({"name": "suno", "status": "info",
                        "detail": "Suno MCP server not configured (optional)",
                        "fix": SUNO_MCP_FIX["add"]})

    # --- Overall status ("info" is neither a warning nor a failure) ---
    statuses = [c["status"] for c in checks]
    if "fail" in statuses:
        overall = "fail"
    elif "warn" in statuses:
        overall = "warn"
    else:
        overall = "ok"

    return _safe_json({
        "status": overall,
        "checks": checks,
        "venv": venv_raw,
        "skills": skills_raw,
        "collisions": collisions_raw,
        "suno": suno_raw,
    })


# ---------------------------------------------------------------------------
# Diagnose
# ---------------------------------------------------------------------------


def _check_config() -> dict[str, Any]:
    """Check config completeness and path accessibility."""
    state = _shared.cache.get_state()
    config = state.get("config", {})

    issues: list[str] = []

    # Required fields
    for field in ("artist_name", "content_root", "audio_root", "documents_root"):
        if not config.get(field):
            issues.append(f"Missing required config field: {field}")

    # Path existence
    for field in ("content_root", "audio_root", "documents_root"):
        path_str = config.get(field, "")
        if path_str:
            p = Path(path_str).expanduser()
            if not p.is_dir():
                issues.append(f"{field} does not exist: {path_str}")

    if issues:
        return {"name": "config", "status": "fail", "detail": "; ".join(issues)}
    return {"name": "config", "status": "ok", "detail": "All required fields set, paths accessible"}


def _check_state_cache() -> dict[str, Any]:
    """Check state cache file integrity."""
    cache_path = Path.home() / ".bitwize-music" / "cache" / "state.json"

    if not cache_path.exists():
        return {"name": "state_cache", "status": "warn",
                "detail": "state.json not found — run rebuild_state()"}

    try:
        data = json.loads(cache_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as e:
        return {"name": "state_cache", "status": "fail",
                "detail": f"Cannot parse state.json: {e}"}

    version = data.get("version", "unknown")
    album_count = len(data.get("albums", {}))
    return {"name": "state_cache", "status": "ok",
            "detail": f"Schema {version}, {album_count} album(s)"}


def _check_disk_space() -> dict[str, Any]:
    """Check disk space on audio root."""
    state = _shared.cache.get_state()
    audio_root = state.get("config", {}).get("audio_root", "")
    if not audio_root:
        return {"name": "disk_space", "status": "warn",
                "detail": "audio_root not configured"}

    p = Path(audio_root).expanduser()
    if not p.exists():
        return {"name": "disk_space", "status": "warn",
                "detail": f"audio_root does not exist: {audio_root}"}

    usage = shutil.disk_usage(str(p))
    free_gb = usage.free / (1024 ** 3)
    total_gb = usage.total / (1024 ** 3)

    if free_gb < 1.0:
        return {"name": "disk_space", "status": "fail",
                "detail": f"{free_gb:.1f} GB free of {total_gb:.0f} GB on audio root"}
    if free_gb < 5.0:
        return {"name": "disk_space", "status": "warn",
                "detail": f"{free_gb:.1f} GB free of {total_gb:.0f} GB on audio root"}
    return {"name": "disk_space", "status": "ok",
            "detail": f"{free_gb:.1f} GB free of {total_gb:.0f} GB on audio root"}


def _check_ffmpeg() -> dict[str, Any]:
    """Check if ffmpeg is available."""
    if shutil.which("ffmpeg"):
        return {"name": "ffmpeg", "status": "ok", "detail": "Found in PATH"}
    return {"name": "ffmpeg", "status": "warn",
            "detail": "Not found — needed for promo videos and audio conversion"}


def _check_database() -> dict[str, Any]:
    """Check database connectivity if enabled."""
    # From config.yaml itself: the state cache keeps only enabled, host and
    # name, and leaves the login out on purpose.
    from tools.database.connection import get_db_config

    db_config = get_db_config()
    if not db_config:
        return {"name": "database", "status": "ok",
                "detail": "Not enabled (optional)"}

    for field in ("host", "name", "user"):
        if not db_config.get(field):
            return {"name": "database", "status": "fail",
                    "detail": f"Database enabled but missing field: {field}"}

    try:
        import psycopg2
        conn = psycopg2.connect(
            host=db_config["host"],
            port=db_config.get("port", 5432),
            dbname=db_config["name"],
            user=db_config["user"],
            password=db_config.get("password", ""),
            connect_timeout=5,
        )
        conn.close()
        return {"name": "database", "status": "ok", "detail": "Connected successfully"}
    except ImportError:
        return {"name": "database", "status": "fail",
                "detail": "psycopg2 not installed — pip install psycopg2-binary"}
    except Exception as e:
        return {"name": "database", "status": "fail",
                "detail": f"Connection failed: {e}"}


def _check_cloud() -> dict[str, Any]:
    """Check cloud config if enabled."""
    # From config.yaml itself: the state cache doesn't keep the cloud section.
    from tools.shared.config import coerce_yaml_bool, load_config

    cloud = (load_config() or {}).get("cloud") or {}
    if not coerce_yaml_bool(cloud.get("enabled", False), default=False, context="cloud.enabled"):
        return {"name": "cloud", "status": "ok",
                "detail": "Not enabled (optional)"}

    provider = cloud.get("provider", "")
    if provider == "r2":
        r2 = cloud.get("r2") or {}
        missing = [f for f in ("account_id", "access_key_id", "secret_access_key", "bucket")
                   if not r2.get(f)]
        if missing:
            return {"name": "cloud", "status": "fail",
                    "detail": f"R2 enabled but missing: {', '.join(missing)}"}
    elif provider == "s3":
        s3 = cloud.get("s3") or {}
        missing = [f for f in ("access_key_id", "secret_access_key", "bucket")
                   if not s3.get(f)]
        if missing:
            return {"name": "cloud", "status": "fail",
                    "detail": f"S3 enabled but missing: {', '.join(missing)}"}
    elif not provider:
        return {"name": "cloud", "status": "fail",
                "detail": "Cloud enabled but no provider set"}

    return {"name": "cloud", "status": "ok",
            "detail": f"Provider: {provider}, configured"}


async def diagnose() -> str:
    """Run comprehensive health checks on the plugin environment.

    Checks config completeness, state cache integrity, disk space,
    tool availability, and optional service connectivity.

    Returns:
        JSON with per-check results and overall status
    """
    checks = [
        _check_config(),
        _check_state_cache(),
        _check_disk_space(),
        _check_ffmpeg(),
        _check_database(),
        _check_cloud(),
    ]

    # Add venv check (reuse existing logic)
    venv_result = json.loads(await check_venv_health())
    venv_status = venv_result.get("status", "error")
    if venv_status == "ok":
        checks.append({"name": "venv", "status": "ok",
                        "detail": f"{venv_result.get('checked', 0)} packages verified"})
    elif venv_status == "stale":
        mismatches = venv_result.get("mismatches", [])
        missing = venv_result.get("missing", [])
        parts = []
        if mismatches:
            parts.append(f"{len(mismatches)} outdated")
        if missing:
            parts.append(f"{len(missing)} missing")
        checks.append({"name": "venv", "status": "warn",
                        "detail": ", ".join(parts),
                        "fix": venv_result.get("fix_command")})
    else:
        checks.append({"name": "venv", "status": "fail",
                        "detail": venv_result.get("message", venv_status)})

    # Add skill registration check
    skills_result = _check_skill_registration()
    skills_status = skills_result.get("status", "error")
    if skills_status == "ok":
        checks.append({"name": "skills", "status": "ok",
                        "detail": f"{skills_result.get('ok_count', 0)} skills registered"})
    elif skills_status == "stale":
        parts = []
        if skills_result.get("missing"):
            parts.append(f"{len(skills_result['missing'])} missing")
        if skills_result.get("ghost"):
            parts.append(f"{len(skills_result['ghost'])} ghost")
        checks.append({"name": "skills", "status": "warn",
                        "detail": ", ".join(parts),
                        "fix": skills_result.get("fix_message")})
    else:
        checks.append({"name": "skills", "status": "warn",
                        "detail": skills_result.get("message", skills_status)})

    # Add version check
    version_result = json.loads(await get_plugin_version())
    if version_result.get("needs_upgrade"):
        count = version_result.get("pending_migration_count", 0)
        checks.append({"name": "plugin_version", "status": "warn",
                        "detail": f"{count} migration note(s) pending up to "
                                  f"v{version_result.get('current_version')} — run get_pending_migrations"})
    else:
        checks.append({"name": "plugin_version", "status": "ok",
                        "detail": f"v{version_result.get('current_version', 'unknown')}"})

    # Overall status
    statuses = [c["status"] for c in checks]
    if "fail" in statuses:
        overall = "fail"
    elif "warn" in statuses:
        overall = "warn"
    else:
        overall = "ok"

    return _safe_json({
        "status": overall,
        "checks": checks,
        "total": len(checks),
        "ok": statuses.count("ok"),
        "warn": statuses.count("warn"),
        "fail": statuses.count("fail"),
    })


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------

def register(mcp: Any) -> None:
    """Register plugin version, health check, venv, and diagnostic tools."""
    mcp.tool()(get_plugin_version)
    mcp.tool()(get_pending_migrations)
    mcp.tool()(acknowledge_migrations)
    mcp.tool()(check_venv_health)
    mcp.tool()(health_check)
    mcp.tool()(diagnose)
