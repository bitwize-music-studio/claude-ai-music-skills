"""Tests for skill definitions: frontmatter, model refs, prerequisites, sections."""

import json
import os
import re
import sys
from pathlib import Path

import pytest

from tests import suno_contract

pytestmark = pytest.mark.plugin

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent


def _plugin_version() -> str | None:
    """Version declared in .claude-plugin/plugin.json, or None if unreadable."""
    plugin_json = PROJECT_ROOT / ".claude-plugin" / "plugin.json"
    try:
        return json.loads(plugin_json.read_text(encoding="utf-8")).get("version")
    except (OSError, ValueError):
        return None

# Required frontmatter fields
REQUIRED_SKILL_FIELDS = {'name', 'description', 'model'}

# Valid model values: tier aliases (auto-track the frontier model of that tier) or
# the special values inherit/default. Pinned model IDs are intentionally rejected —
# skills must use an alias so new model releases need no file edits.
MODEL_PATTERN = re.compile(r'^(opus|sonnet|haiku|inherit|default)$')

# Valid values for the `effort:` frontmatter field. Availability is
# model-dependent (e.g. xhigh is unsupported on Sonnet 4.6); Claude Code falls
# back to the highest supported level at or below the one set.
VALID_EFFORT = {'low', 'medium', 'high', 'xhigh', 'max'}

# Model tiers that honor the `effort:` setting. Haiku does NOT support effort,
# so setting it there is a no-op and we keep it off those skills.
EFFORT_CAPABLE_TIERS = {'opus', 'sonnet'}


def _model_tier(model: str) -> str:
    """Derive tier (opus/sonnet/haiku) from a model alias or pinned ID."""
    lowered = (model or '').lower()
    for tier in ('opus', 'sonnet', 'haiku'):
        if tier in lowered:
            return tier
    return 'unknown'

# Skills that require external dependencies
SKILLS_WITH_REQUIREMENTS = {
    'mastering-engineer': ['matchering', 'pyloudnorm', 'scipy', 'numpy', 'soundfile'],
    'mix-engineer': ['noisereduce', 'scipy', 'numpy', 'soundfile'],
    'promo-director': ['ffmpeg', 'pillow', 'librosa'],
    'sheet-music-publisher': ['AnthemScore', 'MuseScore', 'pypdf', 'reportlab'],
    'document-hunter': ['playwright', 'chromium'],
    'cloud-uploader': ['boto3'],
}

# System skills with non-standard structure
SYSTEM_SKILLS = {'about', 'help'}

# Required structural elements with accepted alternatives
REQUIRED_STRUCTURE = [
    (
        'agent title (# heading)',
        [r'^# .+'],
    ),
    (
        'task description',
        [r'^## Your Task', r'^## Purpose', r'^## Instructions'],
    ),
    (
        'procedural content',
        [r'^## .*Workflow', r'^## Step 1', r'^## Commands',
         r'^## Research Process', r'^## The \d+-Point Checklist',
         r'^## Domain Expertise', r'^## Key Skills',
         r'^## Output Format', r'^## Instructions',
         r'^## \d+\. '],
    ),
    (
        'closing guidance',
        [r'^## Remember', r'^## Important Notes', r'^## Common Mistakes',
         r'^## Implementation Notes', r'^## Error Handling',
         r'^## Troubleshooting', r'^## Adding New Tests',
         r'^## Technical Reference', r'^## Model Recommendation'],
    ),
]

# System skills to skip in SKILL_INDEX.md check
SKIP_SKILLS_INDEX = {'help', 'about', 'configure', 'test'}


def _skill_frontmatter(all_skill_frontmatter, skill_name: str) -> dict:
    """Return a named skill's parsed frontmatter, failing hard if unusable.

    A skill that is absent from skills/ or whose YAML frontmatter fails to
    parse is a broken plugin asset, not a reason to skip: skipping reports
    green for a shipped file that Claude Code cannot load. (On Windows a
    path/encoding failure surfaces here too, so a skip would hide an
    OS-specific breakage.)
    """
    fm = all_skill_frontmatter.get(skill_name)
    assert fm is not None, (
        f"Skill '{skill_name}' not found in skills/ — expected "
        f"skills/{skill_name}/SKILL.md"
    )
    assert '_error' not in fm, (
        f"skills/{skill_name}/SKILL.md frontmatter failed to parse: {fm['_error']}"
    )
    return fm


def _skill_content(all_skill_frontmatter, skill_name: str) -> str:
    """Return a named skill's SKILL.md body, failing hard if unusable."""
    return _skill_frontmatter(all_skill_frontmatter, skill_name).get('_content', '')


def _cache_dir_for_this_version() -> Path | None:
    """Plugin cache dir matching this checkout's version, or None if absent."""
    version = _plugin_version()
    if not version:
        return None
    cache_base = Path.home() / ".claude" / "plugins" / "cache" / "bitwize-music"
    if not cache_base.is_dir():
        return None
    for org_or_name in cache_base.iterdir():
        if not org_or_name.is_dir():
            continue
        candidate = org_or_name / version
        if (candidate / "skills").is_dir():
            return candidate
    return None


# Set to 1 where the plugin has just been installed (CI's plugin-install smoke
# job): the "no cache" skip then fails instead (#676).
REQUIRE_PLUGIN_CACHE_ENV = "BITWIZE_REQUIRE_PLUGIN_CACHE"


def _cached_skill_names() -> set:
    """Skill names in the plugin cache entry for this version.

    Skips when there is no cache entry for this exact version — the only
    honest "nothing to compare" state — unless BITWIZE_REQUIRE_PLUGIN_CACHE=1,
    where the plugin was just installed and a missing cache fails (#676).
    """
    cache_dir = _cache_dir_for_this_version()
    if cache_dir is None and os.environ.get(REQUIRE_PLUGIN_CACHE_ENV) == "1":
        pytest.fail(
            f"{REQUIRE_PLUGIN_CACHE_ENV}=1 but there is no plugin cache entry for "
            f"v{_plugin_version()} under ~/.claude/plugins/cache/bitwize-music"
        )
    if cache_dir is None:
        pytest.skip(
            f"No plugin cache entry for v{_plugin_version()} "
            f"(plugin not installed from the marketplace at this version) "
            f"— nothing to compare against"
        )
    return {p.parent.name for p in (cache_dir / "skills").glob("*/SKILL.md")}


@pytest.fixture(scope="module")
def cached_skills() -> set:
    """Skill names registered in the plugin cache entry for this version.

    See _cached_skill_names and TestSkillRegistrationIntegrity.
    """
    return _cached_skill_names()


class TestRequirePluginCacheFlag:
    """#676: in CI's plugin-install smoke job the registration tests must run;
    the flag turns their "no cache" skip into a failure."""

    def test_no_cache_skips_without_the_flag(self, monkeypatch):
        monkeypatch.delenv(REQUIRE_PLUGIN_CACHE_ENV, raising=False)
        monkeypatch.setattr(sys.modules[__name__], "_cache_dir_for_this_version", lambda: None)
        with pytest.raises(pytest.skip.Exception):
            _cached_skill_names()

    def test_no_cache_fails_with_the_flag(self, monkeypatch):
        monkeypatch.setenv(REQUIRE_PLUGIN_CACHE_ENV, "1")
        monkeypatch.setattr(sys.modules[__name__], "_cache_dir_for_this_version", lambda: None)
        with pytest.raises(pytest.fail.Exception, match=REQUIRE_PLUGIN_CACHE_ENV):
            _cached_skill_names()

    def test_cache_present_lists_its_skills(self, monkeypatch, tmp_path):
        monkeypatch.setenv(REQUIRE_PLUGIN_CACHE_ENV, "1")
        (tmp_path / "skills" / "resume").mkdir(parents=True)
        (tmp_path / "skills" / "resume" / "SKILL.md").write_text("x", encoding="utf-8")
        monkeypatch.setattr(sys.modules[__name__], "_cache_dir_for_this_version", lambda: tmp_path)
        assert _cached_skill_names() == {"resume"}


class TestSkillMdExists:
    """All skill directories must have a SKILL.md file."""

    def test_skill_md_exists(self, all_skill_dirs):
        missing = [
            d.name for d in all_skill_dirs
            if not (d / "SKILL.md").exists()
        ]
        assert not missing, f"Missing SKILL.md in: {', '.join(missing)}"


class TestFrontmatter:
    """All skills must have valid YAML frontmatter."""

    def test_all_frontmatter_valid(self, all_skill_frontmatter):
        errors = {
            name: fm['_error']
            for name, fm in all_skill_frontmatter.items()
            if '_error' in fm
        }
        assert not errors, f"Invalid frontmatter: {errors}"

    def test_required_fields(self, all_skill_frontmatter):
        missing = {}
        for name, fm in all_skill_frontmatter.items():
            if '_error' in fm:
                continue
            gaps = REQUIRED_SKILL_FIELDS - set(fm.keys())
            if gaps:
                missing[name] = gaps
        assert not missing, f"Missing required fields: {missing}"


class TestModelReferences:
    """All model references must match the valid pattern."""

    def test_model_format(self, all_skill_frontmatter):
        invalid = {}
        for name, fm in all_skill_frontmatter.items():
            if '_error' in fm:
                continue
            model = fm.get('model', '')
            if model and not MODEL_PATTERN.match(model):
                invalid[name] = model
        assert not invalid, f"Invalid model references: {invalid}"


class TestEffortLevels:
    """The `effort:` field must be valid and present on effort-capable skills."""

    def test_effort_value_valid(self, all_skill_frontmatter):
        invalid = {}
        for name, fm in all_skill_frontmatter.items():
            if '_error' in fm:
                continue
            effort = fm.get('effort')
            if effort is not None and effort not in VALID_EFFORT:
                invalid[name] = effort
        assert not invalid, (
            f"Invalid effort values (allowed: {sorted(VALID_EFFORT)}): {invalid}"
        )

    def test_effort_present_on_capable_skills(self, all_skill_frontmatter):
        missing = {}
        for name, fm in all_skill_frontmatter.items():
            if '_error' in fm:
                continue
            tier = _model_tier(fm.get('model', ''))
            if tier in EFFORT_CAPABLE_TIERS and not fm.get('effort'):
                missing[name] = tier
        assert not missing, (
            f"Opus/Sonnet skills must set an effort level: {missing}"
        )

    def test_effort_absent_on_haiku_skills(self, all_skill_frontmatter):
        # Haiku does not support effort; setting it is a misleading no-op.
        present = {}
        for name, fm in all_skill_frontmatter.items():
            if '_error' in fm:
                continue
            if _model_tier(fm.get('model', '')) == 'haiku' and fm.get('effort'):
                present[name] = fm.get('effort')
        assert not present, (
            f"Haiku skills must not set effort (unsupported, no-op): {present}"
        )


class TestRequirements:
    """Skills with external deps should have requirements field."""

    def test_requirements_field(self, all_skill_frontmatter):
        """Skills with external dependencies must declare a `requirements` field.

        Every skill in SKILLS_WITH_REQUIREMENTS ships today with a requirements
        field, so this is a real, currently-satisfied invariant — not advisory.
        Dropping the field would leave `/bitwize-music:setup` unable to see the
        skill's dependencies.
        """
        missing = []
        for skill_name, expected_deps in SKILLS_WITH_REQUIREMENTS.items():
            fm = _skill_frontmatter(all_skill_frontmatter, skill_name)
            if 'requirements' not in fm:
                missing.append(
                    f"{skill_name} uses {', '.join(expected_deps[:3])}... "
                    f"but has no requirements field"
                )
        assert not missing, (
            "Skills with external dependencies missing a `requirements` field:\n"
            + "\n".join(missing)
        )


class TestSkillSections:
    """Skills must have required structural sections."""

    def test_required_sections(self, all_skill_frontmatter):
        failures = []
        for skill_name, fm in all_skill_frontmatter.items():
            if '_error' in fm or skill_name in SYSTEM_SKILLS:
                continue
            content = fm.get('_content', '')
            for check_name, patterns in REQUIRED_STRUCTURE:
                found = any(
                    re.search(p, content, re.MULTILINE) for p in patterns
                )
                if not found:
                    failures.append(f"{skill_name}: missing {check_name}")
        assert not failures, "Missing sections:\n" + "\n".join(failures)


class TestSupportingFiles:
    """All supporting files referenced in SKILL.md must exist on disk."""

    SUPPORTING_FILE_PATTERN = re.compile(
        r'\[([^\]]+)\]\(([^)]+)\)',  # Markdown link [text](path)
    )

    def test_supporting_files_exist(self, all_skill_dirs, project_root):
        missing = []
        for skill_dir in all_skill_dirs:
            skill_md = skill_dir / "SKILL.md"
            if not skill_md.exists():
                continue

            content = skill_md.read_text()
            # Find the "## Supporting Files" section
            section_match = re.search(
                r'^## Supporting Files\s*\n(.*?)(?=\n---|\n## |\Z)',
                content,
                re.MULTILINE | re.DOTALL,
            )
            if not section_match:
                continue

            section = section_match.group(1)
            for match in self.SUPPORTING_FILE_PATTERN.finditer(section):
                ref_path = match.group(2)
                # Skip external links and anchors
                if ref_path.startswith(('http://', 'https://', '#', 'mailto:')):
                    continue
                # Absolute paths from plugin root (e.g., /reference/...)
                if ref_path.startswith('/'):
                    full_path = project_root / ref_path.lstrip('/')
                else:
                    full_path = skill_dir / ref_path
                if not full_path.exists():
                    missing.append(f"{skill_dir.name}/{ref_path}")

        assert not missing, (
            f"Missing supporting files: {', '.join(missing)}"
        )


class TestInstrumentalGuard:
    """Skills that process lyrics must have an Instrumental Guard section (#115)."""

    @pytest.mark.parametrize("skill_name", [
        'lyric-writer',
        'lyric-refiner',
        'lyric-reviewer',
        'pronunciation-specialist',
    ])
    def test_instrumental_guard_section(self, all_skill_frontmatter, skill_name):
        content = _skill_content(all_skill_frontmatter, skill_name)
        assert 'Instrumental Guard' in content, (
            f"{skill_name} SKILL.md missing 'Instrumental Guard' section"
        )


class TestPreGenInstrumental:
    """pre-generation-check must handle instrumental tracks (#115, #129)."""

    def test_instrumental_gate_skipping(self, all_skill_frontmatter):
        """pre-generation-check must document skipping gates for instrumental tracks."""
        content = _skill_content(all_skill_frontmatter, 'pre-generation-check')
        assert 'instrumental' in content.lower(), (
            "pre-generation-check SKILL.md missing instrumental gate skipping"
        )
        assert 'skip' in content.lower(), (
            "pre-generation-check SKILL.md missing skip logic for instrumental gates"
        )

    def test_instrumental_field_sync_validation(self, all_skill_frontmatter):
        """pre-generation-check must block on instrumental field mismatch (#129)."""
        content = _skill_content(all_skill_frontmatter, 'pre-generation-check')
        assert 'mismatch' in content.lower(), (
            "pre-generation-check SKILL.md missing instrumental field mismatch blocking"
        )


class TestGuidedRegeneration:
    """resume and next-step must support guided regeneration workflow (#116)."""

    @pytest.mark.parametrize("skill_name", ['resume', 'next-step'])
    def test_generation_log_rating_reference(self, all_skill_frontmatter, skill_name):
        """Skill must reference Generation Log Rating with checkmark."""
        content = _skill_content(all_skill_frontmatter, skill_name)
        assert 'Generation Log Rating' in content, (
            f"{skill_name} SKILL.md missing Generation Log Rating reference"
        )

    @pytest.mark.parametrize("skill_name", ['resume', 'next-step'])
    def test_batch_approve_workflow(self, all_skill_frontmatter, skill_name):
        """Skill must document batch-approve workflow."""
        content = _skill_content(all_skill_frontmatter, skill_name)
        assert 'batch-approve' in content, (
            f"{skill_name} SKILL.md missing batch-approve workflow documentation"
        )


class TestAlbumStatusManagement:
    """Album status flows must be documented (#118)."""

    def test_verify_sources_auto_advancement(self, all_skill_frontmatter):
        """verify-sources must document auto-advancement of album status."""
        content = _skill_content(all_skill_frontmatter, 'verify-sources')
        assert 'auto-advance' in content.lower() or 'auto advance' in content.lower(), (
            "verify-sources SKILL.md missing auto-advancement documentation"
        )

    def test_plugin_rules_documentary_album_flow(self, claude_md_content):
        """The plugin rules must give the documentary album status flow."""
        assert 'documentary only' in claude_md_content, (
            "reference/plugin-rules.md missing the documentary-only research statuses"
        )
        assert 'Research Complete' in claude_md_content, (
            "reference/plugin-rules.md missing 'Research Complete' status for documentary flow"
        )

    def test_status_tracking_documents_both_album_flows(self, reference_dir):
        """status-tracking.md must give the documentary and the standard album flows."""
        content = (reference_dir / "workflows" / "status-tracking.md").read_text(encoding="utf-8")
        assert 'Documentary' in content and 'Research Complete' in content, (
            "status-tracking.md missing the documentary album status flow"
        )
        assert 'Standard (non-documentary) albums' in content, (
            "status-tracking.md missing the standard album status flow"
        )


class TestInstrumentalFieldSyncValidation:
    """validate-album must warn on instrumental field mismatch (#129)."""

    def test_validate_album_mismatch_warning(self, all_skill_frontmatter):
        content = _skill_content(all_skill_frontmatter, 'validate-album')
        assert 'mismatch' in content.lower(), (
            "validate-album SKILL.md missing instrumental field mismatch warning"
        )


class TestSkillIndex:
    """All skills must be documented in SKILL_INDEX.md."""

    def test_skills_in_index(self, all_skill_frontmatter, reference_dir):
        skill_index_file = reference_dir / "SKILL_INDEX.md"
        assert skill_index_file.exists(), (
            "reference/SKILL_INDEX.md missing — it is a required plugin asset "
            "(reference/plugin-rules.md routes skill lookups through it)"
        )

        index_content = skill_index_file.read_text(encoding="utf-8")
        missing = []
        for skill_name in all_skill_frontmatter:
            if skill_name in SKIP_SKILLS_INDEX:
                continue
            if f"`{skill_name}`" not in index_content and f"/{skill_name}" not in index_content:
                missing.append(skill_name)

        assert not missing, f"Skills not in SKILL_INDEX.md: {', '.join(missing)}"


class TestSkillRegistrationIntegrity:
    """On-disk skills must match the Claude Code plugin cache (#234).

    The plugin cache is a *local developer artifact* — Claude Code populates
    ~/.claude/plugins/cache/ when the plugin is installed from the marketplace,
    and it is keyed by released version. There are exactly two honest states:

    * no cache entry for the version in this working tree — nothing to compare,
      so these tests skip (CI runners and any checkout whose version has not been
      released yet land here);
    * a cache entry for this exact version exists — the cached skill set must
      then match skills/ on disk, and a mismatch is a real defect that must fail.

    This replaces a blanket ``xfail(strict=False)``, which passed whether the
    assertion held or not and so guarded nothing. Anchoring to the working
    tree's own version also fixes a latent bug in the ghost check: it used to
    union *every* cached version, so a skill legitimately deleted three releases
    ago was reported as a ghost forever.
    """

    def test_no_ghost_skills_in_cache(self, skills_dir, cached_skills):
        """Skills in plugin cache but not on disk are ghost registrations."""
        source_skills = {p.parent.name for p in skills_dir.glob("*/SKILL.md")}
        assert source_skills, "No skills found on disk in skills/*/SKILL.md"

        ghost = cached_skills - source_skills
        assert not ghost, (
            f"Ghost skills in plugin cache v{_plugin_version()} (deleted from "
            f"skills/ but still registered): {', '.join(sorted(ghost))} "
            f"— run: claude plugin update bitwize-music"
        )

    def test_no_missing_skills_in_cache(self, skills_dir, cached_skills):
        """Skills on disk must also be present in the plugin cache."""
        source_skills = {p.parent.name for p in skills_dir.glob("*/SKILL.md")}
        assert source_skills, "No skills found on disk in skills/*/SKILL.md"

        missing = source_skills - cached_skills
        assert not missing, (
            f"Skills on disk but missing from plugin cache v{_plugin_version()}: "
            f"{', '.join(sorted(missing))} — run: claude plugin update bitwize-music"
        )


SUNO_TOOL_PREFIX = 'mcp__suno__'

# The tools on Suno's MCP server, from the snapshot of its input schemas
# (tests/suno_contract.py). Refreshing the snapshot brings in a tool Suno adds.
SUNO_TOOLS = suno_contract.tool_names()

# Suno tools a skill names but leaves to Claude Code's permission prompt on
# purpose, as {skill: {tool, ...}}. A tool that spends credits and has no
# go-ahead step of its own in the skill belongs here, not in allowed-tools.
NAMED_BUT_ASKED_FIRST: dict[str, set[str]] = {}


def _suno_pre_approvals(frontmatter: dict) -> list[str]:
    """The Suno entries in a skill's ``allowed-tools``, as written.

    ``allowed-tools`` is a YAML list in this repo, but Claude Code also reads
    one comma- or space-separated line, so both are understood here.
    """
    tools = frontmatter.get('allowed-tools') or []
    if isinstance(tools, str):
        tools = re.split(r'[,\s]+', tools)
    return [str(tool) for tool in tools if str(tool).startswith('mcp__suno')]


def _skill_body(frontmatter: dict) -> str:
    """A SKILL.md's text after its frontmatter."""
    content = frontmatter.get('_content', '')
    return content.split('---', 2)[2] if content.startswith('---') else content


def _names_tool(body: str, tool: str) -> bool:
    """True when a skill's text names a Suno tool (``audio-listen`` is not ``audio-listen-wait``)."""
    return re.search(rf'(?<![a-z-]){re.escape(tool)}(?![a-z-])', body) is not None


class TestSunoToolPreApproval:
    """A skill pre-approves the Suno tools it uses by name (#652).

    ``mcp__suno__*`` also pre-approves every tool Suno adds to its server
    later. Suno added image and video tools that spend a credit balance of
    their own, and that wildcard would have let eleven skills call them with
    no permission prompt.
    """

    def test_no_skill_pre_approves_every_suno_tool(self, all_skill_frontmatter):
        wildcards = {}
        for name, fm in all_skill_frontmatter.items():
            broad = [
                entry for entry in _suno_pre_approvals(fm)
                if '*' in entry or not entry[len(SUNO_TOOL_PREFIX):]
            ]
            if broad:
                wildcards[name] = broad
        assert not wildcards, (
            "Skills that pre-approve every Suno tool, including ones Suno adds "
            f"later — name the tools the skill uses instead: {wildcards}"
        )

    def test_a_pre_approved_suno_tool_is_one_the_skill_names(self, all_skill_frontmatter):
        unnamed = {}
        for name, fm in all_skill_frontmatter.items():
            body = _skill_body(fm)
            for entry in _suno_pre_approvals(fm):
                tool = entry[len(SUNO_TOOL_PREFIX):]
                if '*' in tool or not tool:
                    continue  # the test above reports these
                if not _names_tool(body, tool):
                    unnamed.setdefault(name, []).append(entry)
        assert not unnamed, (
            "Suno tools a skill pre-approves but never names in its text — "
            f"drop them from allowed-tools or name them where they are called: {unnamed}"
        )

    def test_a_suno_tool_the_skill_names_is_pre_approved(self, all_skill_frontmatter):
        """The other direction: a call the skill's text makes must not stop at a prompt.

        A step borrowed from another skill ("as /bitwize-music:generate Step 4
        does") has to name the tool it calls, or nothing here can see it.
        """
        left_out = {}
        for name, fm in all_skill_frontmatter.items():
            approved = {entry[len(SUNO_TOOL_PREFIX):] for entry in _suno_pre_approvals(fm)}
            if not approved:
                continue  # a skill that pre-approves no Suno tool asks for each call
            body = _skill_body(fm)
            named = {tool for tool in SUNO_TOOLS if _names_tool(body, tool)}
            missing = named - approved - NAMED_BUT_ASKED_FIRST.get(name, set())
            if missing:
                left_out[name] = sorted(missing)
        assert not left_out, (
            "Suno tools a skill names but does not pre-approve, so the call would stop "
            "at a permission prompt — add them to allowed-tools, or to "
            f"NAMED_BUT_ASKED_FIRST when that is intended: {left_out}"
        )

    @pytest.mark.parametrize('written', [
        ['Read', 'mcp__suno__*'],
        'Read, Edit, Bash, mcp__suno__*',
        'Read Edit mcp__suno__*',
    ])
    def test_a_wildcard_is_found_however_the_list_is_written(self, written):
        assert _suno_pre_approvals({'allowed-tools': written}) == ['mcp__suno__*']

    def test_the_suno_skills_still_pre_approve_their_tools(self, all_skill_frontmatter):
        """Guards the two tests above against passing because nothing was read."""
        generate = _suno_pre_approvals(_skill_frontmatter(all_skill_frontmatter, 'generate'))
        assert 'mcp__suno__audio-create' in generate
        assert 'mcp__suno__audio-wait' in generate
        check_take = _suno_pre_approvals(_skill_frontmatter(all_skill_frontmatter, 'check-take'))
        assert 'mcp__suno__audio-listen' in check_take

    def test_a_pre_approved_suno_tool_is_on_sunos_server(self, all_skill_frontmatter):
        unknown = {}
        for name, fm in all_skill_frontmatter.items():
            for entry in _suno_pre_approvals(fm):
                tool = entry[len(SUNO_TOOL_PREFIX):]
                if tool and '*' not in tool and tool not in SUNO_TOOLS:
                    unknown.setdefault(name, []).append(entry)
        assert not unknown, (
            "Suno tools a skill pre-approves that are not on Suno's server, by the snapshot "
            f"in {suno_contract.SNAPSHOT_NAME} — a misspelt name, or a tool Suno removed: {unknown}"
        )


class TestSunoCallsAsWritten:
    """The Suno calls the skills and references spell out are calls Suno takes (#726).

    A session sends what a skill's text says. Suno refuses an argument it does
    not have, and its schemas change, so every call written as
    ``tool(argument: ...)`` is read against the snapshot of Suno's input
    schemas (tests/suno_contract.py).
    """

    FOLDERS = ('skills', 'reference')

    def _written(self, project_root):
        found = []
        for folder in self.FOLDERS:
            for path in sorted((project_root / folder).rglob('*.md')):
                text = path.read_text(encoding='utf-8')
                for tool, arguments in suno_contract.calls_in(text, SUNO_TOOLS):
                    found.append((path.relative_to(project_root).as_posix(), tool, arguments))
        return found

    def test_every_argument_a_written_call_names_is_one_suno_has(self, project_root):
        wrong = [
            f"{path}: {problem}"
            for path, tool, arguments in self._written(project_root)
            for problem in suno_contract.call_problems(tool, arguments)
        ]
        assert not wrong, (
            "Suno calls written with an argument Suno's tool does not have, by the snapshot in "
            f"{suno_contract.SNAPSHOT_NAME}. Correct the text, or refresh the snapshot if Suno "
            f"changed ({suno_contract.REFRESH}):\n  " + "\n  ".join(wrong)
        )

    def test_the_written_calls_are_found(self, project_root):
        """Guards the test above against passing because nothing was read."""
        written = self._written(project_root)
        assert len(written) >= 60
        clip_batches = [
            arguments for path, tool, arguments in written
            if path == 'skills/music-video/SKILL.md' and tool == 'sequence-generate'
        ]
        assert clip_batches, "music-video no longer writes its sequence-generate calls out"
        assert any('shot_id' in (arguments.get('shots') or {}) for arguments in clip_batches)
