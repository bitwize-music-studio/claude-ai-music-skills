"""Contract checks for Codex workflows that start without a trusted hook."""

import json

import pytest

pytestmark = pytest.mark.plugin

GUIDE = "](../../reference/runtime-compatibility.md#direct-entry-in-codex)"
UTILITIES = ("about", "genre-creator", "help", "test")


def first_instruction(skill_dir):
    """Skip frontmatter and titles, including skills with no Input field."""
    skill = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
    body = skill.split("\n---\n", 1)[1].strip()
    return next(part for part in body.split("\n\n") if not part.startswith("#"))


class TestCodexDirectEntry:
    """The direct entry points load shared guidance without a startup hook."""

    @pytest.mark.parametrize(
        ("prompt_index", "skill_name"), [(1, "lyric-writer"), (2, "suno-engineer")]
    )
    def test_starter_prompt_names_its_entry_skill(self, project_root, prompt_index, skill_name):
        manifest = (project_root / ".codex-plugin/plugin.json").read_text(encoding="utf-8")
        prompt = json.loads(manifest)["interface"]["defaultPrompt"][prompt_index]

        assert f"$bitwize-music:{skill_name}" in prompt

    def test_workspace_skills_load_guidance_first(self, all_skill_dirs):
        # Startup and diagnostics must also work before a workspace is ready.
        startup = {"setup", "configure", "health-check", "session-start", "resume"}
        for path in all_skill_dirs:
            if path.name in startup or path.name in UTILITIES:
                continue
            opening = first_instruction(path)
            assert "In Codex" in opening and GUIDE in opening, path.name

    @pytest.mark.parametrize("skill_name", ["session-start", "resume"])
    def test_startup_loads_both_installed_guides(self, skills_dir, skill_name):
        guide = (skills_dir / skill_name / "codex.md").read_text(encoding="utf-8")
        assert "](../../reference/runtime-compatibility.md)" in guide
        assert "](../../reference/plugin-rules.md)" in guide

    def test_shared_rules_allow_direct_entry_without_the_hook(self, reference_dir):
        rules = (reference_dir / "plugin-rules.md").read_text(encoding="utf-8")
        start = rules.split("## Session start", 1)[1].split("\n## ", 1)[0]
        exception, fallback, default = start.partition("Otherwise")
        assert "In Codex" in exception and "direct-entry guide" in exception
        assert "instead of running `session-start`" in exception
        assert fallback and "/bitwize-music:session-start" in default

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

    def test_resume_checks_current_workspace_before_online_lookup(self, skills_dir):
        guide = (skills_dir / "resume/codex.md").read_text(encoding="utf-8")
        online = guide.split("## When MCP is connected", 1)[1].split(
            "## When MCP is unavailable", 1
        )[0]
        assert GUIDE in online
        assert online.index(GUIDE) < online.index("album lookup")
        assert "do not switch to the offline procedure" in online

        offline = guide.split("## When MCP is unavailable", 1)[1]
        assert "read-only" in offline and "config.yaml" in offline
        assert "Leave the album files" in offline

    def test_session_start_checks_current_workspace_before_loading_state(self, skills_dir):
        guide = (skills_dir / "session-start/codex.md").read_text(encoding="utf-8")
        before_health, health, after_health = guide.partition('health_check(runtime="codex")')
        assert health and GUIDE in before_health
        assert "get_config(require_current=True)" in before_health
        assert "do not use the offline" in before_health
        assert after_health.index("**Step 1.6.") < after_health.index('load_override("CLAUDE.md")')
        assert "When MCP is unavailable" in after_health
        assert "read-only report" in after_health

    @pytest.mark.parametrize("skill_name", UTILITIES)
    def test_utility_resolves_paths_without_setup(self, skills_dir, skill_name):
        opening = first_instruction(skills_dir / skill_name)
        assert "](../../reference/runtime-compatibility.md#resolve-the-installed-plugin-root)" in opening
        assert "#direct-entry-in-codex" not in opening

    def test_genre_creator_requires_a_separate_checkout_before_writing(self, skills_dir):
        skill = (skills_dir / "genre-creator/SKILL.md").read_text(encoding="utf-8")
        opening = skill.split("## Your Task", 1)[1].split("## Workflow", 1)[0]
        codex, heading, claude = opening.partition("In Claude Code")
        assert "read-only" in codex and "source checkout" in codex
        assert "user" in codex and "confirm" in codex
        assert "`.git`" in codex and "`genres/INDEX.md`" in codex and "both preset files" in codex
        assert "all four" in codex and "outside the installed" in codex
        assert "draft" in codex and "without writing" in codex
        assert "${CLAUDE_PLUGIN_ROOT}" not in codex
        assert heading and "${CLAUDE_PLUGIN_ROOT}" in claude

    def test_tutorial_help_works_before_workspace_setup(self, skills_dir):
        opening = first_instruction(skills_dir / "tutorial")
        help_text, resume, workflow = opening.partition("`resume`")
        assert "`help`" in help_text and "#resolve-the-installed-plugin-root" in help_text
        assert "#direct-entry-in-codex" not in help_text
        assert resume and "#direct-entry-in-codex" in workflow

    def test_setup_can_bootstrap_without_a_working_server(self, skills_dir):
        skill = (skills_dir / "setup/SKILL.md").read_text(encoding="utf-8")
        opening = skill.split("## Your Task", 1)[0]
        assert "](../../reference/runtime-compatibility.md#setup-in-codex)" in opening
        assert "#direct-entry-in-codex" not in opening

    @pytest.mark.parametrize(
        ("name", "standalone"),
        [("voice-checker", "standalone prose file"), ("plagiarism-checker", "pasted lyrics")],
    )
    def test_standalone_reviews_do_not_require_album_setup(self, skills_dir, name, standalone):
        opening = first_instruction(skills_dir / name)
        review, target, album = opening.partition("For album or track requests")
        assert standalone in review and "#skill-names-and-inputs" in review
        assert GUIDE not in review and target and GUIDE in album

    def test_pasted_pronunciation_scan_can_run_before_setup(self, skills_dir):
        opening = first_instruction(skills_dir / "pronunciation-specialist")
        standalone, target, workspace = opening.partition("For track files")
        assert "pasted lyrics" in standalone and "~/.bitwize-music/config.yaml" in standalone
        assert "check_homographs" in standalone and "Skip overrides" in standalone
        assert GUIDE not in standalone and target and GUIDE in workspace

    def test_voice_account_commands_do_not_require_an_album(self, skills_dir):
        opening = first_instruction(skills_dir / "suno-voice")
        account, target, workspace = opening.partition("To set or remove")
        assert "`list`" in account and "`create`" in account and "Step 2" in account
        assert GUIDE not in account and target and GUIDE in workspace

    def test_mastering_advice_can_use_bundled_presets_before_setup(self, skills_dir):
        opening = first_instruction(skills_dir / "mastering-engineer")
        advice, target, workspace = opening.partition("For audio files")
        assert "general advice" in advice and "(genre-presets.md)" in advice
        assert "custom presets" in workspace
        assert GUIDE not in advice and target and GUIDE in workspace

    def test_next_step_uses_verification_phase_before_track_status(self, skills_dir):
        # The session/resume E2E fixture has two Not Started tracks and one pending source.
        text = (skills_dir / "next-step/SKILL.md").read_text(encoding="utf-8")
        decision = text.split("## Decision Tree", 1)[1]
        before, status_rule, _ = decision.partition('Album has tracks with status "Not Started"')
        assert status_rule and "get_album_progress" in before
        assert "`Verification`" in before and "/bitwize-music:verify-sources" in before
        # Every host follows it, as in resume: only the direct-entry line is Codex's own.
        assert "In Codex" not in before
