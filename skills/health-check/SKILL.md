---
name: health-check
description: Runs plugin health checks (venv packages, skill registration, and album slug collisions). Use when the user asks to check plugin health, verify setup, or troubleshoot missing skills.
model: haiku
allowed-tools:
  - ToolSearch
  - bitwize-music-mcp
---

# Health Check

## Your Task

Run the `health_check` MCP tool and report results to the user.

## Workflow

**IMPORTANT: Do NOT use Bash for any step. Use only the tools listed below.**

If `collisions.status` is `not_checked`, report the returned fix. If
`suno.reminder` is null, skip the optional setup reminder.

### Codex

Call the installed bitwize-music MCP tool `health_check(runtime="codex")` directly.
If unavailable, recommend `$bitwize-music:setup mcp` and stop. Report the returned
status, checks and fixes, then stop before the Claude Code steps and examples.

- Skills `not_checked` counts installed files only. Verify registration in the skill picker or `skills/list`.
- Suno `not_checked` is informational. Check the active session's MCP settings.
  If unavailable, report registration as unknown. If missing and reminders are enabled,
  link to [Suno setup](https://help.suno.com/en/articles/14551425).
- For a missing venv, recommend `$bitwize-music:setup`. For each warning, show the fix from that check.

### Claude Code

1. Use the `ToolSearch` tool with query `select:mcp__plugin_bitwize-music_bitwize-music-mcp__health_check` to load the MCP tool schema
2. Call `mcp__plugin_bitwize-music_bitwize-music-mcp__health_check` (the MCP tool, not a CLI command)
3. Report results clearly using the format below

## Report Format

### All OK

```
HEALTH CHECK: OK
  Venv: N packages verified
  Skills: N skills registered
  Collisions: no album slug collisions
  Suno: MCP server configured as 'suno' (local)
```

When the `suno` check is `info` (no Suno MCP server registered), the overall status is still OK — the server is optional. Add one line under the OK block, from the result's `suno.fix`:

```
SUNO [info]
  No Suno MCP server registered (optional — /bitwize-music:generate and /bitwize-music:listen need it)
  Add it: claude mcp add --transport http suno https://api.suno.com/mcp — then run /mcp and sign in
```

### Warnings

```
HEALTH CHECK: WARN

VENV [warn]
  N outdated: pkg1 (1.0 -> 1.1), pkg2 (2.0 -> 2.1)
  N missing: pkg3, pkg4
  Fix: <the venv check's `fix` field from the health_check result> (already the correct command for the user's OS)

SKILLS [warn]
  N missing from Claude Code: skill-a, skill-b
  N ghost (deleted but cached): skill-c
  Fix: claude plugin update bitwize-music

COLLISIONS [warn]
  N album slug collision(s):
  slug-name: kept [genre-a], shadowed by [genre-b]
  Fix: Rename one album with /bitwize-music:rename or move its directory, then run rebuild_state

For comprehensive diagnostics, run the `diagnose` MCP tool.
```

### Failure

```
HEALTH CHECK: FAIL

VENV [fail]
  Venv not found at ~/.bitwize-music/venv
  Fix: /bitwize-music:setup
```

## Remember

1. **Be concise** — this is a status report
2. **Show fix commands** — always include the fix command when status is not ok
3. In Claude Code, suggest `diagnose` for warnings. Its skill check reads the Claude Code cache.
