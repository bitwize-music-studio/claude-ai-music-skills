"""Contract checks for Codex workflows that start without a trusted hook."""

import json

import pytest

pytestmark = pytest.mark.plugin


class TestCodexDirectEntry:
    """The direct entry points load shared guidance without a startup hook."""

    @pytest.mark.parametrize(
        ("prompt_index", "skill_name"), [(1, "lyric-writer"), (2, "suno-engineer")]
    )
    def test_starter_prompt_names_its_entry_skill(self, project_root, prompt_index, skill_name):
        manifest = (project_root / ".codex-plugin/plugin.json").read_text(encoding="utf-8")
        prompt = json.loads(manifest)["interface"]["defaultPrompt"][prompt_index]

        assert f"$bitwize-music:{skill_name}" in prompt

    @pytest.mark.parametrize(
        "skill_name",
        [
            "lyric-writer", "lyric-reviewer", "suno-engineer", "pre-generation-check", "generate",
            "new-album", "researcher", "import-audio", "mix-engineer",
            "album-art-director", "album-conceptualizer", "check-take", "cloud-uploader",
            "document-hunter", "edit-take", "extend-take", "listen", "lyric-video",
            "music-video", "promo-director", "pronunciation-specialist", "sound-effects",
            "suno-voice",
        ],
    )
    def test_skill_loads_guidance_before_its_workflow(self, skills_dir, skill_name):
        skill = (skills_dir / skill_name / "SKILL.md").read_text(encoding="utf-8")
        body = skill.split("\n---\n", 1)[1].strip()
        # Promo and cloud workflows start with prose instead of an Input field.
        _, opening, *_ = body.split("\n\n")
        assert "](../../reference/runtime-compatibility.md#direct-entry-in-codex)" in opening

    @pytest.mark.parametrize("skill_name", ["session-start", "resume"])
    def test_startup_loads_both_installed_guides(self, skills_dir, skill_name):
        guide = (skills_dir / skill_name / "codex.md").read_text(encoding="utf-8")
        assert "](../../reference/runtime-compatibility.md)" in guide
        assert "](../../reference/plugin-rules.md)" in guide

    def test_direct_entry_checks_config_before_loading_overrides(self, reference_dir):
        guide = (reference_dir / "runtime-compatibility.md").read_text(encoding="utf-8")
        _, heading, remaining = guide.partition("## Direct entry in Codex\n")

        assert heading
        section = remaining.split("\n## ", 1)[0]
        assert "](plugin-rules.md)" in section
        assert "](#resolve-the-installed-plugin-root)" in section
        before, check, after = section.partition("get_config(require_current=True)")
        assert check and "~/.bitwize-music/config.yaml" in before
        recovery, override, _ = after.partition('load_override("CLAUDE.md")')
        assert override and "rebuild_state" in recovery
        assert "stop" in recovery.lower() and "retry once" in recovery.lower()
