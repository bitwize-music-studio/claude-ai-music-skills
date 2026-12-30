"""Shared pytest fixtures for plugin and unit tests."""

import os
import sys
import types
from pathlib import Path
from typing import Any, Dict

import pytest

# Ensure project root is on sys.path for imports
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from tests import sharding
from tests.suno_contract import Watch as SunoWatch
from tests.fixtures.audio import (
    make_bass,
    make_bright,
    make_clicks_and_pops,
    make_clipping,
    make_drums,
    make_full_mix,
    make_noisy,
    make_phase_partial,
    make_phase_problem,
    make_silent_gaps,
    make_vocal,
    write_wav,
)
from tools.state.parsers import parse_frontmatter


@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(config, items):
    """Keep only this CI shard's tests when PYTEST_SHARD="i/n" is set.

    trylast: shard positions are taken after -k/-m deselection, so every
    shard of a run splits the same final list. See tests/sharding.py.
    """
    spec = os.environ.get(sharding.ENV_VAR)
    if not spec:
        return
    try:
        index, total = sharding.parse_shard(spec)
    except ValueError as exc:
        raise pytest.UsageError(str(exc)) from exc
    kept, dropped = sharding.split(items, index, total)
    if dropped:
        config.hook.pytest_deselected(items=dropped)
        items[:] = kept


SERVER_PY = str(
    (PROJECT_ROOT / "servers" / "bitwize-music-server" / "server.py").resolve()
)


def _server_copies(request):
    """Every loaded copy of server.py: in sys.modules, or held by the test's module.

    The server tests load server.py with ``spec_from_file_location`` +
    ``exec_module`` and keep it in a module global (``server = _import_server()``)
    without registering it in ``sys.modules``, so a ``sys.modules`` scan alone
    finds none of them. The test's own module globals do.
    """
    candidates = list(sys.modules.values())
    try:
        test_module = request.module
    except AttributeError:  # an item outside a Python module (a doctest file)
        test_module = None
    if test_module is not None:
        candidates += [v for v in vars(test_module).values() if isinstance(v, types.ModuleType)]
    seen = set()
    for module in candidates:
        module_file = getattr(module, "__file__", None)
        # Cheap basename short-circuit before the resolve() so the scan stays
        # a string comparison for the thousands of non-matching modules.
        if not module_file or not module_file.endswith("server.py") or id(module) in seen:
            continue
        if str(Path(module_file).resolve()) != SERVER_PY:
            continue
        seen.add(id(module))
        yield module


@pytest.fixture(autouse=True)
def _isolate_state_cache(monkeypatch, tmp_path, request):
    """Redirect the state-cache indexer away from the real ~/.bitwize-music cache.

    Many flows funnel through ``tools.state.indexer.write_state``/``read_state``
    (master_album's status_update stage, rename, streaming URL updates, album
    status transitions, cache rebuilds, ...). Several call sites import
    ``write_state`` lazily inside the calling function
    (``from tools.state.indexer import write_state``), so patching a *different*
    module's attribute (e.g. ``server.write_state``) does not intercept them —
    only patching the globals ``write_state`` itself reads
    (``tools.state.indexer.CACHE_DIR`` / ``STATE_FILE`` / ``LOCK_FILE``) works
    regardless of how/where the function was imported. A test file that forgot
    (or incorrectly targeted) this patch was silently clobbering a developer's
    real state.json with fixture data on every full-suite run. This autouse
    fixture makes every test safe by default; tests that need a specific cache
    path (e.g. test_indexer.py) can still monkeypatch.setattr(indexer, ...)
    themselves afterward — that simply overrides this for that test.

    The MCP server module needs the same treatment separately: server.py does
    ``from tools.state.indexer import STATE_FILE, CONFIG_FILE`` — a by-VALUE
    copy — and StateCache._is_stale() / _update_mtimes() stat those module
    globals, so patching the indexer alone still leaves server-module code
    statting the developer's real ~/.bitwize-music files (read-only, but a
    concurrent session touching them mid-test can spuriously flip _is_stale).
    Test files load server.py under assorted names via
    importlib.util.spec_from_file_location ("state_server",
    "state_server_features", "state_server_streaming", ...) and hold it in a
    module global without registering it in sys.modules, so match copies by
    __file__, in sys.modules and in the test module's globals (_server_copies),
    and patch every copy.
    """
    import tools.state.indexer as indexer_mod

    cache_dir = tmp_path / "_isolated_state_cache"
    monkeypatch.setattr(indexer_mod, "CACHE_DIR", cache_dir)
    monkeypatch.setattr(indexer_mod, "STATE_FILE", cache_dir / "state.json")
    monkeypatch.setattr(indexer_mod, "LOCK_FILE", cache_dir / "state.lock")
    # The MCP server refreshes its state when config.yaml is newer than the state.
    # Off by default here: a test that hands the cache a sample state next to a mock
    # config file would otherwise read the developer's real config and rescan their
    # library. The tests of that refresh turn it back on. Patched on the indexer
    # because it is one module however many copies of server.py the tests load.
    monkeypatch.setattr(indexer_mod, "AUTO_REFRESH_ON_CONFIG_CHANGE", False)

    for module in _server_copies(request):
        monkeypatch.setattr(module, "STATE_FILE", cache_dir / "state.json")
        monkeypatch.setattr(module, "CONFIG_FILE", cache_dir / "config.yaml")


# The developer's real config, and the names the plugin's modules keep their own
# by-value copy of its path under (computed from Path.home() at import).
_REAL_CONFIG = Path.home() / ".bitwize-music" / "config.yaml"
_CONFIG_PATH_ATTRS = ("CONFIG_PATH", "CONFIG_FILE", "_CONFIG_PATH")


@pytest.fixture(autouse=True)
def _isolate_real_config(monkeypatch, tmp_path):
    """Give every test the view CI has: no ~/.bitwize-music/config.yaml.

    CI has no config, so the suite is written for none. On a developer's
    machine the real one leaked in: ``load_config`` (and through it the
    overrides folder's mastering presets) and the indexer's ``read_config``
    read it, and ``tools.database.connection``, ``tools.mixing.mix_tracks`` and
    ``tools.mastering.master_tracks`` keep their own copy of its path. A test
    then passed on CI and failed locally, or the other way round.

    Every ``tools.*`` module already imported whose copy of the path is the real
    one is pointed at a file that does not exist. Test files import the modules
    they use at the top, so they are loaded before this runs; a module first
    imported inside a test keeps the real path. Tests that need a config write
    one and patch the module themselves, which overrides this.
    """
    import tools.shared.config  # noqa: F401  (the copy every other reader shares)
    import tools.state.indexer  # noqa: F401

    missing = tmp_path / "_isolated_config" / "config.yaml"
    for name, module in list(sys.modules.items()):
        if module is None or not (name == "tools" or name.startswith("tools.")):
            continue
        for attr in _CONFIG_PATH_ATTRS:
            if getattr(module, attr, None) == _REAL_CONFIG:
                monkeypatch.setattr(module, attr, missing)


@pytest.fixture(autouse=True)
def _isolate_iterm(monkeypatch, tmp_path):
    """Keep every test away from the developer's real iTerm2.

    ``tools.playback.iterm`` drives iTerm2 with AppleScript and keeps its
    browser profiles in ~/Library/Application Support/iTerm2/DynamicProfiles.
    Neither lives under the state cache, so the fixture above does not cover
    them. A suite run inside iTerm2 must never split the developer's terminal,
    close their panes or delete their profiles — and ``close_panes`` removes
    the profiles file even when it has no pane to close. Tests that exercise
    the module install their own fake over these.
    """
    import tools.playback.iterm as iterm_mod

    def _refuse(script, *args):
        raise AssertionError(
            "a test reached real AppleScript - fake tools.playback.iterm._osascript"
        )

    monkeypatch.setattr(iterm_mod, "_osascript", _refuse)
    monkeypatch.setattr(iterm_mod, "_plugin_installed", lambda: False)
    monkeypatch.setattr(
        iterm_mod, "dynamic_profiles_dir", lambda: tmp_path / "_isolated_iterm_profiles"
    )


SERVER_DIR = PROJECT_ROOT / "servers" / "bitwize-music-server"


class _EmptyStateCache:
    """A state cache holding no albums, what the server has before its first scan."""

    def __init__(self) -> None:
        self._state: dict[str, Any] = {"albums": {}, "ideas": {}, "session": {}}

    def get_state(self) -> dict[str, Any]:
        return self._state

    def get_state_ref(self) -> dict[str, Any]:
        return self._state


@pytest.fixture(autouse=True)
def _isolate_handler_state_cache(monkeypatch):
    """Give every test the server's state cache it started with, or an empty one.

    ``handlers._shared.cache`` is ``None`` until ``server.py`` sets it, and the
    handlers read it directly (``_track_fade_out``, ``_derive_album_genre``, the
    gates). A test that drives a handler without loading ``server.py`` or
    installing a fake cache therefore passed only when an earlier test on the
    same xdist worker had left a cache behind, and failed when run alone or
    sharded differently (#651, #670). Other tests assigned ``_shared.cache``
    directly and never put it back, which is how caches got left behind.

    So for every test: when there is no cache, install an empty one; either
    way, restore the original afterwards, however the test changed it. A test
    that needs ``cache is None`` still sets it itself (``patch.object`` or
    assignment), which runs after this.
    """
    if str(SERVER_DIR) not in sys.path:
        # Appended, not inserted first, so server.py cannot shadow anything.
        sys.path.append(str(SERVER_DIR))
    try:
        import handlers._shared as shared
    except ImportError:
        return
    original = shared.cache
    # setattr records the original for monkeypatch to restore at teardown, even
    # when the value is unchanged here.
    monkeypatch.setattr(shared, "cache", original if original is not None else _EmptyStateCache())


@pytest.fixture(autouse=True)
def _isolate_browser_launch(monkeypatch):
    """Keep every test from starting a real browser app.

    ``tools.playback.browser`` opens a browser the user named through macOS
    ``open -a``, or by running its program elsewhere. A suite run must never
    open windows on the developer's desktop. Tests that exercise it install
    their own fakes over these.
    """
    import tools.playback.browser as browser_mod

    def _refuse(argv, *args, **kwargs):
        raise AssertionError(
            "a test reached a real browser launch - fake tools.playback.browser._run_open/_spawn"
        )

    monkeypatch.setattr(browser_mod, "_run_open", _refuse)
    monkeypatch.setattr(browser_mod, "_spawn", _refuse)


@pytest.fixture(autouse=True)
def _reset_warned_bad_values():
    """Reset the shared coercers' once-per-process warn dedup (#556).

    `tools.shared.config.coerce_yaml_bool`/`coerce_yaml_float` now warn on
    a given (setting, bad value) pair only once per process, to stop a
    persistently bad override from logging identical text once per stem
    per track. That is a real process-lifetime cache — exactly the kind
    of global state that makes test order matter: two tests in different
    files asserting "this bad value warns" for the *same* (context,
    value) pair would see only the first one actually log, since the
    dedup set is shared across the whole pytest session. Clearing it
    before every test keeps each test's warning assertions independent of
    what ran before it, while still exercising the real dedup logic
    within any single test.
    """
    import tools.shared.config as shared_config
    shared_config._WARNED_BAD_VALUES.clear()


@pytest.fixture(autouse=True)
def suno_contract(monkeypatch):
    """Fail a test whose handlers built a request Suno's schemas refuse (#726).

    The plugin never calls Suno: a handler builds a request and a skill sends
    it. So nothing in a test run would notice a request that Suno's server
    refuses. This looks at every answer the Suno handlers give during the test
    (``tests/suno_contract.py``) and, when the test ends, fails it for a
    request the recorded schemas would not take, naming the tool and the
    argument. A handler's own "don't send this" (``supported`` or ``ready``
    false) is respected.

    A test can ask for the fixture to see what was looked at:
    ``suno_contract.checked`` lists the tool of each request.
    """
    watch = SunoWatch()
    watch.install(monkeypatch)
    yield watch
    failure = watch.failure()
    if failure:
        pytest.fail(failure, pytrace=False)


@pytest.fixture(scope="session")
def project_root() -> Path:
    """Path to the repository root."""
    return PROJECT_ROOT


@pytest.fixture(scope="session")
def skills_dir(project_root) -> Path:
    """Path to skills/ directory."""
    return project_root / "skills"


@pytest.fixture(scope="session")
def templates_dir(project_root) -> Path:
    """Path to templates/ directory."""
    return project_root / "templates"


@pytest.fixture(scope="session")
def reference_dir(project_root) -> Path:
    """Path to reference/ directory."""
    return project_root / "reference"


@pytest.fixture(scope="session")
def genres_dir(project_root) -> Path:
    """Path to genres/ directory."""
    return project_root / "genres"


@pytest.fixture(scope="session")
def config_dir(project_root) -> Path:
    """Path to config/ directory."""
    return project_root / "config"


@pytest.fixture(scope="session")
def all_skill_dirs(skills_dir) -> list:
    """List of all skill directory paths."""
    if not skills_dir.exists():
        return []
    return sorted(
        d for d in skills_dir.iterdir()
        if d.is_dir() and not d.name.startswith('.')
    )


@pytest.fixture(scope="session")
def all_skill_frontmatter(all_skill_dirs) -> Dict[str, Dict[str, Any]]:
    """Dict of skill_name -> parsed frontmatter for all skills."""
    skills = {}
    for skill_dir in all_skill_dirs:
        skill_md = skill_dir / "SKILL.md"
        if not skill_md.exists():
            skills[skill_dir.name] = {'_error': 'Missing SKILL.md'}
            continue

        content = skill_md.read_text(encoding="utf-8")
        frontmatter = parse_frontmatter(content)

        if not frontmatter and not content.startswith('---'):
            frontmatter = {'_error': 'No frontmatter (missing opening ---)'}
        elif not frontmatter and content.startswith('---'):
            frontmatter = {'_error': 'No frontmatter (missing closing ---)'}

        frontmatter['_path'] = str(skill_md)
        frontmatter['_content'] = content
        skills[skill_dir.name] = frontmatter

    return skills


def _expand_imports(path: Path, seen: set[Path] | None = None) -> str:
    """A memory file's text with its ``@path`` import lines replaced by the files.

    Claude Code expands a line that is just ``@some/file.md`` into that file's
    contents. Since #664 ``CLAUDE.md`` is only ``@AGENTS.md`` and
    ``@reference/plugin-rules.md``, so the instructions a session in this repo
    gets are the expanded text, not the two lines.
    """
    seen = set() if seen is None else seen
    path = path.resolve()
    if path in seen or not path.exists():
        return ""
    seen.add(path)
    parts = []
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped.startswith("@") and " " not in stripped and len(stripped) > 1:
            parts.append(_expand_imports(path.parent / stripped[1:], seen))
        else:
            parts.append(line)
    return "\n".join(parts) + "\n"


@pytest.fixture(scope="session")
def claude_md_content(project_root) -> str:
    """The instructions CLAUDE.md gives a session, ``@`` imports expanded.

    That is ``AGENTS.md`` (contributor rules) plus ``reference/plugin-rules.md``
    (the rules the SessionStart hook gives plugin users).
    """
    return _expand_imports(project_root / "CLAUDE.md")


# ---------------------------------------------------------------------------
# Audio fixtures — see tests/fixtures/audio/__init__.py for generators
# ---------------------------------------------------------------------------


@pytest.fixture
def vocal_wav(tmp_path):
    """Formant-shaped vocal with sibilant bursts."""
    data, rate = make_vocal()
    return write_wav(str(tmp_path / "vocal.wav"), data, rate)


@pytest.fixture
def drums_wav(tmp_path):
    """Sharp transients with exponential decay."""
    data, rate = make_drums()
    return write_wav(str(tmp_path / "drums.wav"), data, rate)


@pytest.fixture
def bass_wav(tmp_path):
    """80 Hz fundamental + harmonics."""
    data, rate = make_bass()
    return write_wav(str(tmp_path / "bass.wav"), data, rate)


@pytest.fixture
def full_mix_wav(tmp_path):
    """Layered vocal + drums + bass mix."""
    data, rate = make_full_mix()
    return write_wav(str(tmp_path / "full_mix.wav"), data, rate)


@pytest.fixture
def clipping_wav(tmp_path):
    """Hard-clipped signal (should fail QC)."""
    data, rate = make_clipping()
    return write_wav(str(tmp_path / "clipping.wav"), data, rate)


@pytest.fixture
def phase_problem_wav(tmp_path):
    """Phase-inverted stereo (should fail mono compat)."""
    data, rate = make_phase_problem()
    return write_wav(str(tmp_path / "phase_problem.wav"), data, rate)


@pytest.fixture
def bright_wav(tmp_path):
    """Excessive high-frequency energy (should trigger tinniness)."""
    data, rate = make_bright()
    return write_wav(str(tmp_path / "bright.wav"), data, rate)


@pytest.fixture
def noisy_wav(tmp_path):
    """Signal with elevated noise floor."""
    data, rate = make_noisy()
    return write_wav(str(tmp_path / "noisy.wav"), data, rate)


@pytest.fixture
def clicks_and_pops_wav(tmp_path):
    """Tonal bed + musical transients + injected single-sample spikes."""
    data, rate = make_clicks_and_pops()
    return write_wav(str(tmp_path / "clicks_and_pops.wav"), data, rate)


@pytest.fixture
def silent_gaps_wav(tmp_path):
    """2s audio + 1s silent gap + 2s audio (should fail silence QC)."""
    data, rate = make_silent_gaps()
    return write_wav(str(tmp_path / "silent_gaps.wav"), data, rate)


@pytest.fixture
def phase_partial_wav(tmp_path):
    """90-degree phase shift on R channel — partial cancellation in mono."""
    data, rate = make_phase_partial()
    return write_wav(str(tmp_path / "phase_partial.wav"), data, rate)


@pytest.fixture
def stem_dir(tmp_path):
    """Directory with per-stem WAV files for mixing tests."""
    stems = tmp_path / "stems" / "01-test-track"
    stems.mkdir(parents=True)

    for name, generator in [
        ("vocals", make_vocal),
        ("drums", make_drums),
        ("bass", make_bass),
    ]:
        data, rate = generator(duration=1.5)
        write_wav(str(stems / f"{name}.wav"), data, rate)

    return str(stems)
