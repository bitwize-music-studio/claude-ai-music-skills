"""Core query tools — albums, tracks, sessions, config, search, paths."""

from __future__ import annotations

import logging
import re
import sys
from pathlib import Path
from typing import Any

from handlers import _shared
from handlers._atomic import atomic_write_text
from handlers._shared import (
    _CODE_BLOCK_SECTIONS,
    _MARKDOWN_LINK_RE,
    _SECTION_NAMES,
    ALBUM_COMPLETE,
    ALBUM_CONCEPT,
    ALBUM_RELEASED,
    STATUS_UNKNOWN,
    TRACK_COMPLETED_STATUSES,
    TRACK_FINAL,
    TRACK_GENERATED,
    TRACK_IN_PROGRESS,
    TRACK_NOT_STARTED,
    _album_dir,
    _extract_code_block,
    _extract_markdown_section,
    _find_track_or_error,
    _normalize_slug,
    _safe_json,
)
from tools.shared.venv import venv_dir, venv_python
from tools.state.indexer import build_config_section, read_config, write_state
from tools.state.parsers import (
    normalize_sources_verified,
    parse_track_file,
    sources_verified_cleared,
)

logger = logging.getLogger(__name__)


# =============================================================================
# Module-specific constants
# =============================================================================

# Fields that can be updated in the track details table
_UPDATABLE_FIELDS = {
    "status": "Status",
    "explicit": "Explicit",
    "suno-link": "Suno Link",
    "suno_link": "Suno Link",
    "sources-verified": "Sources Verified",
    "sources_verified": "Sources Verified",
    "stems": "Stems",
    "pov": "POV",
    # Generation Settings table (templates/track.md § Generation Settings, v6)
    "model": "Model",
    "variety": "Variety",
    "max-mode": "Max Mode",
    "max_mode": "Max Mode",
}

# Rows that live in the `### Generation Settings` table rather than Track Details.
# The row rewrite is scoped to that section so the Generation Log's multi-column
# "Model" header can never be matched.
_GENERATION_SETTINGS_FIELDS = frozenset({"Model", "Variety", "Max Mode"})
# Note: the gate (handlers/gates.py) locates this section with _extract_markdown_section,
# which bounds the section at the next heading; here we only need the start offset because
# the row regex matches a single bold-key table row, which cannot occur in the Generation
# Log's multi-column table.
_GENERATION_SETTINGS_HEADING_RE = re.compile(r"(?m)^#{1,3}\s+Generation Settings\s*$")


# =============================================================================
# Helper functions
# =============================================================================

def _detect_phase(album: dict[str, Any]) -> str:
    """Detect the current workflow phase for an album.

    Follows the "Current Phase" table in skills/resume/SKILL.md (Step 4) and
    its decision tree (#679 item 10): every track Generated or Final with any
    still Generated is Review & Approve (listen, mark keepers ✓); every track
    Final, or the album Complete, is Mastering; Released is Released.
    """
    status = album.get("status", STATUS_UNKNOWN)
    tracks = album.get("tracks", {})

    if status == ALBUM_RELEASED:
        return "Released"
    if status == ALBUM_COMPLETE:
        return "Mastering"

    track_statuses = [t.get("status", STATUS_UNKNOWN) for t in tracks.values()]

    if status == ALBUM_CONCEPT or not track_statuses:
        return "Planning"

    # Count by status
    not_started = sum(1 for s in track_statuses if s == TRACK_NOT_STARTED)
    in_progress = sum(1 for s in track_statuses if s == TRACK_IN_PROGRESS)
    generated = sum(1 for s in track_statuses if s == TRACK_GENERATED)
    final = sum(1 for s in track_statuses if s == TRACK_FINAL)
    total = len(track_statuses)
    sources_pending = sum(
        1 for t in tracks.values()
        if not sources_verified_cleared(t.get("sources_verified", "N/A"))
    )

    if sources_pending > 0:
        return "Verification"
    if not_started > 0 or in_progress > 0:
        return "Writing"
    if generated == 0 and final == 0:
        return "Ready to Write"
    if final == total:
        return "Mastering"
    if generated > 0 and (generated + final) < total:
        return "Generating"
    # Every track Generated or Final, some still Generated.
    if generated > 0:
        return "Review & Approve"

    # Fallback phase name (not an album status constant — this is a workflow phase)
    return "In Progress"


def _collision_warning(state: dict[str, Any], slug: str) -> dict[str, Any] | None:
    """Build a collision warning for a resolved album slug, if any (#392).

    Uses ``state.get`` throughout — pre-1.3.0 states lack album_collisions.
    """
    for record in state.get("album_collisions", []):
        if record.get("slug") != slug:
            continue
        kept = record.get("kept", {})
        shadowed = record.get("shadowed", [])
        shadowed_desc = ", ".join(
            f"{s.get('genre', '?')} ({s.get('path', '?')})" for s in shadowed
        )
        return {
            "slug": slug,
            "visible": kept,
            "shadowed": shadowed,
            "message": (
                f"Album slug '{slug}' exists under multiple genres — showing "
                f"the '{kept.get('genre', '?')}' album; shadowed: "
                f"{shadowed_desc}. Rename one album with "
                f"/bitwize-music:rename or move its directory, then run "
                f"rebuild_state."
            ),
        }
    return None


# =============================================================================
# Tool functions
# =============================================================================

async def find_album(name: str) -> str:
    """Find an album by name with fuzzy matching.

    Auto-rebuilds state cache if empty or missing, so callers never need
    fallback glob logic.

    Args:
        name: Album name, slug, or partial match (e.g., "my-album", "my album", "My Album")

    Returns:
        JSON with found album data, or error with available albums
    """
    state = _shared.cache.get_state()
    albums = state.get("albums", {})

    # Auto-rebuild if state is empty or missing albums
    if not albums:
        logger.info("find_album: no albums in cache, attempting auto-rebuild")
        rebuilt, rebuild_error = _shared.rebuild_cache()
        if rebuilt is not None:
            state = rebuilt
            albums = state.get("albums", {})
        else:
            return _safe_json({
                "found": False,
                "error": (
                    f"No albums in the state cache, and rebuilding it failed: "
                    f"{rebuild_error}. Fix that, then run rebuild_state."
                ),
                "rebuilt": False,
            })
        if not albums:
            return _safe_json({
                "found": False,
                "error": "No albums found (state rebuilt but still empty)",
                "rebuilt": True,
            })

    normalized = _normalize_slug(name)

    # Exact match first
    if normalized in albums:
        response = {
            "found": True,
            "slug": normalized,
            "album": albums[normalized],
        }
        warning = _collision_warning(state, normalized)
        if warning:
            response["collision_warning"] = warning
        return _safe_json(response)

    # Fuzzy match: check if input is substring of slug or vice versa
    matches = {
        slug: data
        for slug, data in albums.items()
        if normalized in slug or slug in normalized
    }

    if len(matches) == 1:
        slug = next(iter(matches))
        response = {
            "found": True,
            "slug": slug,
            "album": matches[slug],
        }
        warning = _collision_warning(state, slug)
        if warning:
            response["collision_warning"] = warning
        return _safe_json(response)
    elif len(matches) > 1:
        return _safe_json({
            "found": False,
            "multiple_matches": list(matches.keys()),
            "error": f"Multiple albums match '{name}': {', '.join(matches.keys())}",
        })
    else:
        return _safe_json({
            "found": False,
            "available_albums": list(albums.keys()),
            "error": f"No album found matching '{name}'",
        })


async def list_albums(status_filter: str = "") -> str:
    """List all albums with summary info.

    Args:
        status_filter: Optional status to filter by (e.g., "In Progress", "Complete", "Released")

    Returns:
        JSON array of album summaries
    """
    state = _shared.cache.get_state()
    albums = state.get("albums", {})

    result = []
    for slug, album in albums.items():
        status = album.get("status", STATUS_UNKNOWN)

        # Apply filter if provided
        if status_filter and status.lower() != status_filter.lower():
            continue

        result.append({
            "slug": slug,
            "title": album.get("title", slug),
            "genre": album.get("genre", ""),
            "status": status,
            "track_count": album.get("track_count", 0),
            "tracks_completed": album.get("tracks_completed", 0),
        })

    response: dict[str, Any] = {"albums": result, "count": len(result)}

    # Shadowed albums are invisible above — make collisions unmissable (#392)
    collisions = state.get("album_collisions", [])
    if collisions:
        slugs = ", ".join(c.get("slug", "?") for c in collisions)
        response["collisions"] = collisions
        response["warning"] = (
            f"{len(collisions)} album slug collision(s) detected ({slugs}) — "
            f"shadowed albums are hidden from this list. Rename one album "
            f"with /bitwize-music:rename or move its directory, then run "
            f"rebuild_state."
        )

    return _safe_json(response)


async def get_track(album_slug: str, track_slug: str) -> str:
    """Get details for a specific track.

    Args:
        album_slug: Album slug (e.g., "my-album")
        track_slug: Track slug (e.g., "01-track-name")

    Returns:
        JSON with track data or error
    """
    state = _shared.cache.get_state()
    albums = state.get("albums", {})

    # Normalize inputs
    album_slug = _normalize_slug(album_slug)
    track_slug = _normalize_slug(track_slug)

    album = albums.get(album_slug)
    if not album:
        return _safe_json({
            "found": False,
            "error": f"Album '{album_slug}' not found",
            "available_albums": list(albums.keys()),
        })

    tracks = album.get("tracks", {})
    track = tracks.get(track_slug)
    if not track:
        return _safe_json({
            "found": False,
            "error": f"Track '{track_slug}' not found in album '{album_slug}'",
            "available_tracks": list(tracks.keys()),
        })

    return _safe_json({
        "found": True,
        "album_slug": album_slug,
        "track_slug": track_slug,
        "track": track,
    })


async def list_tracks(album_slug: str) -> str:
    """List all tracks for an album in one call (avoids N+1 queries).

    Args:
        album_slug: Album slug (e.g., "my-album")

    Returns:
        JSON with all tracks for the album, or error if album not found
    """
    state = _shared.cache.get_state()
    albums = state.get("albums", {})

    normalized = _normalize_slug(album_slug)
    album = albums.get(normalized)
    if not album:
        return _safe_json({
            "found": False,
            "error": f"Album '{album_slug}' not found",
            "available_albums": list(albums.keys()),
        })

    tracks = album.get("tracks", {})
    track_list = []
    for slug, track in sorted(tracks.items()):
        track_list.append({
            "slug": slug,
            "title": track.get("title", slug),
            "status": track.get("status", STATUS_UNKNOWN),
            "explicit": track.get("explicit", False),
            "has_suno_link": track.get("has_suno_link", False),
            "sources_verified": track.get("sources_verified", "N/A"),
        })

    return _safe_json({
        "found": True,
        "album_slug": normalized,
        "album_title": album.get("title", normalized),
        "tracks": track_list,
        "track_count": len(track_list),
    })


async def get_session() -> str:
    """Get current session context.

    Returns:
        JSON with session data (last_album, last_track, last_phase, pending_actions)
    """
    state = _shared.cache.get_state()
    session = state.get("session", {})
    return _safe_json({"session": session})


async def update_session(
    album: str = "",
    track: str = "",
    phase: str = "",
    action: str = "",
    clear: bool = False,
) -> str:
    """Update session context.

    Args:
        album: Set last_album (album slug)
        track: Set last_track (track slug)
        phase: Set last_phase (e.g., "Writing", "Generating", "Mastering")
        action: Append a pending action
        clear: Clear all session data before applying updates

    Returns:
        JSON with updated session
    """
    session = _shared.cache.update_session(
        album=album or None,
        track=track or None,
        phase=phase or None,
        action=action or None,
        clear=clear,
    )
    return _safe_json({"session": session})


async def rebuild_state() -> str:
    """Force full rebuild of state cache from markdown files.

    Use when state seems stale or after manual file edits.

    Returns:
        JSON with rebuild result summary
    """
    rebuilt, rebuild_error = _shared.rebuild_cache()
    if rebuilt is None:
        return _safe_json({"error": rebuild_error})
    state = rebuilt

    album_count = len(state.get("albums", {}))
    track_count = sum(
        len(a.get("tracks", {})) for a in state.get("albums", {}).values()
    )
    ideas_count = len(state.get("ideas", {}).get("items", []))
    skills_count = state.get("skills", {}).get("count", 0)
    collisions = state.get("album_collisions", [])

    result: dict[str, Any] = {
        "success": True,
        "albums": album_count,
        "tracks": track_count,
        "ideas": ideas_count,
        "skills": skills_count,
        "collision_count": len(collisions),
    }
    if collisions:
        slugs = ", ".join(c.get("slug", "?") for c in collisions)
        result["collisions"] = collisions
        result["warning"] = (
            f"{len(collisions)} album slug collision(s) detected ({slugs}). "
            f"Rename one album with /bitwize-music:rename or move its "
            f"directory, then run rebuild_state."
        )
    return _safe_json(result)


async def get_config(require_current: bool = False) -> str:
    """Get resolved configuration (paths, artist name, settings).

    Args:
        require_current: Refuse cached settings unless they match the current
            workspace config. Use before loading overrides or writing files.

    Returns:
        JSON with config section from state
    """
    expected = None
    if require_current:
        # StateCache keeps the previous workspace if a config refresh fails.
        raw = read_config()
        if raw is None:
            return _safe_json({"error": "Cannot read or parse ~/.bitwize-music/config.yaml."})
        for section, key in (
            ("artist", "name"), ("paths", "content_root"),
            ("paths", "audio_root"), ("paths", "documents_root"),
        ):
            fields = raw.get(section)
            value = fields.get(key) if isinstance(fields, dict) else None
            if not isinstance(value, str) or not value.strip():
                return _safe_json({"error": f"Set {section}.{key} in ~/.bitwize-music/config.yaml."})
        expected = build_config_section(raw)

    state = _shared.cache.get_state()
    config = state.get("config", {})

    if not config:
        return _safe_json({"error": "No config in state. Run rebuild_state first."})
    if expected is not None and config != expected:
        return _safe_json({"error": "Cached settings differ from config.yaml. Run rebuild_state first."})

    return _safe_json({"config": config})


async def get_python_command() -> str:
    """Get the correct Python command for running plugin scripts via bash.

    Returns the absolute path to the venv Python interpreter and the plugin
    root directory. Use this before any bash invocation of plugin Python
    scripts to avoid hitting system Python (which lacks dependencies).

    Returns:
        JSON with:
            python: Absolute path to the venv Python interpreter
                (Scripts\\python.exe on Windows, bin/python3 elsewhere)
            plugin_root: Absolute path to the plugin directory
            venv_exists: Whether the venv exists
            usage: Ready-to-paste command template
            warning: Only present if venv is missing, with install instructions
    """
    venv_python_path = venv_python()
    venv_exists = venv_python_path.is_file()

    result: dict[str, Any] = {
        "python": str(venv_python_path),
        "plugin_root": str(_shared.PLUGIN_ROOT),
        "venv_exists": venv_exists,
        "usage": f'"{venv_python_path}" "$PLUGIN_DIR/tools/<script>.py" <args>',
    }

    if not venv_exists:
        create_cmd = "py -3" if sys.platform == "win32" else "python3"
        result["warning"] = (
            f"Venv not found at {venv_dir()}. "
            f'Create it with: {create_cmd} -m venv "{venv_dir()}" && '
            f'"{venv_python_path}" -m pip install pyloudnorm scipy numpy '
            "soundfile matchering pillow pyyaml boto3"
        )

    return _safe_json(result)


async def get_ideas(status_filter: str = "") -> str:
    """Get album ideas with status counts.

    Args:
        status_filter: Optional status to filter by (e.g., "Pending", "In Progress")

    Returns:
        JSON with ideas counts and items
    """
    state = _shared.cache.get_state()
    ideas = state.get("ideas", {})

    counts = ideas.get("counts", {})
    items = ideas.get("items", [])

    if status_filter:
        items = [i for i in items if i.get("status", "").lower() == status_filter.lower()]

    return _safe_json({
        "counts": counts,
        "items": items,
        "total": len(items),
    })


async def search(query: str, scope: str = "all") -> str:
    """Full-text search across albums, tracks, ideas, and skills.

    Args:
        query: Search query (case-insensitive substring match)
        scope: What to search - "albums", "tracks", "ideas", "skills", or "all" (default)

    Returns:
        JSON with matching results grouped by type
    """
    state = _shared.cache.get_state()
    query_lower = query.lower()
    results: dict[str, Any] = {"query": query, "scope": scope}

    if scope in ("all", "albums"):
        album_matches = []
        for slug, album in state.get("albums", {}).items():
            title = album.get("title", "")
            genre = album.get("genre", "")
            if (query_lower in slug.lower() or
                    query_lower in title.lower() or
                    query_lower in genre.lower()):
                album_matches.append({
                    "slug": slug,
                    "title": title,
                    "genre": genre,
                    "status": album.get("status", STATUS_UNKNOWN),
                })
        results["albums"] = album_matches

    if scope in ("all", "tracks"):
        track_matches = []
        for album_slug, album in state.get("albums", {}).items():
            for track_slug, track in album.get("tracks", {}).items():
                title = track.get("title", "")
                if (query_lower in track_slug.lower() or
                        query_lower in title.lower()):
                    track_matches.append({
                        "album_slug": album_slug,
                        "track_slug": track_slug,
                        "title": title,
                        "status": track.get("status", STATUS_UNKNOWN),
                    })
        results["tracks"] = track_matches

    if scope in ("all", "ideas"):
        idea_matches = []
        for idea in state.get("ideas", {}).get("items", []):
            title = idea.get("title", "")
            genre = idea.get("genre", "")
            if (query_lower in title.lower() or
                    query_lower in genre.lower()):
                idea_matches.append(idea)
        results["ideas"] = idea_matches

    if scope in ("all", "skills"):
        skill_matches = []
        for name, skill in state.get("skills", {}).get("items", {}).items():
            description = skill.get("description", "")
            model_tier = skill.get("model_tier", "")
            if (query_lower in name.lower() or
                    query_lower in description.lower() or
                    query_lower in model_tier.lower()):
                skill_matches.append({
                    "name": name,
                    "description": description,
                    "model_tier": model_tier,
                    "user_invocable": skill.get("user_invocable", True),
                })
        results["skills"] = skill_matches

    total = sum(len(v) for k, v in results.items() if isinstance(v, list))
    results["total_matches"] = total

    return _safe_json(results)


async def get_pending_verifications(
    album_slug: str = "",
    summary_only: bool = False,
) -> str:
    """Get albums and tracks with pending source verification.

    Args:
        album_slug: Filter to a single album (empty = all albums, default)
        summary_only: When True, return only counts
                     (total_pending_tracks, albums_with_pending_count),
                     skip the full albums_with_pending dict (default False)

    Returns:
        JSON with tracks whose sources_verified is neither Verified nor N/A,
        grouped by album
    """
    state = _shared.cache.get_state()
    albums = state.get("albums", {})

    # Optional album filter
    if album_slug:
        normalized = _normalize_slug(album_slug)
        albums = {s: d for s, d in albums.items() if s == normalized}

    pending = {}
    for slug, album in albums.items():
        tracks = album.get("tracks", {})
        # Anything but Verified (any date) or N/A is still waiting for a human
        # (#679 item 1): "Not verified", "TBD", "⏳ Pending" included.
        pending_tracks = [
            {
                "slug": t_slug,
                "title": t.get("title", t_slug),
                "sources_verified": t.get("sources_verified", "N/A"),
            }
            for t_slug, t in tracks.items()
            if not sources_verified_cleared(t.get("sources_verified", "N/A"))
        ]
        if pending_tracks:
            pending[slug] = {
                "album_title": album.get("title", slug),
                "tracks": pending_tracks,
            }

    total = sum(len(a["tracks"]) for a in pending.values())

    if summary_only:
        return _safe_json({
            "total_pending_tracks": total,
            "albums_with_pending_count": len(pending),
        })

    return _safe_json({
        "albums_with_pending": pending,
        "total_pending_tracks": total,
    })


async def resolve_path(path_type: str, album_slug: str, genre: str = "") -> str:
    """Resolve the full filesystem path for an album's content, audio, or documents directory.

    Uses config and state cache to construct the correct mirrored path structure:
        content:   {content_root}/artists/{artist}/albums/{genre}/{album}/
        audio:     {audio_root}/artists/{artist}/albums/{genre}/{album}/
        documents: {documents_root}/artists/{artist}/albums/{genre}/{album}/
        tracks:    {content_root}/artists/{artist}/albums/{genre}/{album}/tracks/
        overrides: {overrides_path} or {content_root}/overrides/

    Args:
        path_type: One of "content", "audio", "documents", "tracks", "overrides"
        album_slug: Album slug (e.g., "my-album"). Ignored for "overrides".
        genre: Genre slug. Required for "content", "audio", "documents", and "tracks". If omitted, looked up from state cache.

    Returns:
        JSON with resolved path or error
    """
    if path_type not in ("content", "audio", "documents", "tracks", "overrides"):
        return _safe_json({
            "error": f"Invalid path_type '{path_type}'. Must be 'content', 'audio', 'documents', 'tracks', or 'overrides'.",
        })

    state = _shared.cache.get_state()
    config = state.get("config", {})

    if not config:
        return _safe_json({"error": "No config in state. Run rebuild_state first."})

    # Overrides doesn't need album info
    if path_type == "overrides":
        overrides = config.get("overrides_dir", "")
        if overrides:
            return _safe_json({"path": overrides, "path_type": path_type})
        content_root = config.get("content_root", "")
        return _safe_json({
            "path": str(Path(content_root) / "overrides"),
            "path_type": path_type,
        })

    artist = config.get("artist_name", "")
    if not artist:
        return _safe_json({"error": "No artist_name in config."})

    normalized = _normalize_slug(album_slug)

    # All album path types need genre — try state cache if not provided
    if path_type in ("content", "tracks", "audio", "documents") and not genre:
        albums = state.get("albums", {})
        album_data = albums.get(normalized, {})
        genre = album_data.get("genre", "")
        if not genre:
            return _safe_json({
                "error": f"Genre required for '{path_type}' path. Provide genre parameter or ensure album '{album_slug}' exists in state.",
            })

    content_root = config.get("content_root", "")
    audio_root = config.get("audio_root", "")
    documents_root = config.get("documents_root", "")

    root_map = {
        "content": content_root,
        "tracks": content_root,
        "audio": audio_root,
        "documents": documents_root,
    }
    try:
        base = _album_dir(
            root_map[path_type],
            artist=artist,
            genre=genre,
            album=normalized,
            subdir="tracks" if path_type == "tracks" else "",
            # Stated rather than inherited: this is the one site that has always
            # applied the resolved confinement check, and it must keep it.
            confine=True,
        )
    except ValueError as exc:
        return _safe_json({"error": str(exc)})

    resolved = str(base)

    return _safe_json({
        "path": resolved,
        "path_type": path_type,
        "album_slug": normalized,
        "genre": genre,
    })


async def resolve_track_file(album_slug: str, track_slug: str) -> str:
    """Find a track's file path and return its full metadata from state cache.

    More complete than get_track — includes the resolved file path and album context.

    Args:
        album_slug: Album slug (e.g., "my-album")
        track_slug: Track slug or number (e.g., "01-track-name" or "01")

    Returns:
        JSON with track path, metadata, and album context
    """
    state = _shared.cache.get_state()
    albums = state.get("albums", {})

    normalized_album = _normalize_slug(album_slug)
    album = albums.get(normalized_album)
    if not album:
        return _safe_json({
            "found": False,
            "error": f"Album '{album_slug}' not found",
            "available_albums": list(albums.keys()),
        })

    tracks = album.get("tracks", {})
    normalized_track = _normalize_slug(track_slug)

    # Exact match first
    if normalized_track in tracks:
        track = tracks[normalized_track]
        return _safe_json({
            "found": True,
            "album_slug": normalized_album,
            "track_slug": normalized_track,
            "path": track.get("path", ""),
            "album_path": album.get("path", ""),
            "genre": album.get("genre", ""),
            "track": track,
        })

    # Prefix match — allow "01" to match "01-track-name"
    prefix_matches = {
        slug: data for slug, data in tracks.items()
        if slug.startswith(normalized_track)
    }

    if len(prefix_matches) == 1:
        slug = next(iter(prefix_matches))
        track = prefix_matches[slug]
        return _safe_json({
            "found": True,
            "album_slug": normalized_album,
            "track_slug": slug,
            "path": track.get("path", ""),
            "album_path": album.get("path", ""),
            "genre": album.get("genre", ""),
            "track": track,
        })
    elif len(prefix_matches) > 1:
        return _safe_json({
            "found": False,
            "error": f"Multiple tracks match '{track_slug}': {', '.join(prefix_matches.keys())}",
            "matches": list(prefix_matches.keys()),
        })

    return _safe_json({
        "found": False,
        "error": f"Track '{track_slug}' not found in album '{album_slug}'",
        "available_tracks": list(tracks.keys()),
    })


async def list_track_files(album_slug: str, status_filter: str = "") -> str:
    """List all tracks for an album with file paths and optional status filtering.

    Unlike list_tracks, includes file paths and supports filtering by status.

    Args:
        album_slug: Album slug (e.g., "my-album")
        status_filter: Optional status filter (e.g., "Not Started", "In Progress", "Generated", "Final")

    Returns:
        JSON with track list including paths, or error if album not found
    """
    state = _shared.cache.get_state()
    albums = state.get("albums", {})

    normalized = _normalize_slug(album_slug)
    album = albums.get(normalized)
    if not album:
        return _safe_json({
            "found": False,
            "error": f"Album '{album_slug}' not found",
            "available_albums": list(albums.keys()),
        })

    tracks = album.get("tracks", {})
    track_list = []
    for slug, track in sorted(tracks.items()):
        status = track.get("status", STATUS_UNKNOWN)

        if status_filter and status.lower() != status_filter.lower():
            continue

        track_list.append({
            "slug": slug,
            "title": track.get("title", slug),
            "status": status,
            "path": track.get("path", ""),
            "explicit": track.get("explicit", False),
            "has_suno_link": track.get("has_suno_link", False),
            "sources_verified": track.get("sources_verified", "N/A"),
        })

    return _safe_json({
        "found": True,
        "album_slug": normalized,
        "album_title": album.get("title", normalized),
        "album_path": album.get("path", ""),
        "genre": album.get("genre", ""),
        "tracks": track_list,
        "track_count": len(track_list),
        "total_tracks": len(tracks),
    })


async def extract_section(album_slug: str, track_slug: str, section: str) -> str:
    """Extract a specific section from a track's markdown file.

    Reads the track file from disk and returns the content under the
    specified heading. For sections with code blocks (lyrics, style, streaming),
    returns just the code block content.

    Args:
        album_slug: Album slug (e.g., "my-album")
        track_slug: Track slug or number (e.g., "01-track-name" or "01")
        section: Section to extract. Options:
            "style" or "style-box" — Suno style prompt
            "lyrics" or "lyrics-box" — Suno lyrics
            "streaming" or "streaming-lyrics" — Streaming platform lyrics
            "pronunciation" or "pronunciation-notes" — Pronunciation table
            "concept" — Track concept description
            "source" — Source material
            "original-quote" — Original quote text
            "musical-direction" — Tempo, feel, instrumentation
            "production-notes" — Technical production notes
            "generation-log" — Generation attempt history
            "phonetic-review" — Phonetic review checklist

    Returns:
        JSON with section content or error
    """
    # Resolve the heading name
    section_key = section.lower().strip()
    heading = _SECTION_NAMES.get(section_key)
    if not heading:
        return _safe_json({
            "error": f"Unknown section '{section}'. Valid options: {', '.join(sorted(_SECTION_NAMES.keys()))}",
        })

    # Find the track file path via state cache
    state = _shared.cache.get_state()
    albums = state.get("albums", {})
    normalized_album = _normalize_slug(album_slug)
    album = albums.get(normalized_album)

    if not album:
        return _safe_json({
            "found": False,
            "error": f"Album '{album_slug}' not found",
            "available_albums": list(albums.keys()),
        })

    tracks = album.get("tracks", {})
    matched_slug, track_data, error = _find_track_or_error(tracks, track_slug, album_slug)
    if error:
        return error
    assert track_data is not None

    track_path = track_data.get("path", "")
    if not track_path:
        return _safe_json({"found": False, "error": f"No path stored for track '{matched_slug}'"})

    # Read the file
    path = Path(track_path)
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        return _safe_json({"error": f"Cannot read track file: {e}"})

    # Extract the section
    content = _extract_markdown_section(text, heading)
    if content is None:
        return _safe_json({
            "found": False,
            "error": f"Section '{heading}' not found in track file",
            "track_slug": matched_slug,
        })

    # For code-block sections, extract just the code block
    code_content = None
    if heading in _CODE_BLOCK_SECTIONS:
        code_content = _extract_code_block(content)

    return _safe_json({
        "found": True,
        "album_slug": normalized_album,
        "track_slug": matched_slug,
        "section": heading,
        "content": code_content if code_content is not None else content,
        "raw_content": content if code_content is not None else None,
    })


async def update_track_field(
    album_slug: str,
    track_slug: str,
    field: str,
    value: str,
    force: bool = False,
) -> str:
    """Update a metadata field in a track's markdown file.

    Modifies the track's details table (| **Key** | Value |) and rebuilds
    the state cache to reflect the change.

    Args:
        album_slug: Album slug (e.g., "my-album")
        track_slug: Track slug or number (e.g., "01-track-name" or "01")
        field: Field to update. Options:
            "status" — Track status (Not Started, Sources Pending, Sources Verified, In Progress, Generated, Final)
            "explicit" — Explicit flag (Yes, No)
            "suno-link" or "suno_link" — Suno generation link
            "sources-verified" or "sources_verified" — Verification status
            "stems" — Stems available (Yes, No)
            "pov" — Point of view
            "model" — Generation Settings model (v6.1, v6.1-wild, v6, v6-wild, v6-mini,
            Custom: <name>)
            "variety" — Generation Settings Variety (Off, Normal, High, Extra, Max)
            "max-mode" or "max_mode" — Generation Settings Max Mode (On, Off)
        value: New value for the field
        force: Override transition validation (for recovery/correction only)

    Returns:
        JSON with update result or error
    """
    # Lazy imports to avoid circular dependencies
    from handlers.gates import _check_pre_gen_gates_for_track
    from handlers.status import (
        _CANONICAL_TRACK_STATUS,
        _VALID_TRACK_STATUSES,
        _album_keeps_research,
        _validate_track_transition,
    )
    from handlers.text_analysis import _load_artist_blocklist

    # Validate field
    field_key = field.lower().strip()
    table_key = _UPDATABLE_FIELDS.get(field_key)
    if not table_key:
        return _safe_json({
            "error": f"Unknown field '{field}'. Valid options: {', '.join(sorted(_UPDATABLE_FIELDS.keys()))}",
        })

    # Validate status value against allowed track statuses
    if field_key == "status" and value.lower().strip() not in _VALID_TRACK_STATUSES:
        return _safe_json({
            "error": (
                f"Invalid track status '{value}'. Valid options: "
                "Not Started, Sources Pending, Sources Verified, "
                "In Progress, Generated, Final"
            ),
        })

    # Find track path via state cache
    state = _shared.cache.get_state()
    albums = state.get("albums", {})
    normalized_album = _normalize_slug(album_slug)
    album = albums.get(normalized_album)

    if not album:
        return _safe_json({
            "found": False,
            "error": f"Album '{album_slug}' not found",
        })

    tracks = album.get("tracks", {})
    matched_slug, track_data, error = _find_track_or_error(tracks, track_slug, album_slug)
    if error:
        return error
    assert track_data is not None

    # Validate status transition before any file I/O
    if field_key == "status":
        current_status = track_data.get("status", TRACK_NOT_STARTED)
        err = _validate_track_transition(current_status, value, force=force)
        if err:
            return _safe_json({"error": err})
        # Not Started → In Progress skips source verification, which only a
        # track with nothing to verify may do: on an album that keeps research
        # (the documentary layout create_track checks), the track's own Sources
        # Verified field must clear first (#679 item 6).
        canonical_current = _CANONICAL_TRACK_STATUS.get(
            str(current_status).lower().strip(), current_status)
        canonical_target = _CANONICAL_TRACK_STATUS.get(value.lower().strip(), value)
        sources_value = track_data.get("sources_verified", "N/A")
        if (
            not force
            and canonical_current == TRACK_NOT_STARTED
            and canonical_target == TRACK_IN_PROGRESS
            and not sources_verified_cleared(sources_value)
            and album.get("path")
            and _album_keeps_research(Path(album["path"]))
        ):
            return _safe_json({
                "error": (
                    f"Cannot skip to 'In Progress' — this track's sources are not "
                    f"verified (Sources Verified: {sources_value}) and the album keeps "
                    f"research. Go through 'Sources Pending' → 'Sources Verified' "
                    f"(/bitwize-music:verify-sources), set Sources Verified to N/A if "
                    f"the track has no sources, or use force=True to override."
                ),
            })

    track_path = track_data.get("path", "")
    if not track_path:
        return _safe_json({"found": False, "error": f"No path stored for track '{matched_slug}'"})

    # Read the file
    path = Path(track_path)
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        return _safe_json({"error": f"Cannot read track file: {e}"})

    # Pre-generation gate enforcement: block transition to "Generated" if gates fail
    if field_key == "status" and not force:
        canonical_new = _CANONICAL_TRACK_STATUS.get(value.lower().strip(), value)
        if canonical_new == TRACK_GENERATED:
            blocklist = _load_artist_blocklist()
            state_config = state.get("config", {})
            gen_cfg = state_config.get("generation", {})
            gate_blocking, _, gate_results = _check_pre_gen_gates_for_track(
                track_data, text, blocklist,
                max_lyric_words=gen_cfg.get("max_lyric_words", 800),
            )
            if gate_blocking > 0:
                return _safe_json({
                    "error": f"Cannot transition to 'Generated' — {gate_blocking} pre-generation gate(s) failed",
                    "failed_gates": [g for g in gate_results if g.get("severity") == "BLOCKING"],
                    "hint": "Fix the issues above, or use force=True to override.",
                })

    # Suno link gate: block Generated → Final if no Suno link (configurable)
    if field_key == "status" and not force:
        canonical_new = _CANONICAL_TRACK_STATUS.get(value.lower().strip(), value)
        if canonical_new == TRACK_FINAL:
            state_config = state.get("config", {})
            gen_config = state_config.get("generation", {})
            require_link = gen_config.get("require_suno_link_for_final", True)
            if require_link and not track_data.get("has_suno_link", False):
                return _safe_json({
                    "error": "Cannot mark track as 'Final' — no Suno link set. "
                             "Set the Suno link first with update_track_field("
                             "suno-link), or use force=True to override. "
                             "To disable this check, set "
                             "generation.require_suno_link_for_final: false in config.",
                })
            # Only a take the user marked ✓ makes a track Final (plugin-rules
            # "Gates and statuses"; #679 item 3). The config switch above waives
            # the Suno link only; force=True is the one override.
            # lazy: handlers.generation imports handlers.gates
            from handlers.generation import parse_generation_log

            if not any(take["approved"] for take in parse_generation_log(text)):
                return _safe_json({
                    "error": "Cannot mark track as 'Final' — no keeper marked ✓ in "
                             "its Generation Log. The user picks the keeper: listen "
                             "to the takes (/bitwize-music:listen), mark the chosen "
                             "row ✓ in the Rating column (/bitwize-music:generate "
                             "logs takes), then set Final. Use force=True only to "
                             "override.",
                })

    # Source verification gate: check that actual source links exist before a
    # value that clears the track (Verified, any date) is written.
    if (
        field_key in ("sources-verified", "sources_verified")
        and not force
        and sources_verified_cleared(value)
        and normalize_sources_verified(value) != "N/A"
    ):
        has_links = False
        # Check 1: SOURCES.md or RESEARCH.md in the album directory. Plugin
        # rules let sources live in either file (create_track picks the one
        # the album has), so a link in RESEARCH.md counts too (#683).
        album_path = album.get("path", "")
        if album_path:
            for source_file in ("SOURCES.md", "RESEARCH.md"):
                sources_path = Path(album_path) / source_file
                if not sources_path.exists():
                    continue
                try:
                    sources_text = sources_path.read_text(encoding="utf-8")
                except (OSError, UnicodeDecodeError):
                    continue
                if _MARKDOWN_LINK_RE.search(sources_text):
                    has_links = True
                    break
        # Check 2: Track file Source section for inline links
        if not has_links:
            source_section = _extract_markdown_section(text, "Source")
            if source_section and _MARKDOWN_LINK_RE.search(source_section):
                has_links = True
        if not has_links:
            return _safe_json({
                "error": (
                    "Cannot verify sources — no markdown links found in "
                    "SOURCES.md, RESEARCH.md or the track's Source section. "
                    "Add [text](url) "
                    "links before verifying, or use force=True to override."
                ),
            })

    # Find and replace the table row: | **Key** | old_value |
    pattern = re.compile(
        r'^(\|\s*\*\*' + re.escape(table_key) + r'\*\*\s*\|)\s*.*?\s*\|',
        re.MULTILINE,
    )
    search_from = 0
    if table_key in _GENERATION_SETTINGS_FIELDS:
        heading = _GENERATION_SETTINGS_HEADING_RE.search(text)
        if not heading:
            return _safe_json({
                "error": "Track file has no Generation Settings section — add one "
                         "(see templates/track.md § Generation Settings)",
                "track_slug": matched_slug,
            })
        search_from = heading.end()
    match = pattern.search(text, search_from)
    if not match:
        return _safe_json({
            "error": f"Field '{table_key}' not found in track file table",
            "track_slug": matched_slug,
        })

    new_row = f"{match.group(1)} {value} |"
    updated_text = text[:match.start()] + new_row + text[match.end():]

    # Write back
    try:
        atomic_write_text(path, updated_text)
    except OSError as e:
        return _safe_json({"error": f"Cannot write track file: {e}"})

    logger.info("Updated %s.%s field '%s' to '%s'", normalized_album, matched_slug, table_key, value)

    # Re-parse the track and update cache. If this fails, the file write
    # already succeeded — log the error but still report success.
    parsed = {}
    try:
        parsed = parse_track_file(path)
        if matched_slug in tracks:
            tracks[matched_slug].update({
                "status": parsed.get("status", tracks[matched_slug].get("status")),
                "explicit": parsed.get("explicit", tracks[matched_slug].get("explicit")),
                "has_suno_link": parsed.get("has_suno_link", tracks[matched_slug].get("has_suno_link")),
                "sources_verified": parsed.get("sources_verified", tracks[matched_slug].get("sources_verified")),
                "mtime": path.stat().st_mtime,
            })
            write_state(state)
    except Exception as e:
        logger.warning("File written but cache update failed for %s.%s: %s", normalized_album, matched_slug, e)

    # A status change is followed through to the album: its README Tracklist row,
    # and the album's own status once every track is Final. The track update has
    # already succeeded, so a failure here is logged, not returned.
    extras: dict[str, Any] = {}
    if field_key == "status":
        try:
            from handlers.album_fields import after_track_status_change

            extras = await after_track_status_change(
                normalized_album, matched_slug, str(parsed.get("status") or value),
            )
        except Exception as e:
            logger.warning(
                "Album follow-up failed for %s.%s: %s", normalized_album, matched_slug, e,
            )

    return _safe_json({
        "success": True,
        "album_slug": normalized_album,
        "track_slug": matched_slug,
        "field": table_key,
        "value": value,
        "track": parsed,
        **extras,
    })


async def get_album_progress(album_slug: str) -> str:
    """Get album progress breakdown with completion stats and phase detection.

    Provides a single-call summary of album state: track counts by status,
    completion percentage, and detected workflow phase. Eliminates duplicate
    progress calculation in album-dashboard and resume skills.

    Args:
        album_slug: Album slug (e.g., "my-album")

    Returns:
        JSON with progress data or error
    """
    state = _shared.cache.get_state()
    albums = state.get("albums", {})

    normalized = _normalize_slug(album_slug)
    album = albums.get(normalized)
    if not album:
        return _safe_json({
            "found": False,
            "error": f"Album '{album_slug}' not found",
            "available_albums": list(albums.keys()),
        })

    tracks = album.get("tracks", {})
    track_count = len(tracks)

    # Count by status
    status_counts: dict[str, int] = {}
    for track in tracks.values():
        s = track.get("status", STATUS_UNKNOWN)
        status_counts[s] = status_counts.get(s, 0) + 1

    tracks_completed = sum(
        count for s, count in status_counts.items() if s in TRACK_COMPLETED_STATUSES
    )

    completion_pct = round((tracks_completed / track_count * 100), 1) if track_count > 0 else 0.0

    # Detect phase
    phase = _detect_phase(album)

    # Generated tracks whose takes all still await the user's decision.
    from handlers.generation import parse_generation_log  # lazy: avoids an import cycle

    pending: list[dict[str, Any]] = []
    for slug, track in sorted(tracks.items()):
        if track.get("status") != TRACK_GENERATED or not track.get("path"):
            continue
        try:
            track_text = Path(track["path"]).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        takes = [take for take in parse_generation_log(track_text) if take["url"]]
        if takes and not any(take["approved"] for take in takes):
            pending.append({
                "track_slug": slug, "title": track.get("title", slug), "takes": len(takes),
            })

    return _safe_json({
        "found": True,
        "album_slug": normalized,
        "album_title": album.get("title", normalized),
        "album_status": album.get("status", STATUS_UNKNOWN),
        "genre": album.get("genre", ""),
        "phase": phase,
        "track_count": track_count,
        "tracks_completed": tracks_completed,
        "completion_percentage": completion_pct,
        "tracks_by_status": status_counts,
        "sources_pending": sum(
            1 for t in tracks.values()
            if not sources_verified_cleared(t.get("sources_verified", "N/A"))
        ),
        "takes_pending_decision": pending,
        "suno_workspace": album.get("suno_workspace"),
        "suno_playlist": album.get("suno_playlist"),
        "suno_cover": album.get("suno_cover"),
    })


# =============================================================================
# Registration
# =============================================================================

def register(mcp: Any) -> None:
    """Register core query tools with the MCP server."""
    mcp.tool()(find_album)
    mcp.tool()(list_albums)
    mcp.tool()(get_track)
    mcp.tool()(list_tracks)
    mcp.tool()(get_session)
    mcp.tool()(update_session)
    mcp.tool()(rebuild_state)
    mcp.tool()(get_config)
    mcp.tool()(get_python_command)
    mcp.tool()(get_ideas)
    mcp.tool()(search)
    mcp.tool()(get_pending_verifications)
    mcp.tool()(resolve_path)
    mcp.tool()(resolve_track_file)
    mcp.tool()(list_track_files)
    mcp.tool()(extract_section)
    mcp.tool()(update_track_field)
    mcp.tool()(get_album_progress)
