"""tests/suno_contract.py — what Suno's MCP server accepts, for tests (#726).

The plugin never calls Suno itself: a handler builds a request and a skill sends
it. No unit test reaches Suno, so a request its server would refuse passes every
test unless something here knows what Suno accepts. That is the snapshot of
Suno's input schemas in tests/fixtures/suno_tool_schemas.json, and this file
tests the code that reads it:

    problems(tool, request)        — why Suno would refuse a request
    sendable(module, payload)      — the request in a handler's answer, as a skill sends it
    Watch                          — checks every answer the handlers give during a test
    calls_in(text, tools)          — the Suno calls written in a skill or a reference
    call_problems(tool, arguments) — the arguments of such a call Suno does not have
    snapshot_from(dump) / render() — the snapshot, rebuilt from Suno's live definitions

Usage:
    python -m pytest tests/unit/test_suno_contract.py -v
"""

from __future__ import annotations

import importlib.metadata
import json
import re
import sys
import types
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from tests import suno_contract as sc

# A small stand-in for Suno's schemas, so each test shows what it relies on.
SCHEMAS = {
    "video-create": {
        "type": "object",
        "additionalProperties": False,
        "required": ["prompt", "idempotency_key"],
        "properties": {
            "prompt": {"type": "string", "minLength": 1},
            "speed": {"type": "string", "enum": ["turbo", "standard"]},
            "duration_s": {"type": "integer", "minimum": 2},
            "idempotency_key": {"type": "string"},
        },
    },
    "audio-create": {
        "type": "object",
        "additionalProperties": False,
        "required": ["idempotency_key"],
        "properties": {
            "title": {"type": "string"},
            "voice_id": {"type": "string"},
            "controls": {
                "type": "object",
                "additionalProperties": False,
                "properties": {"variety": {"type": "integer"}},
            },
            "idempotency_key": {"type": "string"},
        },
    },
    "sequence-generate": {
        "type": "object",
        "additionalProperties": False,
        "required": ["id", "idempotency_key"],
        "properties": {
            "id": {"type": "string"},
            "idempotency_key": {"type": "string"},
            "shots": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["shot_id"],
                    "properties": {
                        "shot_id": {"type": "string"},
                        "prompt": {"type": "string"},
                        "duration_s": {"type": "integer"},
                    },
                },
            },
        },
    },
    "image-create": {
        "type": "object",
        "additionalProperties": False,
        "required": ["prompt", "idempotency_key"],
        "properties": {"prompt": {"type": "string"}, "idempotency_key": {"type": "string"}},
    },
    "audio-retrieve": {
        "type": "object",
        "additionalProperties": False,
        "required": ["id"],
        "properties": {"id": {"type": "string"}},
    },
}

GOOD_CLIP = {"prompt": "rain on a window", "idempotency_key": "album/track/clip/1"}

needs_validator = pytest.mark.skipif(
    not sc.can_validate(), reason="jsonschema is not installed here (it comes with mcp)",
)


class TestTheValidator:
    """jsonschema judges the requests. It comes with mcp, not with the test requirements."""

    def test_it_is_installed_wherever_the_mcp_sdk_is(self):
        """A hard failure, not a skip: without it the check passes everything in silence."""
        try:
            importlib.metadata.version("mcp")
        except importlib.metadata.PackageNotFoundError:
            pytest.skip("the MCP SDK is not installed here, so jsonschema need not be")
        assert sc.can_validate(), (
            "jsonschema no longer comes with mcp, so no Suno request is being checked: "
            "add jsonschema to requirements-test.txt"
        )

    def test_without_it_requests_are_counted_but_not_judged(self, monkeypatch):
        monkeypatch.setattr(sc, "jsonschema", None)
        module = _handler_module()
        watch = sc.Watch(modules={module.__name__: module}, known=SCHEMAS)
        watch.install(monkeypatch)
        module._safe_json({"ready": True, "request": {"prompt": "rain", "speed": "slow"}})
        assert watch.checked == ["video-create"]
        assert watch.failure() is None

    def test_without_it_asking_for_problems_says_what_is_missing(self, monkeypatch):
        monkeypatch.setattr(sc, "jsonschema", None)
        with pytest.raises(RuntimeError, match="jsonschema"):
            sc.problems("video-create", GOOD_CLIP, SCHEMAS)


@needs_validator
class TestProblems:
    def test_a_request_suno_takes_has_none(self):
        assert sc.problems("video-create", GOOD_CLIP, SCHEMAS) == []

    def test_an_argument_suno_does_not_have(self):
        found = sc.problems("video-create", {**GOOD_CLIP, "quality": "hd"}, SCHEMAS)
        assert len(found) == 1
        assert "quality" in found[0]

    def test_a_value_suno_does_not_offer(self):
        found = sc.problems("video-create", {**GOOD_CLIP, "speed": "slow"}, SCHEMAS)
        assert len(found) == 1
        assert found[0].startswith("speed: ")
        assert "slow" in found[0]

    def test_a_required_argument_left_out(self):
        found = sc.problems("video-create", {"idempotency_key": "k"}, SCHEMAS)
        assert len(found) == 1
        assert "prompt" in found[0]

    def test_a_problem_inside_a_list_is_located(self):
        request = {
            "id": "seq", "idempotency_key": "k",
            "shots": [{"shot_id": "a"}, {"shot_id": "b", "duration_s": "five"}],
        }
        assert sc.problems("sequence-generate", request, SCHEMAS) == [
            "shots/1/duration_s: 'five' is not of type 'integer'",
        ]

    def test_a_tool_suno_does_not_have(self):
        assert sc.problems("video-make", GOOD_CLIP, SCHEMAS) == [
            "video-make is not one of Suno's tools",
        ]

    def test_a_request_with_no_tool_named(self):
        assert sc.problems(None, GOOD_CLIP, SCHEMAS) == ["the answer names no Suno tool for its request"]


class TestSendable:
    def test_the_request_a_handler_says_may_be_sent(self):
        payload = {"supported": True, "tool": "audio-create", "request": {"title": "Tide"}}
        assert sc.sendable("handlers.generation", payload, SCHEMAS) == (
            "audio-create", {"title": "Tide", "idempotency_key": sc.SAMPLE_KEY},
        )

    def test_the_handlers_own_request_is_left_as_it_was(self):
        request = {"title": "Tide"}
        sc.sendable("handlers.generation", {"tool": "audio-create", "request": request}, SCHEMAS)
        assert request == {"title": "Tide"}

    def test_a_module_that_builds_for_one_tool_need_not_name_it(self):
        payload = {"ready": True, "request": {"prompt": "rain"}}
        assert sc.sendable("handlers.promo_clip", payload, SCHEMAS) == (
            "video-create", {"prompt": "rain", "idempotency_key": sc.SAMPLE_KEY},
        )

    def test_album_art_keeps_its_request_under_suno(self):
        payload = {"ready": True, "codex": None, "suno": {"tool": "image-create", "request": {"prompt": "a lighthouse"}}}
        assert sc.sendable("handlers.album_art", payload, SCHEMAS) == (
            "image-create", {"prompt": "a lighthouse", "idempotency_key": sc.SAMPLE_KEY},
        )

    def test_the_voice_id_a_skill_looks_up_is_added(self):
        payload = {"tool": "audio-create", "request": {"title": "Tide"}, "voice": {"name": "Marlow"}}
        _, request = sc.sendable("handlers.generation", payload, SCHEMAS)
        assert request["voice_id"] == sc.SAMPLE_VOICE_ID

    def test_a_key_the_handler_set_is_kept(self):
        payload = {"tool": "audio-create", "request": {"title": "Tide", "idempotency_key": "mine"}}
        assert sc.sendable("handlers.generation", payload, SCHEMAS)[1]["idempotency_key"] == "mine"

    def test_no_key_is_added_for_a_tool_that_takes_none(self):
        payload = {"tool": "audio-retrieve", "request": {"id": "clip"}}
        assert sc.sendable("handlers.generation", payload, SCHEMAS) == ("audio-retrieve", {"id": "clip"})

    def test_a_request_for_no_tool_is_still_handed_over(self):
        assert sc.sendable("handlers.generation", {"request": {"title": "Tide"}}, SCHEMAS) == (
            None, {"title": "Tide"},
        )

    @pytest.mark.parametrize("payload", [
        {"supported": False, "tool": "audio-create", "request": {"title": "Tide"}},
        {"ready": False, "request": {"prompt": "rain"}},
        {"ready": True, "request": {}},
        {"ready": True, "request": None},
        {"error": "Album not found"},
        {"ready": True, "suno": None},
        ["not", "a", "plan"],
        None,
    ])
    def test_nothing_to_check(self, payload):
        assert sc.sendable("handlers.promo_clip", payload, SCHEMAS) is None

    def test_a_module_that_builds_no_suno_request(self):
        payload = {"ready": True, "request": {"prompt": "rain"}}
        assert sc.sendable("handlers.streaming", payload, SCHEMAS) is None


def _handler_module(name="handlers.promo_clip"):
    module = types.ModuleType(name)
    module._safe_json = lambda data: json.dumps(data)
    return module


@needs_validator
class TestWatch:
    """What the suno_contract fixture in tests/conftest.py does for every test."""

    def _watch(self, monkeypatch, module=None):
        module = module or _handler_module()
        watch = sc.Watch(modules={module.__name__: module}, known=SCHEMAS)
        watch.install(monkeypatch)
        return watch, module

    def test_a_request_suno_takes_is_counted_and_the_answer_is_untouched(self, monkeypatch):
        watch, module = self._watch(monkeypatch)
        payload = {"ready": True, "request": {"prompt": "rain"}}
        assert module._safe_json(payload) == json.dumps(payload)
        assert watch.checked == ["video-create"]
        assert watch.refused == []
        assert watch.failure() is None

    def test_a_request_suno_would_refuse_is_reported(self, monkeypatch):
        watch, module = self._watch(monkeypatch)
        module._safe_json({"ready": True, "request": {"prompt": "rain", "speed": "slow"}})
        assert watch.checked == ["video-create"]
        failure = watch.failure()
        assert "video-create" in failure
        assert "speed: 'slow' is not one of ['turbo', 'standard']" in failure
        assert '"speed": "slow"' in failure  # the request, so the test's author can see it
        assert "tests/fixtures/suno_tool_schemas.json" in failure

    def test_an_answer_with_nothing_to_send_is_not_counted(self, monkeypatch):
        watch, module = self._watch(monkeypatch)
        module._safe_json({"ready": False, "request": {"prompt": "rain", "speed": "slow"}})
        module._safe_json({"error": "Album not found"})
        assert watch.checked == []
        assert watch.failure() is None

    def test_a_handler_module_that_is_not_loaded_is_left_alone(self, monkeypatch):
        watch = sc.Watch(modules={}, known=SCHEMAS)
        watch.install(monkeypatch)  # must not raise
        assert watch.checked == []

    def test_the_handler_keeps_working_when_the_check_itself_breaks(self, monkeypatch):
        watch, module = self._watch(monkeypatch)
        monkeypatch.setattr(sc, "sendable", lambda *args, **kwargs: 1 / 0)
        assert module._safe_json({"ready": True}) == '{"ready": true}'
        assert "ZeroDivisionError" in watch.failure()

    def test_the_wrapper_goes_when_the_test_ends(self):
        module = _handler_module()
        original = module._safe_json
        with pytest.MonkeyPatch.context() as patch:
            sc.Watch(modules={module.__name__: module}, known=SCHEMAS).install(patch)
            assert module._safe_json is not original
        assert module._safe_json is original


class TestTheHandlersWatched:
    def test_every_handler_that_answers_with_a_request_is_watched(self):
        """A new handler module that builds a Suno request has to be named in HANDLER_TOOLS,
        or its requests would go unchecked without anything failing."""
        handlers = PROJECT_ROOT / "servers" / "bitwize-music-server" / "handlers"
        answering = {
            f"handlers.{path.stem}" for path in handlers.glob("*.py")
            if re.search(r'"request"\s*:', path.read_text(encoding="utf-8"))
        }
        assert answering == set(sc.HANDLER_TOOLS)


TOOLS = frozenset({
    "audio-create", "audio-listen", "audio-listen-wait", "playlists-list",
    "playlists-list-clips", "sequence-generate", "sequence-update", "visuals-models", "visuals-wait",
})


class TestCallsIn:
    def test_a_call_and_the_arguments_it_names(self):
        text = 'Call `audio-create(title: "Tide", model: "v6.1", idempotency_key: "{album}/{track}")`.'
        assert sc.calls_in(text, TOOLS) == [
            ("audio-create", {"title": None, "model": None, "idempotency_key": None}),
        ]

    def test_arguments_named_without_a_value_or_marked_optional(self):
        text = '`sequence-generate(id, step: "clips", model, resolution?, speed?, dry_run: true)`'
        assert sc.calls_in(text, TOOLS) == [
            ("sequence-generate", {
                "id": None, "step": None, "model": None, "resolution": None, "speed": None, "dry_run": None,
            }),
        ]

    def test_the_names_inside_an_object_or_a_list_of_objects(self):
        text = '`sequence-update(id, style: {}, shots: [{shot_id, asset_id, lip_sync?}], idempotency_key)`'
        assert sc.calls_in(text, TOOLS) == [
            ("sequence-update", {
                "id": None, "style": {}, "shots": {"shot_id": None, "asset_id": None, "lip_sync": None},
                "idempotency_key": None,
            }),
        ]

    def test_words_in_a_quoted_value_are_not_arguments(self):
        text = '`audio-listen(id: <clip_id>, question: "Is the tempo fast, slow or: neither?")`'
        assert sc.calls_in(text, TOOLS) == [("audio-listen", {"id": None, "question": None})]

    def test_a_placeholder_may_hold_commas_colons_and_apostrophes(self):
        text = "`visuals-wait(ids: <up to 8 ids, comma-separated: the batch's>, view: \"summary\")`"
        assert sc.calls_in(text, TOOLS) == [("visuals-wait", {"ids": None, "view": None})]

    def test_the_longer_tool_name_is_the_one_called(self):
        text = "`playlists-list-clips(playlist_id: <id>)` and `audio-listen-wait(id: <id>)`"
        assert [tool for tool, _ in sc.calls_in(text, TOOLS)] == ["playlists-list-clips", "audio-listen-wait"]

    def test_the_server_prefix_is_dropped(self):
        assert sc.calls_in("`mcp__suno__audio-create(title: <t>)`", TOOLS) == [("audio-create", {"title": None})]

    def test_a_call_with_no_arguments(self):
        assert sc.calls_in("Read `visuals-models()` first.", TOOLS) == [("visuals-models", {})]

    def test_a_tool_that_is_only_named_is_not_a_call(self):
        assert sc.calls_in("Send it with `audio-create` (ten credits), then `audio-listen`.", TOOLS) == []

    def test_another_tools_call_is_not_sunos(self):
        text = "`get_audio-create(title: <t>)` and `my-audio-create(title: <t>)`"
        assert sc.calls_in(text, TOOLS) == []

    def test_a_call_that_never_closes_is_left_out(self):
        assert sc.calls_in("`audio-create(title: <t>, and then the sentence wanders off.\n\nNext paragraph)", TOOLS) == []

    def test_what_is_not_an_argument_name_is_skipped(self):
        text = "`audio-create(…)`, `audio-create(the request as built)` and `audio-create(<request>)`"
        assert sc.calls_in(text, TOOLS) == [("audio-create", {}), ("audio-create", {}), ("audio-create", {})]


class TestCallProblems:
    def test_arguments_suno_has(self):
        assert sc.call_problems("video-create", {"prompt": None, "speed": None}, SCHEMAS) == []

    def test_an_argument_suno_does_not_have(self):
        assert sc.call_problems("video-create", {"prompt": None, "quality": None}, SCHEMAS) == [
            "video-create has no argument 'quality'",
        ]

    def test_a_name_inside_a_list_of_objects(self):
        arguments = {"id": None, "shots": {"shot_id": None, "seconds": None}}
        assert sc.call_problems("sequence-generate", arguments, SCHEMAS) == [
            "sequence-generate has no argument 'shots.seconds'",
        ]

    def test_a_name_inside_an_object(self):
        assert sc.call_problems("audio-create", {"controls": {"variety": None, "weirdness": None}}, SCHEMAS) == [
            "audio-create has no argument 'controls.weirdness'",
        ]

    def test_names_inside_a_value_suno_leaves_open_are_not_judged(self):
        assert sc.call_problems("video-create", {"prompt": {"anything": None}}, SCHEMAS) == []

    def test_a_tool_suno_does_not_have(self):
        assert sc.call_problems("video-make", {}, SCHEMAS) == ["video-make is not one of Suno's tools"]


DUMP = [
    {
        "name": "playlists-create",
        "description": "Make a playlist. Costs nothing.",
        "inputSchema": {
            "type": "object",
            "title": "PlaylistsCreate",
            "additionalProperties": False,
            "required": ["name"],
            "properties": {
                "name": {"type": "string", "description": "What to call it.", "maxLength": 80},
                "description": {"type": "string", "description": "Shown under the name.", "examples": ["Demos"]},
                "clips": {"type": "array", "items": {"type": "string", "description": "A song id."}, "default": []},
            },
        },
    },
    {"name": "account-usage", "description": "Balances.", "inputSchema": {"type": "object", "properties": {}}},
]


class TestSnapshotFrom:
    def test_a_tools_list_answer(self):
        snapshot = sc.snapshot_from({"tools": DUMP})
        assert sorted(snapshot["tools"]) == ["account-usage", "playlists-create"]

    def test_tools_in_the_api_shape_with_the_server_prefix(self):
        dump = [{"name": "mcp__suno__" + tool["name"], "input_schema": tool["inputSchema"]} for tool in DUMP]
        assert sc.snapshot_from(dump) == sc.snapshot_from({"tools": DUMP})

    def test_sunos_prose_is_left_out_and_an_argument_called_description_stays(self):
        schema = sc.snapshot_from(DUMP)["tools"]["playlists-create"]
        assert schema == {
            "type": "object",
            "additionalProperties": False,
            "required": ["name"],
            "properties": {
                "name": {"type": "string", "maxLength": 80},
                "description": {"type": "string"},
                "clips": {"type": "array", "items": {"type": "string"}, "default": []},
            },
        }

    def test_tools_of_another_server_are_left_out(self):
        dump = [
            {"name": "mcp__suno__account-usage", "input_schema": {"type": "object"}},
            {"name": "mcp__github__create_issue", "input_schema": {"type": "object"}},
            {"name": "Bash", "input_schema": {"type": "object"}},
        ]
        assert list(sc.snapshot_from(dump)["tools"]) == ["account-usage"]

    @pytest.mark.parametrize("dump", [[], {"tools": []}, {"something": "else"}, [{"name": "Bash", "input_schema": {}}]])
    def test_a_dump_with_no_suno_tools_is_refused(self, dump):
        with pytest.raises(ValueError, match="no Suno tools"):
            sc.snapshot_from(dump)

    def test_a_tool_without_a_schema_is_refused(self):
        with pytest.raises(ValueError, match="account-usage"):
            sc.snapshot_from({"tools": [{"name": "account-usage", "description": "Balances."}]})

    def test_the_same_tools_render_the_same_text_in_any_order(self):
        text = sc.render(sc.snapshot_from(DUMP))
        assert text == sc.render(sc.snapshot_from(list(reversed(DUMP))))
        assert text.endswith("\n")
        assert json.loads(text) == sc.snapshot_from(DUMP)


class TestTheSnapshot:
    """The committed snapshot itself."""

    def test_it_holds_the_tools_the_handlers_build_requests_for(self):
        named = {tool for tool in sc.HANDLER_TOOLS.values() if tool}
        named |= {"audio-covers-create", "audio-extensions-create", "speech-create"}  # generation names these itself
        assert named <= sc.tool_names()

    def test_every_tool_takes_an_object(self):
        assert all(schema.get("type") == "object" for schema in sc.schemas().values())

    def test_it_is_in_the_form_the_refresh_script_writes(self):
        text = sc.SNAPSHOT.read_text(encoding="utf-8")
        assert text == sc.render(sc.snapshot_from({"tools": [
            {"name": name, "inputSchema": schema} for name, schema in sc.schemas().items()
        ]}))

    @needs_validator
    def test_it_is_what_problems_reads_by_default(self):
        assert sc.problems("account-usage", {}) == []
        assert sc.problems("account-usage", {"month": "last"}) != []
        assert sc.problems("account-usages", {}) == ["account-usages is not one of Suno's tools"]


OLD = {
    "audio-old": {"type": "object", "properties": {}},
    "video-create": {
        "type": "object",
        "additionalProperties": False,
        "required": ["prompt", "mute"],
        "properties": {
            "prompt": {"type": "string"},
            "duration_s": {"type": "integer", "maximum": 15},
            "mute": {"type": "boolean"},
        },
    },
}
NEW = {
    "custom-models-list": {"type": "object", "properties": {}},
    "video-create": {
        "type": "object",
        "additionalProperties": False,
        "required": ["prompt", "idempotency_key"],
        "properties": {
            "prompt": {"type": "string"},
            "duration_s": {"type": "integer"},
            "speed": {"type": "string", "enum": ["turbo", "standard"]},
            "idempotency_key": {"type": "string"},
        },
    },
}


class TestChanges:
    def test_one_line_a_change(self):
        assert sc.changes(OLD, NEW) == [
            "+ custom-models-list: new tool",
            "- audio-old: gone",
            "+ video-create: new argument idempotency_key",
            "+ video-create: new argument speed",
            "- video-create: argument mute gone",
            "~ video-create: argument duration_s changed",
            "! video-create: idempotency_key is now required",
        ]

    def test_nothing_changed(self):
        assert sc.changes(OLD, OLD) == []

    def test_an_argument_no_longer_required(self):
        relaxed = {"video-create": {**OLD["video-create"], "required": ["prompt"]}}
        assert sc.changes({"video-create": OLD["video-create"]}, relaxed) == [
            "~ video-create: mute is no longer required",
        ]

    def test_a_change_outside_the_arguments(self):
        opened = {"video-create": {**OLD["video-create"], "additionalProperties": True}}
        assert sc.changes({"video-create": OLD["video-create"]}, opened) == [
            "~ video-create: the schema itself changed",
        ]


class TestMain:
    """python3 -m tests.suno_contract tools.json"""

    def _dump(self, tmp_path, dump):
        path = tmp_path / "tools.json"
        path.write_text(json.dumps(dump), encoding="utf-8")
        return str(path)

    def test_it_rewrites_the_snapshot_and_says_what_changed(self, tmp_path, capsys):
        target = tmp_path / "snapshot.json"
        target.write_text(sc.render({"tools": {"account-usage": {"type": "object", "properties": {}}}}), encoding="utf-8")
        assert sc.main([self._dump(tmp_path, {"tools": DUMP})], snapshot=target) == 0
        assert target.read_text(encoding="utf-8") == sc.render(sc.snapshot_from(DUMP))
        out = capsys.readouterr().out
        assert "2 tools written" in out
        assert "+ playlists-create: new tool" in out
        assert "account-usage" not in out.replace(str(target), "")

    def test_a_first_snapshot(self, tmp_path, capsys):
        target = tmp_path / "snapshot.json"
        assert sc.main([self._dump(tmp_path, DUMP)], snapshot=target) == 0
        assert json.loads(target.read_text(encoding="utf-8")) == sc.snapshot_from(DUMP)
        assert "+ account-usage: new tool" in capsys.readouterr().out

    def test_the_same_dump_again_changes_nothing(self, tmp_path, capsys):
        target = tmp_path / "snapshot.json"
        dump = self._dump(tmp_path, DUMP)
        sc.main([dump], snapshot=target)
        capsys.readouterr()
        assert sc.main([dump], snapshot=target) == 0
        assert "nothing changed" in capsys.readouterr().out

    def test_a_dump_that_is_not_sunos_leaves_the_snapshot_alone(self, tmp_path, capsys):
        target = tmp_path / "snapshot.json"
        target.write_text("kept", encoding="utf-8")
        assert sc.main([self._dump(tmp_path, [{"name": "Bash", "input_schema": {}}])], snapshot=target) == 1
        assert target.read_text(encoding="utf-8") == "kept"
        assert "no Suno tools" in capsys.readouterr().err

    def test_a_dump_that_is_not_there(self, tmp_path, capsys):
        target = tmp_path / "snapshot.json"
        assert sc.main([str(tmp_path / "missing.json")], snapshot=target) == 1
        assert not target.exists()
        assert "missing.json" in capsys.readouterr().err

    def test_without_a_dump_it_says_how_to_call_it(self, tmp_path, capsys):
        assert sc.main([], snapshot=tmp_path / "snapshot.json") == 2
        assert "python3 -m tests.suno_contract" in capsys.readouterr().err
