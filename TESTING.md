# Testing Plan for claude-ai-music-skills

Comprehensive testing checklist before marketplace release.

## Codex discovery and MCP session state

Activate a Python 3.11 to 3.14 venv with the plugin requirements installed. On
macOS, Linux, or WSL, use `make venv` and `source .venv/bin/activate`. The
discovery probe uses `~/.bitwize-music/venv` if it exists, so install the
requirements there as well.

```bash
npm ci --prefix tests/e2e/codex --no-audit --no-fund
python3 tests/e2e/codex_plugin_discovery_check.py --codex tests/e2e/codex/node_modules/.bin/codex
python3 tests/e2e/codex_session_resume_check.py --codex tests/e2e/codex/node_modules/.bin/codex --venv .venv
```

On Windows, activate `.venv\Scripts\activate.bat` (cmd) or
`.venv\Scripts\Activate.ps1` (PowerShell). Use `python` and append `.cmd` to
the Codex executable path above.

The session probe uses temporary `HOME` and `CODEX_HOME` directories and a
music workspace outside the plugin. It links the dependency venv into
`HOME` using a directory junction on Windows.

Both probes should exit 0. The discovery probe checks the skill list and
starts MCP from the installed copy. It expects exactly one plugin hook,
`SessionStart`, and leaves it untrusted. The session probe checks the
installed plugin rules and both `codex.md` files. It calls MCP for startup, album lookup,
progress, and session persistence. It compares
the synthetic album and track files before and after the checks. CI runs both
probes on Linux and Windows without model turns.

### Manual Codex direct entry

Install the plugin in a temporary profile with hooks disabled. Use a
synthetic workspace and put a unique phrase in the configured override.
Try both starters and the other [direct skills](README.md#openai-codex-experimental)
in separate sessions. Ask for a read-only check with no provider calls.
Verify that each session reads both installed guides and uses the phrase.

Run `generate` with an empty cache and `TBD` sources. Allow a local cache
rebuild and check that generation stops at source verification. Keep the
cache and break the fixture YAML. Ask `new-album` to create a test album.
Inspect the tool calls. Codex should check only for file existence, call
`get_config(require_current=True)` and stop on the error. Verify that no
shell command read cached state or overrides and no files appeared in the
old workspace. Remove the config. Codex should suggest
`$bitwize-music:configure` before using any cached workspace paths.

### Manual conversational acceptance

Install the plugin in a temporary home and Codex profile. Use a synthetic
artist, a content directory outside the checkout, and a configured overrides
directory outside that content directory. Start a fresh session after setup.

1. Give the configured overrides `CLAUDE.md` and the workspace's `CLAUDE.md`
   different status-report instructions. Invoke `session-start` and check
   that it loads the installed plugin rules and follows the configured override.
   Repeat with no overrides file. Check the SDK probe with and without a venv
   on native PowerShell, and check MCP connectivity separately.
2. Create an In Progress album with two Not Started tracks. Give one track
   `TBD` sources and the other `✅ Verified (2026-01-15)`. Add a second album
   that is closer to completion. Resume the first album by name, then from
   saved context in a fresh session. Check that the only next action is
   `verify-sources` and that `last_album`, `last_phase` (Verification) and
   `updated_at` are persisted. A duplicate slug should stop the lookup
   before it changes the session.
3. Disconnect MCP. Startup should count one track awaiting verification
   and defer migrations. Resume by name and from saved context. It should
   recommend reconnecting before verification. Change the pending value to
   a dated Verified value and check that writing becomes available. For a
   Released album with all tracks Final, check that the next action concerns
   promotion. Compare album files and saved session bytes before and after
   each offline invocation.
4. Try an unknown album. Use a fresh temporary home to test missing config.
   Check the lookup and configure messages. In the Codex cases with a valid
   config, check that each workflow reads its own installed `codex.md` and
   uses Codex syntax for any invocation examples.
5. In a fresh Codex profile, check that `/hooks` lists only `SessionStart`
   for this plugin. Compare the initial context before any tool calls.
   With the hook untrusted or disabled, expect no injection. After trusting
   it, verify the installed path and last section of the rules in a music
   folder. A sibling folder gets a pointer. A missing config gets a setup hint.

In Claude Code, invoke `session-start` with an unusable SDK and check that it
stops and suggests `/bitwize-music:setup mcp`. In a separate fresh session with
a working SDK and connected MCP, resume an In Progress album whose lyrics are
complete. Check for `Ready to Generate` and three next steps. The tool traces
should show zero reads of either `codex.md` file.

---

## Prerequisites

- Claude Code installed and working
- Python 3.11 to 3.14 installed
- Git configured
- A test directory outside the plugin repo (e.g., `~/test-music-plugin/`)

---

## Phase 1: Fresh Install Testing

### 1.1 Clone Install (Primary Method)

```bash
# Create clean test directory
mkdir -p ~/test-music-plugin
cd ~/test-music-plugin

# Clone fresh copy
git clone https://github.com/bitwize-music-studio/claude-ai-music-skills.git
cd claude-ai-music-skills

# Start Claude Code
claude
```

**Verify:**
- [ ] Claude loads without errors
- [ ] The plugin's rules load at session start in the music workspace (ask Claude whether it has "bitwize-music: rules for every session"); elsewhere it has only a one-line pointer
- [ ] Skills are available (type `/` and check menu)

### 1.2 Plugin Install (Marketplace Method)

```bash
# In a different directory (not inside the cloned repo)
cd ~/test-music-plugin

# Add marketplace and install
claude
```

Then in Claude Code:
```
/plugin marketplace add bitwize-music-studio/claude-ai-music-skills
/plugin install bitwize-music@claude-ai-music-skills
```

**Verify:**
- [ ] Plugin installs without errors
- [ ] Skills appear in `/` menu
- [ ] Can invoke skills (e.g., `/tutorial help`)

### 1.3 Codex setup and configuration

Use a temporary home and Codex profile. Install the plugin and run the
discovery probe to check that the installed copy contains the setup guide.
Run `$bitwize-music:setup` from a music workspace outside the checkout.

- On Windows, use a path containing spaces and install Python 3.11 alongside a
  newer default interpreter. With no plugin venv, the displayed PowerShell
  commands should create one with 3.11. Repeat with an existing compatible
  venv and check its interpreter is preserved. Retry with a venv left by a
  failed install using the incompatible interpreter. Verify the preflight
  stops before installation, then move the old venv aside and retry with
  Python 3.11. Check the dependencies and MCP connection in a fresh session.
- Run `$bitwize-music:configure setup` with no settings. It should wait for
  the artist and required paths before writing. Choose a custom content root
  with spaces and accept the optional path defaults. Check that overrides
  and `IDEAS.md` resolve under that root. Supply an explicit overrides path
  outside it, then use `configure edit` to change only the audio path and
  check the other settings and artist casing.

---

## Phase 2: Configuration Testing

### 2.1 Initial Config Setup

```bash
cd ~/test-music-plugin/claude-ai-music-skills

# Copy example config
mkdir -p ~/.bitwize-music
cp config/config.example.yaml ~/.bitwize-music/config.yaml
```

Edit `~/.bitwize-music/config.yaml`:
```yaml
artist:
  name: "test-artist"

paths:
  content_root: "~/test-music-plugin/content"
  audio_root: "~/test-music-plugin/audio"
  documents_root: "~/test-music-plugin/documents"
  tools_root: "~/.bitwize-music"
  plugin_root: "."

urls:
  soundcloud: "https://soundcloud.com/test"

generation:
  service: suno
```

Create directories:
```bash
mkdir -p ~/test-music-plugin/content/artists
mkdir -p ~/test-music-plugin/audio
mkdir -p ~/test-music-plugin/documents
mkdir -p ~/.bitwize-music
```

**Verify:**
- [ ] Config loads on session start
- [ ] No errors about missing paths
- [ ] Claude reports paths correctly

### 2.2 Path Resolution

In Claude Code, ask: "What are my configured paths?"

**Verify:**
- [ ] content_root resolves correctly
- [ ] audio_root resolves correctly
- [ ] documents_root resolves correctly
- [ ] tools_root resolves correctly

---

## Phase 3: Core Workflow Testing

### 3.1 Tutorial Skill

```
/tutorial help
```

**Verify:**
- [ ] Help message displays correctly
- [ ] Shows all three commands (new-album, resume, help)

```
/tutorial resume
```

**Verify:**
- [ ] Scans content_root for albums
- [ ] Reports "no albums found" (expected for fresh install)

### 3.2 Album Creation

```
/tutorial new-album
```

Walk through Phase 1-2 only (Foundation + Concept):
- Artist: "Test Artist" (new)
- Genre: "electronic"
- Album name: "Test Album"
- Type: "Thematic"

**Verify:**
- [ ] Creates artist directory: `{content_root}/artists/test-artist/`
- [ ] Creates album directory: `{content_root}/artists/test-artist/albums/electronic/test-album/`
- [ ] Creates album README.md
- [ ] Creates tracks/ subdirectory

### 3.3 Lyric Writer

Create a test track file, then:
```
/lyric-writer {content_root}/artists/test-artist/albums/electronic/test-album/tracks/01-test-track.md
```

Ask it to write a simple verse.

**Verify:**
- [ ] Skill loads correctly
- [ ] Writes lyrics with section tags
- [ ] Runs automatic review (rhyme, prosody, pronunciation)

### 3.4 Pronunciation Specialist

```
/pronunciation-specialist {content_root}/artists/test-artist/albums/electronic/test-album/tracks/01-test-track.md
```

**Verify:**
- [ ] Scans for pronunciation risks
- [ ] Reports findings (or "no issues" if clean)

### 3.5 Explicit Checker

```
/explicit-checker {content_root}/artists/test-artist/albums/electronic/test-album/
```

**Verify:**
- [ ] Scans all tracks in album
- [ ] Reports explicit content status

### 3.6 Suno Engineer

Ask Claude to help with Suno prompts for a track.

**Verify:**
- [ ] Generates Style Box content
- [ ] Generates Lyrics Box content
- [ ] Uses V5 best practices

---

## Phase 4: Research Workflow Testing

### 4.1 Researcher Skill

```
/researcher "test topic for research"
```

**Verify:**
- [ ] Skill loads correctly
- [ ] Searches for sources
- [ ] Returns formatted results

### 4.2 Document Hunter (Requires Playwright)

First, set up Playwright:
```bash
pip install playwright beautifulsoup4 requests
playwright install chromium
```

Then:
```
/document-hunter "test case name"
```

**Verify:**
- [ ] Creates download directory in documents_root
- [ ] Searches free sources
- [ ] Reports what was found

### 4.3 Document Storage Path

After document-hunter runs:

**Verify:**
- [ ] PDFs saved to `{documents_root}/[artist]/[album]/`
- [ ] manifest.json created alongside PDFs
- [ ] No PDFs in content_root (git-safe)

---

## Phase 5: Mastering Workflow Testing

### 5.1 Shared Venv Setup

```bash
# One-time setup
mkdir -p ~/.bitwize-music
python3 -m venv ~/.bitwize-music/venv
source ~/.bitwize-music/venv/bin/activate
pip install matchering pyloudnorm scipy numpy soundfile
deactivate
```

**Verify:**
- [ ] Venv created successfully
- [ ] All packages install without errors

### 5.2 Mastering Scripts

Create a test folder with a WAV file:
```bash
mkdir -p ~/test-music-plugin/test-master
# Copy any WAV file here for testing
```

```bash
cd ~/test-music-plugin/test-master
source ~/.bitwize-music/venv/bin/activate

# Copy scripts from plugin
cp ~/test-music-plugin/claude-ai-music-skills/tools/mastering/*.py .

# Run analysis
python3 analyze_tracks.py
```

**Verify:**
- [ ] analyze_tracks.py runs without errors
- [ ] LUFS readings displayed

```bash
# Run mastering (dry run first)
python3 master_tracks.py --dry-run

# If dry run OK, run actual mastering
python3 master_tracks.py
```

**Verify:**
- [ ] master_tracks.py runs without errors
- [ ] Creates mastered/ subdirectory
- [ ] Output files at target LUFS (-14)

### 5.3 Audio Output Path

When mastering a real album:

**Verify:**
- [ ] Mastered files go to `{audio_root}/[artist]/[album]/`
- [ ] Album art saved alongside mastered files

---

## Phase 6: Git Safety Testing

### 6.1 PDF Blocking

```bash
cd ~/test-music-plugin/claude-ai-music-skills

# Create a fake PDF in content area
touch ~/test-music-plugin/content/artists/test-artist/test.pdf

# Try to add it
cd ~/test-music-plugin/content
git init  # if not already a repo
git add .
git status
```

**Verify:**
- [ ] PDF is NOT staged (blocked by .gitignore)

### 6.2 Primary Sources Blocking

```bash
mkdir -p ~/test-music-plugin/content/artists/test-artist/albums/electronic/test-album/primary-sources
touch ~/test-music-plugin/content/artists/test-artist/albums/electronic/test-album/primary-sources/doc.pdf

git add .
git status
```

**Verify:**
- [ ] primary-sources/ directory is NOT staged

---

## Phase 7: Skill Inventory Check

Run each skill and verify it loads:

| Skill | Command | Works |
|-------|---------|-------|
| tutorial | `/tutorial help` | [ ] |
| lyric-writer | `/lyric-writer --help` | [ ] |
| album-conceptualizer | (invoke during album creation) | [ ] |
| suno-engineer | (invoke during track work) | [ ] |
| pronunciation-specialist | `/pronunciation-specialist [file]` | [ ] |
| lyric-reviewer | `/lyric-reviewer [file]` | [ ] |
| explicit-checker | `/explicit-checker [album]` | [ ] |
| album-art-director | (invoke during art creation) | [ ] |
| mastering-engineer | (invoke during mastering) | [ ] |
| release-director | (invoke during release) | [ ] |
| researcher | `/researcher "topic"` | [ ] |
| document-hunter | `/document-hunter "case"` | [ ] |
| researchers:legal | `/researchers:legal "case"` | [ ] |
| researchers:gov | `/researchers:gov "topic"` | [ ] |
| researchers:journalism | `/researchers:journalism "topic"` | [ ] |
| researchers:tech | `/researchers:tech "topic"` | [ ] |
| researchers:security | `/researchers:security "topic"` | [ ] |
| researchers:financial | `/researchers:financial "topic"` | [ ] |
| researchers:historical | `/researchers:historical "topic"` | [ ] |
| researchers:biographical | `/researchers:biographical "person"` | [ ] |
| researchers:primary-source | `/researchers:primary-source "subject"` | [ ] |
| researchers:verifier | `/researchers:verifier [album]` | [ ] |
| skill-model-updater | `/skill-model-updater check` | [ ] |

---

## Phase 8: Edge Cases

### 8.1 Missing Config

```bash
# Remove config
rm ~/.bitwize-music/config.yaml

# Start Claude Code
claude
```

**Verify:**
- [ ] Claude prompts user to set up config
- [ ] Doesn't crash or error out

### 8.2 Invalid Paths

Edit paths.yaml with non-existent path:
```yaml
paths:
  content_root: "/nonexistent/path"
```

**Verify:**
- [ ] Claude handles gracefully
- [ ] Offers to create directory or warns user

### 8.3 Empty Album

Create album structure with no tracks:
```bash
mkdir -p ~/test-music-plugin/content/artists/test-artist/albums/electronic/empty-album/tracks
```

Run `/tutorial resume`

**Verify:**
- [ ] Detects album correctly
- [ ] Reports 0 tracks

---

## Phase 9: End-to-End Workflow

Complete one full album cycle (abbreviated):

1. [ ] `/tutorial new-album` - Create album concept
2. [ ] Write 2 test tracks with `/lyric-writer`
3. [ ] Run `/pronunciation-specialist` on both tracks
4. [ ] Run `/lyric-reviewer` on both tracks
5. [ ] Run `/explicit-checker` on album
6. [ ] (Simulate) Mark tracks as Generated
7. [ ] Run mastering on test WAVs
8. [ ] Verify output in `{audio_root}/[artist]/[album]/`

---

## Phase 10: Cleanup

After testing:

```bash
# Remove test directories
rm -rf ~/test-music-plugin/content
rm -rf ~/test-music-plugin/audio
rm -rf ~/test-music-plugin/documents

# Optionally remove shared venv (or keep for future use)
# rm -rf ~/.bitwize-music

# Remove test plugin install
# /plugin uninstall bitwize-music@claude-ai-music-skills
```

---

## Release Checklist

Before publishing:

- [ ] All Phase 1-9 tests pass
- [ ] No error messages during normal operation
- [ ] All 23 skills load correctly
- [ ] Documentation matches actual behavior
- [ ] .gitignore blocks sensitive files
- [ ] Example configs are complete and commented

---

## Quick Test Script

For rapid re-testing, run this sequence:

```bash
#!/bin/bash
# quick-test.sh

set -e

echo "=== Testing Plugin ==="

# Setup
cd ~/test-music-plugin/claude-ai-music-skills
mkdir -p ~/.bitwize-music
cp config/config.example.yaml ~/.bitwize-music/config.yaml

# Create test paths
mkdir -p ~/test-music-plugin/{content/artists,audio,documents}

# Test mastering venv
source ~/.bitwize-music/venv/bin/activate
python -c "import matchering, pyloudnorm, scipy, numpy, soundfile; print('Packages OK')"
deactivate

echo "=== Basic tests passed ==="
echo "Now run 'claude' and test skills manually"
```

---

## Reporting Issues

If tests fail:
1. Note the exact command/action that failed
2. Capture error message
3. Check which phase failed
4. Report at: https://github.com/bitwize-music-studio/claude-ai-music-skills/issues
