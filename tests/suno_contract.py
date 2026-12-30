"""What Suno's MCP server accepts, for tests (#726).

The plugin never calls Suno itself. A handler builds a request and a skill sends
it, so no unit test reaches Suno, and a request its server would refuse passes
every test unless something knows what Suno accepts. That is the snapshot beside
this file, ``fixtures/suno_tool_schemas.json``: the input schema of every tool on
Suno's server (names, types, enums, which arguments are required), without
Suno's descriptions.

Two things are checked against it:

* every request a handler builds during a test, by the ``suno_contract`` fixture
  in ``conftest.py`` (see ``Watch``);
* every Suno call written in a skill or a reference, by
  ``tests/plugin/test_skills.py`` (see ``calls_in`` and ``call_problems``).

It checks shape, not behaviour: prices, limits Suno states only in prose, and
what a call does are out of its sight. And it knows Suno's server as of the last
refresh, so after a change on Suno's side refresh it first::

    python3 -m tests.suno_contract tools.json

``tools.json`` is a dump of Suno's live tool definitions: the server's
``tools/list`` answer as an MCP client receives it, or the ``tools`` array a
client sends to the model (there Suno's tools are the ones named
``mcp__suno__…``). Suno's server needs a suno.com sign-in, so nothing here
fetches it. The command rewrites the snapshot and prints what changed; the test
suite then shows which of the plugin's requests and written calls no longer fit.

``jsonschema`` does the validating. It is not in the requirements files by name:
it comes with ``mcp``, which the server itself needs. Where ``mcp`` is not
installed (the test requirements alone), requests are still found and counted
but not judged, and a test in ``tests/unit/test_suno_contract.py`` fails if
``mcp`` is ever installed without it.
"""

from __future__ import annotations

import functools
import json
import re
import sys
from collections.abc import Iterable, Iterator, Mapping
from pathlib import Path
from typing import Any

try:
    import jsonschema
except ImportError:  # only where mcp is not installed: jsonschema comes with it
    jsonschema = None

SNAPSHOT = Path(__file__).resolve().parent / "fixtures" / "suno_tool_schemas.json"
SNAPSHOT_NAME = "tests/fixtures/suno_tool_schemas.json"
REFRESH = "python3 -m tests.suno_contract <a dump of Suno's tool definitions>"

# What a skill adds to a handler's request before it calls Suno.
SAMPLE_KEY = "sample-album/01-sample-track/2026-06-15T12:00:00Z"
SAMPLE_VOICE_ID = "voice-id-from-voices-list"

# The handler modules that build a Suno request, and the tool it is for. None:
# the answer names the tool itself, because the module builds for several.
HANDLER_TOOLS: dict[str, str | None] = {
    "handlers.generation": None,
    "handlers.take_extend": None,
    "handlers.take_edit": "audio-create",
    "handlers.suno_sounds": "sounds-create",
    "handlers.lyric_video": "video-assemble",
    "handlers.promo_clip": "video-create",
    "handlers.music_video": "sequence-create",
    "handlers.album_art": "image-create",
}

_SERVER = "mcp__suno__"
_MESSAGE_LIMIT = 300

Schemas = Mapping[str, Mapping[str, Any]]


@functools.lru_cache(maxsize=1)
def schemas() -> dict[str, dict[str, Any]]:
    """Suno's tools and their input schemas, from the snapshot."""
    tools: dict[str, dict[str, Any]] = json.loads(SNAPSHOT.read_text(encoding="utf-8"))["tools"]
    return tools


def tool_names() -> frozenset[str]:
    """The names of the tools on Suno's server."""
    return frozenset(schemas())


def can_validate() -> bool:
    """Whether jsonschema is here to judge a request with."""
    return jsonschema is not None


# --- requests the handlers build -------------------------------------------------


def problems(tool: str | None, request: Any, known: Schemas | None = None) -> list[str]:
    """Why Suno would refuse ``request`` for ``tool``; empty when it would not."""
    known = schemas() if known is None else known
    if tool is None:
        return ["the answer names no Suno tool for its request"]
    if tool not in known:
        return [f"{tool} is not one of Suno's tools"]
    if jsonschema is None:
        raise RuntimeError("jsonschema is not installed, so a request cannot be judged; it comes with mcp")
    found = []
    errors = jsonschema.Draft202012Validator(known[tool]).iter_errors(request)
    for error in sorted(errors, key=lambda err: [str(part) for part in err.absolute_path]):
        where = "/".join(str(part) for part in error.absolute_path)
        message = error.message[:_MESSAGE_LIMIT]
        found.append(f"{where}: {message}" if where else message)
    return found


def sendable(module: str, payload: Any, known: Schemas | None = None) -> tuple[str | None, dict[str, Any]] | None:
    """The Suno request in a handler's answer, as a skill would send it.

    None when the module builds no Suno request, when the answer carries none,
    or when the handler itself says not to send it (``supported`` or ``ready``
    false). The handler's own request is not changed: a copy gets what the skill
    adds, an idempotency key where the tool takes one and the id of a saved
    Voice the skill looks up.
    """
    if module not in HANDLER_TOOLS or not isinstance(payload, dict):
        return None
    if payload.get("supported") is False or payload.get("ready") is False:
        return None
    holder = payload if "request" in payload else payload.get("suno")  # album art keeps its own under "suno"
    if not isinstance(holder, dict):
        return None
    request = holder.get("request")
    if not isinstance(request, dict) or not request:
        return None
    known = schemas() if known is None else known
    tool = holder.get("tool") or HANDLER_TOOLS[module]
    sent = dict(request)
    if "idempotency_key" in (known.get(tool) or {}).get("properties", {}):
        sent.setdefault("idempotency_key", SAMPLE_KEY)
    if isinstance(payload.get("voice"), dict):
        sent.setdefault("voice_id", SAMPLE_VOICE_ID)
    return tool, sent


class Watch:
    """Checks every answer the handlers give while it is installed.

    Each handler module returns through its own ``_safe_json``. ``install`` puts
    a wrapper around each one that is loaded, for as long as ``monkeypatch``
    lasts. The wrapper hands the answer on untouched and never raises, so a
    handler behaves the same with or without it; what Suno would refuse is kept
    in ``refused`` for the fixture to fail the test with afterwards.
    """

    def __init__(self, modules: Mapping[str, Any] | None = None, known: Schemas | None = None) -> None:
        self._modules = sys.modules if modules is None else modules
        self._known = known
        self.checked: list[str] = []  # the tool of each request looked at
        self.refused: list[tuple[str, str, str]] = []  # (tool, problem, the request as JSON)

    def install(self, monkeypatch: Any) -> None:
        for name in HANDLER_TOOLS:
            module = self._modules.get(name)
            original = getattr(module, "_safe_json", None)
            if original is not None:
                monkeypatch.setattr(module, "_safe_json", self._wrapped(name, original))

    def _wrapped(self, name: str, original: Any) -> Any:
        def safe_json_checked(payload: Any, *args: Any, **kwargs: Any) -> Any:
            self._check(name, payload)
            return original(payload, *args, **kwargs)

        return safe_json_checked

    def _check(self, name: str, payload: Any) -> None:
        try:
            found = sendable(name, payload, self._known)
            if found is None:
                return
            tool, request = found
            self.checked.append(str(tool))
            if not can_validate():
                return
            shown = json.dumps(request, ensure_ascii=False, default=str)
            for problem in problems(tool, request, self._known):
                self.refused.append((str(tool), problem, shown))
        except Exception as exc:  # the check must never change what a handler does
            self.refused.append((name, f"the check itself failed: {exc!r}", ""))

    def failure(self) -> str | None:
        """What to fail the test with, or None when Suno would take everything."""
        if not self.refused:
            return None
        lines = ["Suno's schema refuses a request this test built:"]
        for tool, problem, shown in self.refused:
            lines.append(f"  {tool}: {problem}")
            if shown:
                lines.append(f"    request: {shown}")
        lines.append(
            f"Suno's schemas as last recorded are in {SNAPSHOT_NAME}. If Suno changed, refresh "
            f"them ({REFRESH}); if it did not, the handler builds something Suno refuses."
        )
        return "\n".join(lines)


# --- calls written in skills and references ---------------------------------------

_PAIRS = {"(": ")", "[": "]", "{": "}"}
_NAME = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)\??\s*(?::(.*))?", re.S)
_CALL_LIMIT = 1500

Names = dict[str, Any]  # argument name -> the names inside its value, or None


def calls_in(text: str, tools: Iterable[str]) -> list[tuple[str, Names]]:
    """The Suno calls written in ``text``, each with the arguments it names.

    A call is a tool's name with its arguments in brackets right after it, as
    the skills write them: ``audio-download(id: <clip_id>, format: "mp3")``. An
    argument may be named alone (``model``) or marked optional (``speed?``).
    The names inside an object, or a list of objects, come back nested. A tool
    that is only named is not a call, and neither is one whose brackets never
    close.
    """
    longest_first = sorted(tools, key=len, reverse=True)
    if not longest_first:
        return []
    pattern = re.compile(
        r"(?<![A-Za-z0-9_-])(?:" + re.escape(_SERVER) + ")?("
        + "|".join(re.escape(tool) for tool in longest_first) + r")\("
    )
    found = []
    for match in pattern.finditer(text):
        end = _past(text, match.end() - 1)
        if end == -1:
            continue
        inside = text[match.end():end - 1]
        if len(inside) > _CALL_LIMIT or "`" in inside or re.search(r"\n\s*\n", inside):
            continue  # it ran out of its code span: prose, not a call
        found.append((match.group(1), _names(inside)))
    return found


def _past(text: str, start: int) -> int:
    """The index just past the group that opens at ``text[start]``, or -1 if it never closes."""
    opener = text[start]
    if opener == '"':
        index = start + 1
        while True:
            index = text.find('"', index)
            if index == -1:
                return -1
            if text[index - 1] != "\\":
                return index + 1
            index += 1
    if opener == "<":  # a placeholder: <clip_id>, <up to 8 ids, comma-separated>
        index = text.find(">", start + 1)
        return index + 1 if index != -1 else -1
    closer = _PAIRS[opener]
    index = start + 1
    while index < len(text):
        char = text[index]
        if char == closer:
            return index + 1
        if char in '"<([{':
            index = _past(text, index)
            if index == -1:
                return -1
            continue
        if char in ")]}":
            return -1
        index += 1
    return -1


def _items(inside: str) -> list[str]:
    """``inside`` split at its top-level commas."""
    items, start, index = [], 0, 0
    while index < len(inside):
        char = inside[index]
        if char == ",":
            items.append(inside[start:index])
            start = index + 1
        elif char in '"<([{':
            end = _past(inside, index)
            if end == -1:
                break
            index = end
            continue
        index += 1
    items.append(inside[start:])
    return [item.strip() for item in items if item.strip()]


def _names(inside: str) -> Names:
    names: Names = {}
    for item in _items(inside):
        match = _NAME.fullmatch(item)
        if match is None:
            continue  # "…", a placeholder, a few words of prose: not a named argument
        value = (match.group(2) or "").strip()
        names[match.group(1)] = _inner_names(value) if match.group(2) is not None else None
    return names


def _inner_names(value: str) -> Names | None:
    """The names in an object, or in the first object of a list; None for any other value."""
    if value.startswith("["):
        value = value[1:].lstrip()
    if not value.startswith("{"):
        return None
    end = _past(value, 0)
    return _names(value[1:end - 1]) if end != -1 else None


def call_problems(tool: str, arguments: Names, known: Schemas | None = None) -> list[str]:
    """The arguments a written call names that Suno's tool does not have."""
    known = schemas() if known is None else known
    if tool not in known:
        return [f"{tool} is not one of Suno's tools"]
    return [f"{tool} has no argument '{path}'" for path in _unknown(arguments, known[tool], "")]


def _unknown(names: Names, schema: Mapping[str, Any], prefix: str) -> Iterator[str]:
    if schema.get("type") == "array" and isinstance(schema.get("items"), dict):
        schema = schema["items"]  # the names inside a list of objects
    takes = schema.get("properties")
    if not isinstance(takes, dict) or not (takes or schema.get("additionalProperties") is False):
        return  # Suno leaves this value open: nothing to judge
    for name, inner in names.items():
        if name not in takes:
            yield prefix + name
        elif isinstance(inner, dict):
            yield from _unknown(inner, takes[name], f"{prefix}{name}.")


# --- the snapshot -------------------------------------------------------------------

_PROSE = frozenset({"description", "title", "examples"})
_NAMED_SCHEMAS = frozenset({"properties", "patternProperties", "$defs", "definitions", "dependentSchemas"})
_SCHEMAS = frozenset({
    "items", "prefixItems", "contains", "additionalProperties", "propertyNames",
    "anyOf", "oneOf", "allOf", "not", "if", "then", "else",
})


def snapshot_from(dump: Any) -> dict[str, dict[str, Any]]:
    """The snapshot for a dump of Suno's tool definitions.

    ``dump`` is the server's ``tools/list`` answer (``{"tools": [...]}`` or the
    list itself, each tool with an ``inputSchema``), or tools in the shape a
    client sends them to the model (``input_schema``), where only the ones named
    ``mcp__suno__…`` are Suno's.
    """
    listed = dump.get("tools") if isinstance(dump, dict) else dump
    tools: dict[str, Any] = {}
    for tool in listed if isinstance(listed, list) else []:
        if not isinstance(tool, dict):
            continue
        name = str(tool.get("name") or "")
        if name.startswith(_SERVER):
            name = name[len(_SERVER):]
            schema = tool.get("input_schema", tool.get("inputSchema"))
        elif "input_schema" in tool or name.startswith("mcp__") or not name:
            continue  # the client's own tool, or another server's
        else:
            schema = tool.get("inputSchema")
        if not isinstance(schema, dict):
            raise ValueError(f"{name} has no input schema in the dump")
        tools[name] = _lean(schema)
    if not tools:
        raise ValueError(
            "no Suno tools in the dump: it should be the server's tools/list answer, "
            f"or a list of tools whose names start with {_SERVER}"
        )
    return {"tools": tools}


def _lean(schema: Any) -> Any:
    """A schema without its prose. An argument that is itself called ``description`` stays."""
    if isinstance(schema, list):
        return [_lean(part) for part in schema]
    if not isinstance(schema, dict):
        return schema
    lean: dict[str, Any] = {}
    for key, value in schema.items():
        if key in _PROSE:
            continue
        if key in _NAMED_SCHEMAS and isinstance(value, dict):
            lean[key] = {name: _lean(part) for name, part in value.items()}
        elif key in _SCHEMAS:
            lean[key] = _lean(value)
        else:
            lean[key] = value  # type, enum, required, default, bounds: as Suno wrote them
    return lean


def render(snapshot: Mapping[str, Any]) -> str:
    """The snapshot as the text kept in the repository: the same for the same tools."""
    return json.dumps(snapshot, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def changes(old: Schemas, new: Schemas) -> list[str]:
    """What differs between two sets of schemas, one line a change."""
    lines = [f"+ {tool}: new tool" for tool in sorted(set(new) - set(old))]
    lines += [f"- {tool}: gone" for tool in sorted(set(old) - set(new))]
    for tool in sorted(set(old) & set(new)):
        before, after = old[tool], new[tool]
        had, has = before.get("properties") or {}, after.get("properties") or {}
        needed, needs = set(before.get("required") or []), set(after.get("required") or [])
        lines += [f"+ {tool}: new argument {name}" for name in sorted(set(has) - set(had))]
        lines += [f"- {tool}: argument {name} gone" for name in sorted(set(had) - set(has))]
        lines += [
            f"~ {tool}: argument {name} changed"
            for name in sorted(set(had) & set(has)) if had[name] != has[name]
        ]
        lines += [f"! {tool}: {name} is now required" for name in sorted((needs - needed) & set(has))]
        lines += [f"~ {tool}: {name} is no longer required" for name in sorted((needed - needs) & set(has))]
        rest_before = {key: value for key, value in before.items() if key not in ("properties", "required")}
        rest_after = {key: value for key, value in after.items() if key not in ("properties", "required")}
        if rest_before != rest_after:
            lines.append(f"~ {tool}: the schema itself changed")
    return lines


def main(argv: list[str], snapshot: Path = SNAPSHOT) -> int:
    """Rewrite the snapshot from a dump and print what changed."""
    if len(argv) != 1:
        print(f"usage: {REFRESH}", file=sys.stderr)
        return 2
    try:
        fresh = snapshot_from(json.loads(Path(argv[0]).read_text(encoding="utf-8")))
    except (OSError, ValueError) as exc:
        print(f"{argv[0]}: {exc}", file=sys.stderr)
        return 1
    try:
        old = json.loads(snapshot.read_text(encoding="utf-8"))["tools"]
    except (OSError, ValueError, KeyError, TypeError):
        old = {}
    snapshot.write_text(render(fresh), encoding="utf-8")
    changed = changes(old, fresh["tools"])
    print(f"{len(fresh['tools'])} tools written to {snapshot}")
    print("\n".join(changed) if changed else "nothing changed")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
