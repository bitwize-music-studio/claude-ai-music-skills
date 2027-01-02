# Session start in Codex

Read the [runtime guide](../../reference/runtime-compatibility.md) and
[plugin rules](../../reference/plugin-rules.md) from the installed plugin.
Follow the numbered steps in [session-start](SKILL.md) with the changes below.

**Step 1.** On macOS, Linux, WSL, or Git Bash, use the dependency probe
in the skill. A successful probe confirms that the SDK imports. On native
Windows in PowerShell, use this command.

```powershell
$venvPython = "$env:USERPROFILE\.bitwize-music\venv\Scripts\python.exe"
if (Test-Path -LiteralPath $venvPython -PathType Leaf) {
    & $venvPython -c "import mcp.server.mcpserver" 2>$null
    if ($LASTEXITCODE -ne 0) { & $venvPython -c "import mcp.server.fastmcp" 2>$null }
    if ($LASTEXITCODE -eq 0) { "SDK ready" } else { "SDK unavailable" }
} else { "SDK unavailable" }
```

If both imports fail, stop and recommend `$bitwize-music:setup mcp`. If
the config is missing, recommend `$bitwize-music:configure` and wait for
the workspace paths before continuing.

**Step 1.5.** Call `health_check(runtime="codex")` when MCP is connected.
For an out-of-date venv, use the fix command for the active shell. In
PowerShell, prefix the quoted executable with `&`. The skills status
`not_checked` means the installed skill files are present. Check actual
registration in the skill picker or with `skills/list`. If the skill status
is `error`, stop and recommend reinstalling the plugin. If the SDK imports
but MCP is unavailable, show `Health: MCP unavailable` and recommend
reconnecting. Use only the read-only status fallback below while offline.

**Step 1.6.** If Suno is connected, use the account check in the skill. Otherwise,
check the active session's MCP settings or run `codex mcp list` from the
music workspace with the same profile. If Suno is registered, show its name
and use `codex mcp login <server-name>` if it needs sign-in. If no Suno server
is registered and reminders are enabled, link to
[Suno's setup instructions](https://help.suno.com/en/articles/14551425).
Use `generation.suno_mcp_reminder` in the config when the health result
is unavailable.

**Steps 2–3.** When MCP is connected, follow the
[direct-entry guide](../../reference/runtime-compatibility.md#direct-entry-in-codex)
to check the current config and load `CLAUDE.md` before reading other overrides
or state. If a check fails, stop as the guide says; do not use the offline
fallback to bypass the error. Reuse the checked config in Step 4. The guide's
full-report handoff is already in progress here; do not restart session-start.

When MCP is unavailable, read the workspace config and use the resolved
`paths.overrides` directory (default `{content_root}/overrides`) for workflow
overrides. In both cases, note `pronunciation-guide.md` if present and show
the path of `CLAUDE.md` if read.

**Steps 4–6 when MCP is unavailable.** Read `~/.bitwize-music/cache/state.json`
for a read-only report if it is readable and its artist and content root match
the current config. Use its ideas, albums, and session sections. Count pending
source verifications using `sources_verified_cleared` on each cached track.
Blank or missing values, `N/A`, and `Verified` with an optional date clear the
check. Count every other value and each album with a pending track. If the
cache is unusable, report state as unavailable. Defer migration checks and
leave the workspace and cache untouched until MCP reconnects.

**Report.** Report SDK readiness separately from the MCP connection and say
whether state was loaded via MCP or cache, rebuilt, or unavailable. Name the
skills in Step 7. For invocation examples, use the advertised name, such as
`$bitwize-music:resume`, or point to the skill picker.
