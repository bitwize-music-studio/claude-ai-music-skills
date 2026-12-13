"""Tests for reference documentation: Suno refs, mastering docs, plugin-rules refs."""

import re

import pytest

pytestmark = pytest.mark.plugin

REQUIRED_SUNO_REFS = [
    'best-practices.md',
    'models.md',
    'pronunciation-guide.md',
    'tips-and-tricks.md',
    'structure-tags.md',
    'voice-tags.md',
    'instrumental-tags.md',
    'genre-list.md',
    'mcp-api-mapping.md',
]


class TestSunoReferences:
    """Suno reference files must exist."""

    def test_suno_directory_exists(self, reference_dir):
        assert (reference_dir / "suno").exists(), "reference/suno/ directory missing"

    @pytest.mark.parametrize("ref_file", REQUIRED_SUNO_REFS)
    def test_suno_ref_exists(self, reference_dir, ref_file):
        suno_dir = reference_dir / "suno"
        assert suno_dir.exists(), "Required directory missing: reference/suno/"
        assert (suno_dir / ref_file).exists(), f"Missing: reference/suno/{ref_file}"


class TestMasteringDocs:
    """Mastering workflow documentation must exist."""

    def test_mastering_workflow_exists(self, reference_dir):
        mastering_doc = reference_dir / "mastering" / "mastering-workflow.md"
        assert mastering_doc.exists(), "reference/mastering/mastering-workflow.md missing"


class TestClaudeMdRefs:
    """References named in the instructions CLAUDE.md loads must exist."""

    def test_referenced_docs_exist(self, reference_dir, claude_md_content):
        ref_paths = re.findall(r'/reference/([a-zA-Z0-9_/-]+\.md)', claude_md_content)
        missing = [
            ref for ref in set(ref_paths)
            if not (reference_dir / ref).exists()
        ]
        assert not missing, f"Referenced in AGENTS.md / reference/plugin-rules.md but missing: {missing}"


@pytest.mark.parametrize("guide", [
    "suno/pronunciation-guide.md",
    "suno/best-practices.md",
    "suno/structure-tags.md",
    "mastering/mastering-workflow.md",
])
def test_see_also_paths_resolve_from_installed_plugin(project_root, reference_dir, guide):
    text = (reference_dir / guide).read_text(encoding="utf-8")
    section = text.split("## See Also", 1)[1].split("\n## ", 1)[0]
    paths = re.findall(r"^- \*\*`([^`]+)`\*\*", section, re.MULTILINE)
    assert paths
    for path in paths:
        assert path.startswith("${CLAUDE_PLUGIN_ROOT}/"), path
        assert (project_root / path.removeprefix("${CLAUDE_PLUGIN_ROOT}/")).exists(), path
