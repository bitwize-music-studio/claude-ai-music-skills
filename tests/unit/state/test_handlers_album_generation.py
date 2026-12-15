#!/usr/bin/env python3
"""Unit tests for handlers/album_generation.py and handlers/suno_midi.py.

    get_album_generation_plan(album)   — which tracks can be generated now, and the cost
    get_suno_midi_plan(album, track)   — the keeper clip to transcribe and where the .mid goes
    get_midi_score_plan(album, track)  — the MIDI file a track is to be made from

Usage:
    python -m pytest tests/unit/state/test_handlers_album_generation.py -v
"""

from __future__ import annotations

import json
import struct
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from tests.unit.state.test_handlers_generation import (  # noqa: F401  (album is a fixture)
    CLIP_A,
    CLIP_B,
    LEGACY_KEEPER_ROW,
    _row,
    _run,
    album,
    track_md,
)

from handlers import album_generation as _plan_mod  # noqa: E402
from handlers import suno_midi as _midi_mod  # noqa: E402

pytestmark = pytest.mark.unit

WORKSPACE_ID = "be7f57b5-0cef-4769-ab0e-44b4861bd895"


def _plan(album_slug="test-album"):
    return json.loads(_run(_plan_mod.get_album_generation_plan(album_slug)))


def _add(album, slug, title, status="In Progress", **track):  # noqa: F811
    path = album.path.parent / f"{slug}.md"
    path.write_text(track_md(title=title, status=status, **track), encoding="utf-8")
    album.state["albums"]["test-album"]["tracks"][slug] = {
        "title": title, "status": status, "path": str(path),
    }


@pytest.fixture
def batch(album, monkeypatch):  # noqa: F811
    """Five tracks: ready, ready with Max Mode off, gate-blocked, unsupported model, already generated."""
    tracks = album.state["albums"]["test-album"]["tracks"]
    del tracks["02-no-path"]
    _add(album, "02-second", "Second", settings={"Max Mode": "Off"})
    _add(album, "03-blocked", "Blocked")
    _add(album, "04-unknown", "Unknown", settings={"Model": "V5"})
    _add(album, "05-done", "Done", status="Generated", log_rows=(_row(1, CLIP_A), _row(2, CLIP_B)))

    def fake_gates(track, text, blocklist, max_lyric_words=800):
        if track.get("title") == "Blocked":
            return 2, 0, [
                {"gate": "Sources Verified", "status": "FAIL", "severity": "BLOCKING"},
                {"gate": "Homograph Check", "status": "FAIL", "severity": "BLOCKING"},
                {"gate": "Explicit Flag Set", "status": "PASS"},
            ]
        return 0, 0, []

    monkeypatch.setattr(_plan_mod, "_check_pre_gen_gates_for_track", fake_gates)
    monkeypatch.setattr(_plan_mod, "_load_artist_blocklist", lambda: [])
    return album


class TestGetAlbumGenerationPlan:
    def test_sorts_tracks_into_generate_blocked_and_skipped(self, batch):
        plan = _plan()
        assert plan["found"] is True
        assert plan["generate"] == ["01-first-track", "02-second"]
        assert plan["blocked"] == ["03-blocked", "04-unknown"]
        assert plan["skipped"] == ["05-done"]
        by_slug = {t["track_slug"]: t for t in plan["tracks"]}
        assert by_slug["01-first-track"] == {
            "track_slug": "01-first-track", "title": "First Track", "status": "In Progress",
            "action": "generate", "reason": "", "kind": "song", "custom_model": None,
            "max_mode": True, "credits": 20,
        }
        assert by_slug["03-blocked"]["kind"] == "" and by_slug["05-done"]["kind"] == ""

    def test_each_track_says_what_kind_of_request_it_makes(self, batch):
        """Covers and spoken tracks go to their own Suno tools and cost the same."""
        from tests.unit.state.test_handlers_generation import SOURCE_CLIP, _setup_block

        path = batch.path.parent / "06-cover.md"
        path.write_text(
            track_md(title="Cover", settings={"Max Mode": "Off"})
            + _setup_block(source=f"https://suno.com/song/{SOURCE_CLIP}"),
            encoding="utf-8",
        )
        batch.state["albums"]["test-album"]["tracks"]["06-cover"] = {
            "title": "Cover", "status": "In Progress", "path": str(path),
        }
        spoken = batch.path.parent / "07-spoken.md"
        spoken.write_text(
            track_md(title="Spoken").replace("explicit: ", "spoken: true\nexplicit: ", 1),
            encoding="utf-8",
        )
        batch.state["albums"]["test-album"]["tracks"]["07-spoken"] = {
            "title": "Spoken", "status": "In Progress", "path": str(spoken),
        }
        by_slug = {t["track_slug"]: t for t in _plan()["tracks"]}
        assert (by_slug["06-cover"]["kind"], by_slug["06-cover"]["credits"]) == ("cover", 10)
        # speech-create has no Max Mode, so the track's Max Mode: On costs nothing extra.
        assert (by_slug["07-spoken"]["kind"], by_slug["07-spoken"]["credits"]) == ("speech", 10)
        assert by_slug["07-spoken"]["max_mode"] is False
        assert by_slug["02-second"]["credits"] == 10
        assert by_slug["03-blocked"]["action"] == "blocked"
        assert by_slug["03-blocked"]["reason"] == "gates: Sources Verified, Homograph Check"
        assert by_slug["04-unknown"]["action"] == "blocked"
        assert "not recognized" in by_slug["04-unknown"]["reason"]
        assert by_slug["02-second"]["custom_model"] is None
        assert by_slug["05-done"]["action"] == "skip"
        assert by_slug["05-done"]["reason"] == "already has takes"

    def test_a_custom_model_track_is_generated_and_names_its_model(self, batch):
        _add(batch, "06-custom", "Custom", settings={"Model": "Custom: my-model"})
        entry = next(t for t in _plan()["tracks"] if t["track_slug"] == "06-custom")
        assert entry["action"] == "generate"
        assert entry["custom_model"] == "my-model"

    def test_totals(self, batch):
        plan = _plan()
        assert plan["calls"] == 2
        assert plan["takes"] == 4
        assert plan["estimated_credits"] == 30

    def test_final_track_without_a_log_is_skipped(self, batch):
        _add(batch, "06-final", "Final One", status="Final")
        entry = next(t for t in _plan()["tracks"] if t["track_slug"] == "06-final")
        assert (entry["action"], entry["reason"]) == ("skip", "status is Final")

    def test_workspace_and_suggested_name(self, batch):
        plan = _plan()
        assert plan["workspace"] is None
        assert plan["suggested_workspace_name"] == "Test Album"
        batch.state["albums"]["test-album"]["suno_workspace"] = {"id": WORKSPACE_ID, "name": "Test Album"}
        assert _plan()["workspace"] == {"id": WORKSPACE_ID, "name": "Test Album"}

    def test_nothing_to_generate(self, batch):
        tracks = batch.state["albums"]["test-album"]["tracks"]
        for slug in ("01-first-track", "02-second", "03-blocked", "04-unknown"):
            del tracks[slug]
        plan = _plan()
        assert plan["generate"] == [] and plan["calls"] == 0 and plan["estimated_credits"] == 0

    def test_unknown_album(self, batch):
        assert _plan("nope")["found"] is False


# ===========================================================================
# get_suno_midi_plan
# ===========================================================================


def _midi(track_slug="01-first-track"):
    return json.loads(_run(_midi_mod.get_suno_midi_plan("test-album", track_slug)))


class TestGetSunoMidiPlan:
    def test_keeper_and_target_path(self, album):  # noqa: F811
        album(suno_link=f"[Listen](https://suno.com/song/{CLIP_A})", status="Final")
        plan = _midi()
        assert plan["found"] is True
        assert plan["clip_id"] == CLIP_A
        assert plan["problems"] == []
        target = album.audio_dir / "sheet-music" / "source" / "01-first-track.mid"
        assert plan["midi"] == {"path": str(target), "existing": False}
        assert plan["credits"] == 10

    def test_existing_file_is_reported(self, album):  # noqa: F811
        album(suno_link=f"https://suno.com/song/{CLIP_A}", status="Final")
        target = album.audio_dir / "sheet-music" / "source" / "01-first-track.mid"
        target.parent.mkdir(parents=True)
        target.write_bytes(b"MThd")
        assert _midi()["midi"]["existing"] is True

    def test_no_keeper(self, album):  # noqa: F811
        album(log_rows=(_row(1, CLIP_A), _row(2, CLIP_B)))
        plan = _midi()
        assert plan["clip_id"] is None
        assert [p["code"] for p in plan["problems"]] == ["no_keeper"]

    def test_legacy_link(self, album):  # noqa: F811
        album(log_rows=(LEGACY_KEEPER_ROW,), suno_link="https://suno.com/s/4hZKwZySCc8Lc63Q")
        assert [p["code"] for p in _midi()["problems"]] == ["legacy_link"]

    def test_unknown_track(self, album):  # noqa: F811
        assert _midi("99-missing")["found"] is False


# ===========================================================================
# get_midi_score_plan
# ===========================================================================


def _score(track_slug="01-first-track", midi_path=""):
    return json.loads(_run(_midi_mod.get_midi_score_plan("test-album", track_slug, midi_path)))


def _midi_bytes(fmt=1, tracks=2, division=960, padding=0):
    return (
        b"MThd" + struct.pack(">IHHH", 6, fmt, tracks, division)
        + b"MTrk" + struct.pack(">I", 4) + b"\x00\xff\x2f\x00" + b"\x00" * padding
    )


class TestGetMidiScorePlan:
    def test_a_given_file(self, album, tmp_path):  # noqa: F811
        score = tmp_path / "melody.mid"
        score.write_bytes(_midi_bytes())
        plan = _score(midi_path=str(score))
        assert plan["found"] is True and plan["supported"] is True
        assert plan["midi"] == {
            "path": str(score), "source": "given", "bytes": len(_midi_bytes()),
            "format": 1, "tracks": 2, "division": 960,
        }
        assert (plan["max_bytes"], plan["model"], plan["credits"]) == (262144, "v6.1-wild", 10)
        assert plan["title"] == "First Track"
        assert plan["problems"] == []

    def test_the_tracks_own_midi_is_the_default(self, album):  # noqa: F811
        """MIDI From Suno saves here, so a transcription can be sent back as a score."""
        target = album.audio_dir / "sheet-music" / "source" / "01-first-track.mid"
        target.parent.mkdir(parents=True)
        target.write_bytes(_midi_bytes(fmt=0, tracks=1))
        plan = _score()
        assert plan["supported"] is True
        assert (plan["midi"]["path"], plan["midi"]["source"]) == (str(target), "sheet-music")
        assert (plan["midi"]["format"], plan["midi"]["tracks"]) == (0, 1)

    def test_a_vocal_track_gets_a_sketch(self, album):  # noqa: F811
        score = album.path.parent / "m.mid"
        score.write_bytes(_midi_bytes())
        assert _score(midi_path=str(score))["sketch"] is True
        album(instrumental_fm="true", instrumental_table="Yes", lyrics="[Intro]\n\n[End]")
        assert _score(midi_path=str(score))["sketch"] is False

    def test_no_file_anywhere(self, album):  # noqa: F811
        plan = _score()
        assert plan["supported"] is False and plan["midi"] is None
        assert [p["code"] for p in plan["problems"]] == ["no_midi_file"]

    def test_the_given_file_is_missing(self, album, tmp_path):  # noqa: F811
        plan = _score(midi_path=str(tmp_path / "nope.mid"))
        assert [p["code"] for p in plan["problems"]] == ["midi_file_not_found"]

    def test_a_folder_is_not_a_file(self, album, tmp_path):  # noqa: F811
        assert [p["code"] for p in _score(midi_path=str(tmp_path))["problems"]] == [
            "midi_file_not_found",
        ]

    @pytest.mark.parametrize("data", [b"RIFF\x00\x00\x00\x00WAVE", b"", b"MThd", b"MThd\x00\x00\x00\x07" + b"\x00" * 10])
    def test_not_a_midi_file(self, album, tmp_path, data):  # noqa: F811
        score = tmp_path / "song.mid"
        score.write_bytes(data)
        plan = _score(midi_path=str(score))
        assert plan["supported"] is False
        assert [p["code"] for p in plan["problems"]] == ["not_a_midi_file"]

    def test_too_large_for_suno(self, album, tmp_path):  # noqa: F811
        score = tmp_path / "big.mid"
        score.write_bytes(_midi_bytes(padding=262144))
        plan = _score(midi_path=str(score))
        assert [p["code"] for p in plan["problems"]] == ["midi_too_large"]
        score.write_bytes(_midi_bytes(padding=262144 - len(_midi_bytes())))
        assert _score(midi_path=str(score))["supported"] is True

    def test_unknown_track(self, album):  # noqa: F811
        assert _score("99-missing")["found"] is False


class TestAlbumPlanSourcesGate:
    """#679 item 1: the album plan runs the real Sources Verified gate — anything
    but Verified or N/A keeps a track out of the batch that spends credits."""

    @pytest.mark.parametrize("value", ["Not verified", "TBD", "⏳ Pending", "Pending"])
    def test_unverified_track_is_blocked(self, album, monkeypatch, value):  # noqa: F811
        monkeypatch.setattr(_plan_mod, "_load_artist_blocklist", lambda: [])
        album.state["albums"]["test-album"]["tracks"]["01-first-track"]["sources_verified"] = value
        by_slug = {t["track_slug"]: t for t in _plan()["tracks"]}
        assert by_slug["01-first-track"]["action"] == "blocked", by_slug["01-first-track"]
        assert "Sources Verified" in by_slug["01-first-track"]["reason"]

    @pytest.mark.parametrize("value", ["N/A", "Verified (2026-01-01)"])
    def test_verified_or_na_track_is_not_blocked_by_sources(self, album, monkeypatch, value):  # noqa: F811
        monkeypatch.setattr(_plan_mod, "_load_artist_blocklist", lambda: [])
        album.state["albums"]["test-album"]["tracks"]["01-first-track"]["sources_verified"] = value
        by_slug = {t["track_slug"]: t for t in _plan()["tracks"]}
        assert "Sources Verified" not in by_slug["01-first-track"]["reason"]
