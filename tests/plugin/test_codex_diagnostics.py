"""Host-specific recovery must work before a music workspace is configured."""

import pytest

pytestmark = pytest.mark.plugin


def test_health_check_selects_the_host_before_tool_search(skills_dir):
    text = (skills_dir / "health-check/SKILL.md").read_text(encoding="utf-8")
    workflow = text.split("## Workflow", 1)[1]
    codex, heading, claude = workflow.partition("### Claude Code")
    assert heading and 'health_check(runtime="codex")' in codex
    assert "not_checked" in codex and "$bitwize-music:setup mcp" in codex
    assert "ToolSearch" not in codex and "ToolSearch" in claude


@pytest.mark.parametrize("skill", ["generate", "check-take", "release-director"])
def test_suno_recovery_offers_codex_sign_in(skills_dir, reference_dir, skill):
    text = (skills_dir / skill / "SKILL.md").read_text(encoding="utf-8")
    assert "](../../reference/suno/mcp-api-mapping.md#codex)" in text
    guide = (reference_dir / "suno/mcp-api-mapping.md").read_text(encoding="utf-8")
    codex = guide.split("### Codex", 1)[1].split("### Claude Code", 1)[0]
    assert "codex mcp list" in codex and "codex mcp login <server-name>" in codex
    assert "claude mcp add" not in codex


def test_cover_permission_error_requires_reauthorization_before_retry(skills_dir):
    text = (skills_dir / "release-director/SKILL.md").read_text(encoding="utf-8")
    covers = text.split("**Song covers on suno.com**", 1)[1].split("**The album on suno.com**", 1)[0]
    forbidden = covers.split("`403`", 1)[1].split("`503`", 1)[0]
    assert "`visuals`" in forbidden and "`library:write`" in forbidden
    assert "reauthorize" in forbidden and "already signed in" in forbidden
    assert "only after" in forbidden and "`/mcp`" in forbidden
