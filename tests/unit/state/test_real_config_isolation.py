#!/usr/bin/env python3
"""No test reads the developer's real ~/.bitwize-music/config.yaml.

CI has no config, so every test is written for that. A developer's real config
(a mastering preset in their overrides folder, or the file merely existing)
used to change results locally: ``conftest._isolate_state_cache`` redirected
the server module's ``CONFIG_FILE`` only for copies found in ``sys.modules``,
and the server tests load ``server.py`` without registering it there, while
``load_config``, ``read_config`` and the mixing, mastering and database
modules read the real file directly. These tests hold the fixture to the
CI-equivalent view.
"""

from __future__ import annotations

import importlib
import importlib.util
import sys
import types
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

SERVER_PATH = PROJECT_ROOT / "servers" / "bitwize-music-server" / "server.py"
REAL_CONFIG = Path.home() / ".bitwize-music" / "config.yaml"
REAL_STATE = Path.home() / ".bitwize-music" / "cache" / "state.json"

# Mock MCP SDK if not installed (same pattern as test_handlers_generation.py)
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
    """Load server.py the way the server tests do: held here, not in sys.modules."""
    spec = importlib.util.spec_from_file_location("state_server_config_isolation", SERVER_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


server = _import_server()

# Modules that work out the config path themselves. Imported here, at the top, as
# test files do: the fixture redirects modules loaded before the test runs.
_OWN_COPIES = {}
for _name, _attr in (
    ("tools.database.connection", "CONFIG_PATH"),
    ("tools.mixing.mix_tracks", "_CONFIG_PATH"),
    ("tools.mastering.master_tracks", "_CONFIG_PATH"),
):
    try:
        _OWN_COPIES[_name] = (importlib.import_module(_name), _attr)
    except ImportError:  # optional runtime packages not installed
        _OWN_COPIES[_name] = (None, _attr)


def test_the_server_copy_this_module_holds_is_redirected():
    assert "state_server_config_isolation" not in sys.modules
    assert server.CONFIG_FILE != REAL_CONFIG
    assert server.STATE_FILE != REAL_STATE


def test_a_rebuild_sees_no_config_as_ci_does():
    result = server.StateCache().rebuild()
    assert result["error"].startswith("Config not found at ")


def test_the_shared_and_indexer_readers_find_no_config():
    import tools.shared.config as shared_config
    import tools.state.indexer as indexer

    assert shared_config.CONFIG_PATH != REAL_CONFIG
    assert indexer.CONFIG_FILE != REAL_CONFIG
    assert shared_config.load_config() is None
    assert indexer.read_config() is None


@pytest.mark.parametrize("module_name", sorted(_OWN_COPIES))
def test_modules_with_their_own_copy_are_redirected(module_name):
    module, attr = _OWN_COPIES[module_name]
    if module is None:
        pytest.skip(f"{module_name} not importable")
    assert getattr(module, attr) != REAL_CONFIG


def test_mastering_presets_are_the_shipped_ones():
    """A developer's overrides/mastering-presets.yaml must not move a genre's target."""
    from tools.mastering.config import build_effective_preset

    bundle = build_effective_preset(genre="electronic", source_sample_rate=44100)
    assert bundle["error"] is None
    assert bundle["targets"]["target_lufs"] == -14.0
    assert bundle["targets"]["ceiling_db"] == -1.0
