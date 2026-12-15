#!/usr/bin/env python3
"""
MCP server for bitwize-music plugin.

Provides structured access to albums, tracks, sessions, config, paths,
and track content without shelling out to Python or reading files manually.

Transport: stdio

Usage:
    python3 servers/bitwize-music-server/server.py

Tool handlers are organized into modules under ``handlers/``:

    core            - Albums, tracks, sessions, config, search, paths
    content         - Overrides, reference files, clipboard formatting
    text_analysis   - Homographs, artist names, pronunciation, explicit content
    lyrics_analysis - Syllable counting, readability, rhyme analysis, plagiarism
    album_ops       - Album structure validation and creation
    gates           - Pre-generation gates and release readiness checks
    streaming       - Streaming URL management
    skills          - Skills listing and detail queries
    status          - Album status transitions and track creation
    promo           - Promo directory status and content retrieval
    health          - Plugin version and venv health checks
    ideas           - Idea management (create, update)
    rename          - Album and track renaming
    processing      - Audio mastering, sheet music, promo videos, mix polishing
    database        - Tweet/promo management via PostgreSQL
    maintenance     - Reset mastering, legacy cleanup, audio layout migration
"""
from __future__ import annotations

import logging
import os
import sys
import threading
from pathlib import Path
from typing import Any

# Derive plugin root from environment or file location
# Check CLAUDE_PLUGIN_ROOT first (standard env var), then PLUGIN_ROOT (legacy), then derive from file
PLUGIN_ROOT = Path(
    os.environ.get("CLAUDE_PLUGIN_ROOT") or
    os.environ.get("PLUGIN_ROOT") or
    Path(__file__).resolve().parent.parent.parent
)

# Add plugin root to sys.path for tools.* imports
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

# Add server directory to sys.path for handlers package imports
SERVER_DIR = Path(__file__).resolve().parent
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

# Configure logging to stderr (critical for stdio transport - never print to stdout)
logging.basicConfig(
    level=logging.INFO,
    format="%(levelname)s %(name)s: %(message)s",
    stream=sys.stderr,
)
logger = logging.getLogger(__name__)

# Try to import MCP SDK.
#
# mcp 2.x restructured `mcp.server.fastmcp`'s FastMCP into `mcp.server.mcpserver`'s
# MCPServer and shipped no compat shim (#537). Both classes expose the same surface
# this server uses — `Server(name)`, a no-kwargs `.tool()` decorator, and
# `.run(transport="stdio")` — and both build tool schemas from the handler signature
# via `inspect.signature(fn, eval_str=True)`, so the two lines generate byte-identical
# wire schemas for all registered tools (locked by tests/unit/state/test_tool_schema_parity.py).
#
# 2.x is tried first so that the fallback branch is what the test suite's fake
# `mcp.server.fastmcp` stub satisfies when no SDK is installed at all. Supporting both
# decouples the plugin upgrade from the user's venv upgrade: the venv is updated by
# hand, so a hard cutover would break every existing install the moment the plugin
# updated. `check_venv_health` reports the pin drift and lets users move at their pace.
#
# `_MCPServer` is annotated `Any` rather than left to inference on purpose: only
# one of the two imports resolves on any given box, so mypy's view of this name —
# and therefore whether a `type: ignore` here is required or unused — would
# otherwise depend on which SDK the machine running it happens to have installed.
# `Any` makes the file typecheck identically on both lines.
_MCPServer: Any = None

# 2.x takes an explicit `version`; 1.x's FastMCP has no such parameter and
# hardcodes the SDK's own version instead. See the instantiation below.
_MCP_ACCEPTS_VERSION = False

try:
    from mcp.server.mcpserver import MCPServer

    _MCPServer = MCPServer
    _MCP_ACCEPTS_VERSION = True
except ImportError:
    try:
        # mcp >= 2.1.1 ships `mcp/server/fastmcp.py` as a migration hint that raises
        # ModuleNotFoundError on import, so at runtime this behaves exactly as if the
        # module were absent. mypy reads that stub, though, and finds no `FastMCP`.
        # The ignore is needed only where 2.1.1+ is installed; `unused-ignore` keeps it
        # legal under warn_unused_ignores on 1.x, 2.0.0-2.1.0, and CI's lint venv (no mcp).
        # It must stay on the `from` line: mypy reports the error there, not on the name.
        from mcp.server.fastmcp import (  # type: ignore[attr-defined, unused-ignore]
            FastMCP,
        )

        _MCPServer = FastMCP
    except ImportError:
        pass

if _MCPServer is None:
    print("=" * 70, file=sys.stderr)
    print("ERROR: MCP SDK not installed", file=sys.stderr)
    print("=" * 70, file=sys.stderr)
    print("", file=sys.stderr)
    print("The bitwize-music MCP server requires the MCP SDK.", file=sys.stderr)
    print("", file=sys.stderr)
    print("Install with ONE of these methods:", file=sys.stderr)
    print("", file=sys.stderr)
    print("  1. User install (recommended):", file=sys.stderr)
    print('     pip install --user "mcp[cli]>=1.28.1,<3" pyyaml', file=sys.stderr)
    print("", file=sys.stderr)
    print("  2. Using pipx:", file=sys.stderr)
    print('     pipx install "mcp<3"', file=sys.stderr)
    print("", file=sys.stderr)
    print("  3. Virtual environment:", file=sys.stderr)
    if sys.platform == "win32":
        _venv_create_hint = r'py -3 -m venv "%USERPROFILE%\.bitwize-music\venv"'
        _venv_python_hint = r"%USERPROFILE%\.bitwize-music\venv\Scripts\python.exe"
    else:
        _venv_create_hint = "python3 -m venv ~/.bitwize-music/venv"
        _venv_python_hint = "$HOME/.bitwize-music/venv/bin/python3"
    print(f"     {_venv_create_hint}", file=sys.stderr)
    print(
        f'     "{_venv_python_hint}" -m pip install "mcp[cli]>=1.28.1,<3" pyyaml',
        file=sys.stderr,
    )
    print("", file=sys.stderr)
    print("After installing, restart Claude Code to reload the plugin.", file=sys.stderr)
    print("=" * 70, file=sys.stderr)
    sys.exit(1)

# Import from plugin's tools
from datetime import UTC

import tools.state.indexer as _indexer
from tools.state.indexer import (
    CONFIG_FILE,
    CURRENT_VERSION,
    STATE_FILE,
    _read_plugin_version,
    build_state,
    carry_migration_tracking,
    incremental_update,
    read_config,
    read_state,
    write_state,
)
from tools.state.parsers import parse_album_readme, parse_track_file  # noqa: F401

# Initialize the MCP server (FastMCP on mcp 1.x, MCPServer on 2.x — see the import above).
#
# `version` lands in serverInfo on the `initialize` response. 2.x accepts it and would
# otherwise default to "", so pass the plugin version — far more useful to a client than
# either the empty string or 1.x's hardcoded SDK version. 1.x has no such parameter, so
# it keeps reporting the SDK version exactly as it does today; nothing regresses there.
_server_kwargs = (
    {"version": _read_plugin_version(PLUGIN_ROOT) or ""} if _MCP_ACCEPTS_VERSION else {}
)
mcp = _MCPServer("bitwize-music-mcp", **_server_kwargs)


# ---------------------------------------------------------------------------
# StateCache — in-memory state with lazy loading and staleness detection
# ---------------------------------------------------------------------------

class StateCache:
    """In-memory cache for state data with lazy loading and staleness detection.

    Thread-safe: all public methods acquire a lock before accessing state.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._state: dict[str, Any] | None = None
        self._state_mtime: float = 0.0
        self._config_mtime: float = 0.0

    def get_state(self) -> dict[str, Any]:
        """Get state, loading from disk if needed or stale."""
        with self._lock:
            if self._is_stale() or self._state is None:
                logger.debug("State cache miss, loading from disk")
                self._load_from_disk()
            return self._state or {}

    def rebuild(self) -> dict[str, Any]:
        """Force full rebuild from markdown files.

        Thread-safe: holds the lock for the session-preservation and
        write phase so concurrent update_session() calls are not lost.
        """
        logger.info("Starting full state rebuild")
        config = read_config()
        if config is None:
            # read_config gives None for a missing file and for one that exists
            # but cannot be read or parsed — say which (#679 item 9).
            if CONFIG_FILE.exists():
                logger.error("Config at %s cannot be read or parsed", CONFIG_FILE)
                return {"error": (
                    f"Config at {CONFIG_FILE} exists but could not be read or "
                    f"parsed as a YAML mapping of settings — fix the file "
                    f"(see /bitwize-music:configure)"
                )}
            logger.error("Config not found at %s", CONFIG_FILE)
            return {"error": f"Config not found at {CONFIG_FILE}"}

        try:
            state = build_state(config, plugin_root=PLUGIN_ROOT)
        except Exception as e:
            logger.error("State build failed: %s", e)
            return {"error": f"State build failed: {e}"}

        # Lock for the read-existing → merge-session → write cycle
        # so concurrent update_session() writes are not overwritten.
        with self._lock:
            existing = read_state()
            if existing and "session" in existing:
                state["session"] = existing["session"]
            # Don't let a rebuild silently acknowledge migrations — carry the
            # prior last_migrated_version forward (issue #320).
            carry_migration_tracking(state, existing)
            write_state(state)
            self._state = state
            self._update_mtimes()

        album_count = len(state.get("albums", {}))
        track_count = sum(
            len(a.get("tracks", {})) for a in state.get("albums", {}).values()
        )
        logger.info(
            "State rebuilt: %d albums, %d tracks", album_count, track_count
        )
        return state

    def update_session(self, **kwargs: Any) -> dict[str, Any]:
        """Update session fields and persist.

        Thread-safe: holds the lock for the entire read-modify-write cycle
        to prevent concurrent updates from overwriting each other.
        """
        from datetime import datetime

        with self._lock:
            if self._is_stale() or self._state is None:
                self._load_from_disk()
            state = self._state
            if not state:
                logger.warning("Cannot update session: no state available")
                return {"error": "No state available"}
            if "error" in state:
                logger.warning("Cannot update session: state has error")
                return {"error": f"State has error: {state['error']}"}

            session = state.get("session", {})

            if kwargs.get("clear"):
                logger.info("Clearing session data")
                session = {
                    "last_album": None,
                    "last_track": None,
                    "last_phase": None,
                    "pending_actions": [],
                    "updated_at": None,
                }
            else:
                if kwargs.get("album") is not None:
                    session["last_album"] = kwargs["album"]
                    logger.debug("Session album set to: %s", kwargs["album"])
                if kwargs.get("track") is not None:
                    session["last_track"] = kwargs["track"]
                if kwargs.get("phase") is not None:
                    session["last_phase"] = kwargs["phase"]
                if kwargs.get("action"):
                    actions = session.get("pending_actions", [])
                    actions.append(kwargs["action"])
                    session["pending_actions"] = actions

            session["updated_at"] = datetime.now(UTC).isoformat()
            state["session"] = session
            write_state(state)
            self._update_mtimes()
            return session  # type: ignore[no-any-return]

    def acknowledge_migrations(self, version: str | None = None) -> dict[str, Any]:
        """Record that plugin migrations through ``version`` are processed.

        Advances ``last_migrated_version`` in state and persists so already
        seen migrations stop surfacing on subsequent session starts. When
        ``version`` is falsy, the currently-installed plugin version is used
        (acknowledge everything up to current). See issue #320.

        Thread-safe: holds the lock for the read-modify-write cycle.
        """
        with self._lock:
            if self._is_stale() or self._state is None:
                self._load_from_disk()
            state = self._state
            if not state:
                logger.warning("Cannot acknowledge migrations: no state available")
                return {"error": "No state available"}
            if "error" in state:
                return {"error": f"State has error: {state['error']}"}

            target = version or _read_plugin_version(PLUGIN_ROOT)
            if not target:
                # Never write a null target: it would un-acknowledge every
                # migration and resurface the full backlog next session (#320).
                logger.warning(
                    "Cannot acknowledge migrations: installed plugin version "
                    "unavailable and no version supplied"
                )
                return {"error": "Cannot determine version to acknowledge"}
            state["last_migrated_version"] = target
            write_state(state)
            self._update_mtimes()
            logger.info("Acknowledged migrations through %s", target)
            return {"last_migrated_version": target}

    def _is_stale(self) -> bool:
        """Check if cached state is stale."""
        try:
            if STATE_FILE.exists():
                current_state_mtime = STATE_FILE.stat().st_mtime
                if current_state_mtime != self._state_mtime:
                    logger.debug("State file mtime changed, cache is stale")
                    return True
            if CONFIG_FILE.exists():
                current_config_mtime = CONFIG_FILE.stat().st_mtime
                if current_config_mtime != self._config_mtime:
                    logger.debug("Config file mtime changed, cache is stale")
                    return True
        except OSError as e:
            logger.debug("Staleness check OSError: %s", e)
            return True
        return False

    def _load_from_disk(self) -> None:
        """Load state from disk into memory.

        If the on-disk state has a different schema version than the running
        code, an inline rebuild is performed (preserving session data).  This
        handles the upgrade path transparently.
        """
        self._state = read_state()
        self._update_mtimes()
        if self._state is None:
            logger.warning("No state file found, will need rebuild")
        else:
            version = self._state.get("version", "")
            if version != CURRENT_VERSION:
                logger.info(
                    "State version %s != current %s, auto-rebuilding",
                    version, CURRENT_VERSION,
                )
                config = read_config()
                if config is not None:
                    try:
                        session = self._state.get("session", {})
                        old_state = self._state
                        state = build_state(config, plugin_root=PLUGIN_ROOT)
                        state["session"] = session
                        # Preserve migration tracking across the auto-rebuild
                        # so an upgrade is not silently marked current (#320).
                        carry_migration_tracking(state, old_state)
                        write_state(state)
                        self._state = state
                        self._update_mtimes()
                        logger.info(
                            "Auto-rebuild complete (v%s -> v%s)",
                            version, CURRENT_VERSION,
                        )
                    except Exception:
                        logger.warning(
                            "Auto-rebuild failed, using existing state",
                            exc_info=True,
                        )
                else:
                    logger.warning("Config not found, cannot auto-rebuild")
            else:
                self._refresh_if_config_changed()
                album_count = len((self._state or {}).get("albums", {}))
                logger.debug("Loaded state from disk: %d albums", album_count)

    def _refresh_if_config_changed(self) -> None:
        """Bring the state up to date when config.yaml changed after it was built.

        The state's config section records the config file's mtime from when it
        was built. A different mtime means the config was edited since, and
        without a refresh every tool keeps answering from the old settings until
        someone runs rebuild_state. ``incremental_update`` re-reads the config
        and rescans only what the change calls for; when it cannot work with the
        state it has, a full rebuild takes over, keeping the session and the
        migration tracking. Any failure leaves the loaded state in place.
        """
        state = self._state
        if not _indexer.AUTO_REFRESH_ON_CONFIG_CHANGE or state is None:
            return
        section = state.get("config")
        recorded = section.get("config_mtime") if isinstance(section, dict) else None
        if isinstance(recorded, bool) or not isinstance(recorded, (int, float)):
            return
        try:
            if not CONFIG_FILE.exists():
                return
            current = CONFIG_FILE.stat().st_mtime
        except OSError:
            return
        if current == recorded:
            return

        config = read_config()
        if config is None:
            logger.warning("Config changed but cannot be read; keeping the cached state")
            return
        try:
            refreshed = incremental_update(state, config)
            if refreshed is None:
                refreshed = build_state(config, plugin_root=PLUGIN_ROOT)
                refreshed["session"] = state.get("session", {})
                carry_migration_tracking(refreshed, state)
            write_state(refreshed)
        except Exception:
            logger.warning(
                "Refresh after a config change failed; using the cached state", exc_info=True,
            )
            return
        self._state = refreshed
        self._update_mtimes()
        logger.info("Config changed since the state was built; state refreshed")

    def _update_mtimes(self) -> None:
        """Update cached mtime values."""
        try:
            if STATE_FILE.exists():
                self._state_mtime = STATE_FILE.stat().st_mtime
            if CONFIG_FILE.exists():
                self._config_mtime = CONFIG_FILE.stat().st_mtime
        except OSError:
            pass

    def get_state_ref(self) -> dict[str, Any]:
        """Get a direct reference to the current in-memory state dict.

        Unlike get_state(), this does NOT check for staleness or reload from
        disk. Use only when you need to mutate the state object that album/track
        references point into (e.g., after writing a file and updating the cache
        in-place).
        """
        return self._state or {}


# Global cache instance
cache = StateCache()


# ---------------------------------------------------------------------------
# Initialize shared state for handler modules
# ---------------------------------------------------------------------------

from handlers import _shared

_shared.cache = cache
_shared.PLUGIN_ROOT = PLUGIN_ROOT


# ---------------------------------------------------------------------------
# Register all handler modules
# ---------------------------------------------------------------------------

from handlers import (
    album_art,
    album_fields,
    album_generation,
    album_ops,
    content,
    core,
    database,
    gates,
    generation,
    health,
    ideas,
    lyric_video,
    lyrics_analysis,
    maintenance,
    music_video,
    playback,
    processing,
    promo,
    promo_clip,
    release_kit,
    rename,
    skills,
    status,
    streaming,
    studio,
    suno_midi,
    suno_release,
    suno_sounds,
    suno_voices,
    take_check,
    take_edit,
    take_extend,
    text_analysis,
)

# Wrap mcp.tool so every handler returns a structured JSON error instead of
# leaking a slug-validation ValueError to the MCP layer (#443). Must run before
# the per-module register() calls below.
_shared.install_error_boundary(mcp)

core.register(mcp)
content.register(mcp)
text_analysis.register(mcp)
lyrics_analysis.register(mcp)
album_ops.register(mcp)
album_art.register(mcp)
album_fields.register(mcp)
gates.register(mcp)
generation.register(mcp)
take_check.register(mcp)
take_edit.register(mcp)
take_extend.register(mcp)
suno_sounds.register(mcp)
lyric_video.register(mcp)
promo_clip.register(mcp)
music_video.register(mcp)
suno_voices.register(mcp)
album_generation.register(mcp)
suno_release.register(mcp)
suno_midi.register(mcp)
playback.register(mcp)
studio.register(mcp)
streaming.register(mcp)
skills.register(mcp)
status.register(mcp)
promo.register(mcp)
health.register(mcp)
ideas.register(mcp)
rename.register(mcp)
release_kit.register(mcp)
processing.register(mcp)
database.register(mcp)
maintenance.register(mcp)


# ---------------------------------------------------------------------------
# Re-exports for backward compatibility (tests import server.X)
# ---------------------------------------------------------------------------

# Status constants and shared helpers (used by tests)
from handlers._shared import (  # noqa: F401
    _CROSS_TRACK_STOPWORDS,
    _GENRE_ALIASES,
    _MARKDOWN_LINK_RE,
    _RE_CODE_BLOCK,
    _RE_SECTION,
    _SECTION_NAMES,
    _SECTION_TAG_RE,
    _STREAMING_PLATFORMS,
    _WORD_TOKEN_RE,
    ALBUM_COMPLETE,
    ALBUM_CONCEPT,
    ALBUM_IN_PROGRESS,
    ALBUM_RELEASED,
    ALBUM_RESEARCH_COMPLETE,
    ALBUM_SOURCES_VERIFIED,
    ALBUM_VALID_STATUSES,
    STATUS_UNKNOWN,
    TRACK_COMPLETED_STATUSES,
    TRACK_FINAL,
    TRACK_GENERATED,
    TRACK_IN_PROGRESS,
    TRACK_NOT_STARTED,
    TRACK_SOURCES_PENDING,
    TRACK_SOURCES_VERIFIED,
    _derive_title_from_slug,
    _extract_code_block,
    _extract_markdown_section,
    _find_album_or_error,
    _find_wav_source_dir,
    _get_valid_genres,
    _normalize_slug,
    _resolve_audio_dir,
    _safe_json,
    _update_frontmatter_block,
)
from handlers.album_art import (  # noqa: F401
    generate_album_art,
    get_album_art_plan,
    import_album_art,
    save_album_art_candidates,
)
from handlers.album_fields import (  # noqa: F401
    sync_album_tracklist,
    update_album_field,
)

# Album ops tools
from handlers.album_generation import get_album_generation_plan  # noqa: F401
from handlers.album_ops import (  # noqa: F401
    create_album_structure,
    get_album_full,
    validate_album_structure,
)

# Content tools
from handlers.content import (  # noqa: F401
    format_for_clipboard,
    get_reference,
    load_override,
)

# Core tools
from handlers.core import (  # noqa: F401
    extract_section,
    find_album,
    get_album_progress,
    get_config,
    get_ideas,
    get_pending_verifications,
    get_python_command,
    get_session,
    get_track,
    list_albums,
    list_track_files,
    list_tracks,
    rebuild_state,
    resolve_path,
    resolve_track_file,
    search,
    update_session,
    update_track_field,
)

# Database tools
from handlers.database import (  # noqa: F401
    db_create_tweet,
    db_delete_tweet,
    db_get_tweet_stats,
    db_init,
    db_list_tweets,
    db_search_tweets,
    db_sync_album,
    db_update_tweet,
)

# Gates tools
from handlers.gates import (  # noqa: F401
    check_streaming_lyrics,
    run_pre_generation_gates,
)

# Suno generation bridge tools
from handlers.generation import (  # noqa: F401
    get_album_workspace,
    get_generation_request,
    get_suno_import_plan,
    log_generation,
    set_album_workspace,
)

# Health tools
from handlers.health import (  # noqa: F401
    acknowledge_migrations,
    check_venv_health,
    diagnose,
    get_pending_migrations,
    get_plugin_version,
    health_check,
)

# Ideas tools
from handlers.ideas import (  # noqa: F401
    create_idea,
    promote_idea,
    update_idea,
)
from handlers.lyric_video import (  # noqa: F401
    get_lyric_video_plan,
    prepare_lyric_video_still,
    save_lyric_video,
)

# Lyrics analysis tools
from handlers.lyrics_analysis import (  # noqa: F401
    analyze_readability,
    analyze_rhyme_scheme,
    check_album_lyrics,
    count_syllables,
    extract_distinctive_phrases,
    validate_section_structure,
)

# Maintenance tools
from handlers.maintenance import (  # noqa: F401
    cleanup_legacy_venvs,
    migrate_audio_layout,
    reset_mastering,
)

# Take-check tools
from handlers.music_video import (  # noqa: F401
    get_music_video_plan,
    get_sung_words,
    plan_music_video_shots,
    save_music_video,
)

# Auditioning tools
from handlers.playback import (  # noqa: F401
    close_song_panes,
    compare_audio,
    get_listen_plan,
    open_song_page,
    play_audio,
    prune_takes_cache,
    stop_audio,
)

# Processing tools
from handlers.processing import (  # noqa: F401
    album_coherence_check,
    album_coherence_correct,
    analyze_audio,
    analyze_mix_issues,
    create_songbook,
    fix_dynamic_track,
    generate_album_sampler,
    generate_promo_videos,
    master_album,
    master_audio,
    master_with_reference,
    measure_album_signature,
    mono_fold_check,
    polish_album,
    polish_and_master_album,
    polish_audio,
    prepare_singles,
    prune_archival,
    publish_sheet_music,
    qc_audio,
    render_codec_preview,
    transcribe_audio,
)

# Promo tools
from handlers.promo import (  # noqa: F401
    get_promo_content,
    get_promo_status,
)

# Promo clip tools
from handlers.promo_clip import get_promo_clip_plan, save_promo_clip  # noqa: F401

# Release kit
from handlers.release_kit import build_release_kit  # noqa: F401

# Rename tools
from handlers.rename import (  # noqa: F401
    rename_album,
    rename_track,
)

# Skills tools
from handlers.skills import (  # noqa: F401
    get_skill,
    list_skills,
)

# Status tools
from handlers.status import (  # noqa: F401
    _ALBUM_STATUS_LEVEL,
    _CANONICAL_ALBUM_STATUS,
    _CANONICAL_TRACK_STATUS,
    _TRACK_STATUS_LEVEL,
    _VALID_ALBUM_TRANSITIONS,
    _VALID_TRACK_STATUSES,
    _VALID_TRACK_TRANSITIONS,
    _check_album_track_consistency,
    _validate_album_transition,
    _validate_track_transition,
    create_track,
    update_album_status,
)

# Streaming tools
from handlers.streaming import (  # noqa: F401
    get_streaming_urls,
    update_streaming_url,
    verify_streaming_urls,
)
from handlers.studio import find_studio_download, open_in_studio  # noqa: F401
from handlers.suno_midi import (  # noqa: F401
    get_midi_score_plan,
    get_suno_midi_plan,
)
from handlers.suno_release import (  # noqa: F401
    get_suno_release_plan,
    set_album_playlist,
    set_album_suno_cover,
)
from handlers.suno_sounds import get_sound_request  # noqa: F401
from handlers.suno_voices import set_track_voice  # noqa: F401
from handlers.take_check import (  # noqa: F401
    evaluate_take_check,
    get_take_check_plan,
)
from handlers.take_edit import get_edit_request  # noqa: F401
from handlers.take_extend import get_extension_request  # noqa: F401

# Text analysis tools
from handlers.text_analysis import (  # noqa: F401
    check_cross_track_repetition,
    check_explicit_content,
    check_homographs,
    check_pronunciation_enforcement,
    extract_links,
    get_lyrics_stats,
    scan_artist_names,
)

# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main() -> None:
    """Start the MCP server."""
    # Enable file-based debug logging if configured
    from tools.shared.logging_config import configure_file_logging
    config = read_config()
    if config:
        configure_file_logging(config)

    logger.info("Starting bitwize-music-state MCP server")
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
