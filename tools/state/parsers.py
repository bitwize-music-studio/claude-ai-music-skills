#!/usr/bin/env python3
"""
Markdown parsing functions for state cache indexer.

Parses album READMEs, track files, and IDEAS.md into structured dicts.
Uses regex against the exact markdown table format in templates:
  | **Key** | Value |
"""

from __future__ import annotations

import re
import unicodedata
import warnings
from pathlib import Path
from typing import Any

# Try to import yaml, provide helpful error if missing
try:
    import yaml
except ImportError:
    yaml = None  # type: ignore[assignment]

# =============================================================================
# Pre-compiled regex patterns (F2: avoid recompilation on every call)
# =============================================================================
_RE_HEADING_H1 = re.compile(r'^#\s+(.+)$', re.MULTILINE)
_RE_TRACKLIST_SECTION = re.compile(r'^##\s+Tracklist', re.MULTILINE)
_RE_TRACK_NUMBER = re.compile(r'^\d+$')
_RE_MARKDOWN_LINK = re.compile(r'\[([^\]]+)\]')
_RE_DIGIT_EXTRACT = re.compile(r'(\d+)')
_RE_IDEAS_SECTION = re.compile(r'^##\s+Ideas\b', re.MULTILINE)
_RE_IDEAS_SPLIT = re.compile(r'^###\s+', re.MULTILINE)
# A Fade Out value is seconds only when it starts with the number: "3s",
# "3.0", "8s (loops toward silence)". "No (loops to track 1)" is not 1 s.
# Release codes, once a distributor has assigned them: an ISRC is CC-XXX-YY-NNNNN
# (stored compact, upper case), a UPC 12 digits or an EAN 13.
_RE_ISRC = re.compile(r'[A-Z]{2}[A-Z0-9]{3}\d{7}')
_RE_UPC = re.compile(r'\d{12,13}')
_RE_CODE_SEPARATORS = re.compile(r'[\s-]')
_RE_FADE_OUT_SECONDS = re.compile(
    r'(\d+(?:\.\d+)?)\s*(?:s|secs?|seconds?)?(?!\w)', re.IGNORECASE)


def _release_code(value: Any, pattern: re.Pattern[str]) -> str | None:
    """*value* without spaces or hyphens, upper case, when it matches *pattern*.

    YAML reads an unquoted UPC as a number, so the value is taken as text first.
    Anything else (blank, "pending", a code cut short) gives None.
    """
    if value is None or isinstance(value, bool):
        return None
    code = _RE_CODE_SEPARATORS.sub('', str(value)).upper()
    return code if pattern.fullmatch(code) else None


def normalize_isrc(value: Any) -> str | None:
    """*value* as a compact upper-case ISRC (USABC2300001), or None when it isn't one."""
    return _release_code(value, _RE_ISRC)


def normalize_upc(value: Any) -> str | None:
    """*value* as a 12-digit UPC or 13-digit EAN without separators, or None when it isn't one."""
    return _release_code(value, _RE_UPC)


def _frontmatter_bool(value: Any, default: bool = False, context: str = "explicit") -> bool:
    """Coerce a frontmatter boolean, honoring quoted strings.

    bool() turns quoted YAML booleans like "false" into True (#388);
    unrecognized values fall back to `default` with a warning rather than
    aborting the parse — frontmatter is hand-edited and a bad flag
    shouldn't drop the whole file from the cache.
    """
    from tools.shared.config import coerce_yaml_bool
    return coerce_yaml_bool(value, default=default, context=context)


def parse_frontmatter(text: str) -> dict[str, Any]:
    """Parse YAML frontmatter from markdown content.

    Expects content starting with '---' delimiter. A UTF-8 byte order mark
    before it, which some editors write, is ignored.

    Returns:
        Dict of frontmatter fields, or empty dict if no frontmatter found.
        On parse error, returns {'_error': str}.
    """
    text = text.removeprefix('\ufeff')
    if not text.startswith('---'):
        return {}

    lines = text.split('\n')
    end_index = -1
    for i, line in enumerate(lines[1:], 1):
        if line.strip() == '---':
            end_index = i
            break

    if end_index == -1:
        return {}

    frontmatter_text = '\n'.join(lines[1:end_index])
    if not frontmatter_text.strip():
        return {}

    if yaml is None:
        return {'_error': 'PyYAML not installed'}  # type: ignore[unreachable]

    try:
        result = yaml.safe_load(frontmatter_text) or {}
        if not isinstance(result, dict):
            return {'_error': f'Frontmatter is not a mapping (got {type(result).__name__})'}
        return result
    except yaml.YAMLError as e:
        return {'_error': f'Invalid YAML: {e}'}


_table_value_cache: dict[str, re.Pattern[str]] = {}


def _extract_table_value(text: str, key: str) -> str | None:
    """Extract a value from a markdown table row matching | **Key** | Value |.

    Args:
        text: Full markdown text to search.
        key: The bold key to look for (without ** markers).

    Returns:
        The value string, stripped, or None if not found.
    """
    # Use cached compiled pattern for each key
    if key not in _table_value_cache:
        _table_value_cache[key] = re.compile(
            r'^\|\s*\*\*' + re.escape(key) + r'\*\*\s*\|\s*(.*?)\s*\|',
            re.MULTILINE
        )
    match = _table_value_cache[key].search(text)
    if match:
        return match.group(1).strip()
    return None


# Marks a status or a Sources Verified value may be dressed in without changing
# what it says: markdown emphasis (**Final**, _Final_, `Final`, ~~ ~~) and
# symbols such as ✅ ✓ ⏳ (with their variation selectors and joiners).
_DECORATION_INLINE = re.compile(r'[*`]|~~')
_DECORATION_CATEGORIES = ('So', 'Sk', 'Mn', 'Cf')


def _strip_decoration(raw: str) -> str:
    """*raw* without emphasis markers and without symbols or blanks at either end."""
    text = _DECORATION_INLINE.sub('', raw).strip()

    def _is_decoration(ch: str) -> bool:
        return ch.isspace() or ch == '_' or unicodedata.category(ch) in _DECORATION_CATEGORIES

    start, end = 0, len(text)
    while start < end and _is_decoration(text[start]):
        start += 1
    while end > start and _is_decoration(text[end - 1]):
        end -= 1
    return text[start:end]


_STATUS_MAP = {
    'concept': 'Concept',
    'in progress': 'In Progress',
    'research complete': 'Research Complete',
    'sources verified': 'Sources Verified',
    'complete': 'Complete',
    'released': 'Released',
    'not started': 'Not Started',
    'sources pending': 'Sources Pending',
    'generated': 'Generated',
    'final': 'Final',
}


def _normalize_status(raw: str | None) -> str:
    """Normalize a status string to canonical form.

    A status is recognised only as a whole: case and decoration (``✅ Final``,
    ``**Final**``, surrounding blanks) are ignored, and nothing else is. A
    value that merely starts with a status ("Finalizing", "Final mix pending",
    "Released soon") is not that status: it comes back as written (trimmed),
    so no gate mistakes it for one. Blank gives "Unknown". (#679 item 5)
    """
    if not raw or not raw.strip():
        return "Unknown"

    status = raw.strip()
    canonical = _STATUS_MAP.get(re.sub(r'\s+', ' ', _strip_decoration(status)).lower())
    return canonical if canonical is not None else status


# The Sources Verified field. Only "Verified" (with or without a date) and
# "N/A" clear a track for generation; anything else is still waiting for a
# human (#679 item 1).
_MONTHS = (r'(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?')
_RE_SOURCES_DATE = (
    r'(?:\d{4}(?:[-/.]\d{1,2}(?:[-/.]\d{1,2})?)?'
    r'|\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}'
    rf'|{_MONTHS}\s+\d{{1,2}}(?:st|nd|rd|th)?,?\s+\d{{4}}'
    rf'|\d{{1,2}}(?:st|nd|rd|th)?\s+{_MONTHS},?\s+\d{{4}})'
)
_RE_SOURCES_VERIFIED = re.compile(
    r'verified(?:\s*(?:\((' + _RE_SOURCES_DATE + r')\)'
    r'|(?:[-\u2013\u2014:,]\s*|on\s+|\s+)(' + _RE_SOURCES_DATE + r')))?',
    re.IGNORECASE,
)


def normalize_sources_verified(raw: str | None) -> str:
    """The canonical form of a track's Sources Verified value.

    ``N/A`` for no value or exactly N/A; ``Verified`` or ``Verified (<date>)``
    for exactly "Verified", optionally dated; ``Pending`` for anything marked
    ❌ or starting with "pending"; otherwise the value as written (trimmed).
    Decoration (✅, bold) is ignored. "Verified, 2 still pending", "Not
    verified", "Unverified", "⏳ Pending" and "TBD" are not Verified.
    """
    if raw is None or not raw.strip():
        return 'N/A'
    value = raw.strip()
    bare = re.sub(r'\s+', ' ', _strip_decoration(value))
    lower = bare.lower()
    if '❌' in value or lower.startswith('pending'):
        return 'Pending'
    if lower == 'n/a':
        return 'N/A'
    match = _RE_SOURCES_VERIFIED.fullmatch(bare)
    if match:
        date = match.group(1) or match.group(2)
        return f'Verified ({date})' if date else 'Verified'
    return value


def sources_verified_cleared(value: str | None) -> bool:
    """True when a Sources Verified value lets the track go ahead: Verified or N/A.

    Accepts a raw table value or the canonical one the state holds. Everything
    else — Pending, "Not verified", "TBD", a half-verified note — blocks.
    """
    canonical = normalize_sources_verified(value)
    return canonical == 'N/A' or _RE_SOURCES_VERIFIED.fullmatch(canonical) is not None


def _parse_suno_ref(value: Any) -> dict[str, str] | None:
    """A ``{id, name}`` block from album frontmatter (``suno_workspace``,
    ``suno_playlist``, ``suno_cover``), or None when it is unset."""
    if not isinstance(value, dict):
        return None
    ref_id = str(value.get('id') or '').strip()
    if not ref_id:
        return None
    return {'id': ref_id, 'name': str(value.get('name') or '').strip()}


def parse_album_readme(path: Path) -> dict[str, Any]:
    """Parse an album README.md into structured data.

    Extracts:
        - YAML frontmatter (title, release_date, explicit, genres)
        - Album Details table (status, track count)
        - Tracklist table (track statuses)

    Args:
        path: Path to album README.md

    Returns:
        Dict with keys: title, status, genre, explicit, release_date,
        track_count, tracks_completed, tracklist, anchor_track, layout.
        On error, includes '_error' key.
    """
    try:
        text = path.read_text(encoding='utf-8')
    except (OSError, UnicodeDecodeError) as e:
        return {'_error': f'Cannot read file: {e}'}

    result: dict[str, Any] = {}

    # Parse frontmatter
    fm = parse_frontmatter(text)
    if '_error' in fm:
        result['_warning'] = fm['_error']
        fm = {}

    # fm.get('title', '') returns the present value even when it is null or a
    # non-string scalar (`title:` → None, `title: 2024` → int), so .strip() on
    # it raised AttributeError and aborted the whole cache rebuild. Coerce via
    # str() and short-circuit on falsy values, mirroring parse_track_file. (#377)
    fm_title = fm.get('title')
    if fm_title:
        result['title'] = str(fm_title).strip('"').strip("'") or _extract_heading(text)
    else:
        result['title'] = _extract_heading(text)
    result['release_date'] = fm.get('release_date') or None
    upc = normalize_upc(fm.get('upc'))
    if upc:
        result['upc'] = upc
    result['explicit'] = _frontmatter_bool(fm.get('explicit', False))

    # Optional anchor-track override for album mastering (issue #290 phase 2).
    # Frontmatter uses 1-based track numbers. Non-int / null / missing → None,
    # and the mastering pipeline falls through to composite anchor scoring.
    anchor_raw = fm.get('anchor_track')
    if isinstance(anchor_raw, bool):  # bool is an int subclass; exclude it
        result['anchor_track'] = None
    elif isinstance(anchor_raw, int):
        result['anchor_track'] = anchor_raw
    else:
        result['anchor_track'] = None

    # Optional layout override for album-mastering LAYOUT.md emitter (#290
    # phase 5, step 7). Accepted shape:
    #
    #     layout:
    #       default_transition: gap | gapless
    #
    # Anything else (missing, non-dict, unknown value, non-string) collapses
    # to None so downstream consumers can default to "gap".
    layout_raw = fm.get('layout')
    parsed_layout: dict[str, str] | None = None
    if isinstance(layout_raw, dict):
        dt_raw = layout_raw.get('default_transition')
        if isinstance(dt_raw, str):
            dt_norm = dt_raw.strip().lower()
            if dt_norm in ('gap', 'gapless'):
                parsed_layout = {'default_transition': dt_norm}
    result['layout'] = parsed_layout

    # Per-album mastering overrides (issue #353). The frontmatter
    # `mastering:` block carries keys that override config.yaml::mastering
    # for this album only. Malformed input collapses to {} so downstream
    # consumers can rely on .get() always finding a dict.
    mastering_raw = fm.get('mastering')
    if isinstance(mastering_raw, dict):
        result['mastering'] = mastering_raw
    else:
        result['mastering'] = {}

    # Streaming URLs from frontmatter
    streaming_fm = fm.get('streaming', {})
    if isinstance(streaming_fm, dict):
        result['streaming_urls'] = {
            k: v for k, v in streaming_fm.items()
            if isinstance(v, str) and v.strip()
        }
    else:
        result['streaming_urls'] = {}

    # Genre from frontmatter list or table
    fm_genres = fm.get('genres', [])
    if fm_genres and isinstance(fm_genres, list) and len(fm_genres) > 0:
        result['genre'] = fm_genres[0]
    else:
        # Try extracting from path (albums/{genre}/{album}/)
        result['genre'] = _extract_genre_from_path(path)

    # The Suno workspace that holds this album's takes (set by /bitwize-music:generate).
    # None until a workspace has been recorded; the template ships an empty block.
    result['suno_workspace'] = _parse_suno_ref(fm.get('suno_workspace'))
    # The Suno playlist of the album's approved takes (set by /bitwize-music:release-director).
    result['suno_playlist'] = _parse_suno_ref(fm.get('suno_playlist'))
    result['suno_cover'] = _parse_suno_ref(fm.get('suno_cover'))

    # Album Details table fields
    result['status'] = _normalize_status(_extract_table_value(text, 'Status'))

    tracks_raw = _extract_table_value(text, 'Tracks')
    result['track_count'] = _parse_track_count(tracks_raw)

    # Parse tracklist table for track status summary
    tracklist = _parse_tracklist_table(text)
    result['tracklist'] = tracklist

    # What the README's hand-maintained tracklist table CLAIMS is complete.
    # This is not the album's tracks_completed and must not be used as it:
    # the table lags the track files (update_track_field rewrites a track file
    # without touching it), so feeding this into state made a full rebuild
    # regress a count the incremental path had right. The state field is
    # derived from the track files by indexer._count_completed_tracks (#523).
    completed_statuses = {'Final'}  # complete = Final, as in the indexer (#683)
    result['tracks_completed'] = sum(
        1 for t in tracklist if t.get('status') in completed_statuses
    )

    return result


def _extract_heading(text: str) -> str:
    """Extract first H1 heading from markdown."""
    match = _RE_HEADING_H1.search(text)
    return match.group(1).strip() if match else ''


def _extract_genre_from_path(path: Path) -> str:
    """Extract genre from album path structure: .../albums/{genre}/{album}/README.md"""
    parts = path.parts
    for i, part in enumerate(parts):
        if part == 'albums' and i + 1 < len(parts):
            return parts[i + 1]
    return ''


def _parse_track_count(raw: str | None) -> int:
    """Parse track count from string like '12' or '[Number]'."""
    if not raw:
        return 0
    match = _RE_DIGIT_EXTRACT.search(raw)
    return int(match.group(1)) if match else 0


def _parse_tracklist_table(text: str) -> list[dict[str, str]]:
    """Parse the Tracklist table from album README.

    Flexibly handles any number of columns (3+). Expects:
    - First column: track number (digits)
    - Second column: title (may contain markdown link)
    - Last column: status

    Example formats (all supported):
    | # | Title | Status |
    | # | Title | POV | Concept | Status |
    | # | Title | POV | Concept | Duration | Status |
    """
    tracks: list[dict[str, str]] = []

    # Find the Tracklist section
    tracklist_match = _RE_TRACKLIST_SECTION.search(text)
    if not tracklist_match:
        return tracks

    # Get text after "## Tracklist" heading
    section_text = text[tracklist_match.end():]

    # Match any table row starting with a digit in the first column
    # Captures: track number (first col), remaining columns as one string
    for line in section_text.split('\n'):
        line = line.strip()
        if not line.startswith('|'):
            # Stop at next section heading or non-table content
            if line.startswith('#'):
                break
            continue

        # Split into columns
        cols = [c.strip() for c in line.split('|')]
        # Remove empty strings from split edges
        if cols and cols[0] == '':
            cols = cols[1:]
        if cols and cols[-1] == '':
            cols = cols[:-1]

        # Need at least 3 columns (number, title, status)
        if len(cols) < 3:
            continue

        # First column must be a track number (digits only)
        num = cols[0].strip()
        if not _RE_TRACK_NUMBER.match(num):
            continue

        title_raw = cols[1]
        status = cols[-1]

        # Extract title from markdown link if present
        link_match = _RE_MARKDOWN_LINK.search(title_raw)
        title = link_match.group(1) if link_match else title_raw.strip()

        tracks.append({
            'number': num.strip().zfill(2),
            'title': title,
            'status': _normalize_status(status),
        })

    if tracklist_match and not tracks:
        warnings.warn("Tracklist section found but no track rows matched", stacklevel=2)

    return tracks


def parse_track_file(path: Path) -> dict[str, Any]:
    """Parse a track markdown file into structured data.

    Extracts:
        - Track Details table (status, explicit, suno link, sources verified)
        - Title from heading or table
        - Optional frontmatter genre (overrides the album's for this track)

    Args:
        path: Path to track .md file

    Returns:
        Dict with keys: title, status, explicit, has_suno_link,
        sources_verified.
        On error, includes '_error' key.
    """
    try:
        text = path.read_text(encoding='utf-8')
    except (OSError, UnicodeDecodeError) as e:
        return {'_error': f'Cannot read file: {e}'}

    result: dict[str, Any] = {}

    # Parse frontmatter (optional — older files may not have it)
    fm = parse_frontmatter(text)
    if '_error' in fm:
        result['_warning'] = fm['_error']
        fm = {}

    # Title: table → frontmatter → heading
    table_title = _extract_table_value(text, 'Title')
    if table_title and not table_title.startswith('['):
        result['title'] = table_title
    elif fm.get('title') and fm['title'] not in ('[Track Title]', ''):
        result['title'] = str(fm['title']).strip('"').strip("'")
    else:
        result['title'] = _extract_heading(text)

    # Status
    result['status'] = _normalize_status(_extract_table_value(text, 'Status'))

    # Explicit: table → frontmatter → False
    explicit_raw = _extract_table_value(text, 'Explicit')
    if explicit_raw:
        result['explicit'] = explicit_raw.lower().strip() in ('yes', 'true')
    elif fm.get('explicit') is not None:
        # A blank `explicit:` (the template's undecided flag) is not a value
        # to coerce or warn about; it reads as False like a missing key.
        result['explicit'] = _frontmatter_bool(fm['explicit'])
    else:
        result['explicit'] = False

    # Suno Link
    suno_link_raw = _extract_table_value(text, 'Suno Link')
    if suno_link_raw and suno_link_raw.strip() not in ('—', '\u2013', '-', ''):
        result['has_suno_link'] = True
    else:
        result['has_suno_link'] = False

    # Genre from frontmatter (optional). Absent on most tracks — the album's
    # genre is the fallback. Set it per track when an album deliberately spans
    # several, so the word-count target follows the track rather than the album.
    fm_genre = fm.get('genre', '')
    if fm_genre and str(fm_genre).strip():
        result['genre'] = str(fm_genre).strip()

    # Suno URL from frontmatter (not in table)
    fm_suno_url = fm.get('suno_url', '')
    if fm_suno_url and str(fm_suno_url).strip():
        result['suno_url'] = str(fm_suno_url).strip()

    # Fade Out: the seconds of fade mastering adds at the end of the track.
    # A value starting with a number above zero is that fade; anything else
    # ("0", "—", "No (seamless loop)", "None — it stops") is no fade (None).
    # No row, or a blank one, leaves fade_out unset: the track never said, so
    # mastering applies its default (fade_out_for_track).
    fade_out_raw = (_extract_table_value(text, 'Fade Out') or '').strip()
    if fade_out_raw:
        fade_match = _RE_FADE_OUT_SECONDS.match(fade_out_raw)
        seconds = float(fade_match.group(1)) if fade_match else 0.0
        result['fade_out'] = seconds if seconds > 0 else None

    # ISRC, once the distributor has assigned one; master_album embeds it.
    isrc = normalize_isrc(fm.get('isrc'))
    if isrc:
        result['isrc'] = isrc

    # Sources Verified — only Verified (any date) or N/A clear the track (#679 item 1)
    result['sources_verified'] = normalize_sources_verified(
        _extract_table_value(text, 'Sources Verified'))

    return result


def parse_ideas_file(path: Path) -> dict[str, Any]:
    """Parse IDEAS.md into structured data.

    Extracts:
        - Idea titles, genres, types, statuses
        - Status counts

    Args:
        path: Path to IDEAS.md

    Returns:
        Dict with keys: counts (dict), items (list of dicts).
        On error, includes '_error' key.
    """
    try:
        text = path.read_text(encoding='utf-8')
    except (OSError, UnicodeDecodeError) as e:
        return {'_error': f'Cannot read file: {e}'}

    items: list[dict[str, str]] = []
    counts: dict[str, int] = {}

    # Split into sections by ### headings (idea entries)
    # Skip template section and preamble
    ideas_section = text
    ideas_marker = _RE_IDEAS_SECTION.search(text)
    if ideas_marker:
        ideas_section = text[ideas_marker.end():]

    # Find each idea entry (### heading)
    idea_blocks = _RE_IDEAS_SPLIT.split(ideas_section)

    for block in idea_blocks[1:]:  # Skip content before first ###
        lines = block.strip().split('\n')
        if not lines:
            continue

        title = lines[0].strip()
        if not title or title.startswith('['):
            # Template placeholder, skip
            continue

        block_text = '\n'.join(lines)

        # Extract fields using **Key**: Value pattern
        genre = _extract_bold_field(block_text, 'Genre')
        idea_type = _extract_bold_field(block_text, 'Type')
        status = _extract_bold_field(block_text, 'Status')
        concept = _extract_bold_field(block_text, 'Concept')
        promoted_to = _extract_bold_field(block_text, 'Promoted To')

        # Normalize status - take first value if it's a choice list
        if status and '|' in status:
            status = status.split('|')[0].strip()

        if not status:
            status = 'Pending'

        items.append({
            'title': title,
            'genre': genre or '',
            'type': idea_type or '',
            'status': status,
            'concept': concept or '',
            'promoted_to': promoted_to or '',
        })

        counts[status] = counts.get(status, 0) + 1

    return {
        'counts': counts,
        'items': items,
    }


_bold_field_cache: dict[str, re.Pattern[str]] = {}


def _extract_bold_field(text: str, key: str) -> str | None:
    """Extract value from a **Key**: Value line, or **Key:** Value."""
    if key not in _bold_field_cache:
        _bold_field_cache[key] = re.compile(
            r'\*\*' + re.escape(key) + r'(?::\*\*|\*\*\s*:)\s*(.+)', re.IGNORECASE
        )
    match = _bold_field_cache[key].search(text)
    if match:
        return match.group(1).strip()
    return None


# =============================================================================
# Skill file parsing
# =============================================================================

# Known model tier keywords in order of precedence
_MODEL_TIER_KEYWORDS = ['opus', 'sonnet', 'haiku']


def _derive_model_tier(model: str) -> str:
    """Derive model tier (opus/sonnet/haiku) from a model alias or ID string.

    Args:
        model: Model alias ("opus"/"sonnet"/"haiku") or full ID (e.g. "claude-opus-4-8").

    Returns:
        Lowercase tier string ("opus", "sonnet", "haiku") or "unknown".
    """
    if not model or not isinstance(model, str):
        return 'unknown'
    lower = model.lower()
    for tier in _MODEL_TIER_KEYWORDS:
        if tier in lower:
            return tier
    return 'unknown'


def parse_skill_file(path: Path) -> dict[str, Any]:
    """Parse a SKILL.md file into structured metadata.

    Extracts YAML frontmatter and normalizes field names (hyphens to
    underscores). Validates that required fields (name, description, model)
    are present.

    Args:
        path: Path to SKILL.md file.

    Returns:
        Dict with skill metadata. On error, includes '_error' key.
        Fields returned:
            name, description, model, model_tier, argument_hint,
            allowed_tools, prerequisites, requirements, user_invocable,
            context, path, mtime
    """
    try:
        text = path.read_text(encoding='utf-8')
    except (OSError, UnicodeDecodeError) as e:
        return {'_error': f'Cannot read file: {e}'}

    fm = parse_frontmatter(text)
    if '_error' in fm:
        return {'_error': fm['_error']}
    if not fm:
        return {'_error': 'No frontmatter found'}

    # Normalize hyphenated keys to underscores
    normalized: dict[str, Any] = {}
    for key, value in fm.items():
        normalized[key.replace('-', '_')] = value

    # Validate required fields
    missing = []
    for field in ('name', 'description'):
        if not normalized.get(field):
            missing.append(field)
    if missing:
        return {'_error': f"Missing required fields: {', '.join(missing)}"}

    # Extract model (default to empty string if missing)
    model = normalized.get('model', '')

    # Build result
    try:
        mtime = path.stat().st_mtime
    except OSError:
        mtime = 0.0

    return {
        'name': normalized['name'],
        'description': normalized['description'],
        'model': model,
        'model_tier': _derive_model_tier(model),
        'argument_hint': normalized.get('argument_hint'),
        'allowed_tools': normalized.get('allowed_tools', []),
        'prerequisites': normalized.get('prerequisites', []),
        'requirements': normalized.get('requirements', {}),
        'user_invocable': normalized.get('user_invocable', True),
        'context': normalized.get('context'),
        'path': str(path),
        'mtime': mtime,
    }
