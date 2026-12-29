"""Host-specific recovery must work before a music workspace is configured."""

import re

import pytest

pytestmark = pytest.mark.plugin


def test_health_check_selects_the_host_before_tool_search(skills_dir):
    text = (skills_dir / "health-check/SKILL.md").read_text(encoding="utf-8")
    workflow = text.split("## Workflow", 1)[1]
    codex, heading, claude = workflow.partition("### Claude Code")
    assert heading and 'health_check(runtime="codex")' in codex
    assert "not_checked" in codex and "$bitwize-music:setup mcp" in codex
    assert "ToolSearch" not in codex and "ToolSearch" in claude
    assert "diagnose" not in codex and "`diagnose`" in claude


@pytest.fixture
def codex_suno_guide(reference_dir):
    guide = (reference_dir / "suno/mcp-api-mapping.md").read_text(encoding="utf-8")
    return guide.split("### Codex", 1)[1].split("### Claude Code", 1)[0]


@pytest.mark.parametrize("skill", ["generate", "check-take", "release-director"])
def test_suno_recovery_offers_codex_sign_in(skills_dir, codex_suno_guide, skill):
    text = (skills_dir / skill / "SKILL.md").read_text(encoding="utf-8")
    assert "](../../reference/suno/mcp-api-mapping.md#codex)" in text
    assert "codex mcp list" in codex_suno_guide
    assert "`codex mcp login <server-name>`" in codex_suno_guide
    assert "claude mcp add" not in codex_suno_guide


def test_cover_permission_error_requires_reauthorization_before_retry(skills_dir, codex_suno_guide):
    text = (skills_dir / "release-director/SKILL.md").read_text(encoding="utf-8")
    covers = text.split("**Song covers on suno.com**", 1)[1].split("**The album on suno.com**", 1)[0]
    forbidden = covers.split("`403`", 1)[1].split("`503`", 1)[0]
    assert "`visuals`" in forbidden and "`library:write`" in forbidden
    assert "reauthorize" in forbidden and "already signed in" in forbidden
    assert "only after" in forbidden and "`/mcp`" in forbidden
    assert "](../../reference/suno/mcp-api-mapping.md#codex)" in forbidden
    assert "do not retry" in forbidden.lower()


def test_cover_reauthorization_keeps_every_other_permission(codex_suno_guide):
    """`codex mcp login --scopes` replaces the scopes Codex asks for, so a short list drops the rest."""
    published = {
        "api:v0", "credits:spend", "download", "library:read", "library:search",
        "library:write", "offline_access", "profile:read",
    }
    commands = re.findall(r"codex mcp login <server-name> --scopes (\S+)", codex_suno_guide)
    assert len(commands) == 1
    assert set(commands[0].split(",")) == published | {"visuals"}
