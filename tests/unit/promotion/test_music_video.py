#!/usr/bin/env python3
"""tools/promotion/music_video.py — laying a music video out as shots for Suno's Sequences.

    plan_shots(duration_s, sections, ...)   — shots on the song's sections, each short enough for a clip
    billed_seconds(shots)                    — what the clips would be charged for
    build_sequence_request(...)              — the arguments for Suno's sequence-create

Nothing here talks to Suno.

Usage:
    python -m pytest tests/unit/promotion/test_music_video.py -v
"""

from __future__ import annotations

import random
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from tools.promotion import music_video as mv

pytestmark = pytest.mark.unit

SONG = "0c1d2e3f-4a5b-4c6d-8e7f-a0b1c2d3e4f5"

# The sections Suno's audio-analysis gave for a 55-second test song.
SECTIONS = [
    {"start_s": 0, "end_s": 9.44, "label": "A"},
    {"start_s": 9.44, "end_s": 29.32, "label": "B"},
    {"start_s": 29.32, "end_s": 38.68, "label": "C"},
    {"start_s": 38.68, "end_s": 48.36, "label": "D"},
    {"start_s": 48.36, "end_s": 55.16, "label": "E"},
]


def _total(shots):
    return round(sum(shot["duration_s"] for shot in shots), 2)


# ===========================================================================
# plan_shots
# ===========================================================================


class TestPlanShots:
    def test_shots_follow_the_sections_and_a_long_section_is_split(self):
        shots = mv.plan_shots(55.16, SECTIONS)
        assert [shot["section"] for shot in shots] == ["A", "B", "B", "C", "D", "E"]
        # The last cut sits 0.2 s before E's start, so the last shot, which ends with the
        # song, is whole seconds: its clip can't run past the song's end.
        assert [shot["duration_s"] for shot in shots] == [9.44, 9.94, 9.94, 9.36, 9.48, 7.0]
        assert [shot["start_s"] for shot in shots] == [0, 9.44, 19.38, 29.32, 38.68, 48.16]

    def test_the_shots_cover_the_song_exactly(self):
        shots = mv.plan_shots(55.16, SECTIONS)
        assert _total(shots) == 55.16
        for before, after in zip(shots, shots[1:], strict=False):
            assert round(before["start_s"] + before["duration_s"], 2) == after["start_s"]

    def test_no_shot_is_longer_than_a_clip_can_be(self):
        shots = mv.plan_shots(200.0, [{"start_s": 0, "end_s": 200.0, "label": "A"}], max_shot_s=15)
        assert all(shot["duration_s"] <= 15 for shot in shots)
        assert _total(shots) == 200.0

    @pytest.mark.parametrize("longest", [6, 8, 10, 15])
    def test_the_longest_shot_can_be_chosen(self, longest):
        shots = mv.plan_shots(55.16, SECTIONS, max_shot_s=longest)
        assert all(shot["duration_s"] <= longest for shot in shots)
        assert _total(shots) == 55.16

    def test_a_longest_shot_outside_what_a_clip_can_be_is_refused(self):
        for bad in (4, 16, 0, -1, float("nan"), "10", None, True):
            with pytest.raises(ValueError, match="5 to 15"):
                mv.plan_shots(55.16, SECTIONS, max_shot_s=bad)

    @pytest.mark.parametrize(("duration", "sections", "kwargs"), [
        (55.16, SECTIONS, {}),
        (200.0, [], {"max_shot_s": 15}),
        (187.43, [], {"max_shot_s": 10, "bpm": 120, "time_signature": 4}),
    ])
    def test_the_last_shot_is_whole_seconds_so_its_clip_ends_with_the_song(
        self, duration, sections, kwargs,
    ):
        """A clip runs a whole number of seconds and can't run past the song's end (Suno's
        music-video guide), so the shot that ends with the song has to be whole seconds."""
        shots = mv.plan_shots(duration, sections, **kwargs)
        last = shots[-1]
        assert float(last["duration_s"]).is_integer(), last
        assert round(last["start_s"] + last["duration_s"], 2) == duration
        assert _total(shots) == duration
        longest = kwargs.get("max_shot_s", mv.DEFAULT_MAX_SHOT_S)
        assert all(mv.MIN_CLIP_S <= shot["duration_s"] <= longest for shot in shots[-2:])

    def test_a_last_shot_too_short_for_a_clip_takes_time_from_the_one_before(self):
        """Shots capped at 8 s: an 8.8 s last section is cut 4.4 + 4.4, and a 4.4 s last shot
        would need a 5 s clip, which runs past the song's end. The last shot becomes 5 s and the
        one before it 3.8: a shot shorter than a clip is fine anywhere but at the end."""
        sections = [{"start_s": 0, "end_s": 78.0, "label": "A"}, {"start_s": 78.0, "end_s": 86.8, "label": "B"}]
        shots = mv.plan_shots(86.8, sections, max_shot_s=8)
        assert [shot["duration_s"] for shot in shots[-2:]] == [3.8, 5.0]
        assert _total(shots) == 86.8

    def test_a_whole_last_shot_shorter_than_a_clip_is_lengthened_too(self):
        """8 s capped at 6 is cut 4 + 4. Four seconds is whole, but a clip is at least five."""
        shots = mv.plan_shots(8.0, [], max_shot_s=6)
        assert [shot["duration_s"] for shot in shots] == [3.0, 5.0]

    @pytest.mark.parametrize("longest", [6, 8, 10, 12.5, 15])
    @pytest.mark.parametrize("seed", range(40))
    def test_whatever_the_limit_the_last_shot_holds_a_clip_or_is_left_alone(self, longest, seed):
        """With any limit: the song is covered, no shot passes the limit, and a last shot that
        was moved is whole seconds and at least a clip long."""
        rng = random.Random(seed * 31 + int(longest * 10))
        sections, at = [], 0.0
        while at < rng.uniform(30, 200):
            length = round(rng.uniform(2, 35), 2)
            sections.append({"start_s": round(at, 2), "end_s": round(at + length, 2), "label": str(len(sections))})
            at += length
        duration = round(at, 2)
        try:
            shots = mv.plan_shots(duration, sections, max_shot_s=longest)
        except ValueError:
            return          # more than 40 shots: refused, which another test covers
        assert _total(shots) == duration
        assert all(0 < shot["duration_s"] <= longest for shot in shots)
        last = float(shots[-1]["duration_s"])
        if last.is_integer():
            assert last >= mv.MIN_CLIP_S

    def test_a_model_with_longer_clips_allows_longer_shots(self):
        """Suno's newer video models make clips of up to 30 or 45 seconds (visuals-models, 2026-12)."""
        whole = [{"start_s": 0, "end_s": 200.0, "label": "A"}]
        shots = mv.plan_shots(200.0, whole, max_shot_s=30, longest_clip_s=45)
        assert max(shot["duration_s"] for shot in shots) > 15
        assert all(shot["duration_s"] <= 30 for shot in shots)
        assert _total(shots) == 200.0

    def test_the_longest_shot_is_held_to_the_models_longest_clip(self):
        with pytest.raises(ValueError, match="5 to 30"):
            mv.plan_shots(55.16, SECTIONS, max_shot_s=31, longest_clip_s=30)

    def test_a_models_longest_clip_has_to_be_a_clip_length(self):
        for bad in (4, 0, -1, float("nan"), "30", None, True, 121):
            with pytest.raises(ValueError, match="longest clip"):
                mv.plan_shots(55.16, SECTIONS, longest_clip_s=bad)

    def test_a_section_too_short_for_a_clip_joins_its_neighbour(self):
        """A clip is at least five seconds, so a two-second shot would be charged for five."""
        sections = [
            {"start_s": 0, "end_s": 2.0, "label": "intro"},
            {"start_s": 2.0, "end_s": 12.0, "label": "A"},
            {"start_s": 12.0, "end_s": 14.5, "label": "tag"},
        ]
        shots = mv.plan_shots(14.5, sections)
        assert [shot["duration_s"] for shot in shots] == [7.25, 7.25] or all(
            shot["duration_s"] >= 5 for shot in shots
        )
        assert _total(shots) == 14.5
        assert all(shot["duration_s"] >= 5 for shot in shots)

    def test_gaps_and_overlaps_in_the_sections_do_not_lose_time(self):
        sections = [
            {"start_s": 0.4, "end_s": 20.0, "label": "A"},
            {"start_s": 19.0, "end_s": 41.0, "label": "B"},
        ]
        shots = mv.plan_shots(45.0, sections)
        assert shots[0]["start_s"] == 0 and _total(shots) == 45.0

    def test_without_sections_the_song_is_cut_evenly(self):
        shots = mv.plan_shots(55.16, [])
        assert _total(shots) == 55.16
        assert all(5 <= shot["duration_s"] <= 10 for shot in shots)
        assert {shot["section"] for shot in shots} == {""}

    def test_a_split_lands_on_a_bar_line_when_the_tempo_is_known(self):
        """4/4 at 189.4 BPM from 0.149 s: a bar is 1.267 s, so section B is cut at a bar, not in mid-phrase."""
        shots = mv.plan_shots(
            55.16, SECTIONS, bpm=189.4, time_signature=4, first_downbeat_s=0.149,
        )
        cut = shots[2]["start_s"]                         # the middle of section B
        bars = (cut - 0.149) / (4 * 60 / 189.4)
        assert abs(bars - round(bars)) < 0.02
        assert _total(shots) == 55.16

    def test_a_bar_line_is_not_taken_when_it_would_leave_a_shot_too_short_for_a_clip(self):
        """10.5 s at 60 BPM: the only bar lines are at 4 and 8 s, and a 4-second shot is charged as 5."""
        shots = mv.plan_shots(10.5, [], bpm=60)
        assert [shot["duration_s"] for shot in shots] == [5.5, 5.0]   # the last one whole seconds

    def test_a_cut_on_a_bar_line_never_pushes_a_shot_past_the_longest(self):
        """Rounded to hundredths after the check, a shot came out 10.01 s and was charged as 11."""
        sections = [{"start_s": 0, "end_s": 20.435, "label": "A"}, {"start_s": 20.435, "end_s": 80.435, "label": "B"}]
        shots = mv.plan_shots(80.435, sections, bpm=120, first_downbeat_s=0.435)
        assert max(shot["duration_s"] for shot in shots) <= 10
        waltz = mv.plan_shots(200.0, [], max_shot_s=15, bpm=96, time_signature=3, first_downbeat_s=0.18)
        assert max(shot["duration_s"] for shot in waltz) <= 15

    @pytest.mark.parametrize("seed", range(40))
    def test_any_song_gives_shots_within_the_limits(self, seed):
        """Whatever the sections and the tempo: the song is covered, and each shot can be one clip."""
        rng = random.Random(seed)
        sections, at = [], 0.0
        while at < rng.uniform(40, 260):
            length = round(rng.uniform(1.5, 40), 2)
            sections.append({"start_s": round(at, 2), "end_s": round(at + length, 2), "label": str(len(sections))})
            at += length
        duration = round(at + rng.uniform(0, 3), 2)
        longest = rng.choice([8, 10, 12, 15])
        tempo = {} if seed % 3 == 0 else {
            "bpm": rng.uniform(60, 190), "time_signature": rng.choice([3, 4, 6]),
            "first_downbeat_s": rng.uniform(0, 2),
        }
        shots = mv.plan_shots(duration, sections, max_shot_s=longest, **tempo)
        assert _total(shots) == duration
        assert shots[0]["start_s"] == 0
        for before, after in zip(shots, shots[1:], strict=False):
            assert round(before["start_s"] + before["duration_s"], 2) == after["start_s"]
        assert all(shot["duration_s"] <= longest for shot in shots), [s["duration_s"] for s in shots]
        if longest >= 10:
            # every section is at least five seconds once short ones are joined, and
            # halving anything over ten seconds leaves more than five
            assert all(shot["duration_s"] >= 5 for shot in shots), [s["duration_s"] for s in shots]
        mv.build_sequence_request(SONG, "T", shots)          # and Suno's own limits hold

    def test_a_song_too_short_for_a_clip_is_refused(self):
        with pytest.raises(ValueError, match="at least 5"):
            mv.plan_shots(3.0, [])

    def test_a_song_that_would_take_more_shots_than_suno_plans_is_refused(self):
        with pytest.raises(ValueError, match="40"):
            mv.plan_shots(600.0, [], max_shot_s=6)

    @pytest.mark.parametrize("duration", [0, -5, float("nan"), float("inf"), "55", None, True])
    def test_a_length_that_is_not_one(self, duration):
        with pytest.raises(ValueError, match="length"):
            mv.plan_shots(duration, SECTIONS)

    def test_sections_that_are_not_sections_are_refused(self):
        for bad in ("A", [{"start_s": "x", "end_s": 3}], [{"label": "A"}], [3]):
            with pytest.raises(ValueError, match="section"):
                mv.plan_shots(55.16, bad)


# ===========================================================================
# billed_seconds
# ===========================================================================


class TestBilledSeconds:
    def test_each_clip_is_charged_by_the_whole_second_rounded_up(self):
        shots = [{"duration_s": 9.44}, {"duration_s": 6.8}, {"duration_s": 10}]
        assert mv.billed_seconds(shots) == 10 + 7 + 10

    def test_the_measured_plan(self):
        assert mv.billed_seconds(mv.plan_shots(55.16, SECTIONS)) == 57

    def test_a_shot_shorter_than_the_shortest_clip_counts_as_one(self):
        """A clip is at least five seconds long. What Suno charges a shorter shot was not measured."""
        assert mv.billed_seconds([{"duration_s": 2.0}]) == 5

    def test_a_model_with_shorter_clips_charges_less_for_a_short_shot(self):
        """A shot's clip is made at the shortest of the model's lengths that covers it."""
        assert mv.billed_seconds([{"duration_s": 2.4}], shortest_clip_s=2) == 3
        assert mv.billed_seconds([{"duration_s": 1.5}], shortest_clip_s=2) == 2
        assert mv.billed_seconds([{"duration_s": 2.4}], shortest_clip_s=4) == 4


# ===========================================================================
# build_sequence_request
# ===========================================================================


CAST = [{"name": "Mara", "asset_ids": ["ast_1234"], "description": "red coat"}]
PLACES = [{"name": "Kitchen", "asset_ids": ["ast_5678", "ast_9abc"]}]


def _shots():
    return [
        {"duration_s": 9.44, "notes": "Wide: a windowsill at dawn. Slow push in."},
        {"duration_s": 9.94, "notes": "Close on a row of lanterns."},
    ]


class TestBuildSequenceRequest:
    def test_the_sequence(self):
        request = mv.build_sequence_request(
            SONG, "First Track", _shots(), aspect="16:9",
            style={"look": "watercolour", "rules": "no people, no text"},
        )
        assert request == {
            "title": "First Track",
            "song_id": SONG,
            "aspect": "16:9",
            "lyrics": False,
            "style": {"look": "watercolour", "rules": "no people, no text"},
            "shots": [
                {"duration_s": 9.44, "notes": "Wide: a windowsill at dawn. Slow push in."},
                {"duration_s": 9.94, "notes": "Close on a row of lanterns."},
            ],
        }

    def test_the_words_can_be_burned_in(self):
        assert mv.build_sequence_request(SONG, "T", _shots(), lyrics=True)["lyrics"] is True

    def test_the_shape_defaults_to_wide(self):
        assert mv.build_sequence_request(SONG, "T", _shots())["aspect"] == "16:9"
        assert mv.build_sequence_request(SONG, "T", _shots(), aspect="9x16")["aspect"] == "9:16"
        with pytest.raises(ValueError, match="4:3"):
            mv.build_sequence_request(SONG, "T", _shots(), aspect="4:3")

    def test_no_style_is_left_out(self):
        assert "style" not in mv.build_sequence_request(SONG, "T", _shots())

    def test_a_shot_keeps_only_what_suno_takes(self):
        shots = [{"duration_s": 9.44, "start_s": 0, "section": "A", "notes": " Wide. ", "characters": ["Mara"], "set": "Kitchen"}]
        (shot,) = mv.build_sequence_request(SONG, "T", shots, characters=CAST, sets=PLACES)["shots"]
        assert shot == {"duration_s": 9.44, "notes": "Wide.", "characters": ["Mara"], "set": "Kitchen"}

    def test_the_cast_and_the_sets(self):
        request = mv.build_sequence_request(SONG, "T", _shots(), characters=CAST, sets=PLACES)
        assert request["characters"] == [{"name": "Mara", "asset_ids": ["ast_1234"], "description": "red coat"}]
        assert request["sets"] == [{"name": "Kitchen", "asset_ids": ["ast_5678", "ast_9abc"]}]

    @pytest.mark.parametrize(("shot", "fragment"), [
        ({"duration_s": 8, "characters": ["Mara"]}, "character"),      # nobody is cast
        ({"duration_s": 8, "set": "Kitchen"}, "set"),                  # there are no sets
    ])
    def test_a_shot_cannot_cite_what_the_sequence_does_not_have(self, shot, fragment):
        with pytest.raises(ValueError, match=fragment):
            mv.build_sequence_request(SONG, "T", [shot])

    @pytest.mark.parametrize("cited", [["Nobody"], "Mara", [3], [["Mara"]]])
    def test_a_citation_that_is_not_a_name_from_the_cast(self, cited):
        with pytest.raises(ValueError, match="character"):
            mv.build_sequence_request(SONG, "T", [{"duration_s": 8, "characters": cited}], characters=CAST)

    @pytest.mark.parametrize("place", ["Garden", 3, ["Kitchen"]])
    def test_a_set_that_is_not_among_the_sets(self, place):
        with pytest.raises(ValueError, match="set"):
            mv.build_sequence_request(SONG, "T", [{"duration_s": 8, "set": place}], sets=PLACES)

    @pytest.mark.parametrize("cast", [
        [{"name": "", "asset_ids": ["ast_1"]}],
        [{"name": "x" * 61, "asset_ids": ["ast_1"]}],
        [{"name": "Mara", "asset_ids": []}],
        [{"name": "Mara", "asset_ids": ["a", "b", "c", "d"]}],
        [{"name": "Mara", "asset_ids": "ast_1"}],
        [{"name": "Mara", "asset_ids": ["ast_1"]}, {"name": "Mara", "asset_ids": ["ast_2"]}],
        [{"name": "Mara", "asset_ids": ["ast_1"], "description": "d" * 501}],
        [{"name": f"C{n}", "asset_ids": ["ast_1"]} for n in range(13)],
        "Mara", [3],
    ])
    def test_a_cast_suno_would_refuse(self, cast):
        with pytest.raises(ValueError, match="character"):
            mv.build_sequence_request(SONG, "T", _shots(), characters=cast)

    def test_more_than_suno_keeps_with_a_sequence_is_refused(self):
        """The style, the cast, the sets and the notes together hold at most 32 KB."""
        shots = [{"duration_s": 5, "notes": "n" * 1000} for _ in range(40)]
        with pytest.raises(ValueError, match="32"):
            mv.build_sequence_request(SONG, "T", shots)
        assert mv.build_sequence_request(SONG, "T", shots[:20])

    def test_a_shot_without_notes_has_none(self):
        (shot,) = mv.build_sequence_request(SONG, "T", [{"duration_s": 8}])["shots"]
        assert shot == {"duration_s": 8}

    @pytest.mark.parametrize("shots", [
        [], "shots", [{"notes": "no length"}], [{"duration_s": 16}], [{"duration_s": 0}],
        [{"duration_s": float("nan")}], [{"duration_s": 8, "notes": "x" * 1001}], [3],
    ])
    def test_shots_suno_would_refuse(self, shots):
        with pytest.raises(ValueError, match="[Ss]hot"):
            mv.build_sequence_request(SONG, "T", shots)

    def test_a_shot_cites_at_most_four_reference_images(self):
        """Suno's music-video guide: a keyframe takes at most 4 reference images."""
        cast = [
            {"name": "Mara", "asset_ids": ["ast_a001", "ast_a002", "ast_a003"]},
            {"name": "Jun", "asset_ids": ["ast_b001"]},
        ]
        places = [{"name": "Pier", "asset_ids": ["ast_c001"]}]
        four = mv.build_sequence_request(
            SONG, "T", [{"duration_s": 8, "characters": ["Mara", "Jun"]}], characters=cast, sets=places,
        )
        assert four["shots"][0]["characters"] == ["Mara", "Jun"]
        with pytest.raises(ValueError, match="4 reference images"):
            mv.build_sequence_request(
                SONG, "T", [{"duration_s": 8, "characters": ["Mara", "Jun"], "set": "Pier"}],
                characters=cast, sets=places,
            )

    def test_a_shot_can_be_as_long_as_the_models_longest_clip(self):
        (shot,) = mv.build_sequence_request(SONG, "T", [{"duration_s": 30}], longest_clip_s=45)["shots"]
        assert shot == {"duration_s": 30}
        with pytest.raises(ValueError, match="up to 45"):
            mv.build_sequence_request(SONG, "T", [{"duration_s": 46}], longest_clip_s=45)

    def test_more_shots_than_suno_plans(self):
        with pytest.raises(ValueError, match="40"):
            mv.build_sequence_request(SONG, "T", [{"duration_s": 5}] * 41)

    @pytest.mark.parametrize("song", ["", "not-a-song", SONG + "0"])
    def test_a_song_id_that_is_not_one(self, song):
        with pytest.raises(ValueError, match="song"):
            mv.build_sequence_request(song, "T", _shots())

    def test_a_title_is_needed_and_trimmed(self):
        assert mv.build_sequence_request(SONG, "  First Track ", _shots())["title"] == "First Track"
        with pytest.raises(ValueError, match="title"):
            mv.build_sequence_request(SONG, "  ", _shots())

    def test_a_style_that_is_not_an_object(self):
        with pytest.raises(ValueError, match="style"):
            mv.build_sequence_request(SONG, "T", _shots(), style="watercolour")


# ===========================================================================
# sung_words — the words sung in each shot, from audio-lyrics-alignment
# ===========================================================================


def _w(word, start, end, success=True):
    return {"word": word, "start_s": start, "end_s": end, "success": success, "p_align": 1}


# Suno's audio-lyrics-alignment for the plugin's test song, as Suno answered
# it (its first two sung lines are missing: Suno's own alignment gap).
# Words come in pieces: "ya" "w" "ning" is one word, and so is ", there" "'" "s".
ALIGNED = [
    _w("Every", 6.736, 6.989), _w(" little", 6.989, 7.68), _w(" plan", 7.698, 10.96),
    _w(" I made", 21.983, 22.383), _w(" is", 22.393, 22.714), _w(" ya", 22.714, 22.878),
    _w("w", 22.878, 23.664), _w("ning", 23.664, 24.015), _w("\nWaiting", 25.178, 25.697),
    _w(" for", 25.697, 25.937), _w(" the", 26.063, 26.291), _w(" day", 26.291, 26.738),
    _w(" to", 26.906, 27.116), _w(" hold", 27.198, 27.548), _w(" still", 27.564, 27.964),
    _w("\n\nSlow", 29.474, 30.232), _w(" down", 30.27, 30.59), _w(", slow", 30.83, 31.351),
    _w(" down", 31.407, 31.727), _w(", let", 32.154, 32.453), _w(" the", 32.454, 32.694),
    _w(" hour", 32.704, 33.949), _w(" unfold", 33.949, 34.429), _w("\nSlow", 34.671, 35.271),
    _w(" down", 35.321, 35.641), _w(", slow", 35.873, 36.397), _w(" down", 36.449, 36.769),
    _w(", there", 38.832, 38.832), _w("'", 38.832, 38.933), _w("s", 38.949, 38.998),
    _w(" a", 38.998, 39.133), _w(" light", 39.133, 39.751), _w(" to", 39.771, 40.114),
    _w(" hold", 40.318, 40.836), _w("\n\nSlow", 44.756, 45.439), _w(" down\n\n", 45.484, 45.804),
]


def _shot(start, end, **extra):
    return {"start_s": start, "duration_s": round(end - start, 2), **extra}


class TestSungWords:
    def test_the_words_sung_in_each_shot(self):
        got = mv.sung_words([_shot(5, 12), _shot(21, 29), _shot(38, 41)], ALIGNED)
        assert [shot["sung"] for shot in got] == [
            "Every little plan",
            "I made is yawning Waiting for the day to hold still",
            "there's a light to hold",
        ]
        assert all(shot["singing"] for shot in got)

    def test_a_shot_with_no_words_in_it_or_just_before_sings_nothing(self):
        """Suno: lip_sync false where no words are sung in the shot or the 4 seconds before it."""
        quiet, after_the_hold, too_soon = mv.sung_words(
            [_shot(0, 5), _shot(15, 21), _shot(12, 21)], ALIGNED,
        )
        assert (quiet["sung"], quiet["singing"]) == ("", False)
        assert (after_the_hold["sung"], after_the_hold["singing"]) == ("", False)
        # "plan" is held until 10.96 s, within the 4 seconds before 12.
        assert (too_soon["sung"], too_soon["singing"]) == ("", True)

    def test_a_word_held_across_a_cut_is_sung_in_both_shots(self):
        before, after = mv.sung_words([_shot(5, 9), _shot(9, 15)], ALIGNED)
        assert before["sung"] == "Every little plan"
        assert after["sung"] == "plan"

    def test_a_shot_keeps_its_id_and_may_give_its_place_as_song_start(self):
        (shot,) = mv.sung_words(
            [{"shot_id": "shot_3", "song_start_s": 29.0, "duration_s": 6.0}], ALIGNED,
        )
        assert shot["shot_id"] == "shot_3"
        assert (shot["start_s"], shot["duration_s"]) == (29.0, 6.0)
        assert shot["sung"] == "Slow down, slow down, let the hour unfold Slow"

    def test_where_a_shot_plays_in_the_song_wins_over_where_it_sits_in_the_cut(self):
        """A Sequence shot carries both: start_s is its place in the cut, song_start_s its place
        in the song. They part once a shot is moved or trimmed, and the words are timed to the song."""
        (shot,) = mv.sung_words(
            [{"shot_id": "shot_2", "start_s": 0.0, "song_start_s": 29.0, "duration_s": 6.0}], ALIGNED,
        )
        assert shot["start_s"] == 29.0
        assert shot["sung"] == "Slow down, slow down, let the hour unfold Slow"

    def test_quote_marks_are_left_out(self):
        """Quoted words in a video prompt get drawn as text."""
        words = [_w('"Hold', 1.0, 1.5), _w(" on”", 1.5, 2.0), _w(" “now\"", 2.0, 2.5)]
        (shot,) = mv.sung_words([_shot(0, 5)], words)
        assert shot["sung"] == "Hold on now"

    def test_words_suno_could_not_place_are_counted(self):
        words = [_w("Here", 1.0, 1.5), _w(" we", 1.5, 2.0, success=False), _w(" go", 2.0, 2.5)]
        (shot,) = mv.sung_words([_shot(0, 5)], words)
        assert (shot["sung"], shot["unplaced"]) == ("Here we go", 1)

    def test_an_instrumental_has_no_words(self):
        (shot,) = mv.sung_words([_shot(0, 5)], [])
        assert (shot["sung"], shot["singing"], shot["unplaced"]) == ("", False, 0)

    @pytest.mark.parametrize(("shots", "words"), [
        ([{"duration_s": 5}], ALIGNED),
        ([{"start_s": 0, "duration_s": 0}], ALIGNED),
        ([{"start_s": -1, "duration_s": 5}], ALIGNED),
        ("shots", ALIGNED),
        ([_shot(0, 5)], [{"word": "x"}]),
        ([_shot(0, 5)], [{"word": "x", "start_s": "1", "end_s": 2}]),
        ([_shot(0, 5)], "words"),
    ])
    def test_what_is_not_a_shot_or_a_word_is_refused(self, shots, words):
        with pytest.raises(ValueError):
            mv.sung_words(shots, words)
