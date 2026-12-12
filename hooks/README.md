# Git Hooks

This directory contains git hooks for the bitwize-music plugin.

## Installation

To install the pre-commit hook:

```bash
# From plugin root
cp hooks/pre-commit .git/hooks/pre-commit
chmod +x .git/hooks/pre-commit
```

Or use the install script:

```bash
bash hooks/install.sh
```

## Pre-commit Hook

Runs 11 validation checks before allowing commits:

1. **Ruff linter** - Code style and quality
2. **JSON/YAML validation** - Config file syntax
3. **Instruction file sizes** - `AGENTS.md` under 40K characters, `reference/plugin-rules.md` under 9,000
4. **Version sync** - Claude plugin, marketplace, and Codex plugin versions match
5. **Skill frontmatter** - All skills have valid YAML frontmatter
6. **CHANGELOG format** - Has [Unreleased] section
7. **Merge conflict markers** - No unresolved conflicts
8. **Large file check** - No files >500KB
9. **Security scan** - Bandit (code) + pip-audit (dependencies)
10. **Unit tests** - pytest on tools/*/tests/
11. **Plugin tests** - Full plugin validation suite

### Security Scan Requirements

The security scan checks for:
- **Code vulnerabilities** using bandit
- **Dependency vulnerabilities** using pip-audit

Install both tools:
```bash
pip install bandit pip-audit
```

### Bypass Hook

If you need to bypass the pre-commit hook (not recommended):
```bash
git commit --no-verify
```

## Hook Development

When updating hooks in this directory, remember to:
1. Test the hook locally by copying to `.git/hooks/`
2. Update this README if adding new checks
3. Keep the hook fast (< 30 seconds for most commits)

## Plugin Hooks

`hooks.json` registers hooks that run inside users' Claude Code sessions, on the system `python3` (standard library only, Python 3.9+):

| Event | Script | Does |
|---|---|---|
| `SessionStart` (startup, resume, clear, compact) | `session_rules.py` | Adds `reference/plugin-rules.md` to the session's context when the working directory is inside the music workspace from `~/.bitwize-music/config.yaml`, a one-line pointer to it anywhere else, and a one-line "not set up yet, run `/bitwize-music:configure`" note when there is no config. This is how users get the plugin's rules: Claude Code never loads a plugin's `CLAUDE.md`. Output must stay under 10,000 characters to arrive whole |
| `PostToolUse` (Write, Edit) | `validate_track.py` | Checks a track file's frontmatter after it is written |
| `PostToolUse` (Write, Edit) | `check_version_sync.py` | Warns when the three plugin version files disagree |

Codex uses [codex.json](codex.json) for `SessionStart` only. The user reviews
it in [Codex's hook settings](https://learn.chatgpt.com/docs/hooks#plugin-bundled-hooks).
The command runs the installed `session_rules.py --codex` with system Python.
It uses the same workspace check and renders skill names as `$bitwize-music:<name>`.
On Windows, the Python launcher reads `PLUGIN_ROOT` from the environment so
the command works with both cmd and PowerShell variable syntax.
