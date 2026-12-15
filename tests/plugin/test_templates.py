"""Tests for template files: existence, structure, references."""

import re
import sys
from pathlib import Path

import pytest

# Ensure project root is on sys.path for imports
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from tools.state.parsers import parse_frontmatter

pytestmark = pytest.mark.plugin

REQUIRED_TEMPLATES = [
    'album.md',
    'track.md',
    'artist.md',
    'research.md',
    'sources.md',
]


class TestTemplateExistence:
    """Required template files must exist."""

    @pytest.mark.parametrize("template", REQUIRED_TEMPLATES)
    def test_required_template_exists(self, templates_dir, template):
        assert (templates_dir / template).exists(), f"Required template missing: {template}"

    def test_referenced_templates_exist(self, templates_dir, claude_md_content):
        template_refs = re.findall(r'/templates/([a-zA-Z0-9_-]+\.md)', claude_md_content)
        missing = [
            ref for ref in set(template_refs)
            if not (templates_dir / ref).exists()
        ]
        assert not missing, f"Templates referenced in AGENTS.md / reference/plugin-rules.md but missing: {missing}"


class TestTrackTemplate:
    """track.md template must have required sections."""

    @pytest.mark.parametrize("section", ['Status', 'Suno Inputs', 'Generation Log'])
    def test_track_template_section(self, templates_dir, section):
        track_template = templates_dir / "track.md"
        assert track_template.exists(), "Required template missing: track.md"
        content = track_template.read_text()
        assert section.lower() in content.lower(), f"track.md missing section: {section}"


class TestAlbumTemplate:
    """album.md template must have required sections."""

    @pytest.mark.parametrize("section", ['Concept', 'Tracklist', 'Production Notes'])
    def test_album_template_section(self, templates_dir, section):
        album_template = templates_dir / "album.md"
        assert album_template.exists(), "Required template missing: album.md"
        content = album_template.read_text()
        assert section.lower() in content.lower(), f"album.md missing section: {section}"


PROMO_TEMPLATES = [
    'campaign.md',
    'twitter.md',
    'instagram.md',
    'tiktok.md',
    'facebook.md',
    'youtube.md',
]

PROMO_REQUIRED_SECTIONS = {
    'campaign.md': ['Campaign Overview', 'Key Messages', 'Schedule'],
    'twitter.md': ['Release Announcement', 'Track Posts'],
    'instagram.md': ['Release Announcement', 'Track Highlights', 'Hashtag'],
    'tiktok.md': ['Release Announcement', 'Track Captions'],
    'facebook.md': ['Release Announcement', 'Track Highlights'],
    'youtube.md': ['Full Album Video', 'Per-Track Videos'],
}


class TestPromoTemplates:
    """Promo templates must exist with required sections."""

    @pytest.mark.parametrize("template", PROMO_TEMPLATES)
    def test_promo_template_exists(self, templates_dir, template):
        promo_dir = templates_dir / "promo"
        assert (promo_dir / template).exists(), f"Promo template missing: promo/{template}"

    @pytest.mark.parametrize("template", PROMO_TEMPLATES)
    def test_promo_template_not_empty(self, templates_dir, template):
        promo_file = templates_dir / "promo" / template
        assert promo_file.exists(), f"Required promo template missing: promo/{template}"
        content = promo_file.read_text()
        assert len(content.strip()) > 50, f"promo/{template} appears to be empty"

    @pytest.mark.parametrize(
        "template,sections",
        [(t, PROMO_REQUIRED_SECTIONS[t]) for t in PROMO_TEMPLATES],
        ids=PROMO_TEMPLATES,
    )
    def test_promo_template_sections(self, templates_dir, template, sections):
        promo_file = templates_dir / "promo" / template
        assert promo_file.exists(), f"Required promo template missing: promo/{template}"
        content = promo_file.read_text().lower()
        for section in sections:
            assert section.lower() in content, (
                f"promo/{template} missing section: {section}"
            )


class TestSourcesTemplatePromoPointer:
    """sources.md should reference promo/ directory."""

    def test_sources_references_promo_dir(self, templates_dir):
        sources = templates_dir / "sources.md"
        assert sources.exists(), "Required template missing: sources.md"
        content = sources.read_text()
        assert 'promo/' in content, "sources.md should reference promo/ directory"


class TestTemplateFrontmatter:
    """Validates that album.md and track.md have parseable YAML frontmatter."""

    def test_album_has_frontmatter(self, templates_dir):
        album = templates_dir / "album.md"
        content = album.read_text()
        assert content.startswith('---'), "album.md must start with YAML frontmatter delimiter"
        fm = parse_frontmatter(content)
        assert isinstance(fm, dict), "album.md frontmatter must parse to a dict"
        assert '_error' not in fm, f"album.md frontmatter parse error: {fm.get('_error')}"

    def test_album_frontmatter_required_fields(self, templates_dir):
        album = templates_dir / "album.md"
        fm = parse_frontmatter(album.read_text())
        for field in ('title', 'explicit', 'genres'):
            assert field in fm, f"album.md frontmatter missing required field: {field}"

    def test_album_frontmatter_has_streaming_block(self, templates_dir):
        """album.md frontmatter must include a streaming: dict with platform keys."""
        album = templates_dir / "album.md"
        fm = parse_frontmatter(album.read_text())
        assert 'streaming' in fm, "album.md frontmatter missing 'streaming' block"
        streaming = fm['streaming']
        assert isinstance(streaming, dict), "streaming must be a dict"
        for platform in ('soundcloud', 'spotify', 'apple_music', 'youtube_music', 'amazon_music'):
            assert platform in streaming, f"streaming block missing platform: {platform}"

    def test_album_frontmatter_no_legacy_url_fields(self, templates_dir):
        """album.md should not have legacy soundcloud_url/spotify_url flat fields."""
        album = templates_dir / "album.md"
        fm = parse_frontmatter(album.read_text())
        assert 'soundcloud_url' not in fm, "album.md still has legacy soundcloud_url field"
        assert 'spotify_url' not in fm, "album.md still has legacy spotify_url field"

    def test_track_has_frontmatter(self, templates_dir):
        track = templates_dir / "track.md"
        content = track.read_text()
        assert content.startswith('---'), "track.md must start with YAML frontmatter delimiter"
        fm = parse_frontmatter(content)
        assert isinstance(fm, dict), "track.md frontmatter must parse to a dict"
        assert '_error' not in fm, f"track.md frontmatter parse error: {fm.get('_error')}"

    def test_track_frontmatter_required_fields(self, templates_dir):
        track = templates_dir / "track.md"
        fm = parse_frontmatter(track.read_text())
        for field in ('title', 'track_number', 'explicit'):
            assert field in fm, f"track.md frontmatter missing required field: {field}"


class TestTemplateTableFields:
    """Validates that required table fields exist in templates."""

    @pytest.mark.parametrize("field", ['Status', 'Tracks', 'Artist', 'Album'])
    def test_album_required_table_fields(self, templates_dir, field):
        album = templates_dir / "album.md"
        content = album.read_text()
        assert f'**{field}**' in content, f"album.md missing table field: {field}"

    @pytest.mark.parametrize("field", [
        'Status', 'Title', 'Track #', 'Suno Link', 'Explicit', 'Sources Verified',
    ])
    def test_track_required_table_fields(self, templates_dir, field):
        track = templates_dir / "track.md"
        content = track.read_text()
        assert f'**{field}**' in content, f"track.md missing table field: {field}"


class TestTrackTemplateLyricsWarning:
    """Validates the parentheses warning in the Lyrics Box."""

    def test_lyrics_box_has_parentheses_warning(self, templates_dir):
        track = templates_dir / "track.md"
        content = track.read_text()
        assert 'Suno sings EVERYTHING literally' in content, (
            "track.md Lyrics Box missing parentheses warning comment"
        )

    def test_no_parenthetical_directions_in_template(self, templates_dir):
        track = templates_dir / "track.md"
        content = track.read_text()
        # These should only appear inside the warning comment, not as actual directions
        bad_directions = ['(whispered)', '(softly)', '(screaming)', '(spoken)', '(laughing)']
        # Strip the warning comment before checking
        without_comment = re.sub(r'<!--.*?-->', '', content, flags=re.DOTALL)
        for direction in bad_directions:
            assert direction.lower() not in without_comment.lower(), (
                f"track.md contains parenthetical direction '{direction}' outside warning comment"
            )


TRACK_REQUIRED_SECTIONS = [
    'Track Details',
    'Concept',
    'Musical Direction',
    'Suno Inputs',
    'Style Box',
    'Exclude Styles',
    'Generation Settings',
    'Lyrics Box',
    'Streaming Lyrics',
    'Production Notes',
    'Pronunciation Notes',
    'Generation Log',
]


class TestTrackTemplateStructure:
    """Validates all expected sections exist in track.md."""

    @pytest.mark.parametrize("section", TRACK_REQUIRED_SECTIONS)
    def test_has_all_required_sections(self, templates_dir, section):
        track = templates_dir / "track.md"
        content = track.read_text()
        assert section.lower() in content.lower(), (
            f"track.md missing required section: {section}"
        )


class TestAlbumArtSection:
    """album.md Album Art section must have platform-agnostic fields (PR #74)."""

    @pytest.mark.parametrize("subsection", [
        'AI Art Platform',
        'Image Prompt',
        'Negative Prompt',
    ])
    def test_album_art_subsections(self, templates_dir, subsection):
        album = templates_dir / "album.md"
        content = album.read_text()
        assert subsection.lower() in content.lower(), (
            f"album.md Album Art missing subsection: {subsection}"
        )


PROMO_PLATFORM_TEMPLATES = ['twitter.md', 'instagram.md', 'tiktok.md', 'facebook.md', 'youtube.md']


class TestPromoCampaignCrossRefs:
    """Platform templates must link back to campaign.md (PR #75)."""

    @pytest.mark.parametrize("template", PROMO_PLATFORM_TEMPLATES)
    def test_campaign_link(self, templates_dir, template):
        promo_file = templates_dir / "promo" / template
        assert promo_file.exists(), f"Required promo template missing: promo/{template}"
        content = promo_file.read_text()
        assert 'campaign.md' in content, (
            f"promo/{template} missing campaign.md cross-reference link"
        )


class TestCampaignLanguageField:
    """campaign.md must have Language field and Platform Copy table (PR #75)."""

    def test_language_field(self, templates_dir):
        campaign = templates_dir / "promo" / "campaign.md"
        assert campaign.exists(), "Required promo template missing: promo/campaign.md"
        content = campaign.read_text()
        assert 'language' in content.lower(), (
            "campaign.md missing Language field in overview table"
        )

    def test_platform_copy_table(self, templates_dir):
        campaign = templates_dir / "promo" / "campaign.md"
        assert campaign.exists(), "Required promo template missing: promo/campaign.md"
        content = campaign.read_text()
        assert 'platform copy' in content.lower(), (
            "campaign.md missing Platform Copy section"
        )

    @pytest.mark.parametrize("platform_file", PROMO_PLATFORM_TEMPLATES)
    def test_platform_copy_links(self, templates_dir, platform_file):
        campaign = templates_dir / "promo" / "campaign.md"
        assert campaign.exists(), "Required promo template missing: promo/campaign.md"
        content = campaign.read_text()
        assert platform_file in content, (
            f"campaign.md Platform Copy table missing link to {platform_file}"
        )


class TestPromoTemplateFormatting:
    """Promo templates should have consistent formatting (PR #75)."""

    @pytest.mark.parametrize("template", PROMO_PLATFORM_TEMPLATES)
    def test_no_emoji_in_templates(self, templates_dir, template):
        promo_file = templates_dir / "promo" / template
        assert promo_file.exists(), f"Required promo template missing: promo/{template}"
        content = promo_file.read_text()
        # Check for common emoji that were removed in PR #75
        for emoji in ['🎵', '🤖', '🔗']:
            assert emoji not in content, (
                f"promo/{template} contains emoji '{emoji}' — should be removed"
            )

    @pytest.mark.parametrize("template", PROMO_PLATFORM_TEMPLATES)
    def test_em_dash_title(self, templates_dir, template):
        """Platform templates should use em dash in title (PR #75 formatting)."""
        promo_file = templates_dir / "promo" / template
        assert promo_file.exists(), f"Required promo template missing: promo/{template}"
        content = promo_file.read_text()
        first_line = content.strip().split('\n')[0]
        assert '—' in first_line or '#' not in first_line, (
            f"promo/{template} title should use em dash separator"
        )


class TestTrackTemplateInstrumental:
    """track.md must support instrumental tracks (#115)."""

    def test_instrumental_frontmatter_field(self, templates_dir):
        """track.md frontmatter must have instrumental field defaulting to false."""
        track = templates_dir / "track.md"
        fm = parse_frontmatter(track.read_text())
        assert 'instrumental' in fm, "track.md frontmatter missing 'instrumental' field"
        assert fm['instrumental'] is False, "track.md instrumental field should default to false"

    def test_instrumental_table_row(self, templates_dir):
        """track.md Track Details table must have an Instrumental row."""
        track = templates_dir / "track.md"
        content = track.read_text()
        assert '**Instrumental**' in content, (
            "track.md missing **Instrumental** row in Track Details table"
        )

    @pytest.mark.parametrize("comment", [
        'VOCAL TRACKS ONLY',
        'INSTRUMENTAL TRACKS',
    ])
    def test_instrumental_section_comments(self, templates_dir, comment):
        """track.md must have HTML comments marking vocal-only and instrumental sections."""
        track = templates_dir / "track.md"
        content = track.read_text()
        assert comment in content, (
            f"track.md missing expected comment marker: {comment}"
        )


class TestTrackTemplateGenerationSettings:
    """The Generation Settings table ships with the v6.1 defaults the gate expects."""

    @pytest.mark.parametrize("row", [
        '| **Model** | v6.1 |',
        '| **Variety** | Off |',
        '| **Max Mode** | On |',
        '| **Duration** | Auto |',
        '| **Weirdness** | 50 |',
        '| **Style Influence** | 50 |',
    ])
    def test_default_rows(self, templates_dir, row):
        content = (templates_dir / "track.md").read_text()
        assert row in content, f"track.md Generation Settings missing default row: {row}"

    def test_vocal_gender_row_present(self, templates_dir):
        content = (templates_dir / "track.md").read_text()
        assert '| **Vocal Gender** |' in content

    def test_no_v5_optimization_placeholder(self, templates_dir):
        content = (templates_dir / "track.md").read_text()
        assert 'V5 optimization tips' not in content
