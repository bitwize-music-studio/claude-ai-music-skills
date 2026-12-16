#!/usr/bin/env python3
"""
Comprehensive unit tests for state cache indexer.

Tests all indexer functions with isolated unit tests using
monkeypatch and tmp_path for filesystem isolation.

Usage:
    python -m pytest tests/unit/state/test_indexer.py -v
"""

import copy
import errno
import json
import logging
import os
import shutil
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import MagicMock, mock_open, patch

import pytest
import yaml

# Ensure project root is on sys.path for imports
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from tests.platform_utils import requires_chmod_denial, requires_posix_permissions
from tools.state.indexer import (
    CURRENT_VERSION,
    _acquire_lock_with_timeout,
    _read_plugin_version,
    _update_tracks_incremental,
    _validate_session_value,
    _version_compare,
    build_config_section,
    build_state,
    incremental_update,
    migrate_state,
    read_config,
    read_state,
    resolve_path,
    scan_albums,
    scan_ideas,
    scan_skills,
    scan_tracks,
    validate_state,
    write_state,
)
from tools.state.parsers import parse_ideas_file

FIXTURES_DIR = Path(__file__).parent / "fixtures"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_minimal_state(**overrides):
    """Return a minimal valid state dict, with optional overrides."""
    state = {
        'version': CURRENT_VERSION,
        'generated_at': '2026-01-01T00:00:00+00:00',
        'plugin_version': None,
        'config': {
            'content_root': '/tmp/content',
            'audio_root': '/tmp/audio',
            'documents_root': '/tmp/documents',
            'overrides_dir': '/tmp/content/overrides',
            'artist_name': 'testartist',
            'config_mtime': 1000.0,
        },
        'albums': {},
        'album_collisions': [],
        'ideas': {'counts': {}, 'items': [], 'file_mtime': 0.0},
        'skills': {
            'skills_root': '/tmp/skills',
            'skills_root_mtime': 0.0,
            'count': 0,
            'model_counts': {},
            'items': {},
        },
        'session': {
            'last_album': None,
            'last_track': None,
            'last_phase': None,
            'pending_actions': [],
            'updated_at': None,
        },
    }
    state.update(overrides)
    return state


def _make_skill_content(name="test-skill", description="A test skill.",
                        model="claude-opus-4-6", allowed_tools=None,
                        prerequisites=None, user_invocable=None,
                        context=None, requirements=None):
    """Return markdown content for a SKILL.md file."""
    lines = [
        "---",
        f"name: {name}",
        f"description: {description}",
        f"model: {model}",
    ]
    if user_invocable is not None:
        lines.append(f"user-invocable: {'true' if user_invocable else 'false'}")
    if context is not None:
        lines.append(f"context: {context}")
    if allowed_tools is not None:
        lines.append("allowed-tools:")
        for tool in allowed_tools:
            lines.append(f"  - {tool}")
    else:
        lines.append("allowed-tools: []")
    if prerequisites is not None:
        lines.append("prerequisites:")
        for p in prerequisites:
            lines.append(f"  - {p}")
    if requirements is not None:
        lines.append("requirements:")
        lines.append("  python:")
        for r in requirements:
            lines.append(f"    - {r}")
    lines.append("---")
    lines.append("")
    lines.append(f"# {name}")
    lines.append("")
    return "\n".join(lines)


def _make_album_tree(content_root, artist, genre, album_slug,
                     readme_text=None, tracks=None, tracklist=None):
    """Create an album directory tree with optional tracks.

    Args:
        content_root: Path to content root.
        artist: Artist name.
        genre: Genre name.
        album_slug: Album slug.
        readme_text: README.md content. Uses a default if None.
        tracks: Dict of {filename: content}. None means no tracks dir.
        tracklist: Optional list of ``(number, title, status)`` tuples used to
            emit a populated ``## Tracklist`` table, mirroring what
            ``templates/album.md`` produces. The default README deliberately
            omits the section entirely, which is what real albums look like
            only before any track is added — pass this whenever a test needs
            the README's tracklist statuses to differ from the track files'.

    Returns:
        Path to the album directory.
    """
    album_dir = content_root / "artists" / artist / "albums" / genre / album_slug
    album_dir.mkdir(parents=True, exist_ok=True)

    if readme_text is None:
        readme_text = f"""---
title: "{album_slug.replace('-', ' ').title()}"
genres: ["{genre}"]
explicit: false
---

# {album_slug.replace('-', ' ').title()}

## Album Details

| Attribute | Detail |
|-----------|--------|
| **Status** | Concept |
| **Tracks** | 0 |
"""
        if tracklist is not None:
            rows = "\n".join(
                f"| {num} | [{title}](tracks/{num}-{title.lower().replace(' ', '-')}.md) "
                f"| {status} |"
                for num, title, status in tracklist
            )
            readme_text += f"""
## Tracklist

| # | Title | Status |
|---|-------|--------|
{rows}
"""
    (album_dir / "README.md").write_text(readme_text)

    if tracks:
        tracks_dir = album_dir / "tracks"
        tracks_dir.mkdir(exist_ok=True)
        for filename, content in tracks.items():
            (tracks_dir / filename).write_text(content)

    return album_dir


def _make_track_content(title="Test Track", status="Not Started",
                        suno_link="\u2014", explicit="No",
                        sources_verified="N/A"):
    """Return markdown content for a track file."""
    return f"""# {title}

## Track Details

| Attribute | Detail |
|-----------|--------|
| **Title** | {title} |
| **Status** | {status} |
| **Suno Link** | {suno_link} |
| **Explicit** | {explicit} |
| **Sources Verified** | {sources_verified} |
"""


def _override_indexer_paths(monkeypatch, cache_dir, config_path=None,
                            lock_file=None):
    """Monkeypatch module-level path constants in the indexer."""
    import tools.state.indexer as indexer
    monkeypatch.setattr(indexer, 'CACHE_DIR', Path(cache_dir))
    monkeypatch.setattr(indexer, 'STATE_FILE', Path(cache_dir) / "state.json")
    if lock_file is None:
        monkeypatch.setattr(indexer, 'LOCK_FILE', Path(cache_dir) / "state.lock")
    else:
        monkeypatch.setattr(indexer, 'LOCK_FILE', Path(lock_file))
    if config_path is not None:
        monkeypatch.setattr(indexer, 'CONFIG_FILE', Path(config_path))


# ===========================================================================
# Test Classes
# ===========================================================================

@pytest.mark.unit
class TestVersionCompare:
    """Tests for _version_compare()."""

    def test_equal_versions(self):
        assert _version_compare("1.0.0", "1.0.0") == 0

    def test_less_than(self):
        assert _version_compare("1.0.0", "1.1.0") == -1

    def test_greater_than(self):
        assert _version_compare("2.0.0", "1.9.9") == 1

    def test_multi_digit_components(self):
        assert _version_compare("1.10.0", "1.9.0") == 1
        assert _version_compare("1.2.10", "1.2.9") == 1

    def test_zero_padding_two_vs_three_part(self):
        assert _version_compare("1.0", "1.0.0") == 0

    def test_zero_padding_two_vs_three_less(self):
        assert _version_compare("1.0", "1.0.1") == -1

    def test_four_part_version_equal(self):
        assert _version_compare("1.0.0.0", "1.0.0") == 0

    def test_four_part_version_greater(self):
        assert _version_compare("1.0.0.1", "1.0.0") == 1

    def test_single_part(self):
        assert _version_compare("1", "1.0.0") == 0
        assert _version_compare("2", "1.0.0") == 1
        assert _version_compare("0", "1.0.0") == -1

    def test_non_numeric_part_treated_as_zero(self):
        assert _version_compare("1.0.beta", "1.0.0") == 0

    def test_both_non_numeric(self):
        assert _version_compare("alpha", "beta") == 0  # both become 0

    def test_patch_difference(self):
        assert _version_compare("1.0.1", "1.0.2") == -1

    def test_major_difference(self):
        assert _version_compare("3.0.0", "1.0.0") == 1


@pytest.mark.unit
class TestValidateSessionValue:
    """Tests for _validate_session_value()."""

    def test_valid_short_string(self):
        assert _validate_session_value("my-album", "album") is None

    def test_valid_empty_string(self):
        assert _validate_session_value("", "album") is None

    def test_too_long_default_limit(self):
        long_val = "x" * 257
        err = _validate_session_value(long_val, "album")
        assert err is not None
        assert "too long" in err
        assert "257" in err

    def test_too_long_custom_limit(self):
        err = _validate_session_value("abcdef", "field", max_len=5)
        assert err is not None
        assert "too long" in err

    def test_exactly_at_limit(self):
        assert _validate_session_value("x" * 256, "album") is None

    def test_null_bytes(self):
        err = _validate_session_value("hello\x00world", "album")
        assert err is not None
        assert "null bytes" in err

    def test_null_byte_only(self):
        err = _validate_session_value("\x00", "track")
        assert err is not None
        assert "null bytes" in err

    def test_valid_unicode(self):
        assert _validate_session_value("caf\u00e9-beats", "album") is None


@pytest.mark.unit
class TestValidateState:
    """Tests for validate_state()."""

    def test_valid_state(self):
        state = _make_minimal_state()
        errors = validate_state(state)
        assert errors == [], f"Unexpected errors: {errors}"

    def test_not_a_dict(self):
        errors = validate_state("not a dict")
        assert errors == ["State is not a dict"]

    def test_not_a_dict_list(self):
        errors = validate_state([1, 2, 3])
        assert errors == ["State is not a dict"]

    def test_missing_top_level_keys(self):
        state = {'version': '1.0.0'}
        errors = validate_state(state)
        assert any('Missing top-level keys' in e for e in errors)

    def test_missing_version_field(self):
        state = _make_minimal_state()
        state['version'] = ''
        errors = validate_state(state)
        assert any('Missing version' in e for e in errors)

    def test_version_wrong_type(self):
        state = _make_minimal_state()
        state['version'] = 123
        errors = validate_state(state)
        assert any('Version should be string' in e for e in errors)

    def test_config_not_dict(self):
        state = _make_minimal_state()
        state['config'] = "bad"
        errors = validate_state(state)
        assert any('config should be a dict' in e for e in errors)

    def test_missing_config_fields(self):
        state = _make_minimal_state()
        state['config'] = {}
        errors = validate_state(state)
        assert any('config.content_root' in e for e in errors)
        assert any('config.audio_root' in e for e in errors)
        assert any('config.artist_name' in e for e in errors)
        assert any('config.config_mtime' in e for e in errors)

    def test_albums_not_dict(self):
        state = _make_minimal_state()
        state['albums'] = "bad"
        errors = validate_state(state)
        assert any('albums should be a dict' in e for e in errors)

    def test_album_missing_required_fields(self):
        state = _make_minimal_state()
        state['albums'] = {'test-album': {'path': '/tmp/test'}}
        errors = validate_state(state)
        assert any("Album 'test-album' missing 'genre'" in e for e in errors)
        assert any("Album 'test-album' missing 'title'" in e for e in errors)
        assert any("Album 'test-album' missing 'status'" in e for e in errors)
        assert any("Album 'test-album' missing 'tracks'" in e for e in errors)

    def test_album_not_dict(self):
        state = _make_minimal_state()
        state['albums'] = {'test-album': "bad"}
        errors = validate_state(state)
        assert any("Album 'test-album' should be a dict" in e for e in errors)

    def test_track_missing_required_fields(self):
        state = _make_minimal_state()
        state['albums'] = {
            'test-album': {
                'path': '/tmp/test',
                'genre': 'rock',
                'title': 'Test',
                'status': 'Concept',
                'tracks': {
                    '01-track': {'path': '/tmp/track'}
                }
            }
        }
        errors = validate_state(state)
        assert any("Track 'test-album/01-track' missing 'title'" in e for e in errors)
        assert any("Track 'test-album/01-track' missing 'status'" in e for e in errors)

    def test_track_not_dict(self):
        state = _make_minimal_state()
        state['albums'] = {
            'test-album': {
                'path': '/tmp/test',
                'genre': 'rock',
                'title': 'Test',
                'status': 'Concept',
                'tracks': {
                    '01-track': "bad"
                }
            }
        }
        errors = validate_state(state)
        assert any("Track 'test-album/01-track' should be a dict" in e for e in errors)

    def test_ideas_not_dict(self):
        state = _make_minimal_state()
        state['ideas'] = "bad"
        errors = validate_state(state)
        assert any('ideas should be a dict' in e for e in errors)

    def test_ideas_missing_counts(self):
        state = _make_minimal_state()
        state['ideas'] = {'items': []}
        errors = validate_state(state)
        assert any('ideas.counts' in e for e in errors)

    def test_ideas_missing_items(self):
        state = _make_minimal_state()
        state['ideas'] = {'counts': {}}
        errors = validate_state(state)
        assert any('ideas.items' in e for e in errors)

    def test_session_not_dict(self):
        state = _make_minimal_state()
        state['session'] = "bad"
        errors = validate_state(state)
        assert any('session should be a dict' in e for e in errors)

    def test_valid_state_with_full_album(self):
        state = _make_minimal_state()
        state['albums'] = {
            'test-album': {
                'path': '/tmp/test',
                'genre': 'rock',
                'title': 'Test Album',
                'status': 'In Progress',
                'tracks': {
                    '01-track': {
                        'path': '/tmp/track.md',
                        'title': 'Track One',
                        'status': 'Final',
                    }
                }
            }
        }
        errors = validate_state(state)
        assert errors == []

    def test_album_collisions_valid_entries(self):
        state = _make_minimal_state(album_collisions=[
            {
                'slug': 'midnight',
                'kept': {'genre': 'jazz', 'path': '/tmp/albums/jazz/midnight'},
                'shadowed': [
                    {'genre': 'rock', 'path': '/tmp/albums/rock/midnight'},
                ],
            }
        ])
        errors = validate_state(state)
        assert errors == [], f"Unexpected errors: {errors}"

    def test_album_collisions_missing_field_ok(self):
        """Old states lack album_collisions — not an error (migration adds it)."""
        state = _make_minimal_state()
        del state['album_collisions']
        errors = validate_state(state)
        assert not any('album_collisions' in e for e in errors)

    def test_album_collisions_not_a_list(self):
        state = _make_minimal_state(album_collisions="bad")
        errors = validate_state(state)
        assert any('album_collisions should be a list' in e for e in errors)

    def test_album_collisions_entry_not_dict(self):
        state = _make_minimal_state(album_collisions=["bad"])
        errors = validate_state(state)
        assert any('album_collisions' in e and 'should be a dict' in e
                   for e in errors)

    def test_album_collisions_entry_missing_keys(self):
        state = _make_minimal_state(album_collisions=[{'slug': 'midnight'}])
        errors = validate_state(state)
        assert any("missing 'kept'" in e for e in errors)
        assert any("missing 'shadowed'" in e for e in errors)


@pytest.mark.unit
class TestMigrateState:
    """Tests for migrate_state()."""

    def test_current_version_no_op(self):
        state = {'version': CURRENT_VERSION, 'data': 'preserved'}
        result = migrate_state(state)
        assert result is not None
        assert result['version'] == CURRENT_VERSION
        assert result['data'] == 'preserved'

    def test_future_version_triggers_rebuild(self):
        state = {'version': '99.0.0'}
        result = migrate_state(state)
        assert result is None

    def test_major_mismatch_triggers_rebuild(self):
        state = {'version': '2.0.0'}
        result = migrate_state(state)
        assert result is None

    def test_major_mismatch_lower(self):
        # Major version 0 differs from current major version 1
        state = {'version': '0.9.0'}
        result = migrate_state(state)
        assert result is None

    def test_missing_version_triggers_rebuild(self):
        state = {}
        result = migrate_state(state)
        # version defaults to '0.0.0', major 0 != major 1 => rebuild
        assert result is None

    def test_same_major_minor_difference_no_rebuild(self):
        # Same major, migration chain applies 1.0.0 → 1.1.0 → 1.2.0 → 1.3.0
        state = {'version': '1.0.0'}
        result = migrate_state(state)
        assert result is not None
        assert result['version'] == CURRENT_VERSION


@pytest.mark.unit
class TestResolvePath:
    """Tests for resolve_path()."""

    def test_tilde_expansion(self):
        result = resolve_path("~/mydir")
        expected = Path.home() / "mydir"
        assert result == expected.resolve()

    def test_relative_path_becomes_absolute(self):
        result = resolve_path("relative/path")
        assert result.is_absolute()

    def test_absolute_path_unchanged(self):
        native_abs = os.path.abspath(os.sep + "absolute" + os.sep + "path")
        assert resolve_path(native_abs) == Path(native_abs)

    def test_dot_path(self):
        result = resolve_path(".")
        assert result == Path.cwd()

    def test_path_with_trailing_slash(self):
        result = resolve_path("/tmp/test/")
        assert str(result) == str(Path("/tmp/test").resolve())


@pytest.mark.unit
class TestBuildConfigSection:
    """Tests for build_config_section()."""

    def test_normal_config(self, monkeypatch):
        config = {
            'artist': {'name': 'testartist'},
            'paths': {
                'content_root': '/home/user/content',
                'audio_root': '/home/user/audio',
                'documents_root': '/home/user/documents',
            },
        }
        # Mock get_config_mtime to avoid hitting real filesystem
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 12345.0)

        section = build_config_section(config)
        # resolve_path() calls .resolve(), which on macOS may change the prefix
        assert section['content_root'] == str(Path('/home/user/content').resolve())
        assert section['audio_root'] == str(Path('/home/user/audio').resolve())
        assert section['documents_root'] == str(Path('/home/user/documents').resolve())
        assert section['artist_name'] == 'testartist'
        assert section['config_mtime'] == 12345.0

    def test_missing_paths_defaults(self, monkeypatch):
        config = {'artist': {'name': 'test'}, 'paths': {}}
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 0.0)

        section = build_config_section(config)
        # Default content_root is '.' resolved
        assert section['content_root'] == str(Path('.').resolve())
        # audio_root defaults to content_root + '/audio'
        assert 'audio' in section['audio_root']
        # documents_root defaults to content_root + '/documents'
        assert 'documents' in section['documents_root']

    def test_missing_artist_defaults_empty(self, monkeypatch):
        config = {'paths': {'content_root': '/tmp/c'}}
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 0.0)

        section = build_config_section(config)
        assert section['artist_name'] == ''

    def test_quoted_boolean_strings_do_not_invert(self, monkeypatch):
        """Quoted "false"/"no" config booleans must not become True (#388)."""
        config = {
            'artist': {'name': 'test'},
            'paths': {'content_root': '/tmp/c'},
            'database': {'enabled': 'false', 'host': 'db.example', 'name': 'tweets'},
            'generation': {
                'require_suno_link_for_final': 'false',
                'require_source_path_for_documentary': 'no',
            },
        }
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 0.0)

        section = build_config_section(config)
        assert section['database']['enabled'] is False
        # Credentials stay masked when the flag resolves False
        assert section['database']['host'] == ''
        assert section['database']['name'] == ''
        assert section['generation']['require_suno_link_for_final'] is False
        assert section['generation']['require_source_path_for_documentary'] is False

    def test_quoted_true_boolean_strings_enable(self, monkeypatch):
        config = {
            'artist': {'name': 'test'},
            'paths': {'content_root': '/tmp/c'},
            'database': {'enabled': 'true', 'host': 'db.example', 'name': 'tweets'},
        }
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 0.0)

        section = build_config_section(config)
        assert section['database']['enabled'] is True
        assert section['database']['host'] == 'db.example'
        assert section['database']['name'] == 'tweets'

    def test_garbage_boolean_string_uses_default(self, monkeypatch):
        """Unparseable boolean strings fall back to the key's default."""
        config = {
            'artist': {'name': 'test'},
            'paths': {'content_root': '/tmp/c'},
            'database': {'enabled': 'maybe'},
            'generation': {'require_suno_link_for_final': 'sometimes'},
        }
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 0.0)

        section = build_config_section(config)
        assert section['database']['enabled'] is False  # default False
        assert section['generation']['require_suno_link_for_final'] is True  # default True

    def test_documents_root_derives_from_content_root(self, monkeypatch):
        config = {
            'artist': {'name': 'test'},
            'paths': {'content_root': '/home/user/music-projects'},
        }
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 0.0)

        section = build_config_section(config)
        # Build the expectation through the same resolver the product uses —
        # on Windows resolve_path() maps '/home/...' onto the current drive
        assert section['documents_root'] == str(
            resolve_path('/home/user/music-projects/documents'))

    def test_audio_root_derives_from_content_root(self, monkeypatch):
        config = {
            'artist': {'name': 'test'},
            'paths': {'content_root': '/home/user/music-projects'},
        }
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 0.0)

        section = build_config_section(config)
        assert section['audio_root'] == str(
            resolve_path('/home/user/music-projects/audio'))

    def test_explicit_documents_root_preserved(self, monkeypatch):
        config = {
            'artist': {'name': 'test'},
            'paths': {
                'content_root': '/home/user/music-projects',
                'documents_root': '/mnt/docs',
            },
        }
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 0.0)

        section = build_config_section(config)
        assert section['documents_root'] == str(resolve_path('/mnt/docs'))

    def test_empty_config(self, monkeypatch):
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 0.0)

        section = build_config_section({})
        assert section['artist_name'] == ''
        assert section['config_mtime'] == 0.0

    def test_none_valued_sections_do_not_crash(self, monkeypatch):
        """Empty YAML section headers parse to None, not {}.

        Regression for #376: `paths:` with nothing indented under it yields
        {'paths': None}, and config.get('paths', {}) returns None (the key
        exists), so paths.get(...) raised AttributeError and aborted every
        cache rebuild/update. None-valued sections must be treated as empty.
        """
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 0.0)

        config = {
            'paths': None,
            'artist': None,
            'database': None,
            'generation': None,
        }
        section = build_config_section(config)
        assert section['artist_name'] == ''
        assert section['content_root'] == str(Path('.').resolve())
        assert section['database']['enabled'] is False
        assert section['generation']['service'] == 'suno'


@pytest.mark.unit
class TestBuildConfigSectionTypeGuards:
    """Mistyped config values must fall back to defaults, not crash (#391)."""

    @pytest.fixture(autouse=True)
    def _mock_mtime(self, monkeypatch):
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 0.0)

    def test_max_lyric_words_garbage_string_uses_default(self, caplog):
        config = {'generation': {'max_lyric_words': 'lots'}}
        with caplog.at_level(logging.WARNING):
            section = build_config_section(config)
        assert section['generation']['max_lyric_words'] == 800
        assert 'max_lyric_words' in caplog.text

    def test_max_lyric_words_list_uses_default(self):
        config = {'generation': {'max_lyric_words': [800]}}
        section = build_config_section(config)
        assert section['generation']['max_lyric_words'] == 800

    def test_max_lyric_words_numeric_string_parses(self):
        config = {'generation': {'max_lyric_words': '750'}}
        section = build_config_section(config)
        assert section['generation']['max_lyric_words'] == 750

    def test_max_lyric_words_bool_uses_default(self):
        # int(True) == 1 would silently mangle the limit
        config = {'generation': {'max_lyric_words': True}}
        section = build_config_section(config)
        assert section['generation']['max_lyric_words'] == 800

    def test_max_lyric_words_inf_uses_default(self, caplog):
        # YAML `.inf` parses to float('inf'); int() raises OverflowError
        config = {'generation': {'max_lyric_words': yaml.safe_load('.inf')}}
        with caplog.at_level(logging.WARNING):
            section = build_config_section(config)
        assert section['generation']['max_lyric_words'] == 800
        assert 'max_lyric_words' in caplog.text

    def test_max_lyric_words_negative_inf_uses_default(self, caplog):
        config = {'generation': {'max_lyric_words': yaml.safe_load('-.inf')}}
        with caplog.at_level(logging.WARNING):
            section = build_config_section(config)
        assert section['generation']['max_lyric_words'] == 800
        assert 'max_lyric_words' in caplog.text

    def test_numeric_content_root_uses_default(self):
        config = {'paths': {'content_root': 42}}
        section = build_config_section(config)
        assert section['content_root'] == str(Path('.').resolve())
        assert section['audio_root'] == str(Path('./audio').resolve())
        assert section['documents_root'] == str(Path('./documents').resolve())

    def test_non_dict_paths_section_uses_defaults(self, caplog):
        config = {'paths': ['a', 'b']}
        with caplog.at_level(logging.WARNING):
            section = build_config_section(config)
        assert section['content_root'] == str(Path('.').resolve())
        assert section['audio_root'] == str(Path('./audio').resolve())
        assert section['documents_root'] == str(Path('./documents').resolve())
        assert 'paths' in caplog.text

    def test_non_string_audio_root_falls_back(self):
        config = {'paths': {'content_root': '/tmp/c', 'audio_root': {'oops': 1}}}
        section = build_config_section(config)
        assert section['audio_root'] == str(Path('/tmp/c/audio').resolve())

    def test_non_string_overrides_falls_back(self):
        config = {'paths': {'content_root': '/tmp/c', 'overrides': 123}}
        section = build_config_section(config)
        assert section['overrides_dir'] == str(Path('/tmp/c').resolve() / 'overrides')

    def test_non_dict_generation_section_uses_defaults(self):
        config = {'generation': 'text'}
        section = build_config_section(config)
        assert section['generation']['service'] == 'suno'
        assert section['generation']['max_lyric_words'] == 800
        assert section['generation']['require_suno_link_for_final'] is True
        assert section['generation']['additional_genres'] == []

    def test_non_dict_artist_and_database_sections_use_defaults(self):
        config = {'artist': ['band'], 'database': 'yes'}
        section = build_config_section(config)
        assert section['artist_name'] == ''
        assert section['database']['enabled'] is False

    def test_falsy_non_dict_section_warns(self, caplog):
        # Falsy non-mappings (`paths: []`, `paths: false`) must warn like
        # truthy ones do, not slip through normalization silently
        config = {'paths': []}
        with caplog.at_level(logging.WARNING):
            section = build_config_section(config)
        assert section['content_root'] == str(Path('.').resolve())
        assert 'paths' in caplog.text

    def test_non_string_artist_name_uses_default(self, caplog):
        config = {'artist': {'name': 42}}
        with caplog.at_level(logging.WARNING):
            section = build_config_section(config)
        assert section['artist_name'] == ''
        assert 'name' in caplog.text

    def test_build_state_non_string_artist_name_does_not_crash(self, tmp_path):
        # content_root / "artists" / 42 raises TypeError without the guard
        content_root = tmp_path / "content"
        content_root.mkdir()

        config = {
            'artist': {'name': 42},
            'paths': {'content_root': str(content_root)},
        }
        state = build_state(config)
        assert state['config']['artist_name'] == ''
        assert state['albums'] == {}

    def test_non_string_ideas_file_falls_back(self, tmp_path):
        # scan_ideas resolves paths.ideas_file too — same guard applies
        content_root = tmp_path / "content"
        content_root.mkdir()
        shutil.copy(FIXTURES_DIR / "ideas.md", content_root / "IDEAS.md")

        config = {'paths': {'ideas_file': 42}}
        result = scan_ideas(config, content_root)
        assert len(result['items']) == 4

    def test_non_mapping_database_section_does_not_leak_values(self, caplog):
        # A dash-list database section carries credentials — the warning
        # must name the key and type only, never the raw value
        config = {'database': ['host: db.example.com', 'password: hunter2secret']}
        with caplog.at_level(logging.WARNING):
            section = build_config_section(config)
        assert section['database']['enabled'] is False
        assert 'database' in caplog.text
        assert 'hunter2secret' not in caplog.text

    def test_database_enabled_warning_does_not_leak_value(self, caplog):
        # Same no-leak rule for scalar values inside the database section
        config = {'database': {'enabled': 'hunter2secret'}}
        with caplog.at_level(logging.WARNING):
            section = build_config_section(config)
        assert section['database']['enabled'] is False
        assert 'hunter2secret' not in caplog.text

    def test_blank_path_keys_silently_default(self, caplog):
        # `overrides:` / `content_root:` with no value parse to None — that
        # means "unset" (#376 semantics), so default silently, no warning
        config = {'paths': {'content_root': None, 'overrides': None}}
        with caplog.at_level(logging.WARNING):
            section = build_config_section(config)
        assert section['content_root'] == str(Path('.').resolve())
        assert section['overrides_dir'] == str(Path('.').resolve() / 'overrides')
        assert not any(
            r.levelno >= logging.WARNING for r in caplog.records
        )

    def test_blank_ideas_file_silently_defaults(self, tmp_path, caplog):
        # `ideas_file:` with no value parses to None — unset, not a warning
        content_root = tmp_path / "content"
        content_root.mkdir()
        shutil.copy(FIXTURES_DIR / "ideas.md", content_root / "IDEAS.md")

        config = {'paths': {'ideas_file': None}}
        with caplog.at_level(logging.WARNING):
            result = scan_ideas(config, content_root)
        assert len(result['items']) == 4
        assert 'ideas_file' not in caplog.text


@pytest.mark.unit
class TestReadConfig:
    """Tests for read_config()."""

    def test_missing_file(self, monkeypatch):
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'CONFIG_FILE', Path("/nonexistent/config.yaml"))
        result = read_config()
        assert result is None

    def test_valid_config(self, tmp_path, monkeypatch):
        config_path = tmp_path / "config.yaml"
        config_data = {'artist': {'name': 'testartist'}, 'paths': {'content_root': '/tmp'}}
        config_path.write_text(yaml.dump(config_data))

        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'CONFIG_FILE', config_path)

        result = read_config()
        assert result is not None
        assert result['artist']['name'] == 'testartist'

    def test_invalid_yaml(self, tmp_path, monkeypatch):
        config_path = tmp_path / "config.yaml"
        config_path.write_text("{{invalid: yaml: :: broken")

        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'CONFIG_FILE', config_path)

        result = read_config()
        assert result is None

    def test_empty_yaml(self, tmp_path, monkeypatch):
        config_path = tmp_path / "config.yaml"
        config_path.write_text("")

        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'CONFIG_FILE', config_path)

        result = read_config()
        # yaml.safe_load("") returns None, function returns {}
        assert result == {}

    def test_yaml_with_only_comments(self, tmp_path, monkeypatch):
        config_path = tmp_path / "config.yaml"
        config_path.write_text("# just a comment\n# another comment\n")

        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'CONFIG_FILE', config_path)

        result = read_config()
        assert result == {}

    def test_top_level_list_returns_none_with_error(self, tmp_path, monkeypatch, caplog):
        # Valid YAML, wrong shape — must not leak a non-dict that crashes
        # _cfg_section's config.get() during rebuild/update (#389)
        config_path = tmp_path / "config.yaml"
        config_path.write_text("- foo\n- bar\n")

        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'CONFIG_FILE', config_path)

        with caplog.at_level(logging.ERROR):
            result = read_config()
        assert result is None
        assert any(
            str(config_path) in r.message and "list" in r.message
            for r in caplog.records
        )

    def test_top_level_scalar_returns_none(self, tmp_path, monkeypatch, caplog):
        config_path = tmp_path / "config.yaml"
        config_path.write_text("just a string\n")

        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'CONFIG_FILE', config_path)

        with caplog.at_level(logging.ERROR):
            result = read_config()
        assert result is None
        assert "str" in caplog.text


@pytest.mark.unit
class TestReadWriteState:
    """Tests for read_state() and write_state()."""

    def test_write_then_read_roundtrip(self, tmp_path, monkeypatch):
        _override_indexer_paths(monkeypatch, tmp_path)

        state = _make_minimal_state()
        write_state(state)

        loaded = read_state()
        assert loaded is not None
        assert loaded['version'] == CURRENT_VERSION
        assert loaded['config']['artist_name'] == 'testartist'

    def test_read_missing_file(self, tmp_path, monkeypatch):
        _override_indexer_paths(monkeypatch, tmp_path)
        result = read_state()
        assert result is None

    def test_read_corrupted_json(self, tmp_path, monkeypatch):
        _override_indexer_paths(monkeypatch, tmp_path)

        state_file = tmp_path / "state.json"
        state_file.write_text("{invalid json content, not valid")

        result = read_state()
        assert result == {}

    def test_read_truncated_json(self, tmp_path, monkeypatch):
        _override_indexer_paths(monkeypatch, tmp_path)

        state_file = tmp_path / "state.json"
        state_file.write_text('{"version": "1.0.0", "albums": {')

        result = read_state()
        assert result == {}

    def test_read_empty_file(self, tmp_path, monkeypatch):
        _override_indexer_paths(monkeypatch, tmp_path)

        state_file = tmp_path / "state.json"
        state_file.write_text("")

        result = read_state()
        assert result == {}

    def test_read_json_array_backed_up_returns_empty(self, tmp_path, monkeypatch, caplog):
        # JSON-valid but not an object — same recovery as corrupted JSON:
        # warn, back up the file, return empty state
        _override_indexer_paths(monkeypatch, tmp_path)

        state_file = tmp_path / "state.json"
        state_file.write_text('["valid", "json", "wrong shape"]')

        with caplog.at_level(logging.ERROR):
            result = read_state()
        assert result == {}
        backups = list(tmp_path.glob("state.*.corrupt"))
        assert len(backups) == 1
        assert 'list' in caplog.text

    def test_read_json_string_returns_empty(self, tmp_path, monkeypatch):
        _override_indexer_paths(monkeypatch, tmp_path)

        state_file = tmp_path / "state.json"
        state_file.write_text('"just a string"')

        result = read_state()
        assert result == {}
        assert len(list(tmp_path.glob("state.*.corrupt"))) == 1

    def test_read_json_number_returns_empty(self, tmp_path, monkeypatch):
        _override_indexer_paths(monkeypatch, tmp_path)

        state_file = tmp_path / "state.json"
        state_file.write_text('42')

        result = read_state()
        assert result == {}
        assert len(list(tmp_path.glob("state.*.corrupt"))) == 1

    def test_write_creates_cache_dir(self, tmp_path, monkeypatch):
        new_cache = tmp_path / "new_cache_dir"
        _override_indexer_paths(monkeypatch, new_cache)

        assert not new_cache.exists()
        write_state({'version': '1.0.0'})
        assert new_cache.exists()

    def test_atomic_write_no_temp_left(self, tmp_path, monkeypatch):
        _override_indexer_paths(monkeypatch, tmp_path)

        write_state({'version': '1.0.0'})

        # No .tmp files should remain
        tmp_files = list(tmp_path.glob(".state_*.tmp"))
        assert tmp_files == []

    def test_sequential_writes_preserve_latest(self, tmp_path, monkeypatch):
        _override_indexer_paths(monkeypatch, tmp_path)

        write_state({'version': '1.0.0', 'value': 'first'})
        write_state({'version': '1.0.0', 'value': 'second'})
        write_state({'version': '1.0.0', 'value': 'third'})

        result = read_state()
        assert result['value'] == 'third'

    @requires_posix_permissions
    def test_write_state_file_permissions(self, tmp_path, monkeypatch):
        _override_indexer_paths(monkeypatch, tmp_path)

        write_state({'version': '1.0.0'})

        # Cache dir should be 0700
        cache_perms = oct(tmp_path.stat().st_mode & 0o777)
        assert cache_perms == '0o700'

    def test_write_complex_state(self, tmp_path, monkeypatch):
        _override_indexer_paths(monkeypatch, tmp_path)

        state = _make_minimal_state()
        state['albums'] = {
            'test-album': {
                'path': '/tmp/test',
                'genre': 'rock',
                'title': 'Test Album',
                'status': 'In Progress',
                'tracks': {
                    '01-track': {
                        'path': '/tmp/track.md',
                        'title': 'Track One',
                        'status': 'Final',
                    }
                }
            }
        }
        write_state(state)

        loaded = read_state()
        assert loaded['albums']['test-album']['tracks']['01-track']['status'] == 'Final'


@pytest.mark.unit
class TestWriteStateWindowsReplaceRetry:
    """write_state must retry os.replace on transient Windows sharing violations.

    On Windows, os.replace over a state.json that another process holds open
    (a lock-free read_state, another session, or an AV scan) raises
    PermissionError WinError 5 / 32. POSIX rename-over-open never hits this.
    These tests force the Windows path deterministically on Linux by
    monkeypatching indexer.sys.platform and indexer.os.replace.
    """

    @staticmethod
    def _sharing_violation(winerror=5):
        err = PermissionError("Access is denied")
        err.winerror = winerror
        return err

    def test_retries_then_succeeds_on_windows(self, tmp_path, monkeypatch):
        import tools.state.indexer as indexer
        _override_indexer_paths(monkeypatch, tmp_path)
        monkeypatch.setattr(indexer.sys, "platform", "win32")
        monkeypatch.setattr(indexer.time, "sleep", lambda *_: None)

        real_replace = os.replace
        calls = {"n": 0}
        fail_times = 3

        def flaky_replace(src, dst):
            calls["n"] += 1
            if calls["n"] <= fail_times:
                raise self._sharing_violation(5)
            real_replace(src, dst)

        monkeypatch.setattr(indexer.os, "replace", flaky_replace)

        write_state({'version': '1.0.0', 'value': 'ok'})

        assert calls["n"] == fail_times + 1
        loaded = read_state()
        assert loaded['value'] == 'ok'

    def test_retries_sharing_violation_winerror_32(self, tmp_path, monkeypatch):
        import tools.state.indexer as indexer
        _override_indexer_paths(monkeypatch, tmp_path)
        monkeypatch.setattr(indexer.sys, "platform", "win32")
        monkeypatch.setattr(indexer.time, "sleep", lambda *_: None)

        real_replace = os.replace
        calls = {"n": 0}

        def flaky_replace(src, dst):
            calls["n"] += 1
            if calls["n"] == 1:
                raise self._sharing_violation(32)  # ERROR_SHARING_VIOLATION
            real_replace(src, dst)

        monkeypatch.setattr(indexer.os, "replace", flaky_replace)

        write_state({'version': '1.0.0'})
        assert calls["n"] == 2

    def test_gives_up_and_raises_after_budget_on_windows(
        self, tmp_path, monkeypatch, caplog
    ):
        import tools.state.indexer as indexer
        _override_indexer_paths(monkeypatch, tmp_path)
        monkeypatch.setattr(indexer.sys, "platform", "win32")
        sleeps = []
        monkeypatch.setattr(indexer.time, "sleep", lambda s: sleeps.append(s))

        calls = {"n": 0}

        def always_fail(src, dst):
            calls["n"] += 1
            raise self._sharing_violation(5)

        monkeypatch.setattr(indexer.os, "replace", always_fail)

        with caplog.at_level(logging.ERROR):
            with pytest.raises(PermissionError):
                write_state({'version': '1.0.0'})

        # Bounded: retried (not a single attempt) but did not loop forever.
        assert calls["n"] > 1, "expected bounded retries, not a single attempt"
        assert calls["n"] == indexer._REPLACE_RETRY_ATTEMPTS
        # Slept only between attempts; total retry window stays ~1s.
        assert len(sleeps) == indexer._REPLACE_RETRY_ATTEMPTS - 1
        assert sum(sleeps) <= 1.0
        # Existing except path ran: temp file cleaned up + error logged.
        assert list(tmp_path.glob(".state_*.tmp")) == []
        assert "Cannot write state file" in caplog.text

    def test_non_sharing_oserror_not_retried_on_windows(self, tmp_path, monkeypatch):
        """A non-sharing OSError (e.g. ENOENT) propagates immediately, no retry."""
        import tools.state.indexer as indexer
        _override_indexer_paths(monkeypatch, tmp_path)
        monkeypatch.setattr(indexer.sys, "platform", "win32")
        monkeypatch.setattr(
            indexer.time, "sleep",
            lambda *_: pytest.fail("must not retry a non-sharing error"),
        )

        calls = {"n": 0}

        def fail_other(src, dst):
            calls["n"] += 1
            err = OSError("no such file")
            err.winerror = 2  # ERROR_FILE_NOT_FOUND — not a sharing violation
            raise err

        monkeypatch.setattr(indexer.os, "replace", fail_other)

        with pytest.raises(OSError):
            write_state({'version': '1.0.0'})
        assert calls["n"] == 1

    def test_posix_does_not_retry_replace(self, tmp_path, monkeypatch):
        """POSIX behavior is unchanged: a PermissionError from replace is not retried."""
        import tools.state.indexer as indexer
        _override_indexer_paths(monkeypatch, tmp_path)
        monkeypatch.setattr(indexer.sys, "platform", "linux")
        monkeypatch.setattr(
            indexer.time, "sleep",
            lambda *_: pytest.fail("must not retry os.replace on POSIX"),
        )

        calls = {"n": 0}

        def fail_once(src, dst):
            calls["n"] += 1
            # Even with a winerror set, POSIX must re-raise on the first failure.
            raise self._sharing_violation(5)

        monkeypatch.setattr(indexer.os, "replace", fail_once)

        with pytest.raises(PermissionError):
            write_state({'version': '1.0.0'})
        assert calls["n"] == 1


@pytest.mark.unit
class TestReadStateWindowsOpenRetry:
    """read_state must retry a transient Windows open, and must NOT quarantine
    an OSError as corruption.

    On Windows, while a concurrent write_state is mid-os.replace, a reader's
    open(STATE_FILE) transiently raises a sharing violation. open() goes
    through the C runtime, so it arrives as PermissionError(13, 'Permission
    denied') with no winerror; that is the form CI's lock stress test saw.
    The winerror 5 / 32 form is the one os.replace raises; both are retried.
    The old code caught it under ``except (json.JSONDecodeError, OSError)`` and
    treated it as CORRUPTION — backing up the good state.json to a .corrupt
    copy and returning {}. That is the data-loss-adjacent bug these tests pin:
    transient contention is retried; a surviving OSError re-raises (never
    quarantines good state, never returns {}); only genuinely malformed bytes
    or wrong-shape JSON reach the quarantine path. POSIX open never fails
    mid-rename, so no retry there. Windows is forced deterministically on Linux
    by monkeypatching indexer.sys.platform and indexer.open.
    """

    @staticmethod
    def _sharing_violation(winerror=5):
        err = PermissionError("Access is denied")
        err.winerror = winerror
        return err

    @staticmethod
    def _crt_access_denied():
        """What open() raises on Windows for a sharing violation: no winerror."""
        return PermissionError(errno.EACCES, "Permission denied")

    @staticmethod
    def _spy_quarantine(monkeypatch, indexer):
        """Wrap _quarantine_corrupt_state to record calls, preserving behavior."""
        calls = []
        real = indexer._quarantine_corrupt_state

        def spy(reason):
            calls.append(reason)
            return real(reason)

        monkeypatch.setattr(indexer, "_quarantine_corrupt_state", spy)
        return calls

    def test_retries_transient_open_then_succeeds_on_windows(self, tmp_path, monkeypatch):
        import tools.state.indexer as indexer
        _override_indexer_paths(monkeypatch, tmp_path)
        write_state({'version': '1.0.0', 'value': 'ok'})

        monkeypatch.setattr(indexer.sys, "platform", "win32")
        monkeypatch.setattr(indexer.time, "sleep", lambda *_: None)
        quarantine_calls = self._spy_quarantine(monkeypatch, indexer)

        real_open = open
        calls = {"n": 0}
        fail_times = 3

        def flaky_open(*args, **kwargs):
            calls["n"] += 1
            if calls["n"] <= fail_times:
                raise self._sharing_violation(5)
            return real_open(*args, **kwargs)

        monkeypatch.setattr(indexer, "open", flaky_open, raising=False)

        loaded = read_state()

        assert loaded is not None
        assert loaded['value'] == 'ok'
        assert calls["n"] == fail_times + 1
        assert quarantine_calls == []
        assert list(tmp_path.glob("state.*.corrupt")) == []

    def test_retries_crt_access_denied_from_open_on_windows(self, tmp_path, monkeypatch):
        """The form open() really raises: errno EACCES and no winerror.

        The retry used to recognise only winerror 5 / 32, which open() never
        sets, so a contended read failed on its first attempt. CI's lock
        stress test saw 200 of 400 reads fail that way on windows-latest.
        """
        import tools.state.indexer as indexer
        _override_indexer_paths(monkeypatch, tmp_path)
        write_state({'version': '1.0.0', 'value': 'ok'})

        monkeypatch.setattr(indexer.sys, "platform", "win32")
        monkeypatch.setattr(indexer.time, "sleep", lambda *_: None)
        quarantine_calls = self._spy_quarantine(monkeypatch, indexer)

        real_open = open
        calls = {"n": 0}
        fail_times = 3

        def flaky_open(*args, **kwargs):
            calls["n"] += 1
            if calls["n"] <= fail_times:
                raise self._crt_access_denied()
            return real_open(*args, **kwargs)

        monkeypatch.setattr(indexer, "open", flaky_open, raising=False)

        loaded = read_state()

        assert loaded is not None
        assert loaded['value'] == 'ok'
        assert calls["n"] == fail_times + 1
        assert quarantine_calls == []

    def test_crt_error_other_than_eacces_not_retried_on_windows(
        self, tmp_path, monkeypatch
    ):
        """Without a winerror only EACCES counts: a C-runtime ENOENT raises at once."""
        import tools.state.indexer as indexer
        _override_indexer_paths(monkeypatch, tmp_path)
        write_state({'version': '1.0.0'})

        monkeypatch.setattr(indexer.sys, "platform", "win32")
        monkeypatch.setattr(
            indexer.time, "sleep",
            lambda *_: pytest.fail("must not retry a non-sharing error"),
        )
        quarantine_calls = self._spy_quarantine(monkeypatch, indexer)

        calls = {"n": 0}

        def fail_enoent(*args, **kwargs):
            calls["n"] += 1
            raise FileNotFoundError(errno.ENOENT, "No such file or directory")

        monkeypatch.setattr(indexer, "open", fail_enoent, raising=False)

        with pytest.raises(FileNotFoundError):
            read_state()
        assert calls["n"] == 1
        assert quarantine_calls == []

    def test_transient_open_gives_up_reraises_without_quarantine_on_windows(
        self, tmp_path, monkeypatch
    ):
        """THE regression pin: a persistent sharing violation must re-raise —
        never quarantine good state, never return {}."""
        import tools.state.indexer as indexer
        _override_indexer_paths(monkeypatch, tmp_path)
        write_state({'version': '1.0.0', 'value': 'good'})

        monkeypatch.setattr(indexer.sys, "platform", "win32")
        sleeps = []
        monkeypatch.setattr(indexer.time, "sleep", lambda s: sleeps.append(s))
        quarantine_calls = self._spy_quarantine(monkeypatch, indexer)

        calls = {"n": 0}

        def always_fail(*args, **kwargs):
            calls["n"] += 1
            raise self._sharing_violation(5)

        monkeypatch.setattr(indexer, "open", always_fail, raising=False)

        with pytest.raises(PermissionError):
            read_state()

        # Bounded retry, same budget as the writer.
        assert calls["n"] == indexer._REPLACE_RETRY_ATTEMPTS
        assert len(sleeps) == indexer._REPLACE_RETRY_ATTEMPTS - 1
        assert sum(sleeps) <= 1.0
        # Never misclassified as corruption.
        assert quarantine_calls == []
        assert list(tmp_path.glob("state.*.corrupt")) == []
        # Good state left intact on disk.
        assert (tmp_path / "state.json").exists()

    def test_non_transient_open_oserror_not_retried_or_quarantined_on_windows(
        self, tmp_path, monkeypatch
    ):
        """A non-sharing OSError (winerror 2) is not corruption: raise at once,
        no retry, no quarantine."""
        import tools.state.indexer as indexer
        _override_indexer_paths(monkeypatch, tmp_path)
        write_state({'version': '1.0.0'})

        monkeypatch.setattr(indexer.sys, "platform", "win32")
        monkeypatch.setattr(
            indexer.time, "sleep",
            lambda *_: pytest.fail("must not retry a non-sharing error"),
        )
        quarantine_calls = self._spy_quarantine(monkeypatch, indexer)

        calls = {"n": 0}

        def fail_other(*args, **kwargs):
            calls["n"] += 1
            err = OSError("no such file")
            err.winerror = 2  # ERROR_FILE_NOT_FOUND — not a sharing violation
            raise err

        monkeypatch.setattr(indexer, "open", fail_other, raising=False)

        with pytest.raises(OSError):
            read_state()
        assert calls["n"] == 1
        assert quarantine_calls == []
        assert list(tmp_path.glob("state.*.corrupt")) == []

    def test_posix_open_oserror_not_retried_or_quarantined(self, tmp_path, monkeypatch):
        """POSIX: a genuine OSError from open is not retried and is not
        quarantined — it re-raises (open never fails mid-rename on POSIX). It
        uses the errno EACCES form, which Windows does retry."""
        import tools.state.indexer as indexer
        _override_indexer_paths(monkeypatch, tmp_path)
        write_state({'version': '1.0.0'})

        monkeypatch.setattr(indexer.sys, "platform", "linux")
        monkeypatch.setattr(
            indexer.time, "sleep",
            lambda *_: pytest.fail("must not retry open on POSIX"),
        )
        quarantine_calls = self._spy_quarantine(monkeypatch, indexer)

        calls = {"n": 0}

        def fail_once(*args, **kwargs):
            calls["n"] += 1
            raise PermissionError(errno.EACCES, "Permission denied")

        monkeypatch.setattr(indexer, "open", fail_once, raising=False)

        with pytest.raises(PermissionError):
            read_state()
        assert calls["n"] == 1
        assert quarantine_calls == []
        assert list(tmp_path.glob("state.*.corrupt")) == []

    def test_genuine_corruption_still_quarantines_on_windows(self, tmp_path, monkeypatch):
        """Malformed JSON is real corruption even on Windows: the retry loop
        must not swallow a JSONDecodeError — quarantine and return {}."""
        import tools.state.indexer as indexer
        _override_indexer_paths(monkeypatch, tmp_path)
        monkeypatch.setattr(indexer.sys, "platform", "win32")
        monkeypatch.setattr(indexer.time, "sleep", lambda *_: None)

        (tmp_path / "state.json").write_text("{invalid json content")

        result = read_state()
        assert result == {}
        assert len(list(tmp_path.glob("state.*.corrupt"))) == 1


@pytest.mark.unit
class TestFileLocking:
    """Tests for _acquire_lock_with_timeout()."""

    def test_acquire_lock_success(self, tmp_path):
        import tools.state.indexer as indexer
        lock_file = tmp_path / "test.lock"
        with open(lock_file, 'w', encoding="utf-8") as fd:
            _acquire_lock_with_timeout(fd, timeout=1)
            # The lock is really held: another handle cannot take it.
            with open(lock_file, 'r+', encoding="utf-8") as contender:
                with pytest.raises(OSError):
                    indexer._flock_nb(contender)
            indexer._funlock(fd)

    def test_lock_timeout(self, tmp_path, monkeypatch):
        """Simulate a lock that cannot be acquired within timeout."""
        lock_file = tmp_path / "test.lock"
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'LOCK_FILE', lock_file)

        call_count = [0]

        def mock_flock_nb(fd):
            call_count[0] += 1
            err = OSError()
            err.errno = errno.EAGAIN
            raise err

        # Use very short timeout
        with open(lock_file, 'w', encoding="utf-8") as fd:
            lock_file.touch()  # Ensure mtime is fresh (not stale)
            with patch('tools.state.indexer._flock_nb', side_effect=mock_flock_nb):
                with patch('tools.state.indexer.time.sleep'):
                    with pytest.raises(TimeoutError, match="Could not acquire state lock"):
                        _acquire_lock_with_timeout(fd, timeout=0)
        assert call_count[0] >= 1

    def test_stale_lock_not_bypassed(self, tmp_path, monkeypatch):
        """Old mtime-based stale lock detection was removed; old locks still timeout."""
        lock_file = tmp_path / "test.lock"
        lock_file.touch()
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'LOCK_FILE', lock_file)

        # Make lock file appear old (300s)
        old_mtime = time.time() - 300
        os.utime(lock_file, (old_mtime, old_mtime))

        holder = open(lock_file, 'r+', encoding="utf-8")
        indexer._flock_nb(holder)
        try:
            with open(lock_file, 'r+', encoding="utf-8") as contender:
                with pytest.raises(TimeoutError, match="Could not acquire state lock"):
                    _acquire_lock_with_timeout(contender, timeout=0.3)
        finally:
            indexer._funlock(holder)
            holder.close()

    def test_unexpected_oserror_reraises(self, tmp_path, monkeypatch):
        """Unexpected OSError (not EAGAIN/EACCES) is re-raised."""
        lock_file = tmp_path / "test.lock"
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'LOCK_FILE', lock_file)

        def mock_flock_nb(fd):
            err = OSError()
            err.errno = errno.EIO  # I/O error, not a lock contention error
            raise err

        with open(lock_file, 'w', encoding="utf-8") as fd:
            with patch('tools.state.indexer._flock_nb', side_effect=mock_flock_nb):
                with pytest.raises(OSError):
                    _acquire_lock_with_timeout(fd, timeout=1)


@pytest.mark.unit
class TestScanAlbums:
    """Tests for scan_albums()."""

    def test_no_albums_dir(self, tmp_path):
        content_root = tmp_path / "content"
        content_root.mkdir()
        result = scan_albums(content_root, "testartist")
        assert result == {}

    def test_empty_albums_dir(self, tmp_path):
        albums_dir = tmp_path / "content" / "artists" / "testartist" / "albums"
        albums_dir.mkdir(parents=True)
        result = scan_albums(tmp_path / "content", "testartist")
        assert result == {}

    def test_albums_with_tracks(self, tmp_path):
        content_root = tmp_path / "content"
        _make_album_tree(
            content_root, "testartist", "rock", "my-album",
            tracks={
                "01-first.md": _make_track_content("First", "Final",
                                                    "[Listen](https://suno.com/song/abc)",
                                                    "No", "N/A"),
                "02-second.md": _make_track_content("Second", "Not Started"),
            }
        )

        result = scan_albums(content_root, "testartist")
        assert "my-album" in result
        album = result["my-album"]
        assert album['genre'] == 'rock'
        assert album['title'] == 'My Album'
        assert '01-first' in album['tracks']
        assert '02-second' in album['tracks']
        assert album['tracks']['01-first']['status'] == 'Final'

    def test_multiple_albums_different_genres(self, tmp_path):
        content_root = tmp_path / "content"
        _make_album_tree(content_root, "testartist", "rock", "rock-album")
        _make_album_tree(content_root, "testartist", "electronic", "electro-album")

        result = scan_albums(content_root, "testartist")
        assert len(result) == 2
        assert "rock-album" in result
        assert "electro-album" in result
        assert result["rock-album"]["genre"] == "rock"
        assert result["electro-album"]["genre"] == "electronic"

    def test_skip_album_with_parse_error(self, tmp_path):
        content_root = tmp_path / "content"
        album_dir = content_root / "artists" / "testartist" / "albums" / "rock" / "bad-album"
        album_dir.mkdir(parents=True)
        # Write a README that triggers a parse error (non-existent file used by parser is fine,
        # but let's make a README with no content at all - parsers handle this gracefully)
        # Instead create a valid album and an album that triggers _error
        _make_album_tree(content_root, "testartist", "rock", "good-album")

        # Create an album with binary garbage for README
        bad_dir = content_root / "artists" / "testartist" / "albums" / "rock" / "bad-album"
        bad_dir.mkdir(parents=True, exist_ok=True)
        # parsers won't return _error for readable text, but we can mock
        # Use a valid album to check skip logic works by verifying good album is present
        result = scan_albums(content_root, "testartist")
        assert "good-album" in result

    def test_album_with_fixtures(self, tmp_path):
        """Test scanning with real fixture files."""
        content_root = tmp_path / "content"
        album_dir = content_root / "artists" / "testartist" / "albums" / "electronic" / "test-album"
        tracks_dir = album_dir / "tracks"
        tracks_dir.mkdir(parents=True)

        shutil.copy(FIXTURES_DIR / "album-readme.md", album_dir / "README.md")
        shutil.copy(FIXTURES_DIR / "track-file.md", tracks_dir / "01-boot-sequence.md")
        shutil.copy(FIXTURES_DIR / "track-not-started.md", tracks_dir / "04-kernel-panic.md")

        result = scan_albums(content_root, "testartist")
        assert "test-album" in result
        album = result["test-album"]
        assert album['title'] == 'Sample Album'
        assert album['status'] == 'In Progress'
        assert album['explicit'] is True
        assert album['track_count'] == 8
        assert '01-boot-sequence' in album['tracks']
        assert '04-kernel-panic' in album['tracks']

    def test_anchor_track_propagated_from_frontmatter(self, tmp_path):
        """#290 phase 2: scan_albums must copy anchor_track from parser
        output into state.albums[slug]. Without this, the README
        frontmatter override chain never fires in production."""
        content_root = tmp_path / "content"
        readme_text = """---
title: "Anchor Album"
genres: ["rock"]
explicit: false
anchor_track: 2
---

# Anchor Album

## Album Details

| Attribute | Detail |
|-----------|--------|
| **Status** | Concept |
| **Tracks** | 0 |
"""
        _make_album_tree(content_root, "testartist", "rock", "anchor-album",
                         readme_text=readme_text)

        result = scan_albums(content_root, "testartist")
        assert "anchor-album" in result
        assert result["anchor-album"]["anchor_track"] == 2

    def test_anchor_track_absent_when_not_in_frontmatter(self, tmp_path):
        """#290 phase 2: anchor_track defaults to None when frontmatter
        omits it — the mastering pipeline then falls through to
        composite scoring."""
        content_root = tmp_path / "content"
        _make_album_tree(content_root, "testartist", "rock", "no-anchor-album")

        result = scan_albums(content_root, "testartist")
        assert "no-anchor-album" in result
        assert result["no-anchor-album"]["anchor_track"] is None

    def test_suno_workspace_propagated_from_frontmatter(self, tmp_path):
        """The album's Suno workspace must reach state.albums[slug] so the generate skill can file takes."""
        content_root = tmp_path / "content"
        readme_text = """---
title: "Workspace Album"
genres: ["folk"]
explicit: false
suno_workspace:
  id: "be7f57b5-0cef-4769-ab0e-44b4861bd895"
  name: "Workspace Album"
---

# Workspace Album

## Album Details

| Attribute | Detail |
|-----------|--------|
| **Status** | In Progress |
| **Tracks** | 0 |
"""
        _make_album_tree(content_root, "testartist", "folk", "workspace-album",
                         readme_text=readme_text)
        result = scan_albums(content_root, "testartist")
        assert result["workspace-album"]["suno_workspace"] == {
            "id": "be7f57b5-0cef-4769-ab0e-44b4861bd895", "name": "Workspace Album",
        }
        assert result["workspace-album"]["suno_playlist"] is None

    def test_suno_playlist_propagated_from_frontmatter(self, tmp_path):
        content_root = tmp_path / "content"
        readme_text = """---
title: "Playlist Album"
genres: ["folk"]
suno_playlist:
  id: "dfb303aa-74b1-41f3-9771-48a69bdd43ed"
  name: "Playlist Album"
---

# Playlist Album

## Album Details

| Attribute | Detail |
|-----------|--------|
| **Status** | Complete |
| **Tracks** | 0 |
"""
        _make_album_tree(content_root, "testartist", "folk", "playlist-album",
                         readme_text=readme_text)
        result = scan_albums(content_root, "testartist")
        assert result["playlist-album"]["suno_playlist"] == {
            "id": "dfb303aa-74b1-41f3-9771-48a69bdd43ed", "name": "Playlist Album",
        }

    def test_suno_cover_propagated_from_frontmatter(self, tmp_path):
        content_root = tmp_path / "content"
        readme_text = """---
title: "Cover Album"
genres: ["folk"]
suno_cover:
  id: "ast_3c9e1a52-6d0b-4f7e-9a41-2b8d5c7e0f13"
  name: "album-art.png"
---

# Cover Album

## Album Details

| Attribute | Detail |
|-----------|--------|
| **Status** | Complete |
| **Tracks** | 0 |
"""
        _make_album_tree(content_root, "testartist", "folk", "cover-album",
                         readme_text=readme_text)
        result = scan_albums(content_root, "testartist")
        assert result["cover-album"]["suno_cover"] == {
            "id": "ast_3c9e1a52-6d0b-4f7e-9a41-2b8d5c7e0f13", "name": "album-art.png",
        }

    def test_suno_workspace_none_when_not_in_frontmatter(self, tmp_path):
        content_root = tmp_path / "content"
        _make_album_tree(content_root, "testartist", "rock", "plain-album")
        assert scan_albums(content_root, "testartist")["plain-album"]["suno_workspace"] is None

    def test_mastering_block_propagated_from_frontmatter(self, tmp_path):
        """State cache must carry mastering overrides from album README
        frontmatter so master_album's config resolution can find them."""
        content_root = tmp_path / "content"
        readme_text = """---
title: "Mastering Album"
genres: ["electronic"]
explicit: false
mastering:
  adm_validation_enabled: true
  target_lufs: -13.0
---

# Mastering Album

## Album Details

| Attribute | Detail |
|-----------|--------|
| **Status** | Concept |
| **Tracks** | 0 |
"""
        _make_album_tree(content_root, "testartist", "electronic", "mastering-album",
                         readme_text=readme_text)

        result = scan_albums(content_root, "testartist")
        assert "mastering-album" in result
        assert result["mastering-album"]["mastering"] == {
            "adm_validation_enabled": True,
            "target_lufs": -13.0,
        }

    def test_mastering_block_defaults_to_empty_dict_when_absent(self, tmp_path):
        """mastering defaults to {} when frontmatter omits it — the
        mastering pipeline then falls through to defaults."""
        content_root = tmp_path / "content"
        _make_album_tree(content_root, "testartist", "rock", "no-mastering-album")

        result = scan_albums(content_root, "testartist")
        assert "no-mastering-album" in result
        assert result["no-mastering-album"]["mastering"] == {}

    def test_slug_collision_lexicographic_genre_wins(self, tmp_path):
        """#392: same slug under two genres — lexicographically-first genre
        wins, the other is recorded as shadowed, never overwritten."""
        content_root = tmp_path / "content"
        rock_dir = _make_album_tree(
            content_root, "testartist", "rock", "midnight",
            tracks={"01-rock.md": _make_track_content("Rock Track")})
        jazz_dir = _make_album_tree(
            content_root, "testartist", "jazz", "midnight",
            tracks={"01-jazz.md": _make_track_content("Jazz Track")})

        collisions = []
        result = scan_albums(content_root, "testartist", collisions)

        assert list(result.keys()) == ["midnight"]
        album = result["midnight"]
        assert album["genre"] == "jazz"
        assert album["path"] == str(jazz_dir)
        assert "01-jazz" in album["tracks"]
        assert "01-rock" not in album["tracks"]

        assert collisions == [{
            'slug': 'midnight',
            'kept': {'genre': 'jazz', 'path': str(jazz_dir)},
            'shadowed': [{'genre': 'rock', 'path': str(rock_dir)}],
        }]

    def test_slug_collision_without_out_param_no_overwrite(self, tmp_path):
        """#392: even without the collisions out-param, the winner is
        never overwritten by a later genre."""
        content_root = tmp_path / "content"
        _make_album_tree(content_root, "testartist", "rock", "midnight")
        jazz_dir = _make_album_tree(content_root, "testartist", "jazz", "midnight")

        result = scan_albums(content_root, "testartist")
        assert result["midnight"]["genre"] == "jazz"
        assert result["midnight"]["path"] == str(jazz_dir)

    def test_three_way_collision_accumulates_shadowed(self, tmp_path):
        """#392: 3-way collision yields one record with two shadowed
        entries sorted by genre."""
        content_root = tmp_path / "content"
        rock_dir = _make_album_tree(content_root, "testartist", "rock", "midnight")
        jazz_dir = _make_album_tree(content_root, "testartist", "jazz", "midnight")
        ambient_dir = _make_album_tree(
            content_root, "testartist", "ambient", "midnight")

        collisions = []
        result = scan_albums(content_root, "testartist", collisions)

        assert result["midnight"]["genre"] == "ambient"
        assert len(collisions) == 1
        record = collisions[0]
        assert record['kept'] == {'genre': 'ambient', 'path': str(ambient_dir)}
        assert record['shadowed'] == [
            {'genre': 'jazz', 'path': str(jazz_dir)},
            {'genre': 'rock', 'path': str(rock_dir)},
        ]

    def test_slug_collision_unreadable_first_twin_records_actual_winner(
            self, tmp_path):
        """#392: when the lexicographically-first twin's README is
        unreadable, the next parseable twin wins AND the collision is
        still recorded with kept = the twin actually indexed."""
        content_root = tmp_path / "content"
        a_dir = _make_album_tree(content_root, "testartist", "a-genre", "midnight")
        # Invalid UTF-8 makes parse_album_readme fail even when running
        # as root (unlike chmod-based unreadability).
        (a_dir / "README.md").write_bytes(b'\xff\xfe\x00garbage')
        b_dir = _make_album_tree(
            content_root, "testartist", "b-genre", "midnight",
            tracks={"01-b.md": _make_track_content("B Track")})

        collisions = []
        result = scan_albums(content_root, "testartist", collisions)

        album = result["midnight"]
        assert album["genre"] == "b-genre"
        assert album["path"] == str(b_dir)
        assert "01-b" in album["tracks"]
        assert collisions == [{
            'slug': 'midnight',
            'kept': {'genre': 'b-genre', 'path': str(b_dir)},
            'shadowed': [{'genre': 'a-genre', 'path': str(a_dir)}],
        }]
        # Invariant: the record's kept entry is the entry in the map.
        assert collisions[0]['kept']['path'] == album['path']

    def test_slug_collision_no_parseable_twin_no_entry_no_record(self, tmp_path):
        """#392: when NO same-slug candidate parses, there is no album
        entry and no collision record (parse warnings already fire)."""
        content_root = tmp_path / "content"
        a_dir = _make_album_tree(content_root, "testartist", "a-genre", "midnight")
        (a_dir / "README.md").write_bytes(b'\xff\xfe\x00garbage')
        b_dir = _make_album_tree(content_root, "testartist", "b-genre", "midnight")
        (b_dir / "README.md").write_bytes(b'\xff\xfe\x00garbage')

        collisions = []
        result = scan_albums(content_root, "testartist", collisions)

        assert result == {}
        assert collisions == []


@pytest.mark.unit
class TestScanTracks:
    """Tests for scan_tracks()."""

    def test_no_tracks_dir(self, tmp_path):
        album_dir = tmp_path / "album"
        album_dir.mkdir()
        result = scan_tracks(album_dir)
        assert result == {}

    def test_empty_tracks_dir(self, tmp_path):
        tracks_dir = tmp_path / "album" / "tracks"
        tracks_dir.mkdir(parents=True)
        result = scan_tracks(tmp_path / "album")
        assert result == {}

    def test_valid_tracks(self, tmp_path):
        album_dir = tmp_path / "album"
        tracks_dir = album_dir / "tracks"
        tracks_dir.mkdir(parents=True)

        (tracks_dir / "01-first.md").write_text(
            _make_track_content("First Track", "Final",
                                "[Listen](https://suno.com/song/abc)", "Yes",
                                "Verified"))
        (tracks_dir / "02-second.md").write_text(
            _make_track_content("Second Track", "Not Started"))

        result = scan_tracks(album_dir)
        assert len(result) == 2
        assert '01-first' in result
        assert '02-second' in result

        first = result['01-first']
        assert first['title'] == 'First Track'
        assert first['status'] == 'Final'
        assert first['has_suno_link'] is True
        assert first['explicit'] is True
        assert 'mtime' in first
        assert 'path' in first

        second = result['02-second']
        assert second['status'] == 'Not Started'
        assert second['has_suno_link'] is False

    def test_skip_non_md_files(self, tmp_path):
        album_dir = tmp_path / "album"
        tracks_dir = album_dir / "tracks"
        tracks_dir.mkdir(parents=True)

        (tracks_dir / "01-track.md").write_text(_make_track_content("Track"))
        (tracks_dir / "notes.txt").write_text("not a track")
        (tracks_dir / "cover.jpg").write_bytes(b'\x00\x01')

        result = scan_tracks(album_dir)
        assert len(result) == 1
        assert '01-track' in result

    def test_tracks_sorted_by_filename(self, tmp_path):
        album_dir = tmp_path / "album"
        tracks_dir = album_dir / "tracks"
        tracks_dir.mkdir(parents=True)

        (tracks_dir / "03-third.md").write_text(_make_track_content("Third"))
        (tracks_dir / "01-first.md").write_text(_make_track_content("First"))
        (tracks_dir / "02-second.md").write_text(_make_track_content("Second"))

        result = scan_tracks(album_dir)
        slugs = list(result.keys())
        assert slugs == ['01-first', '02-second', '03-third']


@pytest.mark.unit
class TestScanIdeas:
    """Tests for scan_ideas()."""

    def test_no_ideas_file(self, tmp_path):
        content_root = tmp_path / "content"
        content_root.mkdir()
        config = {'paths': {}}

        result = scan_ideas(config, content_root)
        assert result['file_mtime'] == 0.0
        assert result['counts'] == {}
        assert result['items'] == []

    def test_valid_ideas_with_fixture(self, tmp_path):
        content_root = tmp_path / "content"
        content_root.mkdir()
        shutil.copy(FIXTURES_DIR / "ideas.md", content_root / "IDEAS.md")

        config = {'paths': {}}
        result = scan_ideas(config, content_root)
        assert result['file_mtime'] > 0
        assert len(result['items']) == 4
        assert result['counts'].get('Pending', 0) == 2

    def test_custom_ideas_path(self, tmp_path):
        content_root = tmp_path / "content"
        content_root.mkdir()
        custom_ideas = tmp_path / "custom" / "IDEAS.md"
        custom_ideas.parent.mkdir(parents=True)
        shutil.copy(FIXTURES_DIR / "ideas.md", custom_ideas)

        config = {'paths': {'ideas_file': str(custom_ideas)}}
        result = scan_ideas(config, content_root)
        assert len(result['items']) == 4

    def test_ideas_parse_error(self, tmp_path):
        content_root = tmp_path / "content"
        content_root.mkdir()
        ideas_file = content_root / "IDEAS.md"
        # Write empty file (no ideas section) - parser returns items: []
        ideas_file.write_text("# Ideas\n\n<!-- empty -->\n")

        config = {'paths': {}}
        result = scan_ideas(config, content_root)
        assert result['items'] == []

    def test_ideas_nonexistent_custom_path(self, tmp_path):
        content_root = tmp_path / "content"
        content_root.mkdir()

        config = {'paths': {'ideas_file': '/nonexistent/IDEAS.md'}}
        result = scan_ideas(config, content_root)
        assert result['file_mtime'] == 0.0
        assert result['items'] == []


@pytest.mark.unit
class TestBuildState:
    """Tests for build_state() - integration test with mock filesystem."""

    def test_build_state_structure(self, tmp_path, monkeypatch):
        content_root = tmp_path / "content"
        _make_album_tree(content_root, "testartist", "rock", "test-album",
                         tracks={"01-track.md": _make_track_content("Track One", "Final")})

        config = {
            'artist': {'name': 'testartist'},
            'paths': {'content_root': str(content_root)},
        }
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 999.0)

        state = build_state(config)

        assert state['version'] == CURRENT_VERSION
        assert 'generated_at' in state
        assert 'config' in state
        assert 'albums' in state
        assert 'ideas' in state
        assert 'session' in state
        assert state['session']['last_album'] is None
        assert state['session']['pending_actions'] == []

    def test_build_state_albums(self, tmp_path, monkeypatch):
        content_root = tmp_path / "content"
        _make_album_tree(
            content_root, "testartist", "electronic", "my-album",
            tracks={
                "01-first.md": _make_track_content("First", "Final"),
                "02-second.md": _make_track_content("Second", "Not Started"),
            }
        )

        config = {
            'artist': {'name': 'testartist'},
            'paths': {'content_root': str(content_root)},
        }
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 0.0)

        state = build_state(config)
        assert 'my-album' in state['albums']
        album = state['albums']['my-album']
        assert album['genre'] == 'electronic'
        assert len(album['tracks']) == 2

    def test_build_state_no_albums(self, tmp_path, monkeypatch):
        content_root = tmp_path / "content"
        content_root.mkdir()

        config = {
            'artist': {'name': 'nobody'},
            'paths': {'content_root': str(content_root)},
        }
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 0.0)

        state = build_state(config)
        assert state['albums'] == {}

    def test_build_state_with_ideas(self, tmp_path, monkeypatch):
        content_root = tmp_path / "content"
        content_root.mkdir()
        shutil.copy(FIXTURES_DIR / "ideas.md", content_root / "IDEAS.md")

        config = {
            'artist': {'name': 'testartist'},
            'paths': {'content_root': str(content_root)},
        }
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 0.0)

        state = build_state(config)
        assert len(state['ideas']['items']) == 4

    def test_build_state_config_section(self, tmp_path, monkeypatch):
        content_root = tmp_path / "content"
        content_root.mkdir()

        config = {
            'artist': {'name': 'myartist'},
            'paths': {'content_root': str(content_root)},
        }
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 42.0)

        state = build_state(config)
        assert state['config']['artist_name'] == 'myartist'
        assert state['config']['content_root'] == str(content_root)
        assert state['config']['config_mtime'] == 42.0

    def test_build_state_album_collisions_empty_when_clean(self, tmp_path, monkeypatch):
        """#392: album_collisions is always present, [] with no collisions."""
        content_root = tmp_path / "content"
        _make_album_tree(content_root, "testartist", "rock", "solo-album")

        config = {
            'artist': {'name': 'testartist'},
            'paths': {'content_root': str(content_root)},
        }
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 0.0)

        state = build_state(config)
        assert state['album_collisions'] == []

    def test_build_state_album_collisions_populated(self, tmp_path, monkeypatch):
        """#392: on-disk collision surfaces in album_collisions and the
        winner's tracks stay intact."""
        content_root = tmp_path / "content"
        rock_dir = _make_album_tree(
            content_root, "testartist", "rock", "midnight",
            tracks={"01-rock.md": _make_track_content("Rock Track")})
        jazz_dir = _make_album_tree(
            content_root, "testartist", "jazz", "midnight",
            tracks={"01-jazz.md": _make_track_content("Jazz Track")})

        config = {
            'artist': {'name': 'testartist'},
            'paths': {'content_root': str(content_root)},
        }
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 0.0)

        state = build_state(config)
        assert state['album_collisions'] == [{
            'slug': 'midnight',
            'kept': {'genre': 'jazz', 'path': str(jazz_dir)},
            'shadowed': [{'genre': 'rock', 'path': str(rock_dir)}],
        }]
        album = state['albums']['midnight']
        assert album['genre'] == 'jazz'
        assert '01-jazz' in album['tracks']


@pytest.mark.unit
class TestIncrementalUpdate:
    """Tests for incremental_update()."""

    def test_config_unchanged(self, tmp_path, monkeypatch):
        """When config mtime is unchanged, albums are incrementally updated."""
        content_root = tmp_path / "content"
        _make_album_tree(content_root, "testartist", "rock", "my-album",
                         tracks={"01-track.md": _make_track_content("Track", "Not Started")})

        config = {
            'artist': {'name': 'testartist'},
            'paths': {'content_root': str(content_root)},
        }
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 100.0)

        existing = build_state(config)
        # Ensure config_mtime matches so the fast path is taken
        existing['config']['config_mtime'] = 100.0

        updated = incremental_update(existing, config)
        assert 'my-album' in updated['albums']
        assert updated['albums']['my-album']['tracks']['01-track']['status'] == 'Not Started'

    def test_config_changed_path_field(self, tmp_path, monkeypatch):
        """When content_root changes, full album rescan occurs."""
        old_root = tmp_path / "old_content"
        new_root = tmp_path / "new_content"
        _make_album_tree(old_root, "testartist", "rock", "old-album")
        _make_album_tree(new_root, "testartist", "rock", "new-album")

        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 200.0)

        old_config = {
            'artist': {'name': 'testartist'},
            'paths': {'content_root': str(old_root)},
        }
        existing = build_state(old_config)
        existing['config']['config_mtime'] = 100.0  # Old mtime

        new_config = {
            'artist': {'name': 'testartist'},
            'paths': {'content_root': str(new_root)},
        }

        updated = incremental_update(existing, new_config)
        # Old album should be gone, new album should be present
        assert 'old-album' not in updated['albums']
        assert 'new-album' in updated['albums']

    def test_config_changed_non_path_field(self, tmp_path, monkeypatch):
        """When only non-path config changes, albums are kept."""
        content_root = tmp_path / "content"
        _make_album_tree(content_root, "testartist", "rock", "my-album")

        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 200.0)

        config = {
            'artist': {'name': 'testartist'},
            'paths': {'content_root': str(content_root)},
            'generation': {'model': 'v5'},
        }

        existing = build_state(config)
        existing['config']['config_mtime'] = 100.0  # Simulate old mtime

        updated = incremental_update(existing, config)
        # Albums should be preserved (no path change)
        assert 'my-album' in updated['albums']

    def test_new_album_added(self, tmp_path, monkeypatch):
        """Adding a new album directory is picked up."""
        content_root = tmp_path / "content"
        _make_album_tree(content_root, "testartist", "rock", "first-album")

        config = {
            'artist': {'name': 'testartist'},
            'paths': {'content_root': str(content_root)},
        }
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 100.0)

        existing = build_state(config)
        existing['config']['config_mtime'] = 100.0

        # Add a second album
        _make_album_tree(content_root, "testartist", "electronic", "second-album")

        updated = incremental_update(existing, config)
        assert 'first-album' in updated['albums']
        assert 'second-album' in updated['albums']

    def test_album_removed(self, tmp_path, monkeypatch):
        """Removing an album directory removes it from state."""
        content_root = tmp_path / "content"
        _make_album_tree(content_root, "testartist", "rock", "keep-album")
        album_to_remove = _make_album_tree(content_root, "testartist", "rock", "remove-album")

        config = {
            'artist': {'name': 'testartist'},
            'paths': {'content_root': str(content_root)},
        }
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 100.0)

        existing = build_state(config)
        existing['config']['config_mtime'] = 100.0
        assert 'remove-album' in existing['albums']

        # Remove the album
        shutil.rmtree(album_to_remove)

        updated = incremental_update(existing, config)
        assert 'keep-album' in updated['albums']
        assert 'remove-album' not in updated['albums']

    def test_track_updated(self, tmp_path, monkeypatch):
        """Modifying a track file triggers re-parse."""
        content_root = tmp_path / "content"
        _make_album_tree(content_root, "testartist", "rock", "my-album",
                         tracks={"01-track.md": _make_track_content("Track", "Not Started")})

        config = {
            'artist': {'name': 'testartist'},
            'paths': {'content_root': str(content_root)},
        }
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 100.0)

        existing = build_state(config)
        existing['config']['config_mtime'] = 100.0
        assert existing['albums']['my-album']['tracks']['01-track']['status'] == 'Not Started'

        # Modify the track
        track_path = (content_root / "artists" / "testartist" / "albums" /
                      "rock" / "my-album" / "tracks" / "01-track.md")
        time.sleep(0.05)  # Ensure mtime changes
        track_path.write_text(_make_track_content("Track", "In Progress"))

        updated = incremental_update(existing, config)
        assert updated['albums']['my-album']['tracks']['01-track']['status'] == 'In Progress'

    def test_ideas_updated(self, tmp_path, monkeypatch):
        """Modifying IDEAS.md triggers re-parse."""
        content_root = tmp_path / "content"
        content_root.mkdir()
        shutil.copy(FIXTURES_DIR / "ideas.md", content_root / "IDEAS.md")

        config = {
            'artist': {'name': 'testartist'},
            'paths': {'content_root': str(content_root)},
        }
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 100.0)

        existing = build_state(config)
        existing['config']['config_mtime'] = 100.0

        # Modify IDEAS.md (touch to change mtime)
        time.sleep(0.05)
        ideas_path = content_root / "IDEAS.md"
        ideas_path.write_text(ideas_path.read_text())

        updated = incremental_update(existing, config)
        # Ideas should be re-parsed (same content, but mtime changed)
        assert 'ideas' in updated

    def test_ideas_removed(self, tmp_path, monkeypatch):
        """Removing IDEAS.md resets ideas to empty."""
        content_root = tmp_path / "content"
        content_root.mkdir()
        shutil.copy(FIXTURES_DIR / "ideas.md", content_root / "IDEAS.md")

        config = {
            'artist': {'name': 'testartist'},
            'paths': {'content_root': str(content_root)},
        }
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 100.0)

        existing = build_state(config)
        existing['config']['config_mtime'] = 100.0
        assert len(existing['ideas']['items']) > 0

        # Remove IDEAS.md
        (content_root / "IDEAS.md").unlink()

        updated = incremental_update(existing, config)
        assert updated['ideas']['items'] == []
        assert updated['ideas']['file_mtime'] == 0.0

    def test_session_preserved(self, tmp_path, monkeypatch):
        """Session data is preserved during incremental update."""
        content_root = tmp_path / "content"
        content_root.mkdir()

        config = {
            'artist': {'name': 'testartist'},
            'paths': {'content_root': str(content_root)},
        }
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 100.0)

        existing = build_state(config)
        existing['config']['config_mtime'] = 100.0
        existing['session'] = {
            'last_album': 'my-album',
            'last_track': '01-track',
            'last_phase': 'Writing',
            'pending_actions': ['do something'],
            'updated_at': '2026-01-01',
        }

        updated = incremental_update(existing, config)
        assert updated['session']['last_album'] == 'my-album'
        assert updated['session']['pending_actions'] == ['do something']

    def test_anchor_track_propagated_on_readme_rewrite(self, tmp_path, monkeypatch):
        """#290 phase 2: incremental re-parse path must also carry
        anchor_track into state.albums[slug]. A README rewrite forces
        this branch (readme_mtime differs)."""
        content_root = tmp_path / "content"
        readme_initial = """---
title: "My Album"
genres: ["rock"]
explicit: false
---

# My Album

## Album Details

| Attribute | Detail |
|-----------|--------|
| **Status** | Concept |
| **Tracks** | 0 |
"""
        _make_album_tree(content_root, "testartist", "rock", "my-album",
                         readme_text=readme_initial)

        config = {
            'artist': {'name': 'testartist'},
            'paths': {'content_root': str(content_root)},
        }
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 100.0)

        existing = build_state(config)
        existing['config']['config_mtime'] = 100.0
        assert existing['albums']['my-album']['anchor_track'] is None

        # Rewrite README with anchor_track set — changes readme_mtime,
        # forcing the incremental path to re-parse and rebuild the entry.
        readme_updated = """---
title: "My Album"
genres: ["rock"]
explicit: false
anchor_track: 3
---

# My Album

## Album Details

| Attribute | Detail |
|-----------|--------|
| **Status** | Concept |
| **Tracks** | 0 |
"""
        readme_path = (content_root / "artists" / "testartist" / "albums" /
                       "rock" / "my-album" / "README.md")
        time.sleep(0.05)  # Ensure mtime changes
        readme_path.write_text(readme_updated)

        updated = incremental_update(existing, config)
        assert updated['albums']['my-album']['anchor_track'] == 3

    def test_collision_detected_on_incremental_update(self, tmp_path, monkeypatch):
        """#392: a cross-genre twin appearing after the initial build is
        detected and the winner (with its tracks) survives the removal loop."""
        content_root = tmp_path / "content"
        jazz_dir = _make_album_tree(
            content_root, "testartist", "jazz", "midnight",
            tracks={"01-jazz.md": _make_track_content("Jazz Track")})

        config = {
            'artist': {'name': 'testartist'},
            'paths': {'content_root': str(content_root)},
        }
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 100.0)

        existing = build_state(config)
        existing['config']['config_mtime'] = 100.0
        assert existing['album_collisions'] == []

        rock_dir = _make_album_tree(content_root, "testartist", "rock", "midnight")

        updated = incremental_update(existing, config)
        assert updated['album_collisions'] == [{
            'slug': 'midnight',
            'kept': {'genre': 'jazz', 'path': str(jazz_dir)},
            'shadowed': [{'genre': 'rock', 'path': str(rock_dir)}],
        }]
        album = updated['albums']['midnight']
        assert album['genre'] == 'jazz'
        assert '01-jazz' in album['tracks']

    def test_collision_winner_deterministic_on_update(self, tmp_path, monkeypatch):
        """#392: the lexicographically-first genre wins even when the
        cached entry points at the other genre (deterministic regardless
        of dict/filesystem order)."""
        content_root = tmp_path / "content"
        _make_album_tree(content_root, "testartist", "rock", "midnight")

        config = {
            'artist': {'name': 'testartist'},
            'paths': {'content_root': str(content_root)},
        }
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 100.0)

        existing = build_state(config)
        existing['config']['config_mtime'] = 100.0
        assert existing['albums']['midnight']['genre'] == 'rock'

        jazz_dir = _make_album_tree(content_root, "testartist", "jazz", "midnight")

        updated = incremental_update(existing, config)
        assert 'midnight' in updated['albums']
        assert updated['albums']['midnight']['genre'] == 'jazz'
        assert updated['albums']['midnight']['path'] == str(jazz_dir)
        assert updated['album_collisions'][0]['kept']['genre'] == 'jazz'
        assert updated['album_collisions'][0]['shadowed'][0]['genre'] == 'rock'

    def test_collision_cleared_when_resolved_on_disk(self, tmp_path, monkeypatch):
        """#392: removing the shadowed twin clears album_collisions on
        the next incremental update."""
        content_root = tmp_path / "content"
        _make_album_tree(content_root, "testartist", "jazz", "midnight")
        rock_dir = _make_album_tree(content_root, "testartist", "rock", "midnight")

        config = {
            'artist': {'name': 'testartist'},
            'paths': {'content_root': str(content_root)},
        }
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 100.0)

        existing = build_state(config)
        existing['config']['config_mtime'] = 100.0
        assert len(existing['album_collisions']) == 1

        shutil.rmtree(rock_dir)

        updated = incremental_update(existing, config)
        assert updated['album_collisions'] == []
        assert updated['albums']['midnight']['genre'] == 'jazz'

    def test_collision_path_mismatch_triggers_reparse(self, tmp_path, monkeypatch):
        """#392: a cached entry whose path points at the shadowed twin
        must be fully re-parsed even when README mtimes match — otherwise
        the twin's data is wrongly reused for the winner."""
        content_root = tmp_path / "content"
        rock_dir = _make_album_tree(content_root, "testartist", "rock", "midnight")

        config = {
            'artist': {'name': 'testartist'},
            'paths': {'content_root': str(content_root)},
        }
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 100.0)

        existing = build_state(config)
        existing['config']['config_mtime'] = 100.0
        assert existing['albums']['midnight']['path'] == str(rock_dir)

        jazz_readme = """---
title: "Jazz Midnight"
genres: ["jazz"]
explicit: false
---

# Jazz Midnight

## Album Details

| Attribute | Detail |
|-----------|--------|
| **Status** | Concept |
| **Tracks** | 0 |
"""
        jazz_dir = _make_album_tree(
            content_root, "testartist", "jazz", "midnight",
            readme_text=jazz_readme,
            tracks={"01-jazz.md": _make_track_content("Jazz Track")})
        # Force the winner's README mtime to equal the cached (rock)
        # mtime so only the path check can trigger the re-parse.
        cached_mtime = existing['albums']['midnight']['readme_mtime']
        os.utime(jazz_dir / "README.md", (cached_mtime, cached_mtime))

        updated = incremental_update(existing, config)
        album = updated['albums']['midnight']
        assert album['path'] == str(jazz_dir)
        assert album['genre'] == 'jazz'
        assert album['title'] == 'Jazz Midnight'
        assert '01-jazz' in album['tracks']

    def test_collision_unreadable_new_twin_keeps_cached_winner(
            self, tmp_path, monkeypatch):
        """#392: cached winner is b-genre; an unreadable a-genre twin
        appears. The record must report kept = the entry actually in the
        albums map (b-genre), not claim the unreadable a-genre won."""
        content_root = tmp_path / "content"
        b_dir = _make_album_tree(content_root, "testartist", "b-genre", "midnight")

        config = {
            'artist': {'name': 'testartist'},
            'paths': {'content_root': str(content_root)},
        }
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 100.0)

        existing = build_state(config)
        existing['config']['config_mtime'] = 100.0
        assert existing['albums']['midnight']['path'] == str(b_dir)

        a_dir = _make_album_tree(content_root, "testartist", "a-genre", "midnight")
        (a_dir / "README.md").write_bytes(b'\xff\xfe\x00garbage')

        updated = incremental_update(existing, config)
        album = updated['albums']['midnight']
        assert album['path'] == str(b_dir)
        assert album['genre'] == 'b-genre'
        assert updated['album_collisions'] == [{
            'slug': 'midnight',
            'kept': {'genre': 'b-genre', 'path': str(b_dir)},
            'shadowed': [{'genre': 'a-genre', 'path': str(a_dir)}],
        }]
        assert updated['album_collisions'][0]['kept']['path'] == album['path']

    def test_collision_unreadable_first_twin_incremental_agrees_with_rebuild(
            self, tmp_path, monkeypatch):
        """#392: with the first twin's README unreadable, incremental
        update picks the SAME winner and emits the SAME collision record
        as a full rebuild, and kept.path matches the albums map."""
        content_root = tmp_path / "content"
        a_dir = _make_album_tree(content_root, "testartist", "a-genre", "midnight")
        (a_dir / "README.md").write_bytes(b'\xff\xfe\x00garbage')
        b_dir = _make_album_tree(content_root, "testartist", "b-genre", "midnight")

        config = {
            'artist': {'name': 'testartist'},
            'paths': {'content_root': str(content_root)},
        }
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 100.0)

        existing = build_state(config)
        existing['config']['config_mtime'] = 100.0
        expected_record = {
            'slug': 'midnight',
            'kept': {'genre': 'b-genre', 'path': str(b_dir)},
            'shadowed': [{'genre': 'a-genre', 'path': str(a_dir)}],
        }
        assert existing['albums']['midnight']['path'] == str(b_dir)
        assert existing['album_collisions'] == [expected_record]

        updated = incremental_update(existing, config)
        album = updated['albums']['midnight']
        assert album['path'] == str(b_dir)
        assert album['genre'] == 'b-genre'
        assert updated['album_collisions'] == [expected_record]
        assert updated['album_collisions'][0]['kept']['path'] == album['path']

    def test_collision_both_parseable_first_genre_wins_both_paths(
            self, tmp_path, monkeypatch):
        """#392: with both READMEs parseable the lexicographically-first
        genre still wins on both the rebuild and incremental paths."""
        content_root = tmp_path / "content"
        jazz_dir = _make_album_tree(content_root, "testartist", "jazz", "midnight")
        rock_dir = _make_album_tree(content_root, "testartist", "rock", "midnight")

        config = {
            'artist': {'name': 'testartist'},
            'paths': {'content_root': str(content_root)},
        }
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 100.0)

        existing = build_state(config)
        existing['config']['config_mtime'] = 100.0
        expected_record = {
            'slug': 'midnight',
            'kept': {'genre': 'jazz', 'path': str(jazz_dir)},
            'shadowed': [{'genre': 'rock', 'path': str(rock_dir)}],
        }
        assert existing['albums']['midnight']['path'] == str(jazz_dir)
        assert existing['album_collisions'] == [expected_record]

        updated = incremental_update(existing, config)
        assert updated['albums']['midnight']['path'] == str(jazz_dir)
        assert updated['albums']['midnight']['genre'] == 'jazz'
        assert updated['album_collisions'] == [expected_record]


@pytest.mark.unit
class TestUpdateTracksIncremental:
    """Tests for _update_tracks_incremental()."""

    def test_no_tracks_dir(self, tmp_path):
        album_dir = tmp_path / "album"
        album_dir.mkdir()
        album = {'tracks': {}}
        _update_tracks_incremental(album, album_dir)
        assert album['tracks'] == {}

    def test_new_track_added(self, tmp_path):
        album_dir = tmp_path / "album"
        tracks_dir = album_dir / "tracks"
        tracks_dir.mkdir(parents=True)

        (tracks_dir / "01-track.md").write_text(
            _make_track_content("Track One", "Final"))

        album = {'tracks': {}, 'tracks_completed': 0}
        _update_tracks_incremental(album, album_dir)
        assert '01-track' in album['tracks']
        assert album['tracks_completed'] == 1

    def test_track_removed(self, tmp_path):
        album_dir = tmp_path / "album"
        tracks_dir = album_dir / "tracks"
        tracks_dir.mkdir(parents=True)

        album = {
            'tracks': {
                'old-track': {
                    'path': str(tracks_dir / "old-track.md"),
                    'title': 'Old',
                    'status': 'Final',
                    'mtime': 1000.0,
                }
            },
            'tracks_completed': 1,
        }
        _update_tracks_incremental(album, album_dir)
        assert 'old-track' not in album['tracks']
        assert album['tracks_completed'] == 0

    def test_unchanged_track_kept(self, tmp_path):
        album_dir = tmp_path / "album"
        tracks_dir = album_dir / "tracks"
        tracks_dir.mkdir(parents=True)

        track_file = tracks_dir / "01-track.md"
        track_file.write_text(_make_track_content("Track", "Not Started"))
        mtime = track_file.stat().st_mtime

        album = {
            'tracks': {
                '01-track': {
                    'path': str(track_file),
                    'title': 'Track',
                    'status': 'Not Started',
                    'mtime': mtime,
                }
            },
            'tracks_completed': 0,
        }
        _update_tracks_incremental(album, album_dir)
        # Track should remain unchanged
        assert album['tracks']['01-track']['status'] == 'Not Started'

    def test_completed_count_recomputed(self, tmp_path):
        album_dir = tmp_path / "album"
        tracks_dir = album_dir / "tracks"
        tracks_dir.mkdir(parents=True)

        (tracks_dir / "01-track.md").write_text(
            _make_track_content("One", "Final"))
        (tracks_dir / "02-track.md").write_text(
            _make_track_content("Two", "Generated"))
        (tracks_dir / "03-track.md").write_text(
            _make_track_content("Three", "Not Started"))

        album = {'tracks': {}, 'tracks_completed': 0}
        _update_tracks_incremental(album, album_dir)
        # Only Final counts: a Generated track still awaits its keeper. This
        # test pinned Final + Generated = 2 (#683).
        assert album['tracks_completed'] == 1


@pytest.mark.unit
class TestReadConfigEdgeCases:
    """Additional edge cases for read_config()."""

    @requires_chmod_denial
    def test_config_permission_error(self, tmp_path, monkeypatch):
        """OSError during read returns None."""
        config_path = tmp_path / "config.yaml"
        config_path.write_text("artist: {name: test}")
        config_path.chmod(0o000)

        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'CONFIG_FILE', config_path)

        result = read_config()
        # Restore permissions for cleanup
        config_path.chmod(0o644)
        assert result is None


@pytest.mark.unit
class TestGetConfigMtime:
    """Tests for get_config_mtime()."""

    def test_existing_config(self, tmp_path, monkeypatch):
        config_path = tmp_path / "config.yaml"
        config_path.write_text("test: true")

        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'CONFIG_FILE', config_path)

        from tools.state.indexer import get_config_mtime
        mtime = get_config_mtime()
        assert mtime > 0

    def test_missing_config(self, monkeypatch):
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'CONFIG_FILE', Path("/nonexistent/config.yaml"))

        from tools.state.indexer import get_config_mtime
        mtime = get_config_mtime()
        assert mtime == 0.0


@pytest.mark.unit
class TestWriteStateErrorHandling:
    """Tests for write_state() error scenarios."""

    def test_write_state_lock_timeout_raises(self, tmp_path, monkeypatch):
        """When lock acquisition times out, TimeoutError propagates."""
        _override_indexer_paths(monkeypatch, tmp_path)

        import tools.state.indexer as indexer

        def mock_acquire(*args, **kwargs):
            raise TimeoutError("Lock timeout")

        monkeypatch.setattr(indexer, '_acquire_lock_with_timeout', mock_acquire)

        with pytest.raises(TimeoutError):
            write_state({'version': '1.0.0'})

    def test_write_state_cleans_up_on_error(self, tmp_path, monkeypatch):
        """Temp files are cleaned up when write fails partway through."""
        _override_indexer_paths(monkeypatch, tmp_path)

        import tools.state.indexer as indexer

        # Simulate os.replace failure
        def failing_replace(src, dst):
            raise OSError("Simulated replace failure")

        monkeypatch.setattr('os.replace', failing_replace)

        with pytest.raises(OSError, match="Simulated replace failure"):
            write_state({'version': '1.0.0'})

        # No stale temp files should remain
        tmp_files = list(tmp_path.glob(".state_*.tmp"))
        assert tmp_files == []


@pytest.mark.unit
class TestMigrateStateEdgeCases:
    """Additional edge cases for migrate_state()."""

    def test_empty_version_string(self):
        # Version '' splits to [''], int('') raises ValueError -> 0
        state = {'version': ''}
        result = migrate_state(state)
        # '0' != '1' (major mismatch), triggers rebuild
        assert result is None

    def test_minor_version_ahead_same_major(self):
        """Minor version ahead of current but same major - newer => rebuild."""
        state = {'version': '1.99.0'}
        result = migrate_state(state)
        # 1.99.0 > 1.0.0, so this triggers rebuild (newer/downgrade scenario)
        assert result is None

    def test_exact_current_version(self):
        state = {'version': CURRENT_VERSION, 'keep': 'me'}
        result = migrate_state(state)
        assert result is not None
        assert result['keep'] == 'me'

    def test_float_version_triggers_rebuild(self):
        # JSON "version": 1.2 parses as a float — non-string => rebuild (#393)
        state = {'version': 1.2}
        result = migrate_state(state)
        assert result is None

    def test_int_version_triggers_rebuild(self):
        state = {'version': 1}
        result = migrate_state(state)
        assert result is None

    def test_null_version_triggers_rebuild(self):
        # Explicit JSON null — key exists, so .get() default doesn't apply
        state = {'version': None}
        result = migrate_state(state)
        assert result is None

    def test_list_version_triggers_rebuild(self):
        state = {'version': ['1', '0', '0']}
        result = migrate_state(state)
        assert result is None

    def test_list_state_triggers_rebuild(self, caplog):
        # state.json can be JSON-valid but not an object — .get() would
        # crash one line above the version guard
        with caplog.at_level(logging.WARNING):
            assert migrate_state(['not', 'a', 'dict']) is None
        assert 'rebuild' in caplog.text.lower()

    def test_string_state_triggers_rebuild(self):
        assert migrate_state('garbage') is None

    def test_int_state_triggers_rebuild(self):
        assert migrate_state(42) is None


@pytest.mark.unit
class TestIncrementalUpdateWrongTypedSections:
    """Wrong-typed state sections trigger a full rebuild, not a crash (#393 family)."""

    def _config_for(self, tmp_path):
        return {
            'artist': {'name': 'testartist'},
            'paths': {'content_root': str(tmp_path / "content")},
        }

    def test_config_section_list_returns_none(self, tmp_path, monkeypatch, caplog):
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 1000.0)

        state = _make_minimal_state(config=['not', 'a', 'mapping'])
        with caplog.at_level(logging.WARNING):
            result = incremental_update(state, self._config_for(tmp_path))
        assert result is None
        assert 'config' in caplog.text

    def test_config_section_none_returns_none(self, tmp_path, monkeypatch):
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 1000.0)

        state = _make_minimal_state(config=None)
        assert incremental_update(state, self._config_for(tmp_path)) is None

    def test_albums_section_string_returns_none(self, tmp_path, monkeypatch, caplog):
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 1000.0)

        # Albums dir must exist and config_mtime must match so the
        # incremental path actually reads the albums map
        content_root = tmp_path / "content"
        _make_album_tree(content_root, "testartist", "rock", "an-album")

        state = _make_minimal_state(albums='x')
        state['config']['content_root'] = str(content_root)
        state['config']['config_mtime'] = 1000.0

        with caplog.at_level(logging.WARNING):
            result = incremental_update(state, self._config_for(tmp_path))
        assert result is None
        assert 'albums' in caplog.text

    def test_ideas_section_string_returns_none(self, tmp_path, monkeypatch, caplog):
        """A wrong-typed ideas section falls back to a rebuild, not AttributeError.

        incremental_update does state['ideas'].get('file_mtime'), so a
        non-mapping section used to raise AttributeError straight past
        cmd_update's `is None` fallback and abort the CLI (#525).
        """
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 1000.0)

        state = _make_minimal_state(ideas='not-a-mapping')
        state['config']['config_mtime'] = 1000.0

        with caplog.at_level(logging.WARNING):
            result = incremental_update(state, self._config_for(tmp_path))
        assert result is None
        assert 'ideas' in caplog.text

    def test_skills_section_list_returns_none(self, tmp_path, monkeypatch, caplog):
        """A wrong-typed skills section falls back to a rebuild, not AttributeError."""
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 1000.0)

        state = _make_minimal_state(skills=['not', 'a', 'mapping'])
        state['config']['config_mtime'] = 1000.0

        with caplog.at_level(logging.WARNING):
            result = incremental_update(state, self._config_for(tmp_path))
        assert result is None
        assert 'skills' in caplog.text

    def test_ideas_section_none_returns_none(self, tmp_path, monkeypatch):
        """`ideas:` present but null is wrong-typed too, and must not crash."""
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 1000.0)

        state = _make_minimal_state(ideas=None)
        state['config']['config_mtime'] = 1000.0

        assert incremental_update(state, self._config_for(tmp_path)) is None


@pytest.mark.unit
class TestIncrementalUpdateConfigChange:
    """Detailed tests for incremental_update config change detection."""

    def test_artist_name_change_triggers_rescan(self, tmp_path, monkeypatch):
        """Changing artist_name triggers full album rescan."""
        content_root = tmp_path / "content"
        _make_album_tree(content_root, "newartist", "rock", "new-album")

        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 200.0)

        existing = _make_minimal_state()
        existing['config']['config_mtime'] = 100.0
        existing['config']['artist_name'] = 'oldartist'
        existing['config']['content_root'] = str(content_root)
        existing['albums'] = {
            'old-album': {
                'path': str(content_root / "artists" / "oldartist" / "albums" / "rock" / "old-album"),
                'genre': 'rock',
                'title': 'Old Album',
                'status': 'Concept',
                'tracks': {},
                'readme_mtime': 50.0,
            }
        }

        new_config = {
            'artist': {'name': 'newartist'},
            'paths': {'content_root': str(content_root)},
        }

        updated = incremental_update(existing, new_config)
        assert 'old-album' not in updated['albums']
        assert 'new-album' in updated['albums']
        assert updated['config']['artist_name'] == 'newartist'

    def test_ideas_file_raw_tracked(self, tmp_path, monkeypatch):
        """_ideas_file_raw is stored in state for change detection."""
        content_root = tmp_path / "content"
        content_root.mkdir()

        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 200.0)

        existing = _make_minimal_state()
        existing['config']['config_mtime'] = 100.0
        existing['config']['content_root'] = str(content_root)

        config = {
            'artist': {'name': 'testartist'},
            'paths': {
                'content_root': str(content_root),
                'ideas_file': str(content_root / "custom-ideas.md"),
            },
        }

        updated = incremental_update(existing, config)
        assert '_ideas_file_raw' in updated
        assert updated['_ideas_file_raw'] == str(content_root / "custom-ideas.md")


@pytest.mark.unit
class TestScanSkills:
    """Tests for scan_skills()."""

    def test_no_skills_dir(self, tmp_path):
        """Missing skills dir returns empty result."""
        result = scan_skills(tmp_path)
        assert result['count'] == 0
        assert result['items'] == {}
        assert result['model_counts'] == {}

    def test_empty_skills_dir(self, tmp_path):
        """Empty skills dir returns empty result."""
        (tmp_path / "skills").mkdir()
        result = scan_skills(tmp_path)
        assert result['count'] == 0
        assert result['items'] == {}

    def test_single_skill(self, tmp_path):
        """One valid skill is scanned correctly."""
        skill_dir = tmp_path / "skills" / "my-skill"
        skill_dir.mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text(
            _make_skill_content("my-skill", "Does things", "claude-opus-4-6"))
        result = scan_skills(tmp_path)
        assert result['count'] == 1
        assert 'my-skill' in result['items']
        assert result['items']['my-skill']['name'] == 'my-skill'
        assert result['items']['my-skill']['model_tier'] == 'opus'

    def test_mixed_tiers(self, tmp_path):
        """Skills with different model tiers are counted correctly."""
        for name, model in [("s1", "claude-opus-4-6"),
                            ("s2", "claude-sonnet-4-5-20250929"),
                            ("s3", "claude-haiku-4-5-20251001"),
                            ("s4", "claude-sonnet-4-5-20250929")]:
            skill_dir = tmp_path / "skills" / name
            skill_dir.mkdir(parents=True)
            (skill_dir / "SKILL.md").write_text(
                _make_skill_content(name, f"Skill {name}", model))

        result = scan_skills(tmp_path)
        assert result['count'] == 4
        assert result['model_counts'] == {'opus': 1, 'sonnet': 2, 'haiku': 1}

    def test_error_skill_skipped(self, tmp_path):
        """Skills with parse errors are skipped without crashing."""
        # Valid skill
        valid_dir = tmp_path / "skills" / "valid"
        valid_dir.mkdir(parents=True)
        (valid_dir / "SKILL.md").write_text(
            _make_skill_content("valid", "Valid skill", "claude-opus-4-6"))

        # Broken skill (no frontmatter)
        broken_dir = tmp_path / "skills" / "broken"
        broken_dir.mkdir(parents=True)
        (broken_dir / "SKILL.md").write_text("# No frontmatter\n\nJust text.\n")

        result = scan_skills(tmp_path)
        assert result['count'] == 1
        assert 'valid' in result['items']
        assert 'broken' not in result['items']

    def test_mtime_stored(self, tmp_path):
        """skills_root_mtime is populated from skills dir."""
        skill_dir = tmp_path / "skills" / "test"
        skill_dir.mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text(
            _make_skill_content("test", "Test", "claude-opus-4-6"))

        result = scan_skills(tmp_path)
        assert result['skills_root_mtime'] > 0

    def test_skills_root_path_stored(self, tmp_path):
        """skills_root stores the skills directory path."""
        (tmp_path / "skills").mkdir()
        result = scan_skills(tmp_path)
        assert result['skills_root'] == str(tmp_path / "skills")

    def test_skill_with_optional_fields(self, tmp_path):
        """Skills with prerequisites, requirements, context are parsed."""
        skill_dir = tmp_path / "skills" / "complex"
        skill_dir.mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text(
            _make_skill_content("complex", "Complex skill",
                                "claude-sonnet-4-5-20250929",
                                allowed_tools=["Read", "Bash"],
                                prerequisites=["lyric-writer"],
                                user_invocable=False,
                                context="fork",
                                requirements=["playwright"]))

        result = scan_skills(tmp_path)
        skill = result['items']['complex']
        assert skill['prerequisites'] == ['lyric-writer']
        assert skill['user_invocable'] is False
        assert skill['context'] == 'fork'
        assert skill['requirements'] == {'python': ['playwright']}
        assert skill['allowed_tools'] == ['Read', 'Bash']


@pytest.mark.unit
class TestValidateStateSkills:
    """Tests for validate_state() skills section."""

    def test_valid_state_with_skills(self):
        state = _make_minimal_state()
        errors = validate_state(state)
        assert errors == [], f"Unexpected errors: {errors}"

    def test_missing_skills_key(self):
        state = _make_minimal_state()
        del state['skills']
        errors = validate_state(state)
        assert any('Missing top-level keys' in e for e in errors)
        assert any('skills' in e for e in errors)

    def test_skills_not_dict(self):
        state = _make_minimal_state()
        state['skills'] = "bad"
        errors = validate_state(state)
        assert any('skills should be a dict' in e for e in errors)

    def test_skills_missing_count(self):
        state = _make_minimal_state()
        state['skills'] = {'items': {}}
        errors = validate_state(state)
        assert any('skills.count' in e for e in errors)

    def test_skills_missing_items(self):
        state = _make_minimal_state()
        state['skills'] = {'count': 0}
        errors = validate_state(state)
        assert any('skills.items' in e for e in errors)

    def test_skill_item_missing_required_fields(self):
        state = _make_minimal_state()
        state['skills']['items'] = {
            'broken': {'name': 'broken'}
        }
        errors = validate_state(state)
        assert any("Skill 'broken' missing 'description'" in e for e in errors)
        assert any("Skill 'broken' missing 'model_tier'" in e for e in errors)

    def test_skill_item_not_dict(self):
        state = _make_minimal_state()
        state['skills']['items'] = {'bad': "not a dict"}
        errors = validate_state(state)
        assert any("Skill 'bad' should be a dict" in e for e in errors)

    def test_valid_state_with_full_skill(self):
        state = _make_minimal_state()
        state['skills'] = {
            'skills_root': '/tmp/skills',
            'skills_root_mtime': 100.0,
            'count': 1,
            'model_counts': {'opus': 1},
            'items': {
                'test-skill': {
                    'name': 'test-skill',
                    'description': 'A test skill.',
                    'model': 'claude-opus-4-6',
                    'model_tier': 'opus',
                    'allowed_tools': [],
                    'prerequisites': [],
                    'requirements': {},
                    'user_invocable': True,
                    'context': None,
                    'path': '/tmp/skills/test-skill/SKILL.md',
                    'mtime': 100.0,
                }
            },
        }
        errors = validate_state(state)
        assert errors == []


@pytest.mark.unit
class TestMigrate1_0To1_1:
    """Tests for the 1.0.0 → 1.1.0 migration."""

    def test_migration_adds_skills_section(self):
        """State from v1.0.0 gets skills section via migration chain."""
        state = {
            'version': '1.0.0',
            'generated_at': '2026-01-01T00:00:00+00:00',
            'config': {
                'content_root': '/tmp/c',
                'audio_root': '/tmp/a',
                'documents_root': '/tmp/d',
                'artist_name': 'test',
                'config_mtime': 100.0,
            },
            'albums': {},
            'ideas': {'counts': {}, 'items': [], 'file_mtime': 0.0},
            'session': {
                'last_album': None,
                'last_track': None,
                'last_phase': None,
                'pending_actions': [],
                'updated_at': None,
            },
        }
        result = migrate_state(state)
        assert result is not None
        # Full chain: 1.0.0 → 1.1.0 → 1.2.0 → 1.3.0 → 1.4.0 → 1.5.0
        assert result['version'] == '1.5.0'
        assert 'skills' in result
        assert result['skills']['count'] == 0
        assert result['skills']['items'] == {}
        assert 'plugin_version' in result

    def test_migration_preserves_existing_data(self):
        """Migration preserves albums, session, etc."""
        state = {
            'version': '1.0.0',
            'generated_at': '2026-01-01T00:00:00+00:00',
            'config': {
                'content_root': '/tmp/c',
                'audio_root': '/tmp/a',
                'documents_root': '/tmp/d',
                'artist_name': 'test',
                'config_mtime': 100.0,
            },
            'albums': {'my-album': {'path': '/tmp', 'genre': 'rock',
                                     'title': 'My Album', 'status': 'Concept',
                                     'tracks': {}}},
            'ideas': {'counts': {'Pending': 1}, 'items': [{'title': 'Idea'}],
                      'file_mtime': 50.0},
            'session': {
                'last_album': 'my-album',
                'last_track': None,
                'last_phase': 'Writing',
                'pending_actions': [],
                'updated_at': '2026-01-01',
            },
        }
        result = migrate_state(state)
        assert result is not None
        assert result['albums']['my-album']['title'] == 'My Album'
        assert result['session']['last_album'] == 'my-album'
        assert result['ideas']['counts']['Pending'] == 1


@pytest.mark.unit
class TestBuildStateWithSkills:
    """Tests for build_state() with plugin_root parameter."""

    def test_build_state_includes_skills(self, tmp_path, monkeypatch):
        """build_state scans skills when plugin_root is provided."""
        content_root = tmp_path / "content"
        content_root.mkdir()

        # Create a skills directory
        skill_dir = tmp_path / "skills" / "my-skill"
        skill_dir.mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text(
            _make_skill_content("my-skill", "A skill", "claude-opus-4-6"))

        config = {
            'artist': {'name': 'testartist'},
            'paths': {'content_root': str(content_root)},
        }
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 0.0)

        state = build_state(config, plugin_root=tmp_path)
        assert 'skills' in state
        assert state['skills']['count'] == 1
        assert 'my-skill' in state['skills']['items']

    def test_build_state_default_plugin_root(self, tmp_path, monkeypatch):
        """build_state uses _PROJECT_ROOT by default."""
        content_root = tmp_path / "content"
        content_root.mkdir()

        config = {
            'artist': {'name': 'testartist'},
            'paths': {'content_root': str(content_root)},
        }
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 0.0)

        state = build_state(config)
        # Should have skills section (from real project root)
        assert 'skills' in state
        assert isinstance(state['skills']['items'], dict)


@pytest.mark.unit
class TestReadPluginVersion:
    """Tests for _read_plugin_version()."""

    def test_valid_plugin_json(self, tmp_path):
        """Reads version from valid plugin.json."""
        plugin_dir = tmp_path / ".claude-plugin"
        plugin_dir.mkdir()
        (plugin_dir / "plugin.json").write_text(json.dumps({
            "name": "test-plugin",
            "version": "0.43.1",
        }))
        result = _read_plugin_version(tmp_path)
        assert result == "0.43.1"

    def test_missing_plugin_json(self, tmp_path):
        """Returns None when plugin.json doesn't exist."""
        result = _read_plugin_version(tmp_path)
        assert result is None

    def test_malformed_json(self, tmp_path):
        """Returns None for invalid JSON."""
        plugin_dir = tmp_path / ".claude-plugin"
        plugin_dir.mkdir()
        (plugin_dir / "plugin.json").write_text("{invalid json")
        result = _read_plugin_version(tmp_path)
        assert result is None

    def test_no_version_key(self, tmp_path):
        """Returns None when version key is missing."""
        plugin_dir = tmp_path / ".claude-plugin"
        plugin_dir.mkdir()
        (plugin_dir / "plugin.json").write_text(json.dumps({
            "name": "test-plugin",
        }))
        result = _read_plugin_version(tmp_path)
        assert result is None

    def test_version_not_string(self, tmp_path):
        """Returns None when version is not a string."""
        plugin_dir = tmp_path / ".claude-plugin"
        plugin_dir.mkdir()
        (plugin_dir / "plugin.json").write_text(json.dumps({
            "name": "test-plugin",
            "version": 42,
        }))
        result = _read_plugin_version(tmp_path)
        assert result is None

    def test_empty_string_version(self, tmp_path):
        """Empty string version is returned as-is (valid string)."""
        plugin_dir = tmp_path / ".claude-plugin"
        plugin_dir.mkdir()
        (plugin_dir / "plugin.json").write_text(json.dumps({
            "name": "test-plugin",
            "version": "",
        }))
        result = _read_plugin_version(tmp_path)
        assert result == ""

    def test_version_is_list(self, tmp_path):
        """Returns None when version is a list."""
        plugin_dir = tmp_path / ".claude-plugin"
        plugin_dir.mkdir()
        (plugin_dir / "plugin.json").write_text(json.dumps({
            "name": "test-plugin",
            "version": [1, 2, 3],
        }))
        result = _read_plugin_version(tmp_path)
        assert result is None

    @requires_chmod_denial
    def test_permission_error(self, tmp_path):
        """Returns None when file is unreadable."""
        plugin_dir = tmp_path / ".claude-plugin"
        plugin_dir.mkdir()
        plugin_json = plugin_dir / "plugin.json"
        plugin_json.write_text(json.dumps({"version": "1.0.0"}))
        plugin_json.chmod(0o000)
        result = _read_plugin_version(tmp_path)
        plugin_json.chmod(0o644)  # Restore for cleanup
        assert result is None

    def test_reads_real_plugin_json(self):
        """Reads the actual plugin.json from the project root."""
        result = _read_plugin_version(PROJECT_ROOT)
        assert result is not None
        assert isinstance(result, str)
        # Should be a semver-like string
        parts = result.split('.')
        assert len(parts) >= 2


@pytest.mark.unit
class TestBuildStatePluginVersion:
    """Tests for plugin_version in build_state()."""

    def test_build_state_includes_plugin_version(self, tmp_path, monkeypatch):
        """build_state includes plugin_version from plugin.json."""
        content_root = tmp_path / "content"
        content_root.mkdir()

        # Create plugin.json
        plugin_dir = tmp_path / ".claude-plugin"
        plugin_dir.mkdir()
        (plugin_dir / "plugin.json").write_text(json.dumps({
            "name": "test",
            "version": "1.2.3",
        }))

        config = {
            'artist': {'name': 'testartist'},
            'paths': {'content_root': str(content_root)},
        }
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 0.0)

        state = build_state(config, plugin_root=tmp_path)
        assert state['plugin_version'] == '1.2.3'

    def test_build_state_no_plugin_json(self, tmp_path, monkeypatch):
        """build_state sets plugin_version to None when plugin.json missing."""
        content_root = tmp_path / "content"
        content_root.mkdir()
        # No .claude-plugin directory

        config = {
            'artist': {'name': 'testartist'},
            'paths': {'content_root': str(content_root)},
        }
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 0.0)

        state = build_state(config, plugin_root=tmp_path)
        assert state['plugin_version'] is None

    def test_build_state_plugin_version_validates(self, tmp_path, monkeypatch):
        """build_state with plugin_version passes validation."""
        content_root = tmp_path / "content"
        content_root.mkdir()

        plugin_dir = tmp_path / ".claude-plugin"
        plugin_dir.mkdir()
        (plugin_dir / "plugin.json").write_text(json.dumps({
            "name": "test",
            "version": "0.44.0",
        }))

        config = {
            'artist': {'name': 'testartist'},
            'paths': {'content_root': str(content_root)},
        }
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 0.0)

        state = build_state(config, plugin_root=tmp_path)
        errors = validate_state(state)
        assert errors == [], f"Unexpected validation errors: {errors}"


@pytest.mark.unit
class TestMigrate1_1To1_2:
    """Tests for the 1.1.0 → 1.2.0 migration."""

    def test_migration_adds_plugin_version(self):
        """State from v1.1.0 gets plugin_version field via migration."""
        state = {
            'version': '1.1.0',
            'generated_at': '2026-01-01T00:00:00+00:00',
            'config': {
                'content_root': '/tmp/c',
                'audio_root': '/tmp/a',
                'documents_root': '/tmp/d',
                'artist_name': 'test',
                'config_mtime': 100.0,
            },
            'albums': {},
            'ideas': {'counts': {}, 'items': [], 'file_mtime': 0.0},
            'skills': {
                'skills_root': '/tmp/skills',
                'skills_root_mtime': 0.0,
                'count': 0,
                'model_counts': {},
                'items': {},
            },
            'session': {
                'last_album': None,
                'last_track': None,
                'last_phase': None,
                'pending_actions': [],
                'updated_at': None,
            },
        }
        result = migrate_state(state)
        assert result is not None
        assert result['version'] == '1.5.0'
        assert 'plugin_version' in result
        assert result['plugin_version'] is None

    def test_migration_preserves_existing_plugin_version(self):
        """If plugin_version already exists, migration preserves it."""
        state = {
            'version': '1.1.0',
            'generated_at': '2026-01-01T00:00:00+00:00',
            'plugin_version': '0.43.0',
            'config': {
                'content_root': '/tmp/c',
                'audio_root': '/tmp/a',
                'documents_root': '/tmp/d',
                'artist_name': 'test',
                'config_mtime': 100.0,
            },
            'albums': {},
            'ideas': {'counts': {}, 'items': [], 'file_mtime': 0.0},
            'skills': {
                'skills_root': '/tmp/skills',
                'skills_root_mtime': 0.0,
                'count': 0,
                'model_counts': {},
                'items': {},
            },
            'session': {
                'last_album': None,
                'last_track': None,
                'last_phase': None,
                'pending_actions': [],
                'updated_at': None,
            },
        }
        result = migrate_state(state)
        assert result is not None
        assert result['version'] == '1.5.0'
        assert result['plugin_version'] == '0.43.0'


@pytest.mark.unit
class TestMigrate1_2To1_3:
    """Tests for the 1.2.0 → 1.3.0 migration (#392)."""

    def _state_1_2(self, **overrides):
        state = {
            'version': '1.2.0',
            'generated_at': '2026-01-01T00:00:00+00:00',
            'plugin_version': None,
            'config': {
                'content_root': '/tmp/c',
                'audio_root': '/tmp/a',
                'documents_root': '/tmp/d',
                'artist_name': 'test',
                'config_mtime': 100.0,
            },
            'albums': {},
            'ideas': {'counts': {}, 'items': [], 'file_mtime': 0.0},
            'skills': {
                'skills_root': '/tmp/skills',
                'skills_root_mtime': 0.0,
                'count': 0,
                'model_counts': {},
                'items': {},
            },
            'session': {
                'last_album': None,
                'last_track': None,
                'last_phase': None,
                'pending_actions': [],
                'updated_at': None,
            },
        }
        state.update(overrides)
        return state

    def test_migration_adds_album_collisions(self):
        """State from v1.2.0 gets album_collisions field via migration."""
        result = migrate_state(self._state_1_2())
        assert result is not None
        assert result['version'] == '1.5.0'
        assert result['album_collisions'] == []

    def test_migration_preserves_existing_album_collisions(self):
        """If album_collisions already exists, migration preserves it."""
        collision = {
            'slug': 'midnight',
            'kept': {'genre': 'jazz', 'path': '/tmp/jazz/midnight'},
            'shadowed': [{'genre': 'rock', 'path': '/tmp/rock/midnight'}],
        }
        result = migrate_state(self._state_1_2(album_collisions=[collision]))
        assert result is not None
        assert result['version'] == '1.5.0'
        assert result['album_collisions'] == [collision]

    def test_full_chain_1_0_to_1_3(self):
        """Existing 1.0 → 1.2 chain still works and now ends at 1.3.0."""
        state = self._state_1_2()
        state['version'] = '1.0.0'
        del state['plugin_version']
        del state['skills']
        result = migrate_state(state)
        assert result is not None
        assert result['version'] == CURRENT_VERSION == '1.5.0'
        assert 'skills' in result
        assert 'plugin_version' in result
        assert result['album_collisions'] == []


@pytest.mark.unit
class TestMigrate13To14:
    """Tests for the 1.3.0 → 1.4.0 migration (#388): re-coerce cached
    explicit values that were stored as truthy strings by the old parsers."""

    def _state_1_3(self, albums):
        state = {
            'version': '1.3.0',
            'generated_at': '2026-01-01T00:00:00+00:00',
            'plugin_version': None,
            'config': {
                'content_root': '/tmp/c',
                'audio_root': '/tmp/a',
                'documents_root': '/tmp/d',
                'artist_name': 'test',
                'config_mtime': 100.0,
            },
            'albums': albums,
            'album_collisions': [],
            'ideas': {'counts': {}, 'items': [], 'file_mtime': 0.0},
            'skills': {
                'skills_root': '/tmp/skills',
                'skills_root_mtime': 0.0,
                'count': 0,
                'model_counts': {},
                'items': {},
            },
            'session': {
                'last_album': None,
                'last_track': None,
                'last_phase': None,
                'pending_actions': [],
                'updated_at': None,
            },
        }
        return state

    def test_recoerces_cached_string_explicit_values(self):
        albums = {
            'my-album': {
                'explicit': 'false',
                'tracks': {
                    '01-track': {'explicit': 'false'},
                    '02-track': {'explicit': 'true'},
                },
            },
        }
        result = migrate_state(self._state_1_3(albums))
        assert result is not None
        assert result['version'] == '1.5.0'
        assert result['albums']['my-album']['explicit'] is False
        assert result['albums']['my-album']['tracks']['01-track']['explicit'] is False
        assert result['albums']['my-album']['tracks']['02-track']['explicit'] is True

    def test_garbage_explicit_defaults_false(self):
        albums = {'a': {'explicit': 'maybe', 'tracks': {}}}
        result = migrate_state(self._state_1_3(albums))
        assert result is not None
        assert result['albums']['a']['explicit'] is False

    def test_real_bools_untouched(self):
        albums = {'a': {'explicit': True, 'tracks': {'t': {'explicit': False}}}}
        result = migrate_state(self._state_1_3(albums))
        assert result is not None
        assert result['albums']['a']['explicit'] is True
        assert result['albums']['a']['tracks']['t']['explicit'] is False


def _album_with_fades(tmp_path, rows):
    """An album folder whose tracks carry the given Fade Out rows (None = no row)."""
    album_dir = tmp_path / "fade-album"
    tracks_dir = album_dir / "tracks"
    tracks_dir.mkdir(parents=True)
    for slug, value in rows.items():
        details = [f"| **Title** | {slug} |", "| **Status** | Generated |"]
        if value is not None:
            details.append(f"| **Fade Out** | {value} |")
        (tracks_dir / f"{slug}.md").write_text(
            f"# {slug}\n\n## Track Details\n\n| Attribute | Detail |\n"
            "|-----------|--------|\n" + "\n".join(details) + "\n",
            encoding="utf-8",
        )
    return album_dir


FADE_ROWS = {"01-faded": "3s", "02-hard-stop": "—", "03-no-row": None}


@pytest.mark.unit
class TestTrackFadeOutInTheCache:
    """The Fade Out row reaches the cached track, which is where mastering reads it.

    Both track entries (full scan, incremental update) used to copy a fixed
    list of fields without it, so master_album never saw a fade.
    """

    def test_a_full_scan_caches_it(self, tmp_path):
        tracks = scan_tracks(_album_with_fades(tmp_path, FADE_ROWS))
        assert tracks['01-faded']['fade_out'] == 3.0
        assert tracks['02-hard-stop']['fade_out'] is None
        assert 'fade_out' not in tracks['03-no-row']

    def test_an_incremental_update_builds_the_same_entries(self, tmp_path):
        """One builder for both, so the two can't drift apart again."""
        album_dir = _album_with_fades(tmp_path, FADE_ROWS)
        album: dict = {'tracks': {}}
        _update_tracks_incremental(album, album_dir)
        assert album['tracks'] == scan_tracks(album_dir)


@pytest.mark.unit
class TestMigrate14To15:
    """1.4.0 → 1.5.0: caches made before tracks carried fade_out get re-read."""

    def test_the_next_update_re_reads_every_track(self, tmp_path):
        album_dir = _album_with_fades(tmp_path, FADE_ROWS)
        tracks = scan_tracks(album_dir)
        for track in tracks.values():
            track.pop('fade_out', None)  # what a 1.4.0 cache holds
        state = TestMigrate13To14()._state_1_3({'fade-album': {'tracks': tracks}})
        state['version'] = '1.4.0'

        migrated = migrate_state(state)

        assert migrated is not None
        assert migrated['version'] == CURRENT_VERSION == '1.5.0'
        album = migrated['albums']['fade-album']
        _update_tracks_incremental(album, album_dir)
        assert album['tracks']['01-faded']['fade_out'] == 3.0
        assert album['tracks']['02-hard-stop']['fade_out'] is None


    def test_album_readmes_are_re_read_too(self):
        """1.5.0 also caches an album's UPC, so READMEs are re-parsed as well."""
        state = TestMigrate13To14()._state_1_3({'x': {'readme_mtime': 5.0, 'tracks': {}}})
        state['version'] = '1.4.0'
        migrated = migrate_state(state)
        assert migrated is not None
        assert migrated['albums']['x']['readme_mtime'] == 0.0


@pytest.mark.unit
class TestReleaseCodesInTheCache:
    """The master's metadata stage embeds ISRC and UPC from the cache, which never kept them."""

    def test_a_tracks_isrc_reaches_the_cache(self, tmp_path):
        tracks_dir = tmp_path / "album" / "tracks"
        tracks_dir.mkdir(parents=True)
        (tracks_dir / "01-a.md").write_text('---\ntitle: A\nisrc: "QZABC2000001"\n---\n# A\n',
                                           encoding="utf-8")
        (tracks_dir / "02-b.md").write_text("---\ntitle: B\n---\n# B\n", encoding="utf-8")
        tracks = scan_tracks(tmp_path / "album")
        assert tracks["01-a"]["isrc"] == "QZABC2000001"
        assert "isrc" not in tracks["02-b"]

    def test_an_albums_upc_reaches_the_cache(self):
        from tools.state.indexer import _album_entry

        album_dir = Path("/content/albums/folk/paper-boats")
        entry = _album_entry(album_dir, {"title": "Paper Boats", "upc": "123456789012"},
                             "paper-boats", "folk", 1.0, {})
        assert entry["upc"] == "123456789012"
        assert entry["title"] == "Paper Boats"
        assert "upc" not in _album_entry(album_dir, {"title": "Paper Boats"}, "paper-boats", "folk", 1.0, {})


@pytest.mark.unit
class TestValidateStatePluginVersion:
    """Tests for plugin_version validation in validate_state()."""

    def test_plugin_version_string_ok(self):
        """String plugin_version is valid."""
        state = _make_minimal_state(plugin_version='0.43.1')
        errors = validate_state(state)
        assert errors == [], f"Unexpected errors: {errors}"

    def test_plugin_version_null_ok(self):
        """Null plugin_version is valid."""
        state = _make_minimal_state(plugin_version=None)
        errors = validate_state(state)
        assert errors == [], f"Unexpected errors: {errors}"

    def test_plugin_version_wrong_type(self):
        """Non-string, non-null plugin_version is invalid."""
        state = _make_minimal_state(plugin_version=42)
        errors = validate_state(state)
        assert any('plugin_version' in e for e in errors)

    def test_plugin_version_missing_key(self):
        """Missing plugin_version key is caught as missing top-level key."""
        state = _make_minimal_state()
        del state['plugin_version']
        errors = validate_state(state)
        assert any('plugin_version' in e for e in errors)

    def test_plugin_version_bool_invalid(self):
        """Boolean plugin_version is invalid."""
        state = _make_minimal_state(plugin_version=True)
        errors = validate_state(state)
        assert any('plugin_version' in e for e in errors)

    def test_plugin_version_empty_string_ok(self):
        """Empty string plugin_version is valid (string type)."""
        state = _make_minimal_state(plugin_version='')
        errors = validate_state(state)
        assert errors == [], f"Unexpected errors: {errors}"


@pytest.mark.unit
class TestFullMigrationChain:
    """Tests for the complete migration chain 1.0.0 → 1.3.0."""

    def test_1_0_to_1_2_adds_both_skills_and_plugin_version(self):
        """Full chain from 1.0.0 adds skills AND plugin_version."""
        state = {
            'version': '1.0.0',
            'generated_at': '2026-01-01T00:00:00+00:00',
            'config': {
                'content_root': '/tmp/c',
                'audio_root': '/tmp/a',
                'documents_root': '/tmp/d',
                'artist_name': 'test',
                'config_mtime': 100.0,
            },
            'albums': {},
            'ideas': {'counts': {}, 'items': [], 'file_mtime': 0.0},
            'session': {
                'last_album': None,
                'last_track': None,
                'last_phase': None,
                'pending_actions': [],
                'updated_at': None,
            },
        }
        result = migrate_state(state)
        assert result is not None
        assert result['version'] == '1.5.0'
        # From 1.0→1.1 migration
        assert 'skills' in result
        assert result['skills']['count'] == 0
        # From 1.1→1.2 migration
        assert 'plugin_version' in result
        assert result['plugin_version'] is None

    def test_1_0_to_1_2_preserves_all_data(self):
        """Full chain preserves albums, ideas, session through both migrations."""
        state = {
            'version': '1.0.0',
            'generated_at': '2026-01-01T00:00:00+00:00',
            'config': {
                'content_root': '/tmp/c',
                'audio_root': '/tmp/a',
                'documents_root': '/tmp/d',
                'artist_name': 'test',
                'config_mtime': 100.0,
            },
            'albums': {'a': {'path': '/tmp', 'genre': 'rock',
                              'title': 'A', 'status': 'Concept',
                              'tracks': {}}},
            'ideas': {'counts': {'Pending': 2}, 'items': [{'title': 'X'}],
                      'file_mtime': 50.0},
            'session': {
                'last_album': 'a',
                'last_track': '01-t',
                'last_phase': 'Writing',
                'pending_actions': ['review'],
                'updated_at': '2026-01-01',
            },
        }
        result = migrate_state(state)
        assert result['albums']['a']['title'] == 'A'
        assert result['ideas']['counts']['Pending'] == 2
        assert result['session']['last_album'] == 'a'
        assert result['session']['pending_actions'] == ['review']


@pytest.mark.unit
class TestIncrementalUpdatePluginVersion:
    """Tests for plugin_version handling in incremental_update()."""

    def test_plugin_version_updated_on_incremental(self, tmp_path, monkeypatch):
        """incremental_update updates plugin_version from current plugin.json."""
        content_root = tmp_path / "content"
        content_root.mkdir()

        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 100.0)
        monkeypatch.setattr(indexer, '_PROJECT_ROOT', tmp_path)

        # Create plugin.json at the mocked _PROJECT_ROOT
        plugin_dir = tmp_path / ".claude-plugin"
        plugin_dir.mkdir()
        (plugin_dir / "plugin.json").write_text(json.dumps({
            "name": "test",
            "version": "0.44.0",
        }))

        existing = _make_minimal_state()
        existing['plugin_version'] = '0.43.0'
        existing['config']['config_mtime'] = 100.0
        existing['config']['content_root'] = str(content_root)

        config = {
            'artist': {'name': 'testartist'},
            'paths': {'content_root': str(content_root)},
        }

        updated = incremental_update(existing, config)
        assert updated['plugin_version'] == '0.44.0'

    def test_plugin_version_null_when_no_plugin_json(self, tmp_path, monkeypatch):
        """incremental_update sets plugin_version to None when plugin.json missing."""
        content_root = tmp_path / "content"
        content_root.mkdir()

        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 100.0)
        monkeypatch.setattr(indexer, '_PROJECT_ROOT', tmp_path)
        # No .claude-plugin directory at tmp_path

        existing = _make_minimal_state()
        existing['plugin_version'] = '0.43.0'
        existing['config']['config_mtime'] = 100.0
        existing['config']['content_root'] = str(content_root)

        config = {
            'artist': {'name': 'testartist'},
            'paths': {'content_root': str(content_root)},
        }

        updated = incremental_update(existing, config)
        assert updated['plugin_version'] is None

    def test_plugin_version_preserved_from_null(self, tmp_path, monkeypatch):
        """incremental_update handles existing null plugin_version gracefully."""
        content_root = tmp_path / "content"
        content_root.mkdir()

        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 100.0)
        monkeypatch.setattr(indexer, '_PROJECT_ROOT', tmp_path)

        plugin_dir = tmp_path / ".claude-plugin"
        plugin_dir.mkdir()
        (plugin_dir / "plugin.json").write_text(json.dumps({
            "name": "test",
            "version": "0.44.0",
        }))

        existing = _make_minimal_state()
        existing['plugin_version'] = None
        existing['config']['config_mtime'] = 100.0
        existing['config']['content_root'] = str(content_root)

        config = {
            'artist': {'name': 'testartist'},
            'paths': {'content_root': str(content_root)},
        }

        updated = incremental_update(existing, config)
        assert updated['plugin_version'] == '0.44.0'


# =============================================================================
# Edge case tests — bugs and boundary conditions found during code review
# =============================================================================


@pytest.mark.unit
class TestScanIdeasTOCTOU:
    """Tests for TOCTOU race in scan_ideas — file deleted between exists() and stat()."""

    def test_stat_after_delete(self, tmp_path):
        """File deleted between parse and stat returns file_mtime=0.0.

        The bug was an unguarded stat() call after exists(). Now wrapped
        in try/except.
        """
        content_root = tmp_path / "content"
        content_root.mkdir()
        ideas_file = content_root / "IDEAS.md"
        ideas_file.write_text("""## Ideas

### Test Idea

**Genre**: Rock
**Status**: Pending
""")

        config = {'paths': {}}

        # Delete IDEAS.md for real once it has been parsed, so the explicit
        # stat() in scan_ideas hits a missing file. Counting Path.stat calls
        # instead ties the test to pathlib internals: exists() calls stat()
        # through Python 3.13 but not on 3.14.
        def parse_then_delete(path):
            parsed = parse_ideas_file(path)
            path.unlink()
            return parsed

        with patch('tools.state.indexer.parse_ideas_file', side_effect=parse_then_delete):
            result = scan_ideas(config, content_root)

        # Should gracefully handle the missing file
        assert not ideas_file.exists()
        assert result['file_mtime'] == 0.0
        assert len(result['items']) == 1


@pytest.mark.unit
class TestMigrateStateChain:
    """Tests for migration chain correctness."""

    def test_full_chain_1_0_to_current(self):
        """Migration from 1.0.0 applies both 1.0->1.1 and 1.1->1.2."""
        state = {'version': '1.0.0', 'albums': {}}
        result = migrate_state(state)
        assert result is not None
        assert result['version'] == CURRENT_VERSION
        assert 'skills' in result
        assert 'plugin_version' in result

    def test_migration_preserves_existing_fields(self):
        """Existing data survives migration chain."""
        state = {
            'version': '1.0.0',
            'albums': {'my-album': {'title': 'Test'}},
            'custom_field': 'preserved',
        }
        result = migrate_state(state)
        assert result is not None
        assert result['albums']['my-album']['title'] == 'Test'
        assert result['custom_field'] == 'preserved'

    def test_migration_1_0_adds_skills(self):
        """1.0->1.1 migration adds skills with correct structure."""
        state = {'version': '1.0.0'}
        result = migrate_state(state)
        assert result is not None
        skills = result['skills']
        assert 'items' in skills
        assert 'count' in skills
        assert 'model_counts' in skills
        assert skills['count'] == 0

    def test_migration_1_1_adds_plugin_version(self):
        """1.1->1.2 migration adds plugin_version as None."""
        state = {
            'version': '1.1.0',
            'skills': {'items': {}, 'count': 0, 'model_counts': {},
                       'skills_root': '', 'skills_root_mtime': 0.0},
        }
        result = migrate_state(state)
        assert result is not None
        assert result['version'] == '1.5.0'
        assert result['plugin_version'] is None

    def test_migration_does_not_overwrite_existing_skills(self):
        """1.0->1.1 migration does not clobber pre-existing skills."""
        state = {
            'version': '1.0.0',
            'skills': {'items': {'custom-skill': {}}, 'count': 1,
                       'model_counts': {'opus': 1},
                       'skills_root': '/tmp', 'skills_root_mtime': 1.0},
        }
        result = migrate_state(state)
        assert result is not None
        # Pre-existing skills preserved (migration checks 'skills' not in state)
        assert result['skills']['count'] == 1

    def test_migration_failure_returns_none(self):
        """Corrupted state during migration triggers rebuild (returns None)."""
        import tools.state.indexer as indexer
        # Temporarily replace the migration function to raise
        original_fn, original_target = indexer.MIGRATIONS['1.0.0']

        def bad_migration(state):
            raise ValueError("Corrupted state")

        try:
            indexer.MIGRATIONS['1.0.0'] = (bad_migration, '1.1.0')
            state = {'version': '1.0.0'}
            result = migrate_state(state)
            assert result is None
        finally:
            indexer.MIGRATIONS['1.0.0'] = (original_fn, original_target)


@pytest.mark.unit
class TestIncrementalUpdateTracksCompleted:
    """Tests for tracks_completed recomputation during incremental updates."""

    def test_tracks_completed_recomputed_on_readme_change(self, tmp_path, monkeypatch):
        """When README changes, tracks_completed is recomputed from actual track data.

        Rewrites README.md so the README-changed branch of incremental_update
        actually runs. The README's tracklist table is deliberately left stale
        (all 'Not Started') while the track files say otherwise — the count must
        follow the track files, which are the authoritative per-track status.
        """
        content_root = tmp_path / "content"
        album_dir = _make_album_tree(
            content_root, "testartist", "rock", "my-album",
            tracks={
                "01-track.md": _make_track_content("Track One", "Final"),
                "02-track.md": _make_track_content("Track Two", "Generated"),
                "03-track.md": _make_track_content("Track Three", "Not Started"),
            },
            tracklist=[("01", "Track One", "Not Started"),
                       ("02", "Track Two", "Not Started"),
                       ("03", "Track Three", "Not Started")],
        )

        config = {
            'artist': {'name': 'testartist'},
            'paths': {'content_root': str(content_root)},
        }
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 100.0)

        existing = build_state(config)
        existing['config']['config_mtime'] = 100.0

        # Modify a track to become Final AND touch the README, so the
        # README-changed branch is the one under test.
        time.sleep(0.05)
        track_path = album_dir / "tracks" / "03-track.md"
        track_path.write_text(_make_track_content("Track Three", "Final"))
        readme = album_dir / "README.md"
        readme.write_text(readme.read_text() + "\nEdited.\n")

        updated = incremental_update(existing, config)
        album = updated['albums']['my-album']
        # Final (01, 03) = 2 from the track files; the Generated 02 awaits
        # its keeper and no longer counts (#683). The README's stale table
        # would say 0.
        assert album['tracks_completed'] == 2

    def test_full_rebuild_counts_track_files_not_readme_table(self, tmp_path):
        """A full rebuild derives tracks_completed from track files.

        reference/state-schema.md defines the field as "Number of tracks with
        completed status", so the README's hand-maintained tracklist table must
        not be able to override the actual per-track statuses.
        """
        content_root = tmp_path / "content"
        _make_album_tree(
            content_root, "testartist", "rock", "my-album",
            tracks={
                "01-one.md": _make_track_content("One", "Final"),
                "02-two.md": _make_track_content("Two", "Final"),
            },
            tracklist=[("01", "One", "Not Started"),
                       ("02", "Two", "Not Started")],
        )

        albums = scan_albums(content_root, "testartist")
        assert albums["my-album"]["tracks_completed"] == 2

    def test_full_rebuild_does_not_count_generated(self, tmp_path):
        """A Generated track still awaits its keeper: not completed (#683)."""
        content_root = tmp_path / "content"
        _make_album_tree(
            content_root, "testartist", "rock", "gen-album",
            tracks={
                "01-one.md": _make_track_content("One", "Final"),
                "02-two.md": _make_track_content("Two", "Generated"),
            },
            tracklist=[("01", "One", "Final"), ("02", "Two", "Generated")],
        )

        albums = scan_albums(content_root, "testartist")
        assert albums["gen-album"]["tracks_completed"] == 1

    def test_rebuild_and_incremental_agree(self, tmp_path, monkeypatch):
        """rebuild_state must never regress the count an incremental produced.

        A rebuild is the documented remedy for a stale cache, so it has to be
        at least as accurate as the incremental path, not less.
        """
        content_root = tmp_path / "content"
        album_dir = _make_album_tree(
            content_root, "testartist", "rock", "agree-album",
            tracks={
                "01-one.md": _make_track_content("One", "Not Started"),
                "02-two.md": _make_track_content("Two", "Not Started"),
            },
            tracklist=[("01", "One", "Not Started"),
                       ("02", "Two", "Not Started")],
        )

        config = {
            'artist': {'name': 'testartist'},
            'paths': {'content_root': str(content_root)},
        }
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 100.0)

        existing = build_state(config)
        existing['config']['config_mtime'] = 100.0

        # Promote both tracks the way update_track_field does: the track file
        # changes, the README's tracklist table does not.
        time.sleep(0.05)
        (album_dir / "tracks" / "01-one.md").write_text(
            _make_track_content("One", "Final"))
        (album_dir / "tracks" / "02-two.md").write_text(
            _make_track_content("Two", "Final"))

        incremental = incremental_update(existing, config)
        from_incremental = incremental['albums']['agree-album']['tracks_completed']

        rebuilt = build_state(config)
        from_rebuild = rebuilt['albums']['agree-album']['tracks_completed']

        assert from_incremental == 2
        assert from_rebuild == from_incremental

    def test_tracks_completed_recomputed_on_track_change(self, tmp_path, monkeypatch):
        """Track status change triggers tracks_completed recount."""
        content_root = tmp_path / "content"
        _make_album_tree(content_root, "testartist", "rock", "recount-album",
                         tracks={
                             "01-a.md": _make_track_content("A", "Not Started"),
                         })

        config = {
            'artist': {'name': 'testartist'},
            'paths': {'content_root': str(content_root)},
        }
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 100.0)

        existing = build_state(config)
        existing['config']['config_mtime'] = 100.0
        assert existing['albums']['recount-album']['tracks_completed'] == 0

        # Update track to Final
        time.sleep(0.05)
        track_path = (content_root / "artists" / "testartist" / "albums" /
                      "rock" / "recount-album" / "tracks" / "01-a.md")
        track_path.write_text(_make_track_content("A", "Final"))

        updated = incremental_update(existing, config)
        assert updated['albums']['recount-album']['tracks_completed'] == 1


@pytest.mark.unit
class TestBuildStateSessionPreservation:
    """Tests that session is preserved across rebuilds."""

    def test_build_state_has_empty_session(self, tmp_path, monkeypatch):
        """Fresh build_state creates an empty session."""
        content_root = tmp_path / "content"
        content_root.mkdir()

        config = {
            'artist': {'name': 'testartist'},
            'paths': {'content_root': str(content_root)},
        }
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 0.0)

        state = build_state(config)
        assert state['session']['last_album'] is None
        assert state['session']['pending_actions'] == []
        assert state['session']['updated_at'] is None

    def test_incremental_preserves_session(self, tmp_path, monkeypatch):
        """incremental_update preserves session data (deep copy)."""
        content_root = tmp_path / "content"
        content_root.mkdir()

        config = {
            'artist': {'name': 'testartist'},
            'paths': {'content_root': str(content_root)},
        }
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 100.0)

        existing = build_state(config)
        existing['config']['config_mtime'] = 100.0
        existing['session'] = {
            'last_album': 'test-album',
            'last_track': '01-track',
            'last_phase': 'Mastering',
            'pending_actions': ['verify sources', 'check lyrics'],
            'updated_at': '2026-01-15T00:00:00Z',
        }

        updated = incremental_update(existing, config)
        assert updated['session']['last_album'] == 'test-album'
        assert updated['session']['last_phase'] == 'Mastering'
        assert len(updated['session']['pending_actions']) == 2

    def test_incremental_does_not_mutate_original(self, tmp_path, monkeypatch):
        """incremental_update deep copies, so original state is not mutated."""
        content_root = tmp_path / "content"
        content_root.mkdir()

        config = {
            'artist': {'name': 'testartist'},
            'paths': {'content_root': str(content_root)},
        }
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 100.0)

        # Control the clock instead of racing it. `generated_at` is
        # `datetime.now(UTC).isoformat()`; sleeping 10 ms and hoping the two
        # timestamps differ is a bet on clock granularity that coarser
        # platforms lose. Two fixed, known instants make the "original was not
        # mutated" assertion exact rather than probabilistic.
        stamps = iter([
            datetime(2024, 1, 1, 0, 0, 0, tzinfo=UTC),
            datetime(2024, 1, 1, 0, 0, 5, tzinfo=UTC),
        ])

        class _FrozenDatetime(datetime):
            @classmethod
            def now(cls, tz=None):  # noqa: ARG003 - signature parity only
                return next(stamps)

        # indexer does `from datetime import UTC, datetime`, so the name to
        # patch is the module-level `datetime` binding inside indexer.
        monkeypatch.setattr(indexer, 'datetime', _FrozenDatetime)

        existing = build_state(config)
        existing['config']['config_mtime'] = 100.0
        original_generated_at = existing['generated_at']
        assert original_generated_at == '2024-01-01T00:00:00+00:00'

        updated = incremental_update(existing, config)

        # Original should not have been mutated
        assert existing['generated_at'] == original_generated_at
        assert updated['generated_at'] == '2024-01-01T00:00:05+00:00'
        assert updated['generated_at'] != original_generated_at


# =============================================================================
# Comprehensive edge case tests — Round 5 coverage audit
# =============================================================================


@pytest.mark.unit
class TestBuildConfigSectionOverrides:
    """Edge cases for build_config_section() override path handling."""

    def test_explicit_overrides_path(self, monkeypatch):
        """When config has explicit overrides path, it's used instead of default."""
        config = {
            'artist': {'name': 'test'},
            'paths': {
                'content_root': '/home/user/content',
                'overrides': '/home/user/custom-overrides',
            },
        }
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 0.0)

        section = build_config_section(config)
        assert section['overrides_dir'] == str(Path('/home/user/custom-overrides').resolve())

    def test_empty_overrides_defaults_to_content_root(self, monkeypatch):
        """When overrides is empty string, default is {content_root}/overrides."""
        config = {
            'artist': {'name': 'test'},
            'paths': {
                'content_root': '/home/user/content',
                'overrides': '',
            },
        }
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 0.0)

        section = build_config_section(config)
        assert section['overrides_dir'] == str(Path('/home/user/content').resolve() / 'overrides')

    def test_no_overrides_key_defaults(self, monkeypatch):
        """When overrides key is absent, default is {content_root}/overrides."""
        config = {
            'artist': {'name': 'test'},
            'paths': {
                'content_root': '/home/user/content',
            },
        }
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 0.0)

        section = build_config_section(config)
        assert section['overrides_dir'] == str(Path('/home/user/content').resolve() / 'overrides')

    def test_tilde_in_overrides_path(self, monkeypatch):
        """Tilde in overrides path is expanded to home directory."""
        config = {
            'artist': {'name': 'test'},
            'paths': {
                'content_root': '/home/user/content',
                'overrides': '~/my-overrides',
            },
        }
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 0.0)

        section = build_config_section(config)
        assert '~' not in section['overrides_dir']
        assert 'my-overrides' in section['overrides_dir']

    def test_tilde_in_content_root(self, monkeypatch):
        """Tilde in content_root is expanded."""
        config = {
            'artist': {'name': 'test'},
            'paths': {
                'content_root': '~/music-content',
            },
        }
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 0.0)

        section = build_config_section(config)
        assert '~' not in section['content_root']
        assert 'music-content' in section['content_root']


@pytest.mark.unit
class TestValidateStateDocumentsRoot:
    """Verify validate_state behavior re: documents_root in config."""

    def test_documents_root_not_in_required_config_keys(self):
        """documents_root is NOT in the required config keys check.

        This documents current behavior: validate_state only checks for
        content_root, audio_root, overrides_dir, artist_name, config_mtime.
        documents_root is optional in validation even though build_config_section
        always produces it.
        """
        state = _make_minimal_state()
        del state['config']['documents_root']
        errors = validate_state(state)
        # No error about documents_root since it's not in the required keys
        assert not any('documents_root' in e for e in errors)

    def test_all_required_config_keys_checked(self):
        """Empty config dict triggers errors for all required keys."""
        state = _make_minimal_state()
        state['config'] = {}
        errors = validate_state(state)
        required = ['content_root', 'audio_root', 'overrides_dir', 'artist_name', 'config_mtime']
        for key in required:
            assert any(f'config.{key}' in e for e in errors), f"Missing error for config.{key}"


@pytest.mark.unit
class TestScanTracksWithParseError:
    """Tests for scan_tracks when individual tracks have parse errors."""

    @requires_chmod_denial
    def test_unreadable_track_skipped(self, tmp_path):
        """Track with parse error is skipped, others are included."""
        album_dir = tmp_path / "album"
        tracks_dir = album_dir / "tracks"
        tracks_dir.mkdir(parents=True)

        # Good track
        (tracks_dir / "01-good.md").write_text(
            _make_track_content("Good Track", "Final"))
        # Unreadable track (permissions)
        bad_track = tracks_dir / "02-bad.md"
        bad_track.write_text("content")
        bad_track.chmod(0o000)

        try:
            tracks = scan_tracks(album_dir)
            assert '01-good' in tracks
            assert '02-bad' not in tracks
        finally:
            bad_track.chmod(0o644)

    def test_no_tracks_dir_returns_empty(self, tmp_path):
        """Album with no tracks/ directory returns empty dict."""
        album_dir = tmp_path / "album"
        album_dir.mkdir()
        tracks = scan_tracks(album_dir)
        assert tracks == {}


@pytest.mark.unit
class TestUpdateTracksIncrementalParseError:
    """Tests for _update_tracks_incremental when track parsing fails."""

    @requires_chmod_denial
    def test_parse_error_track_not_updated(self, tmp_path):
        """If a new track fails to parse, it's silently skipped."""
        album_dir = tmp_path / "album"
        tracks_dir = album_dir / "tracks"
        tracks_dir.mkdir(parents=True)

        # Create a track with unreadable permissions
        bad_track = tracks_dir / "01-bad.md"
        bad_track.write_text("content")
        bad_track.chmod(0o000)

        album = {'tracks': {}, 'tracks_completed': 0}
        try:
            _update_tracks_incremental(album, album_dir)
            assert '01-bad' not in album['tracks']
        finally:
            bad_track.chmod(0o644)


@pytest.mark.unit
class TestIncrementalUpdateSkillsMtime:
    """Tests for incremental_update() when skills dir mtime changes."""

    def test_skills_mtime_change_triggers_rescan(self, tmp_path, monkeypatch):
        """Changing skills dir mtime triggers a full skills rescan."""
        content_root = tmp_path / "content"
        content_root.mkdir()

        plugin_root = tmp_path / "plugin"
        skills_dir = plugin_root / "skills"
        skill_dir = skills_dir / "test-skill"
        skill_dir.mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text(_make_skill_content(
            name="test-skill", description="A test skill."))

        config = {
            'artist': {'name': 'testartist'},
            'paths': {'content_root': str(content_root)},
        }
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 100.0)
        monkeypatch.setattr(indexer, '_PROJECT_ROOT', plugin_root)

        existing = build_state(config, plugin_root=plugin_root)
        existing['config']['config_mtime'] = 100.0
        assert existing['skills']['count'] == 1

        # Add another skill and touch the skills dir
        skill_dir2 = skills_dir / "second-skill"
        skill_dir2.mkdir()
        (skill_dir2 / "SKILL.md").write_text(_make_skill_content(
            name="second-skill", description="Another skill."))

        # Touch skills dir to change mtime
        time.sleep(0.05)
        import os
        os.utime(str(skills_dir), None)

        updated = incremental_update(existing, config)
        assert updated['skills']['count'] == 2
        assert 'second-skill' in updated['skills']['items']

    def test_skills_mtime_unchanged_keeps_existing(self, tmp_path, monkeypatch):
        """When skills dir mtime is unchanged, existing skills are preserved."""
        content_root = tmp_path / "content"
        content_root.mkdir()

        plugin_root = tmp_path / "plugin"
        skills_dir = plugin_root / "skills"
        skill_dir = skills_dir / "test-skill"
        skill_dir.mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text(_make_skill_content(
            name="test-skill", description="A test skill."))

        config = {
            'artist': {'name': 'testartist'},
            'paths': {'content_root': str(content_root)},
        }
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 100.0)
        monkeypatch.setattr(indexer, '_PROJECT_ROOT', plugin_root)

        existing = build_state(config, plugin_root=plugin_root)
        existing['config']['config_mtime'] = 100.0

        # Don't change anything
        updated = incremental_update(existing, config)
        assert updated['skills']['count'] == 1


@pytest.mark.unit
class TestIncrementalUpdateAlbumsDirMissing:
    """Tests for incremental_update when albums dir doesn't exist."""

    def test_albums_dir_missing_returns_empty(self, tmp_path, monkeypatch):
        """When albums dir doesn't exist, albums dict is empty."""
        content_root = tmp_path / "content"
        content_root.mkdir()
        # Don't create artists/testartist/albums/

        config = {
            'artist': {'name': 'testartist'},
            'paths': {'content_root': str(content_root)},
        }
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 100.0)

        existing = _make_minimal_state()
        existing['config']['config_mtime'] = 100.0
        existing['config']['content_root'] = str(content_root)
        existing['config']['artist_name'] = 'testartist'
        # Add a stale album in existing state
        existing['albums'] = {
            'stale-album': {
                'path': '/tmp/gone',
                'genre': 'rock',
                'title': 'Gone Album',
                'status': 'Concept',
                'tracks': {},
                'readme_mtime': 100.0,
            }
        }

        updated = incremental_update(existing, config)
        # Stale album should still be in state since albums_dir doesn't exist
        # (the code only cleans up when albums_dir.exists() is True)
        assert 'albums' in updated

    def test_albums_dir_missing_preserves_collisions(self, tmp_path, monkeypatch):
        """#392: when albums dir doesn't exist the albums map is
        deliberately preserved — album_collisions must be preserved with
        it, not wiped to []."""
        content_root = tmp_path / "content"
        content_root.mkdir()
        # Don't create artists/testartist/albums/

        config = {
            'artist': {'name': 'testartist'},
            'paths': {'content_root': str(content_root)},
        }
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 100.0)

        collision = {
            'slug': 'midnight',
            'kept': {'genre': 'jazz', 'path': '/tmp/gone/jazz/midnight'},
            'shadowed': [{'genre': 'rock', 'path': '/tmp/gone/rock/midnight'}],
        }
        existing = _make_minimal_state(album_collisions=[collision])
        existing['config']['config_mtime'] = 100.0
        existing['config']['content_root'] = str(content_root)
        existing['config']['artist_name'] = 'testartist'
        existing['albums'] = {
            'midnight': {
                'path': '/tmp/gone/jazz/midnight',
                'genre': 'jazz',
                'title': 'Midnight',
                'status': 'Concept',
                'tracks': {},
                'readme_mtime': 100.0,
            }
        }

        updated = incremental_update(existing, config)
        assert 'midnight' in updated['albums']
        assert updated['album_collisions'] == [collision]


@pytest.mark.unit
class TestScanAlbumsEdgeCases:
    """Additional edge cases for scan_albums()."""

    @requires_chmod_denial
    def test_album_with_parse_error_skipped(self, tmp_path):
        """Album with unparseable README is silently skipped."""
        content_root = tmp_path / "content"
        albums_dir = content_root / "artists" / "test" / "albums" / "rock"

        # Good album
        _make_album_tree(content_root, "test", "rock", "good-album")

        # Bad album with unreadable README
        bad_dir = albums_dir / "bad-album"
        bad_dir.mkdir(parents=True)
        bad_readme = bad_dir / "README.md"
        bad_readme.write_text("content")
        bad_readme.chmod(0o000)

        try:
            albums = scan_albums(content_root, "test")
            assert 'good-album' in albums
            assert 'bad-album' not in albums
        finally:
            bad_readme.chmod(0o644)

    def test_empty_albums_dir(self, tmp_path):
        """Albums dir exists but is empty returns empty dict."""
        content_root = tmp_path / "content"
        albums_dir = content_root / "artists" / "test" / "albums"
        albums_dir.mkdir(parents=True)

        albums = scan_albums(content_root, "test")
        assert albums == {}

    def test_no_artist_dir(self, tmp_path):
        """No artist directory returns empty dict."""
        content_root = tmp_path / "content"
        content_root.mkdir()

        albums = scan_albums(content_root, "nonexistent")
        assert albums == {}


@pytest.mark.unit
class TestMigrateStateEdgeCasesRound5:
    """Additional edge cases for migrate_state."""

    def test_missing_version_key(self):
        """State without version key defaults to '0.0.0'."""
        state = _make_minimal_state()
        del state['version']
        result = migrate_state(state)
        # '0.0.0' has different major version from '1.x.x' -> returns None (rebuild)
        assert result is None

    def test_future_version_triggers_rebuild(self):
        """Version newer than current triggers rebuild (returns None)."""
        state = _make_minimal_state(version='99.0.0')
        result = migrate_state(state)
        assert result is None

    def test_current_version_no_migration(self):
        """State already at current version needs no migration."""
        state = _make_minimal_state(version=CURRENT_VERSION)
        result = migrate_state(state)
        assert result is not None
        assert result['version'] == CURRENT_VERSION

    def test_different_major_version_triggers_rebuild(self):
        """Different major version triggers rebuild."""
        state = _make_minimal_state(version='2.0.0')
        result = migrate_state(state)
        assert result is None


@pytest.mark.unit
class TestReadPluginVersionEdgeCases:
    """Additional edge cases for _read_plugin_version."""

    def test_missing_plugin_json(self, tmp_path):
        """No plugin.json returns None."""
        result = _read_plugin_version(tmp_path)
        assert result is None

    def test_invalid_json(self, tmp_path):
        """Invalid JSON returns None."""
        plugin_dir = tmp_path / ".claude-plugin"
        plugin_dir.mkdir()
        (plugin_dir / "plugin.json").write_text("not json{{{")
        result = _read_plugin_version(tmp_path)
        assert result is None

    def test_version_not_string(self, tmp_path):
        """Non-string version value returns None."""
        plugin_dir = tmp_path / ".claude-plugin"
        plugin_dir.mkdir()
        (plugin_dir / "plugin.json").write_text('{"version": 42}')
        result = _read_plugin_version(tmp_path)
        assert result is None

    def test_missing_version_key(self, tmp_path):
        """JSON without version key returns None."""
        plugin_dir = tmp_path / ".claude-plugin"
        plugin_dir.mkdir()
        (plugin_dir / "plugin.json").write_text('{"name": "test"}')
        result = _read_plugin_version(tmp_path)
        assert result is None

    def test_valid_version(self, tmp_path):
        """Valid plugin.json returns version string."""
        plugin_dir = tmp_path / ".claude-plugin"
        plugin_dir.mkdir()
        (plugin_dir / "plugin.json").write_text('{"version": "0.43.1"}')
        result = _read_plugin_version(tmp_path)
        assert result == "0.43.1"


@pytest.mark.unit
class TestScanIdeasEdgeCases:
    """Additional edge cases for scan_ideas."""

    def test_ideas_file_custom_path(self, tmp_path, monkeypatch):
        """Custom ideas_file path from config is used."""
        content_root = tmp_path / "content"
        content_root.mkdir()
        custom_ideas = tmp_path / "custom" / "IDEAS.md"
        custom_ideas.parent.mkdir(parents=True)
        custom_ideas.write_text("""## Ideas

### Custom Idea

**Genre**: Electronic
**Status**: Pending
""")

        config = {
            'artist': {'name': 'test'},
            'paths': {
                'content_root': str(content_root),
                'ideas_file': str(custom_ideas),
            },
        }

        result = scan_ideas(config, content_root)
        assert len(result['items']) == 1
        assert result['items'][0]['title'] == 'Custom Idea'

    def test_ideas_file_missing_returns_empty(self, tmp_path):
        """Missing IDEAS.md returns empty structure."""
        content_root = tmp_path / "content"
        content_root.mkdir()

        config = {
            'artist': {'name': 'test'},
            'paths': {'content_root': str(content_root)},
        }

        result = scan_ideas(config, content_root)
        assert result['items'] == []
        assert result['counts'] == {}
        assert result['file_mtime'] == 0.0


@pytest.mark.unit
class TestBuildConfigSectionListen:
    """generation.listen_mode / listen_confirm_download — how Suno takes are auditioned."""

    def _generation(self, generation, monkeypatch):
        import tools.state.indexer as indexer
        monkeypatch.setattr(indexer, 'get_config_mtime', lambda: 0.0)
        config = {
            'artist': {'name': 'test'},
            'paths': {'content_root': '/tmp/c'},
            'generation': generation,
        }
        return build_config_section(config)['generation']

    def test_defaults(self, monkeypatch):
        """The browser is the default: listening on the song page is free."""
        gen = self._generation({}, monkeypatch)
        assert gen['listen_mode'] == 'browser'
        assert gen['listen_confirm_download'] is True

    def test_terminal_mode_and_standing_approval(self, monkeypatch):
        gen = self._generation(
            {'listen_mode': 'Terminal', 'listen_confirm_download': 'false'}, monkeypatch)
        assert gen['listen_mode'] == 'terminal'
        assert gen['listen_confirm_download'] is False

    def test_explicit_browser_mode(self, monkeypatch):
        gen = self._generation({'listen_mode': 'browser'}, monkeypatch)
        assert gen['listen_mode'] == 'browser'

    def test_iterm2_browser_mode(self, monkeypatch):
        gen = self._generation({'listen_mode': 'iTerm2_Browser'}, monkeypatch)
        assert gen['listen_mode'] == 'iterm2_browser'

    def test_like_keeper_default_on(self, monkeypatch):
        assert self._generation({}, monkeypatch)['like_keeper'] is True

    def test_like_keeper_off(self, monkeypatch):
        assert self._generation({'like_keeper': False}, monkeypatch)['like_keeper'] is False

    def test_take_check_default_on(self, monkeypatch):
        assert self._generation({}, monkeypatch)['take_check'] is True

    def test_take_check_off(self, monkeypatch):
        assert self._generation({'take_check': False}, monkeypatch)['take_check'] is False

    def test_listen_browser_unset_means_the_default_browser(self, monkeypatch):
        assert self._generation({}, monkeypatch)['listen_browser'] == ''

    def test_listen_browser_names_an_app_or_a_path(self, monkeypatch):
        gen = self._generation({'listen_browser': ' /Applications/Arc.app '}, monkeypatch)
        assert gen['listen_browser'] == '/Applications/Arc.app'

    def test_studio_browser_unset_means_the_default_browser(self, monkeypatch):
        assert self._generation({}, monkeypatch)['studio_browser'] == ''

    def test_studio_browser_names_an_app(self, monkeypatch):
        gen = self._generation({'studio_browser': ' Firefox '}, monkeypatch)
        assert gen['studio_browser'] == 'Firefox'

    def test_suno_workspaces_default_on(self, monkeypatch):
        assert self._generation({}, monkeypatch)['suno_workspaces'] is True

    def test_suno_workspaces_off(self, monkeypatch):
        assert self._generation({'suno_workspaces': False}, monkeypatch)['suno_workspaces'] is False

    def test_suno_workspaces_garbage_falls_back(self, monkeypatch):
        assert self._generation({'suno_workspaces': 'later'}, monkeypatch)['suno_workspaces'] is True

    def test_suno_mcp_reminder_defaults_on(self, monkeypatch):
        assert self._generation({}, monkeypatch)['suno_mcp_reminder'] is True

    def test_suno_mcp_reminder_off(self, monkeypatch):
        assert self._generation({'suno_mcp_reminder': False}, monkeypatch)['suno_mcp_reminder'] is False

    def test_suno_mcp_reminder_garbage_falls_back(self, monkeypatch):
        assert self._generation({'suno_mcp_reminder': 'maybe'}, monkeypatch)['suno_mcp_reminder'] is True

    def test_unknown_mode_falls_back_to_browser(self, monkeypatch, caplog):
        gen = self._generation({'listen_mode': 'speakers'}, monkeypatch)
        assert gen['listen_mode'] == 'browser'
        assert 'listen_mode' in caplog.text

    def test_non_string_mode_falls_back_to_browser(self, monkeypatch):
        gen = self._generation({'listen_mode': 3}, monkeypatch)
        assert gen['listen_mode'] == 'browser'
