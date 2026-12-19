"""Codex entry paths for workflows that do not use Claude plugin-root paths."""

import pytest

pytestmark = pytest.mark.plugin

GUIDE = "](../../reference/runtime-compatibility.md#direct-entry-in-codex)"


@pytest.mark.parametrize(
    "name",
    [
        "album-dashboard", "album-ideas", "clipboard", "explicit-checker", "import-art",
        "import-track", "lyric-refiner", "mastering-engineer", "next-step", "promo-reviewer",
        "promo-writer", "promote-idea", "release-director", "release-kit", "rename",
        "sheet-music-publisher", "validate-album", "verify-sources",
    ],
)
def test_workspace_guidance_precedes_the_first_instruction(skills_dir, name):
    skill = (skills_dir / name / "SKILL.md").read_text(encoding="utf-8")
    body = skill.split("\n---\n", 1)[1].strip()
    first = next(part for part in body.split("\n\n") if not part.startswith("#"))
    assert "In Codex" in first and GUIDE in first


@pytest.mark.parametrize(
    ("name", "standalone"),
    [("voice-checker", "standalone prose file"), ("plagiarism-checker", "pasted lyrics")],
)
def test_standalone_reviews_do_not_require_album_setup(skills_dir, name, standalone):
    skill = (skills_dir / name / "SKILL.md").read_text(encoding="utf-8")
    opening = skill.split("## Your Task", 1)[1].strip().split("\n\n", 1)[0]
    review, target, album = opening.partition("For album or track requests")
    assert standalone in review and "#skill-names-and-inputs" in review
    assert GUIDE not in review and target and GUIDE in album


def test_next_step_uses_verification_phase_before_track_status(skills_dir):
    # The session/resume E2E fixture has two Not Started tracks and one pending source.
    text = (skills_dir / "next-step/SKILL.md").read_text(encoding="utf-8")
    decision = text.split("## Decision Tree", 1)[1]
    before, status_rule, _ = decision.partition('Album has tracks with status "Not Started"')
    assert status_rule and "get_album_progress" in before
    assert "`Verification`" in before and "$bitwize-music:verify-sources" in before
