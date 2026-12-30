---
name: setup
description: Detects your Python environment and guides you through installing plugin dependencies. Use on first-time setup or when MCP server fails to start.
argument-hint: <blank for full check | "mcp" | "mastering" | "document-hunter">
model: haiku
allowed-tools:
  - Bash
---

Base directory for this skill: ${CLAUDE_PLUGIN_BASE_DIR}

In Codex, read the [setup guide](../../reference/runtime-compatibility.md#setup-in-codex)
from the installed plugin and use it for plugin paths and MCP checks.

## Your Task

Guide the user through installing bitwize-music plugin dependencies based on their Python environment and requested components.

---

# Setup Assistant

You help users install and verify plugin dependencies.

---

## Step 1: Detect Environment

The pinned packages install on Python 3.11 to 3.14. The pinned SciPy and NumPy
have no ready-made builds for newer versions.

Run the Bash checks below on macOS, Linux, or WSL. A `python3` that is too new
is fine when another version in the range is listed: Step 3 uses that one. If
none is, the user installs one first (`brew install python@3.14` on macOS; on
Debian, Ubuntu or WSL, a `python3.X` package in the range and its `python3.X-venv`).

For a fresh native Windows install, check `py -3.11 --version` and `py -3.11 -m venv --help` in PowerShell.
Python 3.11 has Windows wheels for the pinned dependencies. If using another
compatible installed version, select it explicitly in both steps (for example,
`py -3.12`). Keep a working existing plugin venv.

```bash
# Python version, and any others in the supported range
python3 --version
for v in 3.14 3.13 3.12 3.11; do command -v "python$v"; done

# Check if externally managed
python3 -c "import sysconfig; print(sysconfig.get_path('purelib'))" 2>&1 | grep -q "/usr" && echo "EXTERNALLY_MANAGED" || echo "USER_MANAGED"

# Check for pipx
command -v pipx >/dev/null 2>&1 && echo "pipx: installed" || echo "pipx: not installed"

# Check for venv support
python3 -m venv --help >/dev/null 2>&1 && echo "venv: supported" || echo "venv: not supported"

# Platform
uname -s
```

---

## Step 2: Check Component Status

**IMPORTANT:** Run these checks **sequentially**, not in parallel. If one check fails, continue with the remaining checks to show complete status.

**CRITICAL:** Always check the venv, not system Python!

In PowerShell, set `$venvPython = "$env:USERPROFILE\.bitwize-music\venv\Scripts\python.exe"`.
Use `Test-Path $venvPython` and invoke the checks below with `& $venvPython -c`.
Pass the requirements path as a separate quoted argument to the version check.

```bash
# Set venv path (macOS/Linux/WSL uses bin/python3; native Windows uses Scripts/python.exe)
VENV_PYTHON=~/.bitwize-music/venv/bin/python3
[ -f "$VENV_PYTHON" ] || VENV_PYTHON=~/.bitwize-music/venv/Scripts/python.exe

# Check if venv exists
if [ -f "$VENV_PYTHON" ]; then
    echo "✅ Venv exists at ~/.bitwize-music/venv ($("$VENV_PYTHON" --version 2>&1))"

    # Check each component in the venv
    # 2.x serves MCPServer from mcp.server.mcpserver, 1.x serves FastMCP from
    # mcp.server.fastmcp; the server takes either, so probe both (#537).
    "$VENV_PYTHON" -c "import mcp.server.mcpserver" 2>/dev/null || "$VENV_PYTHON" -c "import mcp.server.fastmcp" 2>/dev/null && echo "✅ mcp installed" || echo "❌ mcp not installed (need mcp[cli]>=1.28.1,<3)"
    "$VENV_PYTHON" -c "import matchering; print('✅ matchering installed')" 2>&1 || echo "❌ matchering not installed"
    "$VENV_PYTHON" -c "import boto3; print('✅ boto3 installed')" 2>&1 || echo "❌ boto3 not installed"
    "$VENV_PYTHON" -c "from playwright.sync_api import sync_playwright; print('✅ playwright installed')" 2>&1 || echo "❌ playwright not installed"

    # Check for version drift against requirements.txt
    "$VENV_PYTHON" -c "
import importlib.metadata, pathlib, sys
reqs = pathlib.Path(sys.argv[1]).read_text(encoding='utf-8')
stale = []
for line in reqs.splitlines():
    line = line.split('#')[0].strip()
    if not line or '==' not in line:
        continue
    name, _, ver = line.partition('==')
    name = name.split('[')[0].strip()
    try:
        installed = importlib.metadata.version(name)
        if installed != ver:
            stale.append(f'  {name}: {installed} → {ver}')
    except importlib.metadata.PackageNotFoundError:
        stale.append(f'  {name}: missing (needs {ver})')
if stale:
    print('⚠️  Version drift detected:')
    print('\n'.join(stale))
else:
    print('✅ All package versions match requirements.txt')
" "${CLAUDE_PLUGIN_ROOT}/requirements.txt" 2>&1
else
    echo "❌ Venv not found at ~/.bitwize-music/venv"
fi
```

All components are installed together in the venv via requirements.txt.

---

## Step 3: Show Installation Commands

Show the commands for the user's shell. In commands the user will paste,
show the quoted absolute path to the installed `requirements.txt` after `-r`.

**macOS, Linux, and WSL**

```bash
venv="$HOME/.bitwize-music/venv"
if [ ! -x "$venv/bin/python3" ]; then
    # The first of these that is Python 3.11 to 3.14
    for py in python3 python3.14 python3.13 python3.12 python3.11; do
        "$py" -c 'import sys; sys.exit(not (3, 11) <= sys.version_info[:2] <= (3, 14))' 2>/dev/null &&
            "$py" -m venv "$venv" && break
    done
fi
if [ -x "$venv/bin/python3" ]; then
    "$venv/bin/python3" -m pip install -r "${CLAUDE_PLUGIN_ROOT}/requirements.txt" &&
        "$venv/bin/python3" -m playwright install chromium
else
    echo "No Python 3.11 to 3.14 found. Install one (macOS: brew install python@3.14), then run this again."
fi
```

If pip stops at SciPy or NumPy, check the venv's Python version from Step 2. A
venv made with a Python outside 3.11 to 3.14 has to be rebuilt: move it aside,
then run the block above again. Choose an unused backup name if
`venv.before-rebuild` already exists.

```bash
mv "$HOME/.bitwize-music/venv" "$HOME/.bitwize-music/venv.before-rebuild"
```

**Windows PowerShell**

Before reusing a venv, run its Python and check that pip can resolve the
current requirements with compatible wheels. The dry run leaves installed
packages as they are.

```powershell
& {
    $venvPath = "$env:USERPROFILE\.bitwize-music\venv"
    $venvPython = "$venvPath\Scripts\python.exe"
    $requirements = "$env:CLAUDE_PLUGIN_ROOT\requirements.txt"

    if (Test-Path -LiteralPath $venvPath) {
        if (-not (Test-Path -LiteralPath $venvPython -PathType Leaf)) {
            throw 'The existing plugin venv is missing its Python executable. Follow the rebuild steps below.'
        }
        & $venvPython -c 'import sys; print(sys.version); sys.exit(sys.version_info < (3, 11))'
        if (-not $?) {
            throw 'The existing plugin venv must run Python 3.11 or newer. Follow the rebuild steps below.'
        }
        & $venvPython -m pip install --dry-run --only-binary=:all: -r "$requirements"
        if (-not $?) {
            throw 'Could not resolve the plugin requirements for this venv. See the pip output for the cause.'
        }
    } else {
        py -3.11 -m venv "$venvPath"
        if (-not $?) { throw 'Could not create the plugin venv with Python 3.11.' }
    }

    & $venvPython -m pip install -r "$requirements"
    if (-not $?) { throw 'Installing the plugin requirements failed. See the pip output.' }
    & $venvPython -m playwright install chromium
}
```

If pip reports a package index or network error, restore access and retry. If
the existing interpreter fails to start, is too old, or cannot satisfy the
pinned requirements, move the failed venv aside and rebuild with Python 3.11.
For example, a venv created with Python 3.15 may have no wheel for the pinned
SciPy version. Verify that 3.11 is installed before moving the old venv.

```powershell
& {
    py -3.11 --version
    if (-not $?) { throw 'Install Python 3.11 before rebuilding the plugin venv.' }
    Rename-Item -LiteralPath "$env:USERPROFILE\.bitwize-music\venv" -NewName 'venv.before-rebuild' -ErrorAction Stop
}
```

Choose an unused backup name if `venv.before-rebuild` already exists. Rerun the
installation block with `py -3.11` to create the replacement venv.

The plugin automatically detects the venv in `~/.bitwize-music/venv` or
`%USERPROFILE%\.bitwize-music\venv` on native Windows.

---

## Step 3.5: Optional — Suno Server and Audio Player

Neither is needed for the plugin to work. Mention them once, after the required components are sorted.

The **Suno MCP server** connects `/bitwize-music:generate`,
`/bitwize-music:listen`, and `/bitwize-music:import-audio --from-suno` to the
user's Suno account. In Claude Code, read the `suno` section of `health_check()`
when available. If a server is configured, show its name and scope. To add
a missing server, show this command.

```bash
claude mcp add --transport http suno https://api.suno.com/mcp
```

Then open `/mcp` in Claude Code and sign in. `--scope user` on the command makes it available in every project, not only this one. The plugin does not ship this server; without it those skills fall back to the clipboard flow, and session start shows these instructions until it is added (`generation.suno_mcp_reminder: false` in the config hides them).

**Audio player** — lets `/bitwize-music:listen` play audio in the terminal. Any one of `mpv` (recommended), `ffplay` (part of ffmpeg) or macOS's built-in `afplay`:

```bash
command -v mpv ffplay afplay   # shows which are installed
brew install mpv               # macOS
sudo apt install mpv           # Debian/Ubuntu/WSL
winget install mpv             # Windows
```

---

## Step 4: Installation Guide

Present a clear, simple installation guide:

1. **Environment detected**: [Python version, Platform]
2. **Missing components**: [list what needs to be installed]
3. **Installation commands**: Show the matching commands from Step 3 with the installed requirements path.
4. **After installation**:
   - Start a new session in the active host to reconnect MCP
   - In Claude Code, check `/plugin` status
   - Invoke the installed `setup` skill again to verify, using the host's skill syntax

---

## Step 5: Verify Installation (if requested)

After installation, re-run Step 2 and report each component's result. Report
the MCP connection separately using the host's connection status from Step 4.
If the SDK imports but the server is unavailable, ask the user to reconnect
in a fresh session.

In Claude Code, run `/bitwize-music:configure` to set up workspace paths.

---

## Output Format

Use clear sections with checkboxes for status:

```markdown
## bitwize-music Setup

### Environment
- Python: 3.12.3
- System: Linux

### Component Status
- [❌] MCP server
- [❌] Audio mastering
- [❌] Cloud uploads
- [❌] Document hunter

### Installation

[Copyable Step 3 commands for the user's shell]

**After installation:**
1. Start a new session in the active host
2. Check the plugin's MCP connection
3. Invoke the installed `setup` skill again to verify

```

---

## Remember

- **Be specific** - show exact commands for their environment
- **Prioritize user install** for externally-managed Python
- **Explain what each component does** so they can decide what to install
- **Test commands work** before suggesting them
- **Clear next steps** after installation
