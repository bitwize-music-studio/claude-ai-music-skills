"""Pre-generation gates and release readiness checks."""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

from handlers import _shared
from handlers import text_analysis as _text_analysis
from handlers._shared import (
    _SECTION_TAG_RE,
    _STREAMING_PLACEHOLDER_MARKERS,
    _extract_code_block,
    _extract_markdown_section,
    _find_album_or_error,
    _find_track_or_error,
    _lyrics_placeholder_in,
    _parse_pronunciation_table,
    _safe_json,
    _template_style_tokens_in,
)
from tools.state.parsers import sources_verified_cleared

logger = logging.getLogger(__name__)


# =============================================================================
# Pre-Generation Gates
# =============================================================================


def _resolve_explicit_decision(file_text: str | None) -> tuple[bool, bool]:
    """Return ``(is_set, value)`` for a track's Explicit flag from its raw file.

    The cached ``explicit`` bool can't distinguish a deliberate "No" from the
    unset template placeholder ("Yes / No") — both parse to ``False`` — so the
    pre-generation gate inspects the raw track file instead. A decision counts
    as *set* only when the Explicit table cell holds a recognized yes/no token
    (not the placeholder) or frontmatter carries an explicit boolean. (#370)

    Returns ``(False, False)`` when the flag is unset or the file is unavailable
    so the gate fails closed.
    """
    if not file_text:
        return False, False
    # Reuse the canonical parsing helpers (other handlers import from
    # tools.state.parsers the same way) so detection matches parse_track_file.
    from tools.state.parsers import _extract_table_value, parse_frontmatter

    raw = _extract_table_value(file_text, "Explicit")
    if raw is not None:
        token = raw.strip().lower()
        if token in ("yes", "true"):
            return True, True
        if token in ("no", "false"):
            return True, False
        # Placeholder ("Yes / No"), dash, or blank → not a conscious decision.
    fm = parse_frontmatter(file_text)
    if "_error" not in fm and isinstance(fm.get("explicit"), bool):
        return True, fm["explicit"]
    return False, False


# Catalog model names accepted by the Generation Settings gate
# (reference/suno/models.md). "Custom: <name>" is accepted by prefix.
_KNOWN_MODELS = frozenset({"v6.1", "v6.1-wild", "v6", "v6-wild", "v6-mini"})
_DURATION_RE = re.compile(r"(\d{1,2}):(\d{2})")


def _is_known_model(value: str) -> bool:
    """True for a catalog model name or a non-empty ``Custom: <name>``."""
    v = value.strip().lower()
    if v in _KNOWN_MODELS:
        return True
    return v.startswith("custom:") and bool(v[len("custom:"):].strip())


def _is_variety_off(value: str) -> bool:
    """Variety is Off when the cell says Off or 0 (Suno: 'reduce the Variety slider to 0')."""
    return value.strip().lower() in {"off", "0"}


def _parse_duration_seconds(value: str | None) -> int | None:
    """Parse the first ``m:ss`` in a Target Duration cell; None if absent."""
    if not value:
        return None
    m = _DURATION_RE.search(value)
    if not m:
        return None
    return int(m.group(1)) * 60 + int(m.group(2))


def _check_pre_gen_gates_for_track(
    t_data: dict[str, Any], file_text: str | None, blocklist: list[dict[str, str]],
    max_lyric_words: int = 800,
) -> tuple[int, int, list[dict[str, Any]]]:
    """Run pre-generation gates on a single track.

    Returns (blocking_count, warning_count, gates_list).
    """
    gates: list[dict[str, Any]] = []
    blocking = 0
    warning_count = 0
    is_instrumental = bool(file_text and re.search(r"(?mi)^instrumental:\s*true\b", file_text))

    # Frontmatter and the Track Details row disagree on Instrumental: which gates
    # apply is unknown, so block and run every gate (#679 item 11; the
    # pre-generation-check skill's "Instrumental field mismatch").
    if file_text:
        # lazy: handlers.generation imports handlers.gates
        from handlers.generation import _instrumental_state

        _, mismatch = _instrumental_state(file_text)
        if mismatch:
            is_instrumental = False
            gates.append({"gate": "Instrumental Flags Agree", "status": "FAIL",
                          "severity": "BLOCKING", "detail": mismatch["detail"]})
            blocking += 1

    # Gate 1: Sources Verified — only Verified (any date) or N/A pass (#679 item 1)
    sources = str(t_data.get("sources_verified") or "N/A")
    if not sources_verified_cleared(sources):
        gates.append({"gate": "Sources Verified", "status": "FAIL", "severity": "BLOCKING",
                      "detail": f"Sources not yet verified by a human (Sources Verified: {sources})"})
        blocking += 1
    else:
        gates.append({"gate": "Sources Verified", "status": "PASS",
                      "detail": f"Status: {sources}"})

    # Gate 2: Lyrics Reviewed
    lyrics_content = None
    if file_text:
        lyrics_section = _extract_markdown_section(file_text, "Lyrics Box")
        if lyrics_section:
            lyrics_content = _extract_code_block(lyrics_section)

    if not lyrics_content or not lyrics_content.strip():
        gates.append({"gate": "Lyrics Reviewed", "status": "FAIL", "severity": "BLOCKING",
                      "detail": "Lyrics Box is empty"})
        blocking += 1
    elif re.search(r'\[TODO\]|\[PLACEHOLDER\]', lyrics_content, re.IGNORECASE):
        gates.append({"gate": "Lyrics Reviewed", "status": "FAIL", "severity": "BLOCKING",
                      "detail": "Lyrics contain [TODO] or [PLACEHOLDER] markers"})
        blocking += 1
    elif placeholder := _lyrics_placeholder_in(lyrics_content):
        gates.append({"gate": "Lyrics Reviewed", "status": "FAIL", "severity": "BLOCKING",
                      "detail": f"Lyrics Box still holds a placeholder ({placeholder})"})
        blocking += 1
    else:
        gates.append({"gate": "Lyrics Reviewed", "status": "PASS",
                      "detail": "Lyrics populated"})

    # Gate 3: Pronunciation Resolved
    if file_text:
        pron_section = _extract_markdown_section(file_text, "Pronunciation Notes")
        pron_entries = []
        if pron_section:
            pron_entries = _parse_pronunciation_table(pron_section)

        if pron_entries and lyrics_content:
            unapplied = []
            for entry in pron_entries:
                if not re.search(re.escape(entry["phonetic"]), lyrics_content, re.IGNORECASE):
                    unapplied.append(entry["word"])
            if unapplied:
                gates.append({"gate": "Pronunciation Resolved", "status": "FAIL", "severity": "BLOCKING",
                              "detail": f"Unapplied: {', '.join(unapplied)}"})
                blocking += 1
            else:
                gates.append({"gate": "Pronunciation Resolved", "status": "PASS",
                              "detail": f"All {len(pron_entries)} entries applied"})
        else:
            gates.append({"gate": "Pronunciation Resolved", "status": "PASS",
                          "detail": "No pronunciation entries to check"})
    else:
        gates.append({"gate": "Pronunciation Resolved", "status": "SKIP",
                      "detail": "Track file not readable"})

    # Gate 4: Explicit Flag Set — re-derived from the raw track file. The cached
    # t_data["explicit"] is always a bool (the "Yes / No" template placeholder
    # resolves to False), so it can't distinguish "unset" from a deliberate "No"
    # and the old `explicit is None` check could never fire. Fails closed when
    # the field is unset or the file is unreadable. (#370)
    explicit_set, explicit_val = _resolve_explicit_decision(file_text)
    if explicit_set:
        gates.append({"gate": "Explicit Flag Set", "status": "PASS",
                      "detail": f"Explicit: {'Yes' if explicit_val else 'No'}"})
    else:
        gates.append({"gate": "Explicit Flag Set", "status": "FAIL", "severity": "BLOCKING",
                      "detail": "Explicit field not set — set to Yes or No before generating"})
        blocking += 1

    # Gate 5: Style Prompt Complete
    style_content = None
    if file_text:
        style_section = _extract_markdown_section(file_text, "Style Box")
        if style_section:
            style_content = _extract_code_block(style_section)

    leftover_style = _template_style_tokens_in(style_content) if style_content else []
    if not style_content or not style_content.strip():
        gates.append({"gate": "Style Prompt Complete", "status": "FAIL", "severity": "BLOCKING",
                      "detail": "Style Box is empty"})
        blocking += 1
    elif leftover_style:
        gates.append({"gate": "Style Prompt Complete", "status": "FAIL", "severity": "BLOCKING",
                      "detail": "Style Box still holds the template placeholder: "
                                + ", ".join(leftover_style)})
        blocking += 1
    else:
        gates.append({"gate": "Style Prompt Complete", "status": "PASS",
                      "detail": f"Style prompt: {len(style_content)} chars"})

    # Gate 5b: Style Box descriptor budget (advisory). The old "4-7 sweet spot"
    # cutoff traced to a single commercial guide, not Suno-official guidance, and
    # flagged the majority of real (deliberately rich, ~10-descriptor) style boxes.
    # Only flag genuine synonym-pile bloat (>12); note very sparse boxes without
    # warning. The principle — every descriptor should add distinct info — stands.
    if style_content and style_content.strip():
        descriptors = [d for d in re.split(r"[,.\n]", style_content) if d.strip()]
        n_desc = len(descriptors)
        if n_desc > 12:
            gates.append({"gate": "Style Box Descriptor Count", "status": "WARN",
                          "severity": "WARNING",
                          "detail": f"{n_desc} descriptors — likely synonym-pile bloat; "
                                    "trim duplicative descriptors (each should add distinct info)"})
            warning_count += 1
        elif n_desc < 3:
            gates.append({"gate": "Style Box Descriptor Count", "status": "PASS",
                          "detail": f"{n_desc} descriptors (sparse — consider one more "
                                    "distinguishing descriptor)"})
        else:
            gates.append({"gate": "Style Box Descriptor Count", "status": "PASS",
                          "detail": f"{n_desc} descriptors"})
    else:
        gates.append({"gate": "Style Box Descriptor Count", "status": "SKIP",
                      "detail": "No style prompt to check"})

    # Gate 5c: Generation Settings (advisory, v6). Variety above Off makes Suno
    # rewrite the Style Box server-side (v6 FAQ: "reduce the Variety slider to
    # 0" to keep your style tags), so an engineered Style Box is only used
    # verbatim at Off. Model must be a catalog name (reference/suno/models.md).
    # Parsing is scoped to the section so Track Details rows (e.g. Target
    # Duration) and the Generation Log's Model column are never matched.
    from tools.state.parsers import _extract_table_value

    settings_section = _extract_markdown_section(file_text, "Generation Settings") if file_text else None
    if not settings_section:
        gates.append({"gate": "Generation Settings", "status": "SKIP",
                      "detail": "No Generation Settings section — add one "
                                "(see templates/track.md § Generation Settings)"})
    else:
        model_val = (_extract_table_value(settings_section, "Model") or "").strip()
        variety_val = (_extract_table_value(settings_section, "Variety") or "").strip()
        max_mode_val = (_extract_table_value(settings_section, "Max Mode") or "").strip()
        problems: list[str] = []
        if not _is_known_model(model_val):
            problems.append(f"Model '{model_val or '—'}' not recognized — use v6.1, "
                            "v6.1-wild, v6, v6-wild, v6-mini or Custom: <name>")
        if not _is_variety_off(variety_val):
            problems.append(f"Variety is '{variety_val or '—'}' — Suno rewrites the Style Box "
                            "at any setting above Off; set Off to use it verbatim")
        if problems:
            gates.append({"gate": "Generation Settings", "status": "WARN", "severity": "WARNING",
                          "detail": "; ".join(problems)})
            warning_count += 1
        else:
            detail = f"Model {model_val}, Variety Off, Max Mode {max_mode_val or '—'}"
            if max_mode_val.lower() == "off":
                assert file_text is not None
                target_secs = _parse_duration_seconds(_extract_table_value(file_text, "Target Duration"))
                if target_secs is not None and target_secs >= 150:
                    detail += (f" — Max Mode off on a {target_secs // 60}:{target_secs % 60:02d} target; "
                               "Suno recommends it for songs over two minutes (2x credits)")
            gates.append({"gate": "Generation Settings", "status": "PASS", "detail": detail})

    # Gate 6: Artist Names Cleared (uses pre-compiled patterns)
    if style_content:
        found_artists = []
        for entry in blocklist:
            name = entry["name"]
            if _text_analysis._artist_pattern(name).search(style_content):
                found_artists.append(name)

        if found_artists:
            gates.append({"gate": "Artist Names Cleared", "status": "FAIL", "severity": "BLOCKING",
                          "detail": f"Found: {', '.join(found_artists)}"})
            blocking += 1
        else:
            gates.append({"gate": "Artist Names Cleared", "status": "PASS",
                          "detail": "No blocked artist names found"})
    else:
        gates.append({"gate": "Artist Names Cleared", "status": "SKIP",
                      "detail": "No style prompt to check"})

    # Gate 7: Homograph Check — scan lyrics for unresolved homographs
    if lyrics_content and lyrics_content.strip():
        found_homographs = []
        for line in lyrics_content.split("\n"):
            stripped = line.strip()
            # Skip section tags like [Verse 1], [Chorus], etc.
            if stripped.startswith("[") and stripped.endswith("]"):
                continue
            for word, pattern in _text_analysis._HOMOGRAPH_PATTERNS.items():
                if pattern.search(line) and word not in found_homographs:
                    found_homographs.append(word)
        if found_homographs:
            gates.append({"gate": "Homograph Check", "status": "FAIL", "severity": "BLOCKING",
                          "detail": f"Unresolved homographs: {', '.join(found_homographs)}"})
            blocking += 1
        else:
            gates.append({"gate": "Homograph Check", "status": "PASS",
                          "detail": "No homograph risks found"})
    elif not lyrics_content or not lyrics_content.strip():
        gates.append({"gate": "Homograph Check", "status": "SKIP",
                      "detail": "No lyrics to check"})

    # Gate 8: Lyric Length — configurable word count limit
    if lyrics_content and lyrics_content.strip():
        lyric_words = [
            w for line in lyrics_content.split("\n")
            if line.strip() and not _SECTION_TAG_RE.match(line.strip())
            for w in line.split() if w
        ]
        wc = len(lyric_words)
        if wc > max_lyric_words:
            gates.append({"gate": "Lyric Length", "status": "FAIL", "severity": "BLOCKING",
                          "detail": f"Lyrics are {wc} words — limit is {max_lyric_words}"})
            blocking += 1
        else:
            gates.append({"gate": "Lyric Length", "status": "PASS",
                          "detail": f"{wc} words (limit {max_lyric_words})"})
    else:
        gates.append({"gate": "Lyric Length", "status": "SKIP",
                      "detail": "No lyrics to check"})

    # Performance Cues on structure tags (advisory) — bare tags cause flat output.
    # Instrumental tracks legitimately use bare structural tags, so skip the check.
    if is_instrumental:
        gates.append({"gate": "Performance Cues", "status": "SKIP",
                      "detail": "Instrumental track — per-section cues optional"})
    elif lyrics_content and lyrics_content.strip():
        struct_tags = [line.strip() for line in lyrics_content.split("\n")
                       if _SECTION_TAG_RE.match(line.strip())]
        cue_bearing = [t for t in struct_tags if re.search(r"\[[^\]]* - [^\]]*\]", t)]
        if len(struct_tags) >= 2 and not cue_bearing:
            gates.append({"gate": "Performance Cues", "status": "WARN", "severity": "WARNING",
                          "detail": f"{len(struct_tags)} structure tags carry no Performance Cues "
                                    "(e.g. [Verse 1 - cold regal]); bare tags are a common cause "
                                    "of flat, generic output"})
            warning_count += 1
        else:
            gates.append({"gate": "Performance Cues", "status": "PASS",
                          "detail": (f"{len(cue_bearing)}/{len(struct_tags)} structure tags carry cues"
                                     if struct_tags else "No structure tags to check")})
    else:
        gates.append({"gate": "Performance Cues", "status": "SKIP",
                      "detail": "No lyrics to check"})

    return blocking, warning_count, gates


async def run_pre_generation_gates(
    album_slug: str,
    track_slug: str = "",
) -> str:
    """Run the pre-generation validation gates (8 blocking + 3 advisory) on a track or album.

    Gates:
        1. Sources Verified — sources_verified is Verified (any date) or N/A
        2. Lyrics Reviewed — Lyrics Box populated, no [TODO]/[PLACEHOLDER], and
           no "[Lyrics here...]" or "[Lyrics to be written]" placeholder lines
        3. Pronunciation Resolved — All Pronunciation Notes entries applied
        4. Explicit Flag Set — Explicit field is "Yes" or "No"
        5. Style Prompt Complete — Non-empty Style Box that is not the
           template's bracketed placeholder
        6. Artist Names Cleared — No real artist names in Style Box
        7. Homograph Check — No unresolved homographs in lyrics
        8. Lyric Length — Lyrics under 800-word Suno limit

        Advisory (WARN, never block): Style Box Descriptor Count, Performance Cues,
        Generation Settings (v6: Variety must be Off, Model must be a catalog name)

    Args:
        album_slug: Album slug (e.g., "my-album")
        track_slug: Specific track slug/number (empty = all tracks)

    Returns:
        JSON with per-track gate results and verdicts
    """
    normalized_album, album, error = _find_album_or_error(album_slug)
    if error:
        return error
    assert album is not None

    all_tracks = album.get("tracks", {})

    # Determine which tracks to check
    if track_slug:
        matched_slug, track_data, error = _find_track_or_error(all_tracks, track_slug, album_slug)
        if error:
            return error
        assert track_data is not None
        tracks_to_check: dict[str, Any] = {matched_slug: track_data}
    else:
        tracks_to_check = all_tracks

    # Load artist blocklist for gate 6
    blocklist = _text_analysis._load_artist_blocklist()

    # Read configurable gate limits
    state = _shared.cache.get_state()
    state_config = state.get("config", {})
    gen_cfg = state_config.get("generation", {})
    max_lyric_words = gen_cfg.get("max_lyric_words", 800)

    track_results: list[dict[str, Any]] = []
    total_blocking = 0
    total_warnings = 0

    for t_slug, t_data in sorted(tracks_to_check.items()):
        # Read track file if available
        file_text = None
        track_path = t_data.get("path", "")
        if track_path:
            try:
                file_text = Path(track_path).read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as e:
                logger.warning("Cannot read track file for pre-gen gates %s: %s", track_path, e)

        blocking, warning_count, gates = _check_pre_gen_gates_for_track(
            t_data, file_text, blocklist,
            max_lyric_words=max_lyric_words,
        )

        verdict = "READY" if blocking == 0 else "NOT READY"
        total_blocking += blocking
        total_warnings += warning_count

        track_results.append({
            "track_slug": t_slug,
            "title": t_data.get("title", t_slug),
            "verdict": verdict,
            "blocking": blocking,
            "warnings": warning_count,
            "gates": gates,
        })

    if len(tracks_to_check) == 1:
        album_verdict = track_results[0]["verdict"]
    elif total_blocking == 0:
        album_verdict = "ALL READY"
    elif any(t["blocking"] == 0 for t in track_results):
        album_verdict = "PARTIAL"
    else:
        album_verdict = "NOT READY"

    return _safe_json({
        "found": True,
        "album_slug": normalized_album,
        "album_verdict": album_verdict,
        "total_tracks": len(track_results),
        "total_blocking": total_blocking,
        "total_warnings": total_warnings,
        "tracks": track_results,
    })


# =============================================================================
# Release Readiness Checks
# =============================================================================

# End-of-line punctuation that shouldn't appear in streaming lyrics.
# Ellipsis (...) is allowed, so we match single trailing punctuation only.
_END_PUNCT_RE = re.compile(r'[.,:;!?]$')


def _starts_lowercase(line: str) -> bool:
    """True when the first letter or digit of *line* is a lowercase letter.

    "Capitalized" is about the first letter, not the first character. Leading
    punctuation is skipped, so a backing vocal in parentheses, quoted speech
    and an elision ("'Cause") are judged on the letter that follows. A line
    that opens with a digit, or is written in a script with no upper case, has
    nothing to capitalize and is never flagged.
    """
    for ch in line:
        if ch.isalnum():
            return ch.islower()
    return False


async def check_streaming_lyrics(album_slug: str, track_slug: str = "") -> str:
    """Check streaming lyrics readiness for an album's tracks.

    Validates that each track has properly formatted streaming lyrics
    (plain text for Spotify/Apple Music). Runs 7 checks per track:
        1. Section Exists — "Streaming Lyrics" heading found
        2. Not Empty — Code block has content beyond whitespace
        3. Not Placeholder — Content doesn't match template placeholder
        4. No Section Tags — No [Verse], [Chorus] etc. lines
        5. Lines Capitalized — The first letter of each line is not lowercase
           (leading punctuation such as "(" or a quotation mark is skipped;
           a line that opens with a digit is fine)
        6. No End Punctuation — Lines don't end with .,:;!? (ellipsis allowed)
        7. Word Count — >= 20 words; if Suno Lyrics exist, >= 80% of Suno count

    Args:
        album_slug: Album slug (e.g., "my-album")
        track_slug: Specific track slug/number (empty = all tracks)

    Returns:
        JSON with per-track check results and verdicts
    """
    normalized_album, album, error = _find_album_or_error(album_slug)
    if error:
        return error
    assert album is not None

    all_tracks = album.get("tracks", {})

    # Determine which tracks to check
    if track_slug:
        matched_slug, track_data, error = _find_track_or_error(all_tracks, track_slug, album_slug)
        if error:
            return error
        assert track_data is not None
        tracks_to_check: dict[str, Any] = {matched_slug: track_data}
    else:
        tracks_to_check = all_tracks

    track_results: list[dict[str, Any]] = []
    total_blocking = 0
    total_warnings = 0

    for t_slug, t_data in sorted(tracks_to_check.items()):
        checks: list[dict[str, Any]] = []
        blocking = 0
        warning_count = 0
        streaming_word_count = 0
        suno_word_count = 0

        # Read track file
        file_text = None
        track_path = t_data.get("path", "")
        if track_path:
            try:
                file_text = Path(track_path).read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as e:
                logger.warning("Cannot read track file for streaming check %s: %s",
                               track_path, e)

        # Extract streaming lyrics section
        streaming_content = None
        if file_text:
            streaming_section = _extract_markdown_section(file_text, "Streaming Lyrics")
            if streaming_section:
                streaming_content = _extract_code_block(streaming_section)

        # Check 1: Section Exists
        if not file_text:
            checks.append({"check": "Section Exists", "status": "FAIL", "severity": "BLOCKING",
                           "detail": "Track file not readable"})
            blocking += 1
        elif _extract_markdown_section(file_text, "Streaming Lyrics") is None:
            checks.append({"check": "Section Exists", "status": "FAIL", "severity": "BLOCKING",
                           "detail": "No '## Streaming Lyrics' heading found"})
            blocking += 1
        else:
            checks.append({"check": "Section Exists", "status": "PASS",
                           "detail": "Section heading found"})

        # Check 2: Not Empty
        if streaming_content and streaming_content.strip():
            checks.append({"check": "Not Empty", "status": "PASS",
                           "detail": "Content present"})
        else:
            checks.append({"check": "Not Empty", "status": "FAIL", "severity": "BLOCKING",
                           "detail": "Streaming lyrics code block is empty or missing"})
            blocking += 1

        # Check 3: Not Placeholder
        if streaming_content and streaming_content.strip():
            is_placeholder = any(
                marker.lower() in streaming_content.lower()
                for marker in _STREAMING_PLACEHOLDER_MARKERS
            )
            if is_placeholder:
                checks.append({"check": "Not Placeholder", "status": "FAIL", "severity": "BLOCKING",
                               "detail": "Content matches template placeholder text"})
                blocking += 1
            else:
                checks.append({"check": "Not Placeholder", "status": "PASS",
                               "detail": "Content is not placeholder"})
        else:
            checks.append({"check": "Not Placeholder", "status": "SKIP",
                           "detail": "No content to check"})

        # Checks 4-7 only run if we have actual content
        if streaming_content and streaming_content.strip():
            lines = streaming_content.split("\n")
            non_blank_lines = [(i + 1, line) for i, line in enumerate(lines) if line.strip()]

            # Check 4: No Section Tags
            tagged_lines = [(ln, line.strip()) for ln, line in non_blank_lines
                            if _SECTION_TAG_RE.match(line.strip())]
            if tagged_lines:
                examples = ", ".join(f"{tag} (line {ln})" for ln, tag in tagged_lines[:5])
                if len(tagged_lines) > 5:
                    examples += f", ... ({len(tagged_lines)} total)"
                checks.append({"check": "No Section Tags", "status": "WARN", "severity": "WARNING",
                               "detail": f"Found {len(tagged_lines)} tag(s): {examples}"})
                warning_count += 1
            else:
                checks.append({"check": "No Section Tags", "status": "PASS",
                               "detail": "No section tags found"})

            # Check 5: Lines Capitalized
            uncapped = [(ln, line.strip()) for ln, line in non_blank_lines
                        if _starts_lowercase(line)
                        and not _SECTION_TAG_RE.match(line.strip())]
            if uncapped:
                examples = ", ".join(
                    f"line {ln}: \"{text[:40]}\"" for ln, text in uncapped[:5]
                )
                if len(uncapped) > 5:
                    examples += f", ... ({len(uncapped)} total)"
                checks.append({"check": "Lines Capitalized", "status": "WARN", "severity": "WARNING",
                               "detail": f"{len(uncapped)} line(s) not capitalized: {examples}"})
                warning_count += 1
            else:
                checks.append({"check": "Lines Capitalized", "status": "PASS",
                               "detail": "All lines start uppercase"})

            # Check 6: No End Punctuation (ellipsis ... is allowed)
            punctuated = []
            for ln, line in non_blank_lines:
                stripped = line.strip()
                if _SECTION_TAG_RE.match(stripped):
                    continue
                # Allow ellipsis (... or more dots)
                if stripped.endswith("..."):
                    continue
                if _END_PUNCT_RE.search(stripped):
                    punctuated.append((ln, stripped))
            if punctuated:
                examples = ", ".join(
                    f"line {ln}: \"{text[-30:]}\"" for ln, text in punctuated[:5]
                )
                if len(punctuated) > 5:
                    examples += f", ... ({len(punctuated)} total)"
                checks.append({"check": "No End Punctuation", "status": "WARN", "severity": "WARNING",
                               "detail": f"{len(punctuated)} line(s) end with punctuation: {examples}"})
                warning_count += 1
            else:
                checks.append({"check": "No End Punctuation", "status": "PASS",
                               "detail": "No trailing punctuation found"})

            # Check 7: Word Count
            # Count words excluding section tags
            words = []
            for line in lines:
                stripped = line.strip()
                if not stripped or _SECTION_TAG_RE.match(stripped):
                    continue
                words.extend(stripped.split())
            streaming_word_count = len(words)

            # Get Suno lyrics word count for comparison
            if file_text:
                suno_section = _extract_markdown_section(file_text, "Lyrics Box")
                if suno_section:
                    suno_content = _extract_code_block(suno_section)
                    if suno_content:
                        suno_words = []
                        for sline in suno_content.split("\n"):
                            s = sline.strip()
                            if not s or _SECTION_TAG_RE.match(s):
                                continue
                            suno_words.extend(s.split())
                        suno_word_count = len(suno_words)

            if streaming_word_count < 20:
                checks.append({"check": "Word Count", "status": "WARN", "severity": "WARNING",
                               "detail": f"Only {streaming_word_count} words (minimum 20 expected)"})
                warning_count += 1
            elif suno_word_count > 0 and streaming_word_count < suno_word_count * 0.8:
                pct = round(streaming_word_count / suno_word_count * 100)
                checks.append({"check": "Word Count", "status": "WARN", "severity": "WARNING",
                               "detail": f"{streaming_word_count} words = {pct}% of Suno lyrics "
                                         f"({suno_word_count} words). Expected >= 80%"})
                warning_count += 1
            else:
                detail = f"{streaming_word_count} words"
                if suno_word_count > 0:
                    pct = round(streaming_word_count / suno_word_count * 100)
                    detail += f" ({pct}% of Suno lyrics)"
                checks.append({"check": "Word Count", "status": "PASS", "detail": detail})
        else:
            # No content — skip content-dependent checks
            for check_name in ("No Section Tags", "Lines Capitalized",
                               "No End Punctuation", "Word Count"):
                checks.append({"check": check_name, "status": "SKIP",
                               "detail": "No content to check"})

        verdict = "READY" if blocking == 0 else "NOT READY"
        total_blocking += blocking
        total_warnings += warning_count

        result = {
            "track_slug": t_slug,
            "title": t_data.get("title", t_slug),
            "verdict": verdict,
            "blocking": blocking,
            "warnings": warning_count,
            "word_count": streaming_word_count,
            "checks": checks,
        }
        if suno_word_count > 0:
            result["suno_word_count"] = suno_word_count
        track_results.append(result)

    if len(tracks_to_check) == 1:
        album_verdict = track_results[0]["verdict"]
    elif total_blocking == 0:
        album_verdict = "ALL READY"
    elif any(t["blocking"] == 0 for t in track_results):
        album_verdict = "PARTIAL"
    else:
        album_verdict = "NOT READY"

    return _safe_json({
        "found": True,
        "album_slug": normalized_album,
        "album_verdict": album_verdict,
        "total_tracks": len(track_results),
        "total_blocking": total_blocking,
        "total_warnings": total_warnings,
        "tracks": track_results,
    })


# =============================================================================
# Registration
# =============================================================================


def register(mcp: Any) -> None:
    mcp.tool()(run_pre_generation_gates)
    mcp.tool()(check_streaming_lyrics)
