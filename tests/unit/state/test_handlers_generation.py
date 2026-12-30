#!/usr/bin/env python3
"""Unit tests for handlers/generation.py — the Suno MCP bridge tools.

    get_generation_request(album, track)  — track file -> audio-create payload
    log_generation(album, track, ...)     — append takes to the Generation Log
    get_suno_import_plan(album, track)    — keeper clip id + import target paths

None of these tools talks to Suno, so every test runs against a temp track
file and a mock state cache. Follows the fixture style of
test_handlers_content.py.

Usage:
    python -m pytest tests/unit/state/test_handlers_generation.py -v
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import sys
import types
from pathlib import Path
from unittest.mock import MagicMock

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

SERVER_PATH = PROJECT_ROOT / "servers" / "bitwize-music-server" / "server.py"

# ---------------------------------------------------------------------------
# Mock MCP SDK if not installed (same pattern as test_handlers_content.py)
# ---------------------------------------------------------------------------

try:
    import mcp.server.fastmcp  # noqa: F401
except ImportError:

    class _FakeFastMCP:
        def __init__(self, name="", **kwargs):
            self.name = name
            self._tools = {}

        def tool(self):
            def decorator(fn):
                self._tools[fn.__name__] = fn
                return fn
            return decorator

        def run(self, transport="stdio"):
            pass

    mcp_mod = types.ModuleType("mcp")
    mcp_server_mod = types.ModuleType("mcp.server")
    mcp_fastmcp_mod = types.ModuleType("mcp.server.fastmcp")
    mcp_fastmcp_mod.FastMCP = _FakeFastMCP
    mcp_mod.server = mcp_server_mod
    mcp_server_mod.fastmcp = mcp_fastmcp_mod
    sys.modules["mcp"] = mcp_mod
    sys.modules["mcp.server"] = mcp_server_mod
    sys.modules["mcp.server.fastmcp"] = mcp_fastmcp_mod


def _import_server():
    spec = importlib.util.spec_from_file_location("state_server_generation", SERVER_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


server = _import_server()

from handlers import _shared as _shared_mod  # noqa: E402
from handlers import generation as _gen_mod  # noqa: E402


def _run(coro):
    return asyncio.run(coro)


class MockStateCache:
    def __init__(self, state):
        self._state = state

    def get_state(self):
        return self._state

    def get_state_ref(self):
        return self._state or {}


# ---------------------------------------------------------------------------
# Track file builder
# ---------------------------------------------------------------------------

DEFAULT_STYLE = (
    "Male baritone, gritty. Alternative rock, clean electric guitar, tight drums. "
    "Modern production."
)
DEFAULT_LYRICS = (
    "[Verse 1 - calm]\nNeon rain on the boulevard tonight\n\n"
    "[Chorus - big]\nHold the line\n\n[End]"
)
DEFAULT_SETTINGS = {
    "Model": "v6",
    "Variety": "Off",
    "Max Mode": "On",
    "Vocal Gender": "Male",
    "Duration": "Auto",
    "Weirdness": "50",
    "Style Influence": "50",
}
PLACEHOLDER_ROW = "| — | — | — | — | — | — |"
CLIP_A = "4ef71736-b95e-489b-b5ac-1a41badceb08"
CLIP_B = "6455b9ea-f786-4769-ac20-a2eb3eb49fee"
CLIP_C = "62ec929c-f72c-43ec-b70e-ed9ebf65cac4"


def _code(body):
    return "" if body is None else f"```\n{body}\n```\n"


def track_md(
    *,
    title="First Track",
    instrumental_fm="false",
    instrumental_table="No",
    style=DEFAULT_STYLE,
    exclude="choir, crowd vocals",
    lyrics=DEFAULT_LYRICS,
    settings=None,
    log_rows=(PLACEHOLDER_ROW,),
    suno_link="—",
    status="In Progress",
):
    """A realistic track file. ``settings=False`` drops the Generation Settings
    section; ``log_rows=None`` drops the Generation Log section entirely."""
    if settings is False:
        settings_block = ""
    else:
        rows = dict(DEFAULT_SETTINGS)
        rows.update(settings or {})
        table = "\n".join(f"| **{k}** | {v} |" for k, v in rows.items())
        settings_block = (
            "### Generation Settings\n\n| Setting | Value |\n|---------|-------|\n"
            f"{table}\n\n"
        )
    if log_rows is None:
        log_block = ""
    else:
        table = "\n".join(log_rows)
        log_block = (
            "## Generation Log\n\n"
            "Mark keepers with ✓ in the Rating column.\n\n"
            "| # | Date | Model | Result | Notes | Rating |\n"
            "|---|------|-------|--------|-------|--------|\n"
            f"{table}\n\n"
            "<!-- OPTIONAL: SoundCloud Waveform Art -->\n\n"
        )
    return (
        "---\n"
        f'title: "{title}"\n'
        "track_number: 1\n"
        f"instrumental: {instrumental_fm}\n"
        "explicit: false\n"
        'suno_url: ""\n'
        "---\n\n"
        f"# {title}\n\n"
        "## Track Details\n\n"
        "| Attribute | Detail |\n|-----------|--------|\n"
        "| **Track #** | 01 |\n"
        f"| **Title** | {title} |\n"
        f"| **Status** | {status} |\n"
        f"| **Suno Link** | {suno_link} |\n"
        "| **Stems** | No |\n"
        f"| **Instrumental** | {instrumental_table} |\n"
        "| **Explicit** | No |\n"
        "| **Sources Verified** | N/A |\n\n"
        "## Concept\n\nA test track.\n\n"
        "## Suno Inputs\n\n"
        f"### Style Box\n*Copy this into Suno's \"Style of Music\" field:*\n\n{_code(style)}\n"
        f"### Exclude Styles\n\n{_code(exclude)}\n"
        f"{settings_block}"
        f"### Lyrics Box\n\n{_code(lyrics)}\n"
        "## Streaming Lyrics\n\n```\nNeon rain on the boulevard tonight\n```\n\n"
        f"{log_block}"
        "## Waveform Art\n\n### ChatGPT Prompt\n\n```\nGenerate a wide cinematic image.\n```\n"
    )


@pytest.fixture
def album(tmp_path, monkeypatch):
    """One album with one track on disk + a mock cache. Returns a helper that
    (re)writes the track file and hands back its path."""
    album_dir = tmp_path / "content" / "album"
    tracks_dir = album_dir / "tracks"
    tracks_dir.mkdir(parents=True)
    track_path = tracks_dir / "01-first-track.md"
    track_path.write_text(track_md(), encoding="utf-8")

    state = {
        "config": {
            "content_root": str(tmp_path / "content"),
            "audio_root": str(tmp_path / "audio"),
            "artist_name": "testartist",
        },
        "albums": {
            "test-album": {
                "title": "Test Album",
                "genre": "electronic",
                "path": str(album_dir),
                "tracks": {
                    "01-first-track": {
                        "title": "First Track",
                        "status": "In Progress",
                        "path": str(track_path),
                    },
                    "02-no-path": {"title": "No Path", "status": "Not Started", "path": ""},
                },
            },
        },
    }
    monkeypatch.setattr(_shared_mod, "cache", MockStateCache(state))
    monkeypatch.setattr(_gen_mod, "write_state", MagicMock())

    def write(**kwargs):
        track_path.write_text(track_md(**kwargs), encoding="utf-8")
        return track_path

    write.path = track_path
    write.state = state
    write.audio_dir = tmp_path / "audio" / "artists" / "testartist" / "albums" / "electronic" / "test-album"
    return write


def _request(album_slug="test-album", track_slug="01-first-track"):
    return json.loads(_run(_gen_mod.get_generation_request(album_slug, track_slug)))


def _codes(result, severity=None):
    return [
        p["code"] for p in result["problems"]
        if severity is None or p["severity"] == severity
    ]


# ===========================================================================
# get_generation_request
# ===========================================================================


class TestGetGenerationRequest:
    def test_vocal_track_maps_every_setting(self, album):
        result = _request()
        assert result["found"] is True
        assert result["supported"] is True
        assert result["track_slug"] == "01-first-track"
        assert result["track_status"] == "In Progress"
        assert result["request"] == {
            "title": "First Track",
            "style": DEFAULT_STYLE,
            "lyrics": DEFAULT_LYRICS,
            "negative_style": "choir, crowd vocals",
            "model": "v6",
            "max_mode": True,
            "vocal_gender": "male",
            "controls": {"variety": 0, "weirdness": 0.5, "style_influence": 0.5},
        }
        # Variety is free for a Suno sign-in; the sliders and the two fields need the grant.
        assert result["needs_grant"] == [
            "controls.weirdness", "controls.style_influence", "negative_style", "vocal_gender",
        ]
        assert result["ignored"] == []
        assert result["problems"] == []

    def test_track_number_prefix_resolves(self, album):
        assert _request(track_slug="01")["track_slug"] == "01-first-track"

    @pytest.mark.parametrize("exclude", ["(none)", "[exclusions, if any]", "—", None])
    def test_no_exclusions_omits_negative_style(self, album, exclude):
        album(exclude=exclude)
        result = _request()
        assert "negative_style" not in result["request"]
        assert "negative_style" not in result["needs_grant"]

    def test_no_prefixed_exclusions_are_sent_bare_with_a_warning(self, album):
        """Tracks written before 0.102.0 list exclusions as 'no drums'. The field
        is already the negation, so 'no drums' there asks for the opposite."""
        album(exclude="no drums, No electric guitar,\nno autotune")
        result = _request()
        assert result["request"]["negative_style"] == "drums, electric guitar, autotune"
        assert "negative_style_no_prefix" in _codes(result, "warning")
        assert result["supported"] is True

    def test_bare_exclusions_raise_no_warning(self, album):
        result = _request()
        assert result["request"]["negative_style"] == "choir, crowd vocals"
        assert "negative_style_no_prefix" not in _codes(result)

    def test_only_a_leading_no_is_a_negation(self, album):
        """'no wave' is a genre, and 'no' inside a word is not a prefix."""
        album(exclude="no wave, nose flute, piano solo, no drums")
        assert _request()["request"]["negative_style"] == "no wave, nose flute, piano solo, drums"

    def test_instrumental_keeps_tag_lyrics_and_drops_vocal_gender(self, album):
        tags = "[Intro]\n\n[Main Theme]\n\n[Outro]\n\n[End]"
        album(instrumental_fm="true", instrumental_table="Yes", lyrics=tags)
        result = _request()
        assert result["supported"] is True
        assert result["request"]["instrumental"] is True
        assert result["request"]["lyrics"] == tags
        assert "vocal_gender" not in result["request"]

    def test_instrumental_without_lyrics_box_is_supported(self, album):
        album(instrumental_fm="true", instrumental_table="Yes", lyrics=None)
        result = _request()
        assert result["supported"] is True
        assert "lyrics" not in result["request"]

    def test_instrumental_mismatch_blocks(self, album):
        album(instrumental_fm="true", instrumental_table="No")
        result = _request()
        assert result["supported"] is False
        assert "instrumental_mismatch" in _codes(result, "blocking")

    def test_a_custom_model_goes_out_by_name_for_the_skill_to_find(self, album):
        # Suno's MCP takes custom_model_id in place of model (2026-11-30); the skill finds
        # the id with custom-models-list, as it finds a Voice's with voices-list.
        album(settings={"Model": "Custom: bitwize-house"})
        result = _request()
        assert result["supported"] is True
        assert result["custom_model"] == {"name": "bitwize-house"}
        assert "model" not in result["request"]
        # The request holds a placeholder where the id goes. Sent as it is, Suno refuses it (a
        # model that isn't the user's is a 404) and nothing is charged: a forgotten lookup can't
        # quietly generate on Suno's default model.
        assert result["request"]["custom_model_id"] == _gen_mod.CUSTOM_MODEL_ID_UNSET
        assert "custom-models-list" in _gen_mod.CUSTOM_MODEL_ID_UNSET
        assert not _codes(result, "blocking")

    def test_a_catalog_model_has_no_custom_model(self, album):
        album(settings={"Model": "v6.1"})
        result = _request()
        assert result["custom_model"] is None
        assert "custom_model_id" not in result["request"]

    def test_custom_with_no_name_is_not_a_model(self, album):
        album(settings={"Model": "Custom:"})
        result = _request()
        assert result["custom_model"] is None
        assert "model_unrecognized" in _codes(result, "blocking")

    @pytest.mark.parametrize("model", ["v6.1", "V6.1-Wild", "v6", "v6-wild", "v6-mini"])
    def test_every_catalog_model_goes_out_as_set(self, album, model):
        album(settings={"Model": model})
        result = _request()
        assert result["supported"] is True
        assert result["request"]["model"] == model.lower()

    @pytest.mark.parametrize("model", ["V5", "v6.2"])
    def test_unrecognized_model_blocks(self, album, model):
        album(settings={"Model": model})
        result = _request()
        assert result["supported"] is False
        assert "model_unrecognized" in _codes(result, "blocking")

    def test_missing_generation_settings_warns_and_uses_defaults(self, album):
        album(settings=False)
        result = _request()
        assert result["supported"] is True
        assert "generation_settings_missing" in _codes(result, "warning")
        for key in ("model", "max_mode", "vocal_gender", "duration"):
            assert key not in result["request"]
        # The plugin's rule is an engineered Style Box used as written, so Variety Off is
        # sent even then: omitted, Suno applies the model's own default (Normal on v6).
        assert result["request"]["controls"] == {"variety": 0}
        assert result["needs_grant"] == ["negative_style"]  # Exclude Styles is its own section

    @pytest.mark.parametrize(
        "cell,expected,warned",
        [("3:15", 195, False), ("0:10", 15, True), ("7:00", 360, True)],
    )
    def test_duration_is_seconds_clamped_to_api_range(self, album, cell, expected, warned):
        album(settings={"Duration": cell})
        result = _request()
        assert result["request"]["duration"] == expected
        assert ("duration_clamped" in _codes(result, "warning")) is warned

    @pytest.mark.parametrize("doc", [
        "templates/track.md", "skills/suno-engineer/SKILL.md",
    ])
    def test_docs_give_the_mcp_duration_range(self, doc):
        """The docs said 10 s–6:00, which is suno.com's slider; through the MCP
        server the range is this module's, and 0:10 goes as 0:15 (#683)."""
        text = (PROJECT_ROOT / doc).read_text(encoding="utf-8")
        lo, hi = _gen_mod._MIN_DURATION, _gen_mod._MAX_DURATION
        mcp_range = f"{lo // 60}:{lo % 60:02d}–{hi // 60}:{hi % 60:02d}"
        assert mcp_range in text
        assert "0:10–6:00" in text  # suno.com's slider, named as such
        assert "10 s–6:00" not in text

    def test_auto_duration_is_omitted(self, album):
        assert "duration" not in _request()["request"]

    def test_sliders_convert_to_fractions(self, album):
        album(settings={"Weirdness": "35", "Style Influence": "80"})
        assert _request()["request"]["controls"] == {
            "variety": 0, "weirdness": 0.35, "style_influence": 0.8,
        }

    def test_unset_and_bad_sliders(self, album):
        album(settings={"Weirdness": "—", "Style Influence": "loud"})
        result = _request()
        assert result["request"]["controls"] == {"variety": 0}
        assert result["needs_grant"] == ["negative_style", "vocal_gender"]
        assert "style_influence_unrecognized" in _codes(result, "warning")

    def test_slider_above_100_is_clamped(self, album):
        album(settings={"Weirdness": "150"})
        result = _request()
        assert result["request"]["controls"]["weirdness"] == 1.0
        assert "weirdness_clamped" in _codes(result, "warning")

    def test_max_mode_off_is_omitted(self, album):
        album(settings={"Max Mode": "Off"})
        assert "max_mode" not in _request()["request"]

    @pytest.mark.parametrize("cell,expected", [
        ("Off", 0), ("off", 0), ("0", 0), ("Exact", 0), ("Exact style", 0),
        ("Normal", 1), ("1", 1), ("High", 2), ("HIGH", 2), ("Extra", 3), ("Max", 4), ("4", 4),
    ])
    def test_variety_is_sent_as_suno_numbers_it(self, album, cell, expected):
        """controls.variety: 0 Off, 1 Normal, 2 High, 3 Extra, 4 Max."""
        album(settings={"Variety": cell})
        result = _request()
        assert result["request"]["controls"]["variety"] == expected
        assert result["ignored"] == []
        assert "variety_unrecognized" not in _codes(result)

    @pytest.mark.parametrize("cell", ["—", "", "-"])
    def test_unset_variety_is_sent_as_off(self, album, cell):
        album(settings={"Variety": cell})
        result = _request()
        assert result["request"]["controls"]["variety"] == 0
        assert "variety_unrecognized" not in _codes(result)

    @pytest.mark.parametrize("cell", ["Medium", "5", "lots"])
    def test_unrecognized_variety_warns_and_is_sent_as_off(self, album, cell):
        album(settings={"Variety": cell})
        result = _request()
        assert result["request"]["controls"]["variety"] == 0
        assert "variety_unrecognized" in _codes(result, "warning")

    def test_variety_needs_no_grant(self, album):
        album(settings={"Variety": "High", "Weirdness": "—", "Style Influence": "—"})
        result = _request()
        assert result["request"]["controls"] == {"variety": 2}
        assert not [key for key in result["needs_grant"] if key.startswith("controls")]

    def test_missing_style_blocks(self, album):
        album(style=None)
        result = _request()
        assert result["supported"] is False
        assert "style_missing" in _codes(result, "blocking")

    def test_template_style_blocks(self, album):
        album(style="[genre], [tempo/BPM], [mood], [vocal description], [instruments], [production notes]")
        assert "style_placeholder" in _codes(_request(), "blocking")

    def test_missing_lyrics_on_vocal_track_blocks(self, album):
        album(lyrics=None)
        assert "lyrics_missing" in _codes(_request(), "blocking")

    def test_template_lyrics_block(self, album):
        album(lyrics="[Verse 1 - calm reflective]\n[Lyrics here...]")
        assert "lyrics_placeholder" in _codes(_request(), "blocking")

    def test_the_older_placeholder_wording_blocks_too(self, album):
        """The gates treat `[Lyrics to be written]` as unwritten; so does the request."""
        album(lyrics="[Verse 1 - calm reflective]\n[Lyrics to be written]")
        assert "lyrics_placeholder" in _codes(_request(), "blocking")

    def test_a_half_filled_template_style_blocks(self, album):
        """One leftover template token would be sent to Suno as a style word."""
        album(style="synthwave, 118 BPM, [mood], [vocal description]")
        result = _request()
        assert "style_placeholder" in _codes(result, "blocking")
        assert "style" not in result["request"]

    def test_other_bracketed_text_in_a_style_is_sent(self, album):
        album(style="dream pop, 92 BPM, [soft female vocals]")
        result = _request()
        assert "style_placeholder" not in _codes(result)
        assert result["request"]["style"] == "dream pop, 92 BPM, [soft female vocals]"

    def test_over_long_fields_block(self, album):
        album(lyrics="la " * 2000, style="x" * 1001)
        codes = _codes(_request(), "blocking")
        assert "lyrics_too_long" in codes
        assert "style_too_long" in codes

    @pytest.mark.parametrize("extra, blocked", [(-1, False), (0, False), (1, True)])
    def test_the_title_limit_is_exact(self, album, extra, blocked):
        """A title one character past Suno's limit must not be sent and spend credits."""
        title = "t" * (_gen_mod._MAX_TITLE + extra)
        album.state["albums"]["test-album"]["tracks"]["01-first-track"]["title"] = title
        result = _request()
        assert result["request"]["title"] == title
        assert ("title_too_long" in _codes(result, "blocking")) is blocked
        assert result["supported"] is not blocked

    @pytest.mark.parametrize("extra, blocked", [(-1, False), (0, False), (1, True)])
    def test_the_lyrics_limit_is_exact(self, album, extra, blocked):
        lyrics = "l" * (_gen_mod._MAX_LYRICS + extra)
        album(lyrics=lyrics)
        result = _request()
        assert result["request"]["lyrics"] == lyrics
        assert ("lyrics_too_long" in _codes(result, "blocking")) is blocked
        assert result["supported"] is not blocked

    def test_spoken_word_leaves_a_custom_model_out(self, album):
        _write_with(album, spoken=True, lyrics="[Intro]\nWords.\n[End]",
                    settings={"Model": "Custom: bitwize-house"})
        result = _request()
        assert result["kind"] == "speech"
        assert result["custom_model"] is None
        assert any(i["setting"] == "Model" for i in result["ignored"])

    @pytest.mark.parametrize("extra, blocked", [(-1, False), (0, False), (1, True)])
    def test_the_spoken_script_limit_is_exact(self, album, extra, blocked):
        script = "s" * (_gen_mod._MAX_LYRICS + extra)
        _write_with(album, spoken=True, lyrics=f"[Intro]\n{script}\n[End]")
        result = _request()
        assert result["kind"] == "speech"
        assert result["request"]["script"] == script
        assert ("script_too_long" in _codes(result, "blocking")) is blocked
        assert result["supported"] is not blocked

    @pytest.mark.parametrize("extra, blocked", [(-1, False), (0, False), (1, True)])
    def test_the_exclude_styles_limit_is_exact(self, album, extra, blocked):
        negative = "n" * (_gen_mod._MAX_NEGATIVE_STYLE + extra)
        album(exclude=negative)
        result = _request()
        assert result["request"]["negative_style"] == negative
        assert ("negative_style_too_long" in _codes(result, "blocking")) is blocked
        assert result["supported"] is not blocked

    def test_unknown_album(self, album):
        result = _request(album_slug="nope")
        assert result["found"] is False

    def test_unknown_track(self, album):
        result = _request(track_slug="99-missing")
        assert result["found"] is False

    def test_track_without_path(self, album):
        result = _request(track_slug="02-no-path")
        assert result["found"] is False
        assert "path" in result["error"].lower()


# ===========================================================================
# log_generation
# ===========================================================================


def _log(clips, model="v6", notes="via MCP, 10 credits", track_slug="01-first-track"):
    return json.loads(_run(_gen_mod.log_generation(
        "test-album", track_slug, model, clips, notes,
    )))


def _two_clips():
    return [
        {"clip_id": CLIP_A, "status": "complete", "duration_s": 63.16},
        {"clip_id": CLIP_B, "status": "complete", "duration_s": 193.56},
    ]


@pytest.fixture
def fixed_today(monkeypatch):
    monkeypatch.setattr(_gen_mod, "_today", lambda: "2026-06-15")


class TestLogGeneration:
    def test_replaces_placeholder_row(self, album, fixed_today):
        result = _log(_two_clips())
        assert result["success"] is True
        text = album.path.read_text(encoding="utf-8")
        assert PLACEHOLDER_ROW not in text
        assert (
            f"| 1 | 2026-06-15 | v6 | [Listen](https://suno.com/song/{CLIP_A}) "
            "| 1:03, via MCP, 10 credits | — |\n"
            f"| 2 | 2026-06-15 | v6 | [Listen](https://suno.com/song/{CLIP_B}) "
            "| 3:14, via MCP, 10 credits | — |\n"
        ) in text

    def test_returns_rows_with_urls(self, album, fixed_today):
        result = _log(_two_clips())
        assert [r["row"] for r in result["rows"]] == [1, 2]
        assert result["rows"][0]["url"] == f"https://suno.com/song/{CLIP_A}"
        assert result["rows"][1]["clip_id"] == CLIP_B

    def test_appends_after_existing_rows_and_continues_numbering(self, album, fixed_today):
        existing = (
            "| 1 | 2026-02-12 | V5 | [Keeper](https://suno.com/s/4hZKwZySCc8Lc63Q) | first | ✓ |",
            "| 2 | 2026-02-12 | V5 | [Listen](https://suno.com/s/OLQGp22IPLbpsOdX) | dark | — |",
        )
        album(log_rows=existing)
        result = _log(_two_clips())
        assert [r["row"] for r in result["rows"]] == [3, 4]
        lines = album.path.read_text(encoding="utf-8").split("\n")
        start = lines.index(existing[0])
        assert lines[start + 1] == existing[1]
        assert lines[start + 2].startswith("| 3 | 2026-06-15 | v6 | [Listen](")
        assert lines[start + 3].startswith("| 4 | 2026-06-15 | v6 | [Listen](")
        assert lines[start + 4] == ""

    def test_leaves_the_rest_of_the_file_alone(self, album, fixed_today):
        before = album.path.read_text(encoding="utf-8")
        _log(_two_clips())
        after = album.path.read_text(encoding="utf-8")
        head, tail = before.split(PLACEHOLDER_ROW)
        assert after.startswith(head)
        assert after.endswith(tail)
        assert "| **Status** | In Progress |" in after

    def test_failed_clip_is_logged_as_failed(self, album, fixed_today):
        _log([{"clip_id": CLIP_A, "status": "error", "error": "moderation: lyrics rejected"}])
        text = album.path.read_text(encoding="utf-8")
        assert (
            "| 1 | 2026-06-15 | v6 | Failed "
            "| via MCP, 10 credits, error: moderation: lyrics rejected | — |"
        ) in text

    def test_notes_and_model_cannot_break_the_table(self, album, fixed_today):
        _log(
            [{"clip_id": CLIP_A, "status": "complete"}],
            model="v6 | wild", notes="via | MCP\nsecond line",
        )
        text = album.path.read_text(encoding="utf-8")
        assert (
            f"| 1 | 2026-06-15 | v6 / wild | [Listen](https://suno.com/song/{CLIP_A}) "
            "| via / MCP second line | — |"
        ) in text

    def test_empty_notes_leave_a_dash(self, album, fixed_today):
        _log([{"clip_id": CLIP_A, "status": "complete"}], notes="")
        assert "| — | — |\n" in album.path.read_text(encoding="utf-8")

    def test_uppercase_clip_id_is_normalized(self, album, fixed_today):
        result = _log([{"clip_id": CLIP_A.upper(), "status": "complete"}])
        assert result["rows"][0]["clip_id"] == CLIP_A

    @pytest.mark.parametrize("bad", ["", "not-a-uuid", "https://suno.com/song/x", "4ef71736"])
    def test_invalid_clip_id_is_rejected_before_writing(self, album, fixed_today, bad):
        before = album.path.read_text(encoding="utf-8")
        result = _log([{"clip_id": bad, "status": "complete"}])
        assert "error" in result
        assert album.path.read_text(encoding="utf-8") == before

    def test_no_clips_is_an_error(self, album):
        assert "error" in _log([])

    def test_missing_generation_log_section_is_an_error(self, album, fixed_today):
        album(log_rows=None)
        before = album.path.read_text(encoding="utf-8")
        result = _log(_two_clips())
        assert "Generation Log" in result["error"]
        assert album.path.read_text(encoding="utf-8") == before

    def test_section_without_a_table_gets_one(self, album, fixed_today):
        text = track_md().replace(
            "| # | Date | Model | Result | Notes | Rating |\n"
            "|---|------|-------|--------|-------|--------|\n"
            f"{PLACEHOLDER_ROW}\n\n",
            "",
        )
        album.path.write_text(text, encoding="utf-8")
        _log([{"clip_id": CLIP_A, "status": "complete"}])
        after = album.path.read_text(encoding="utf-8")
        assert (
            "| # | Date | Model | Result | Notes | Rating |\n"
            "|---|------|-------|--------|-------|--------|\n"
            f"| 1 | 2026-06-15 | v6 | [Listen](https://suno.com/song/{CLIP_A}) "
            "| via MCP, 10 credits | — |\n"
        ) in after
        assert after.index("| 1 | 2026-06-15") < after.index("## Waveform Art")

    def test_refreshes_the_cache_entry(self, album, fixed_today):
        _log(_two_clips())
        entry = album.state["albums"]["test-album"]["tracks"]["01-first-track"]
        assert entry["mtime"] == album.path.stat().st_mtime
        _gen_mod.write_state.assert_called_once_with(album.state)

    def test_unknown_track(self, album):
        assert _log(_two_clips(), track_slug="99-missing")["found"] is False

    def test_a_failed_write_is_reported_and_the_file_is_left_alone(self, album, fixed_today, monkeypatch):
        """The takes were paid for: a log row that could not be written must say so."""
        def fail(path, text):
            raise OSError("disk full")

        monkeypatch.setattr(_gen_mod, "atomic_write_text", fail)
        before = album.path.read_text(encoding="utf-8")
        entry = album.state["albums"]["test-album"]["tracks"]["01-first-track"]
        result = _log(_two_clips())
        assert result == {"error": "Cannot write track file: disk full"}
        assert album.path.read_text(encoding="utf-8") == before
        assert "mtime" not in entry
        _gen_mod.write_state.assert_not_called()

    def test_a_failed_cache_refresh_still_logs_the_takes(self, album, fixed_today):
        _gen_mod.write_state.side_effect = OSError("state.json is read-only")
        result = _log(_two_clips())
        assert result["success"] is True
        assert [r["row"] for r in result["rows"]] == [1, 2]
        assert f"[Listen](https://suno.com/song/{CLIP_B})" in album.path.read_text(encoding="utf-8")


# ===========================================================================
# parse_generation_log
# ===========================================================================


def _row(number, clip_id, rating="—", notes="via MCP"):
    return (
        f"| {number} | 2026-06-15 | v6 | [Listen](https://suno.com/song/{clip_id}) "
        f"| {notes} | {rating} |"
    )


LEGACY_KEEPER_ROW = (
    "| 1 | 2026-02-12 | V5 | [Keeper](https://suno.com/s/4hZKwZySCc8Lc63Q) | solo piano | ✓ |"
)


class TestParseGenerationLog:
    def test_rows_with_song_urls_carry_clip_ids(self):
        text = track_md(log_rows=(_row(1, CLIP_A, notes="1:03, via MCP"), _row(2, CLIP_B, "✓")))
        takes = _gen_mod.parse_generation_log(text)
        assert [(t["row"], t["clip_id"], t["approved"]) for t in takes] == [
            (1, CLIP_A, False), (2, CLIP_B, True),
        ]
        assert takes[0] == {
            "row": 1,
            "date": "2026-06-15",
            "model": "v6",
            "url": f"https://suno.com/song/{CLIP_A}",
            "clip_id": CLIP_A,
            "notes": "1:03, via MCP",
            "rating": "—",
            "approved": False,
            "duration_s": 63,
            "credits": None,
            "version": "",
            "version_of": None,
            "version_keeper": False,
        }

    def test_a_version_row_is_never_the_tracks_keeper(self):
        """An instrumental version of a take is kept beside the track, not as the track."""
        text = track_md(log_rows=(
            _row(1, CLIP_A, "✓"),
            _row(2, CLIP_B, "✓", notes="0:55, instrumental version of take 1, via MCP, 10 credits"),
            _row(3, CLIP_C, notes="0:55, Instrumental version of take 1, via MCP"),
        ))
        takes = _gen_mod.parse_generation_log(text)
        assert [(t["version"], t["version_of"], t["approved"], t["version_keeper"]) for t in takes] == [
            ("", None, True, False),
            ("instrumental", 1, False, True),
            ("instrumental", 1, False, False),
        ]
        assert _gen_mod.keeper_clip(text)[:2] == (CLIP_A, "generation_log")

    @pytest.mark.parametrize("notes", [
        "instrumental break is too long", "an instrumental version would be nice", "take 2, instrumental",
    ])
    def test_ordinary_notes_do_not_make_a_version(self, notes):
        take = _gen_mod.parse_generation_log(track_md(log_rows=(_row(1, CLIP_A, notes=notes),)))[0]
        assert take["version"] == "" and take["version_of"] is None

    @pytest.mark.parametrize("notes,duration_s,credits", [
        ("0:52, via MCP, 10 credits", 52, 10),
        ("3:14, edit of take 2 (day to tide), via MCP, 10 credits", 194, 10),
        ("12:05, long one", 725, None),
        ("via MCP, 20 credits", None, 20),
        ("1 credit", None, 1),
        ("wrong tempo, vocal too high", None, None),
        ("—", None, None),
    ])
    def test_length_and_cost_are_read_from_the_notes(self, notes, duration_s, credits):
        """log_generation writes "m:ss, ..., N credits"; older hand-written notes carry neither."""
        take = _gen_mod.parse_generation_log(track_md(log_rows=(_row(1, CLIP_A, notes=notes),)))[0]
        assert take["duration_s"] == duration_s
        assert take["credits"] == credits

    def test_legacy_share_links_have_no_clip_id(self):
        take = _gen_mod.parse_generation_log(track_md(log_rows=(LEGACY_KEEPER_ROW,)))[0]
        assert take["url"] == "https://suno.com/s/4hZKwZySCc8Lc63Q"
        assert take["clip_id"] is None
        assert take["approved"] is True

    def test_rows_without_a_link_are_kept(self):
        rows = (
            "| 1 | 2026-09-30 | v6 | Kept | user: legit awesome | ✓ |",
            "| 2 | 2026-06-15 | v6 | Failed | error: moderation | — |",
        )
        takes = _gen_mod.parse_generation_log(track_md(log_rows=rows))
        assert [(t["row"], t["url"], t["approved"]) for t in takes] == [
            (1, None, True), (2, None, False),
        ]

    def test_bare_url_in_the_result_cell(self):
        row = f"| 1 | 2026-06-15 | v6 | https://suno.com/song/{CLIP_A} | first | — |"
        assert _gen_mod.parse_generation_log(track_md(log_rows=(row,)))[0]["clip_id"] == CLIP_A

    def test_header_separator_and_placeholder_are_not_takes(self):
        assert _gen_mod.parse_generation_log(track_md()) == []

    def test_no_generation_log_section(self):
        assert _gen_mod.parse_generation_log(track_md(log_rows=None)) == []

    def test_older_five_column_table(self):
        text = (
            "# Old Track\n\n## Generation Log\n\n"
            "| # | Date | Result | Notes | Rating |\n|---|------|--------|-------|--------|\n"
            "| 1 | 2025-12-27 | [Listen](https://suno.com/s/Cae0VZjtvVTOrnBy) | First gen | ✓ |\n"
        )
        take = _gen_mod.parse_generation_log(text)[0]
        assert take["url"] == "https://suno.com/s/Cae0VZjtvVTOrnBy"
        assert take["model"] == ""
        assert take["notes"] == "First gen"
        assert take["approved"] is True


# ===========================================================================
# get_suno_import_plan
# ===========================================================================


def _plan(track_slug="01-first-track", version=""):
    return json.loads(_run(_gen_mod.get_suno_import_plan("test-album", track_slug, version)))


INSTRUMENTAL_NOTES = "0:55, instrumental version of take 1, via MCP, 10 credits"


class TestImportAVersion:
    def test_the_marked_instrumental_goes_to_the_versions_folder(self, album):
        album(suno_link=f"https://suno.com/song/{CLIP_A}", log_rows=(
            _row(1, CLIP_A, "✓"),
            _row(2, CLIP_B, notes=INSTRUMENTAL_NOTES),
            _row(3, CLIP_C, "✓", notes=INSTRUMENTAL_NOTES),
        ))
        plan = _plan(version="instrumental")
        assert plan["problems"] == []
        assert (plan["version"], plan["clip_id"], plan["take"]) == ("instrumental", CLIP_C, 3)
        assert plan["song_url"] == f"https://suno.com/song/{CLIP_C}"
        assert plan["wav"] == {
            "path": str(album.audio_dir / "versions" / "01-first-track-instrumental.wav"),
            "existing": None,
        }
        assert plan["stems"] is None

    def test_an_imported_version_is_reported(self, album):
        album(log_rows=(_row(1, CLIP_A, "✓"), _row(2, CLIP_B, "✓", notes=INSTRUMENTAL_NOTES)))
        target = album.audio_dir / "versions" / "01-first-track-instrumental.wav"
        target.parent.mkdir(parents=True)
        target.write_bytes(b"RIFF")
        assert _plan(version="instrumental")["wav"]["existing"] == str(target)

    def test_the_keeper_import_is_unchanged_by_version_rows(self, album):
        album(log_rows=(_row(1, CLIP_A, "✓"), _row(2, CLIP_B, "✓", notes=INSTRUMENTAL_NOTES)))
        plan = _plan()
        assert (plan["clip_id"], plan["version"], plan["problems"]) == (CLIP_A, "", [])
        assert plan["wav"]["path"] == str(album.audio_dir / "01-first-track.wav")
        assert plan["stems"]["files"]["vocals"].endswith("0 Lead Vocals.wav")

    def test_no_version_marked(self, album):
        album(log_rows=(
            _row(1, CLIP_A, "✓"), _row(2, CLIP_B, notes=INSTRUMENTAL_NOTES),
            _row(3, CLIP_C, notes=INSTRUMENTAL_NOTES),
        ))
        plan = _plan(version="instrumental")
        assert plan["clip_id"] is None
        assert _codes(plan, "blocking") == ["no_version_keeper"]
        assert "rows 2, 3" in plan["problems"][0]["detail"]

    def test_two_versions_marked(self, album):
        album(log_rows=(
            _row(1, CLIP_A, "✓"), _row(2, CLIP_B, "✓", notes=INSTRUMENTAL_NOTES),
            _row(3, CLIP_C, "✓", notes=INSTRUMENTAL_NOTES),
        ))
        assert _codes(_plan(version="instrumental"), "blocking") == ["version_keeper_ambiguous"]

    def test_no_version_made(self, album):
        album(log_rows=(_row(1, CLIP_A, "✓"),))
        assert _codes(_plan(version="instrumental"), "blocking") == ["no_version_takes"]

    @pytest.mark.parametrize("version", ["acappella", "karaoke"])
    def test_an_unknown_version(self, album, version):
        album(log_rows=(_row(1, CLIP_A, "✓"),))
        assert _codes(_plan(version=version), "blocking") == ["version_unknown"]

    def test_the_name_is_matched_loosely(self, album):
        album(log_rows=(_row(1, CLIP_A, "✓"), _row(2, CLIP_B, "✓", notes=INSTRUMENTAL_NOTES)))
        assert _plan(version=" Instrumental ")["clip_id"] == CLIP_B


class TestGetSunoImportPlan:
    def test_clip_id_comes_from_the_suno_link(self, album):
        album(suno_link=f"[Listen](https://suno.com/song/{CLIP_A})", status="Final")
        plan = _plan()
        assert plan["found"] is True
        assert plan["clip_id"] == CLIP_A
        assert plan["clip_source"] == "suno_link"
        assert plan["song_url"] == f"https://suno.com/song/{CLIP_A}"
        assert plan["problems"] == []
        assert plan["wav"] == {
            "path": str(album.audio_dir / "01-first-track.wav"),
            "existing": None,
        }
        stems_dir = album.audio_dir / "stems" / "01-first-track"
        assert plan["stems"]["dir"] == str(stems_dir)
        assert plan["stems"]["exists"] is False
        assert len(plan["stems"]["files"]) == 12
        assert plan["stems"]["files"]["vocals"] == str(stems_dir / "0 Lead Vocals.wav")
        assert plan["stems"]["files"]["fx"] == str(stems_dir / "9 FX.wav")

    def test_bare_url_suno_link(self, album):
        album(suno_link=f"https://suno.com/song/{CLIP_B}")
        assert _plan()["clip_id"] == CLIP_B

    def test_originals_directory_is_the_import_target_when_present(self, album):
        album(suno_link=f"https://suno.com/song/{CLIP_A}")
        (album.audio_dir / "originals").mkdir(parents=True)
        assert _plan()["wav"]["path"] == str(
            album.audio_dir / "originals" / "01-first-track.wav"
        )

    def test_an_already_imported_file_is_reported(self, album):
        album(suno_link=f"https://suno.com/song/{CLIP_A}")
        album.audio_dir.mkdir(parents=True)
        hand_named = album.audio_dir / "01 - First Track.wav"
        hand_named.write_bytes(b"RIFF")
        assert _plan()["wav"]["existing"] == str(hand_named)

    def test_falls_back_to_the_single_approved_take(self, album):
        album(log_rows=(_row(1, CLIP_A), _row(2, CLIP_B, "✓")))
        plan = _plan()
        assert plan["clip_id"] == CLIP_B
        assert plan["clip_source"] == "generation_log"
        assert plan["problems"] == []

    def test_two_approved_takes_and_no_link_is_ambiguous(self, album):
        album(log_rows=(_row(1, CLIP_A, "✓"), _row(2, CLIP_B, "✓")))
        plan = _plan()
        assert plan["clip_id"] is None
        assert _codes(plan, "blocking") == ["keeper_ambiguous"]

    def test_no_approved_take(self, album):
        album(log_rows=(_row(1, CLIP_A), _row(2, CLIP_B)))
        plan = _plan()
        assert plan["clip_id"] is None
        assert _codes(plan, "blocking") == ["no_keeper"]

    def test_legacy_share_link_carries_no_clip_id(self, album):
        album(suno_link="https://suno.com/s/4hZKwZySCc8Lc63Q", log_rows=(LEGACY_KEEPER_ROW,))
        plan = _plan()
        assert plan["clip_id"] is None
        assert plan["song_url"] == "https://suno.com/s/4hZKwZySCc8Lc63Q"
        assert _codes(plan, "blocking") == ["legacy_link"]

    def test_stem_filenames_route_to_the_right_mix_buckets(self, tmp_path):
        """The names written for Suno's 12 stems must land in the processing
        bucket discover_stems gives each instrument — 'fx' has no bucket of its
        own and belongs in 'other'."""
        from tools.mixing.mix_tracks import discover_stems

        for filename in _gen_mod.SUNO_STEM_FILENAMES.values():
            (tmp_path / filename).write_bytes(b"")
        routed = {bucket: Path(str(path)).name for bucket, path in discover_stems(tmp_path).items()}
        assert routed == {
            "vocals": "0 Lead Vocals.wav",
            "backing_vocals": "1 Backing Vocals.wav",
            "drums": "2 Drums.wav",
            "bass": "3 Bass.wav",
            "guitar": "4 Guitar.wav",
            "keyboard": "5 Keyboard.wav",
            "percussion": "6 Percussion.wav",
            "strings": "7 Strings.wav",
            "synth": "8 Synth.wav",
            "other": "9 FX.wav",
            "brass": "10 Brass.wav",
            "woodwinds": "11 Woodwinds.wav",
        }

    def test_audio_root_not_configured(self, album):
        album.state["config"]["audio_root"] = ""
        assert "error" in _plan()

    def test_unknown_track(self, album):
        assert _plan(track_slug="99-missing")["found"] is False


# ===========================================================================
# Album workspaces: get_album_workspace / set_album_workspace
# ===========================================================================

WORKSPACE_ID = "be7f57b5-0cef-4769-ab0e-44b4861bd895"
CLIP_C = "71af26e1-7ca6-486b-8511-a5a93ddc10df"

README_WITH_BLOCK = """---
title: "Test Album"
release_date: ""  # YYYY-MM-DD (fill in when releasing)
genres: ["electronic"]
suno_workspace:  # Suno workspace that holds this album's takes; /bitwize-music:generate fills it in
  id: ""
  name: ""
streaming:
  spotify: ""       # Fill in when released
---

# Test Album

## Album Details

| Attribute | Detail |
|-----------|--------|
| **Status** | In Progress |
"""

README_WITHOUT_BLOCK = """---
title: "Test Album"
release_date: ""  # YYYY-MM-DD (fill in when releasing)
genres: ["electronic"]
---

# Test Album
"""


def _workspace(album_slug="test-album"):
    return json.loads(_run(_gen_mod.get_album_workspace(album_slug)))


def _set(album_slug="test-album", workspace_id=WORKSPACE_ID, name="Test Album"):
    return json.loads(_run(_gen_mod.set_album_workspace(album_slug, workspace_id, name)))


def _readme(album, text=README_WITH_BLOCK):
    path = Path(album.state["albums"]["test-album"]["path"]) / "README.md"
    path.write_text(text, encoding="utf-8")
    return path


class TestGetAlbumWorkspace:
    def test_album_without_a_workspace(self, album):
        result = _workspace()
        assert result["found"] is True
        assert result["album_slug"] == "test-album"
        assert result["album_title"] == "Test Album"
        assert result["workspace"] is None
        assert result["suggested_name"] == "Test Album"
        assert result["clips"] == []
        assert result["batches"] == []
        assert result["enabled"] is True

    def test_album_with_a_workspace(self, album):
        album.state["albums"]["test-album"]["suno_workspace"] = {"id": WORKSPACE_ID, "name": "Test Album"}
        assert _workspace()["workspace"] == {"id": WORKSPACE_ID, "name": "Test Album"}

    def test_clips_come_from_every_generation_log(self, album):
        album(log_rows=(_row(1, CLIP_A), _row(2, CLIP_B, rating="✓"), LEGACY_KEEPER_ROW))
        second = album.path.parent / "02-second.md"
        second.write_text(track_md(title="Second", log_rows=(_row(1, CLIP_C),)), encoding="utf-8")
        album.state["albums"]["test-album"]["tracks"]["02-second"] = {
            "title": "Second", "status": "Generated", "path": str(second),
        }
        result = _workspace()
        assert result["clips"] == [
            {"track_slug": "01-first-track", "take": 1, "clip_id": CLIP_A, "keeper": False},
            {"track_slug": "01-first-track", "take": 2, "clip_id": CLIP_B, "keeper": True},
            {"track_slug": "02-second", "take": 1, "clip_id": CLIP_C, "keeper": False},
        ]
        assert result["batches"] == [[CLIP_A, CLIP_B, CLIP_C]]

    def test_batches_hold_at_most_fifty_clips(self, album, monkeypatch):
        """workspaces-update-clips takes 50 ids per call."""
        rows = tuple(_row(n, f"{n:08x}-0000-4000-8000-000000000000") for n in range(1, 121))
        album(log_rows=rows)
        batches = _workspace()["batches"]
        assert [len(b) for b in batches] == [50, 50, 20]
        assert batches[0][0] == "00000001-0000-4000-8000-000000000000"

    def test_placeholder_title_suggests_the_slug(self, album):
        album.state["albums"]["test-album"]["title"] = "[Album Title]"
        result = _workspace()
        assert result["album_title"] == "[Album Title]"
        assert result["suggested_name"] == "test-album"

    def test_config_switch(self, album):
        album.state["config"]["generation"] = {"suno_workspaces": False}
        assert _workspace()["enabled"] is False

    def test_unknown_album(self, album):
        assert _workspace("nope")["found"] is False


class TestSetAlbumWorkspace:
    def test_fills_the_template_block_and_keeps_comments(self, album):
        path = _readme(album)
        result = _set()
        assert result == {
            "updated": True, "path": str(path),
            "workspace": {"id": WORKSPACE_ID, "name": "Test Album"},
        }
        text = path.read_text(encoding="utf-8")
        assert f'  id: "{WORKSPACE_ID}"' in text
        assert '  name: "Test Album"' in text
        assert "# YYYY-MM-DD (fill in when releasing)" in text      # comments survive
        assert "# Suno workspace that holds this album's takes" in text
        assert "# Fill in when released" in text
        assert text.endswith("| **Status** | In Progress |\n")      # body untouched
        from tools.state.parsers import parse_album_readme
        assert parse_album_readme(path)["suno_workspace"] == {"id": WORKSPACE_ID, "name": "Test Album"}

    def test_adds_the_block_to_an_older_readme(self, album):
        path = _readme(album, README_WITHOUT_BLOCK)
        assert _set()["updated"] is True
        text = path.read_text(encoding="utf-8")
        assert text.startswith('---\ntitle: "Test Album"\n')
        assert "# YYYY-MM-DD (fill in when releasing)" in text
        assert "\nsuno_workspace:  # Suno workspace that holds this album's takes" in text
        assert f'\n  id: "{WORKSPACE_ID}"\n  name: "Test Album"\n---\n' in text
        from tools.state.parsers import parse_album_readme
        assert parse_album_readme(path)["suno_workspace"] == {"id": WORKSPACE_ID, "name": "Test Album"}

    def test_replaces_an_earlier_workspace(self, album):
        path = _readme(album)
        _set()
        other = "0f3c6c19-0c42-4d4f-9a37-7f5fd1bd2e01"
        assert _set(workspace_id=other, name="Renamed")["workspace"] == {"id": other, "name": "Renamed"}
        text = path.read_text(encoding="utf-8")
        assert text.count("suno_workspace:") == 1
        assert WORKSPACE_ID not in text
        assert f'  id: "{other}"' in text and '  name: "Renamed"' in text

    def test_name_with_quotes_cannot_break_the_frontmatter(self, album):
        path = _readme(album)
        assert _set(name='Say "Hi" \\ again')["updated"] is True
        from tools.state.parsers import parse_album_readme
        assert parse_album_readme(path)["suno_workspace"]["name"] == 'Say "Hi" \\ again'

    def test_refreshes_the_cache_entry(self, album):
        _readme(album)
        _set()
        assert album.state["albums"]["test-album"]["suno_workspace"] == {"id": WORKSPACE_ID, "name": "Test Album"}
        _gen_mod.write_state.assert_called_once()

    @pytest.mark.parametrize("bad", ["", "not-a-uuid", "be7f57b5-0cef-4769-ab0e", "../../etc"])
    def test_rejects_a_bad_workspace_id_before_writing(self, album, bad):
        path = _readme(album)
        before = path.read_text(encoding="utf-8")
        result = _set(workspace_id=bad)
        assert "error" in result
        assert path.read_text(encoding="utf-8") == before

    def test_name_is_required(self, album):
        _readme(album)
        assert "error" in _set(name="   ")

    def test_missing_readme_is_an_error(self, album):
        assert "README" in _set()["error"]

    def test_readme_without_frontmatter_is_an_error(self, album):
        _readme(album, "# Test Album\n\nNo frontmatter here.\n")
        assert "frontmatter" in _set()["error"].lower()

    def test_an_unreadable_readme_is_an_error(self, album):
        path = _readme(album)
        path.write_bytes(b"---\ntitle: \"Test \xff Album\"\n---\n")
        result = _set()
        assert result["error"].startswith(f"Cannot read {path}:")
        assert path.read_bytes() == b"---\ntitle: \"Test \xff Album\"\n---\n"
        assert "suno_workspace" not in album.state["albums"]["test-album"]
        _gen_mod.write_state.assert_not_called()

    @pytest.mark.parametrize("text, error", [
        ("# Test Album\n\nNo frontmatter here.\n", "has no YAML frontmatter"),
        # Already-broken YAML elsewhere in the frontmatter: the edit is refused, not written.
        ('---\ntitle: "Test Album\ngenres: [electronic\n---\n\n# Test Album\n',
         "The frontmatter would not parse after the change; nothing written"),
        # A second block later on would win when parsed, so the new id would not hold.
        ('---\nsuno_workspace:\n  id: ""\ntitle: "Test Album"\nsuno_workspace:\n  id: "old"\n---\n',
         "The frontmatter would not parse after the change; nothing written"),
    ], ids=["no-frontmatter", "invalid-yaml", "duplicate-block"])
    def test_a_readme_that_cannot_take_the_block_is_not_written(self, album, text, error):
        path = _readme(album, text)
        result = _set()
        assert error in result["error"]
        assert path.read_text(encoding="utf-8") == text
        assert "suno_workspace" not in album.state["albums"]["test-album"]
        _gen_mod.write_state.assert_not_called()

    def test_a_failed_write_is_reported_and_the_readme_is_left_alone(self, album, monkeypatch):
        def fail(path, text):
            raise OSError("disk full")

        monkeypatch.setattr(_gen_mod, "atomic_write_text", fail)
        path = _readme(album)
        result = _set()
        assert result == {"error": f"Cannot write {path}: disk full"}
        assert path.read_text(encoding="utf-8") == README_WITH_BLOCK
        assert "suno_workspace" not in album.state["albums"]["test-album"]
        _gen_mod.write_state.assert_not_called()

    def test_a_failed_cache_refresh_still_records_the_workspace(self, album):
        path = _readme(album)
        _gen_mod.write_state.side_effect = OSError("state.json is read-only")
        assert _set()["updated"] is True
        assert f'  id: "{WORKSPACE_ID}"' in path.read_text(encoding="utf-8")

    def test_unknown_album(self, album):
        assert _set("nope")["found"] is False


class TestWorkspaceInOtherTools:
    def test_generation_request_carries_the_workspace_id(self, album):
        album.state["albums"]["test-album"]["suno_workspace"] = {"id": WORKSPACE_ID, "name": "Test Album"}
        assert _request()["request"]["workspace_id"] == WORKSPACE_ID

    def test_generation_request_without_a_workspace(self, album):
        assert "workspace_id" not in _request()["request"]

    def test_import_plan_carries_the_workspace(self, album):
        album(suno_link=f"[Listen](https://suno.com/song/{CLIP_A})", status="Final")
        assert _plan()["workspace"] is None
        album.state["albums"]["test-album"]["suno_workspace"] = {"id": WORKSPACE_ID, "name": "Test Album"}
        assert _plan()["workspace"] == {"id": WORKSPACE_ID, "name": "Test Album"}


# ===========================================================================
# Covers, Voices and spoken word in get_generation_request
# ===========================================================================

SOURCE_CLIP = "71af26e1-7ca6-486b-8511-a5a93ddc10df"


def _setup_block(voice="[Saved Voice name, or —]", source="[Uploaded sample e.g. Splice / earlier Suno generation / — ]",
                 influence="[Slider setting — higher hews closer to the source; shown only when audio is uploaded]",
                 cover_of="[Original song, or the prior generation this reworks]"):
    return f"""

## Cover / Voice Setup

### Original Song Reference

| Attribute | Detail |
|-----------|--------|
| **Cover of** | {cover_of} |
| **Source audio** | {source} |
| **Audio Influence** | {influence} |

### Voice Selection

| Attribute | Detail |
|-----------|--------|
| **Voice** | {voice} |
| **Vocal identity** | [What it locks in] |
"""


def _write_with(album, block="", spoken=False, **kwargs):
    text = track_md(**kwargs) + block
    if spoken:
        assert "instrumental: " in text
        text = text.replace("explicit: ", "spoken: true\nexplicit: ", 1) if "explicit: " in text else text.replace(
            "---\n\n#", "spoken: true\n---\n\n#", 1)
    album.path.write_text(text, encoding="utf-8")


class TestPlainSong:
    def test_a_plain_track_is_a_song_for_audio_create(self, album):
        result = _request()
        assert (result["kind"], result["tool"]) == ("song", "audio-create")
        assert result["voice"] is None and result["cover"] is None

    def test_the_untouched_template_block_changes_nothing(self, album):
        _write_with(album, _setup_block())
        result = _request()
        assert (result["kind"], result["tool"]) == ("song", "audio-create")
        assert result["voice"] is None and result["cover"] is None
        assert result["problems"] == []
        assert "audio_influence" not in result["request"]["controls"]


class TestTheShippedTemplate:
    def test_its_untouched_block_makes_a_plain_song(self, album):
        """templates/track.md ships the Cover / Voice Setup block full of bracketed
        placeholders, one of which shows a suno.com address. None may read as set."""
        template = (PROJECT_ROOT / "templates" / "track.md").read_text(encoding="utf-8")
        block = template[
            template.index("## Cover / Voice Setup"):template.index("<!-- END COVER SECTIONS -->")
        ]
        assert "https://suno.com/song/" in block
        _write_with(album, "\n\n" + block)
        result = _request()
        assert (result["kind"], result["voice"], result["cover"]) == ("song", None, None)
        assert result["problems"] == [] and result["ignored"] == []
        assert "audio_influence" not in result["request"]["controls"]

    def test_its_frontmatter_does_not_mark_tracks_spoken(self):
        template = (PROJECT_ROOT / "templates" / "track.md").read_text(encoding="utf-8")
        assert "# spoken: true" in template
        assert _gen_mod._is_spoken(template) is False


class TestVoice:
    def test_a_named_voice_is_passed_on_for_the_skill_to_resolve(self, album):
        _write_with(album, _setup_block(voice="RTB", influence="75"))
        result = _request()
        assert result["voice"] == {"name": "RTB"}
        assert result["tool"] == "audio-create"
        assert result["request"]["controls"]["audio_influence"] == 0.75
        assert "controls.audio_influence" in result["needs_grant"]
        assert "voice_id" not in result["request"]          # the skill adds it after voices-list

    def test_a_voice_carries_its_own_gender(self, album):
        _write_with(album, _setup_block(voice="RTB"))
        result = _request()
        assert "vocal_gender" not in result["request"]
        assert {"setting": "Vocal Gender", "value": "Male"} == {
            k: v for k, v in result["ignored"][0].items() if k != "reason"}

    @pytest.mark.parametrize("cell,expected", [("0.8", 0.8), ("80%", 0.8), ("80", 0.8), ("1", 0.01), ("1.0", 1.0)])
    def test_audio_influence_as_a_fraction_or_a_percentage(self, album, cell, expected):
        _write_with(album, _setup_block(voice="RTB", influence=cell))
        assert _request()["request"]["controls"]["audio_influence"] == expected

    def test_audio_influence_without_a_voice_or_cover_is_not_sent(self, album):
        _write_with(album, _setup_block(influence="75"))
        result = _request()
        assert "audio_influence" not in result["request"]["controls"]
        assert [(i["setting"], i["value"]) for i in result["ignored"]] == [("Audio Influence", "75")]

    @pytest.mark.parametrize("cell", ["fairly high", "70-80%", "seventy"])
    def test_an_unreadable_audio_influence_is_left_to_suno(self, album, cell):
        _write_with(album, _setup_block(voice="RTB", influence=cell))
        result = _request()
        assert "audio_influence" not in result["request"]["controls"]
        assert "audio_influence_unrecognized" in _codes(result, "warning")
        assert result["supported"] is True

    def test_audio_influence_above_100_is_clamped(self, album):
        _write_with(album, _setup_block(voice="RTB", influence="150"))
        result = _request()
        assert result["request"]["controls"]["audio_influence"] == 1.0
        assert "audio_influence_clamped" in _codes(result, "warning")

    @pytest.mark.parametrize("cell", ["—", "-", "", "none", "[Saved Voice name, or —]"])
    def test_no_voice(self, album, cell):
        _write_with(album, _setup_block(voice=cell))
        assert _request()["voice"] is None

    def test_a_voice_cannot_sing_an_instrumental(self, album):
        _write_with(album, _setup_block(voice="RTB"), instrumental_fm="true", instrumental_table="Yes")
        result = _request()
        assert result["supported"] is False
        assert "voice_on_instrumental" in _codes(result, "blocking")


class TestCover:
    def test_a_suno_source_makes_it_a_cover(self, album):
        _write_with(album, _setup_block(source=f"[take 1](https://suno.com/song/{SOURCE_CLIP})", influence="70"))
        result = _request()
        assert (result["kind"], result["tool"]) == ("cover", "audio-covers-create")
        assert result["cover"] == {
            "source_clip_id": SOURCE_CLIP, "source_url": f"https://suno.com/song/{SOURCE_CLIP}",
        }
        request = result["request"]
        assert request["id"] == SOURCE_CLIP
        assert request["style"] == DEFAULT_STYLE and request["lyrics"] == DEFAULT_LYRICS
        assert request["controls"] == {
            "variety": 0, "weirdness": 0.5, "style_influence": 0.5, "audio_influence": 0.7,
        }
        # audio-covers-create takes neither of these.
        assert "vocal_gender" not in request and "instrumental" not in request
        assert [i["setting"] for i in result["ignored"]] == ["Vocal Gender"]

    def test_an_instrumental_cover_sends_no_lyrics(self, album):
        """audio-covers-create has no instrumental flag: no lyrics is what makes it one."""
        _write_with(album, _setup_block(source=f"https://suno.com/song/{SOURCE_CLIP}"),
                    instrumental_fm="true", instrumental_table="Yes", lyrics="[Intro]\n\n[End]")
        result = _request()
        assert result["supported"] is True
        assert "lyrics" not in result["request"] and "instrumental" not in result["request"]
        assert [i["setting"] for i in result["ignored"]] == ["Lyrics Box"]

    def test_a_vocal_cover_still_needs_lyrics(self, album):
        """Sent without lyrics a cover comes back instrumental, so a vocal track is stopped."""
        _write_with(album, _setup_block(source=f"https://suno.com/song/{SOURCE_CLIP}"), lyrics=None)
        result = _request()
        assert result["supported"] is False
        assert "lyrics_missing" in _codes(result, "blocking")

    def test_a_source_address_with_a_query_string(self, album):
        _write_with(album, _setup_block(source=f"https://suno.com/song/{SOURCE_CLIP}?sh=AbC123"))
        assert _request()["cover"] == {
            "source_clip_id": SOURCE_CLIP, "source_url": f"https://suno.com/song/{SOURCE_CLIP}",
        }

    def test_a_cover_in_a_voice(self, album):
        _write_with(album, _setup_block(voice="RTB", source=f"https://suno.com/song/{SOURCE_CLIP}"))
        result = _request()
        assert result["tool"] == "audio-covers-create" and result["voice"] == {"name": "RTB"}

    def test_a_share_link_source_has_no_clip_id(self, album):
        _write_with(album, _setup_block(source="https://suno.com/s/4hZKwZySCc8Lc63Q"))
        result = _request()
        assert result["supported"] is False
        assert "cover_source_no_clip_id" in _codes(result, "blocking")

    @pytest.mark.parametrize("source", [
        "https://www.suno.com/s/4hZKwZySCc8Lc63Q",
        "https://Suno.com/s/4hZKwZySCc8Lc63Q",
    ])
    def test_any_suno_share_link_gets_the_share_link_message(self, album, source):
        _write_with(album, _setup_block(source=source))
        assert "cover_source_no_clip_id" in _codes(_request(), "blocking")

    @pytest.mark.parametrize("source", [
        "https://notsuno.com/s/4hZKwZySCc8Lc63Q",
        "https://suno.com.evil.example/s/4hZKwZySCc8Lc63Q",
        "https://evil.example/s/4hZKwZySCc8Lc63Q?next=suno.com",
    ])
    def test_a_lookalike_address_is_not_taken_for_suno(self, album, source):
        """The host decides, not where "suno.com" appears in the text (CodeQL
        py/incomplete-url-substring-sanitization)."""
        _write_with(album, _setup_block(source=source))
        result = _request()
        assert "cover_source_not_on_suno" in _codes(result, "blocking")
        assert "cover_source_no_clip_id" not in _codes(result, "blocking")

    def test_a_described_source_stops_the_request(self, album):
        """A cover of audio that is not on Suno must not quietly become an original."""
        _write_with(album, _setup_block(source="Splice sample, uploaded by hand"))
        result = _request()
        assert (result["kind"], result["supported"], result["cover"]) == ("cover", False, None)
        assert "cover_source_not_on_suno" in _codes(result, "blocking")
        assert "id" not in result["request"]

    def test_cover_of_without_a_source_stops_the_request(self, album):
        _write_with(album, _setup_block(cover_of="Paper Boats, take 1"))
        result = _request()
        assert (result["kind"], result["supported"]) == ("cover", False)
        assert "cover_source_missing" in _codes(result, "blocking")


class TestSpokenWord:
    def test_a_spoken_track_goes_to_speech_create(self, album):
        _write_with(album, spoken=True, settings={"Duration": "1:00"})
        result = _request()
        assert (result["kind"], result["tool"]) == ("speech", "speech-create")
        request = result["request"]
        assert request["script"] == "Neon rain on the boulevard tonight\n\nHold the line"
        assert request["style"] == DEFAULT_STYLE
        assert request["title"] == "First Track"
        assert request["backing_music"] is False
        assert request["duration"] == 60
        assert request["vocal_gender"] == "male"
        assert request["negative_style"] == "choir, crowd vocals"
        for key in ("lyrics", "model", "max_mode", "controls", "instrumental"):
            assert key not in request
        assert [i["setting"] for i in result["ignored"]] == ["Model", "Max Mode", "Variety and sliders"]
        assert result["needs_grant"] == ["negative_style", "vocal_gender"]

    def test_backing_music(self, album):
        _write_with(album, spoken=True, settings={"Backing Music": "On"})
        assert _request()["request"]["backing_music"] is True

    def test_a_spoken_track_in_a_voice(self, album):
        _write_with(album, _setup_block(voice="RTB"), spoken=True)
        result = _request()
        assert result["tool"] == "speech-create" and result["voice"] == {"name": "RTB"}

    def test_spoken_and_instrumental_do_not_mix(self, album):
        _write_with(album, spoken=True, instrumental_fm="true", instrumental_table="Yes")
        assert "spoken_instrumental" in _codes(_request(), "blocking")

    def test_a_spoken_cover_is_refused(self, album):
        _write_with(album, _setup_block(source=f"https://suno.com/song/{SOURCE_CLIP}"), spoken=True)
        assert "spoken_cover" in _codes(_request(), "blocking")

    def test_a_script_keeps_its_paragraphs_and_drops_every_tag(self, album):
        _write_with(album, spoken=True, lyrics=(
            "[Intro - hushed]\n\nFirst line here\nSecond line [pause] here\n\n\n"
            "[Part two]\nThird line\n\n[End]"
        ))
        assert _request()["request"]["script"] == (
            "First line here\nSecond line here\n\nThird line"
        )

    def test_tags_alone_are_not_a_script(self, album):
        _write_with(album, spoken=True, lyrics="[Intro]\n\n[End]")
        result = _request()
        assert result["supported"] is False
        assert "script_empty" in _codes(result, "blocking")
        assert "script" not in result["request"]

    def test_a_spoken_track_without_settings_raises_no_warning(self, album):
        _write_with(album, spoken=True, settings=False)
        result = _request()
        assert result["problems"] == [] and result["ignored"] == []
        assert result["request"]["backing_music"] is False

    def test_a_voice_speaks_in_its_own_gender(self, album):
        _write_with(album, _setup_block(voice="RTB"), spoken=True)
        result = _request()
        assert "vocal_gender" not in result["request"]
        assert "Vocal Gender" in [i["setting"] for i in result["ignored"]]


MIDI_UPLOAD = "c2ef630a-a5e8-4bfa-b356-0fb0cb5acfac"


def _midi_request(upload_id=MIDI_UPLOAD):
    return json.loads(_run(_gen_mod.get_generation_request("test-album", "01", upload_id)))


class TestMidiScore:
    def test_an_instrumental_track_plays_the_score(self, album):
        album(instrumental_fm="true", instrumental_table="Yes", lyrics="[Intro]\n\n[End]")
        result = _midi_request()
        assert (result["kind"], result["tool"], result["supported"]) == ("midi", "audio-create", True)
        assert result["request"] == {
            "title": "First Track",
            "midi_upload_id": MIDI_UPLOAD,
            "description": "An instrumental that plays my melody, in this style: " + DEFAULT_STYLE,
            "instrumental": True,
            "model": "v6.1-wild",
        }
        assert result["needs_grant"] == []
        assert result["problems"] == []
        assert [i["setting"] for i in result["ignored"]] == [
            "Lyrics Box", "Exclude Styles", "Model", "Max Mode", "Variety and sliders",
        ]

    def test_a_vocal_track_gets_an_instrumental_sketch(self, album):
        """Suno takes no lyrics with a score, so the track's words wait for a cover."""
        result = _midi_request()
        assert result["supported"] is True
        assert result["request"]["instrumental"] is True
        assert "lyrics" not in result["request"] and "vocal_gender" not in result["request"]
        assert _codes(result) == ["midi_makes_a_sketch"]
        assert "Vocal Gender" in [i["setting"] for i in result["ignored"]]

    def test_a_sketch_needs_no_lyrics_yet(self, album):
        album(lyrics=None)
        assert _midi_request()["supported"] is True

    def test_a_track_already_on_v6_1_wild_has_no_model_to_ignore(self, album):
        album(settings={"Model": "v6.1-wild", "Max Mode": "Off", "Duration": "2:30"})
        settings = [i["setting"] for i in _midi_request()["ignored"]]
        assert "Model" not in settings and "Max Mode" not in settings
        assert "Duration" in settings

    def test_a_voice_waits_for_the_cover(self, album):
        _write_with(album, _setup_block(voice="RTB", influence="75"))
        result = _midi_request()
        assert result["voice"] is None
        assert {"Voice", "Audio Influence"} <= {i["setting"] for i in result["ignored"]}

    def test_a_score_and_a_cover_source_do_not_mix(self, album):
        _write_with(album, _setup_block(source=f"https://suno.com/song/{SOURCE_CLIP}"))
        result = _midi_request()
        assert result["supported"] is False
        assert "midi_and_cover" in _codes(result, "blocking")

    def test_a_spoken_track_plays_no_score(self, album):
        _write_with(album, spoken=True)
        assert "midi_spoken" in _codes(_midi_request(), "blocking")

    @pytest.mark.parametrize("upload_id", ["not an id", "x", "https://suno.com/song/abc"])
    def test_a_bad_upload_id(self, album, upload_id):
        result = _midi_request(upload_id)
        assert result["supported"] is False
        assert "midi_upload_id_invalid" in _codes(result, "blocking")

    def test_the_sketch_is_filed_in_the_album_workspace(self, album):
        album.state["albums"]["test-album"]["suno_workspace"] = {"id": "ws-1", "name": "Test"}
        assert _midi_request()["request"]["workspace_id"] == "ws-1"

    def test_a_blank_upload_id_is_an_ordinary_song(self, album):
        assert _midi_request("  ")["kind"] == "song"


# ===========================================================================
# Suno's own schema (#726)
# ===========================================================================


class TestSunosSchema:
    """The suno_contract fixture (tests/conftest.py) checks every request built here
    against Suno's input schemas. This is the proof that it sees them."""

    def test_the_request_is_checked_against_sunos_schema(self, album, suno_contract):
        assert _request()["supported"] is True
        assert suno_contract.checked == ["audio-create"]
