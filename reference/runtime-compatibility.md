# Shared workflows in Claude Code and Codex

Claude Code and Codex share one `skills/` tree and the same source-verification
rules. Claude Code uses the skills' model, effort, and tool settings. Codex uses
its own model settings and available tools.

## Direct entry in Codex

For skills that link here, these steps replace the full session start in
Codex. [Resolve the installed plugin root](#resolve-the-installed-plugin-root)
and read the [plugin rules](plugin-rules.md) there. Reuse both guides
if already loaded from this copy.

For a full workspace report, run `$bitwize-music:session-start` instead.
It includes health checks and pending migrations.

### Validate the workspace

Check that `~/.bitwize-music/config.yaml` exists. If missing, stop and suggest
`$bitwize-music:configure`. Until validation succeeds, allow no other shell
access outside the plugin.

Call `get_config(require_current=True)`. If it requests `rebuild_state`,
rebuild and retry once with the same flag. If the rebuild or retry fails,
or any other error occurs, report it and stop without switching to offline
mode. If MCP is unavailable, suggest `$bitwize-music:setup mcp`.

Reuse the checked config for immediate repeat checks. Still read config fresh
before creating or moving files or putting the artist name in a path.

### Load workspace instructions

Call `load_override("CLAUDE.md")`. Stop on error. If found, apply the
instructions. Continue with the skill's usual checks and approvals.

## Offline workspace config

For read-only session start or resume without MCP, read
`~/.bitwize-music/config.yaml`. If missing, stop and suggest
`$bitwize-music:configure`. Stop and report the problem if the file is
unreadable, invalid, or lacks a nonblank `artist.name` or `paths.content_root`.
Resolve `paths.overrides` (default `{content_root}/overrides`) from this config.

## Skill names and inputs

In Claude Code, use `/bitwize-music:<skill>` in chat. In Codex, select the
installed skill in the skill picker or use its advertised name in chat, such as
`$bitwize-music:setup` or `$bitwize-music:configure edit`.

Use the installed skill name in status reports, for example, “Use the
`verify-sources` skill for this album.” When showing an invocation, use the
active host's format above.

When shared instructions name a skill, load the corresponding installed
skill. If it is unavailable, tell the user before continuing.

Use the arguments in the user's request when the host leaves `$ARGUMENTS`
unset. For `AskUserQuestion` or missing required inputs, ask through the host's
question tool or in chat and wait for the answer.

## Resolve the installed plugin root

Claude Code supplies `${CLAUDE_PLUGIN_ROOT}`. In Codex, start from the
installed `skills/<name>/SKILL.md` path reported for the active skill. Use
the parent of that `skills/` directory as the plugin root. Check that it
contains `requirements.txt` and `.codex-plugin/plugin.json`.

Use that root for `{plugin_root}` in the rules and `${CLAUDE_PLUGIN_ROOT}` in
shared instructions. In Codex setup commands, substitute its absolute path for
`${CLAUDE_PLUGIN_ROOT}` (Bash) or `$env:CLAUDE_PLUGIN_ROOT` (PowerShell). Quote
the requirements and interpreter paths for the active shell.

## Workspace configuration

Both hosts use `~/.bitwize-music/config.yaml`, `~/.bitwize-music/venv`, and the
configured content, audio, documents, and overrides directories. Read the
config before resolving workspace paths. Preserve existing settings and
artist casing. Use the installed `configure` skill for changes.

## Setup in Codex

Before running the dependency checks or install commands, resolve the
[installed plugin root](#resolve-the-installed-plugin-root) as described above.

For the optional Suno check in Step 3.5, check the active session's MCP
settings or run `codex mcp list` in the music workspace with the same profile.
If Suno is registered, show its name. Otherwise, link to
[Suno's setup instructions](https://help.suno.com/en/articles/14551425).

After installation, start a fresh Codex session and check the plugin's MCP
connection. Rerun `$bitwize-music:setup` to verify dependencies, then run
`$bitwize-music:configure` to set up the workspace.

See the official [Codex skill invocation guidance](https://learn.chatgpt.com/docs/build-skills#how-chatgpt-and-codex-use-skills).
