---
name: test
description: Runs automated tests to validate plugin integrity across 14 categories. Use before creating PRs, after making changes to skills or templates, or to verify plugin health.
argument-hint: "[all | config | skills | templates | workflow | suno | research | mastering | sheet-music | release | consistency | terminology | behavior | quality | e2e | quick]"
model: haiku
context: fork
allowed-tools:
  - Read
  - Grep
  - Glob
  - Bash
---

## Your Task

In Codex, first [resolve the installed plugin root](../../reference/runtime-compatibility.md#resolve-the-installed-plugin-root). Use the synthetic workspace below for the album test.

**Input**: $ARGUMENTS

Run automated tests to validate plugin integrity. Execute each test methodically and report results clearly.

**Default**: Run all tests if no argument provided.

---

# Plugin Test Suite

You are the plugin's automated test runner. Execute each test, track pass/fail, and report actionable results.

Run these checks from the root directory of the plugin you’re testing.

Run pytest with the checkout's test venv. On macOS, Linux or WSL, `make venv` installs the runtime and test dependencies. On native Windows, reuse a compatible venv or create one with `py -3.11 -m venv .venv`. Install the checkout's dependencies with `.\.venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-test.txt`.

Set `$PYTHON` to the test interpreter's absolute path. For an installed copy without a checkout venv, create a temporary test venv with both requirements files from that copy.

## Full Suite (`/test all`)

1. Run pytest against the plugin checkout with the caller's home directory so the registration tests can inspect the installed plugin cache. Record the exit status.
2. Read [test-definitions.md](test-definitions.md) and execute all 14 categories through the album E2E test. Use a separate, configured synthetic workspace for the E2E case.
3. Count each `### TEST:` entry once in the category totals. Mark entries whose definition starts with `DROPPED` as skipped. Give a reason for each skip, including missing prerequisites. Report pytest results and E2E phase subchecks separately. Complete the remaining checks and fixture cleanup after a failure.

## Quick Automated Tests (`/test quick`)

Run the pytest suite with the test interpreter:

```bash
"$PYTHON" -m pytest "${CLAUDE_PLUGIN_ROOT}/tests/" -v
```

This covers:
- **plugin tests** (`tests/plugin/`) - Frontmatter, templates, references, links, terminology, consistency, config, state, genres, integration
- **unit tests** (`tests/unit/`) - State parsers/indexer, shared utilities, mastering functions

Run specific categories:
```bash
"$PYTHON" -m pytest "${CLAUDE_PLUGIN_ROOT}/tests/plugin/test_skills.py" -v       # Skills only
"$PYTHON" -m pytest "${CLAUDE_PLUGIN_ROOT}/tests/plugin/" -v                      # All plugin tests
"$PYTHON" -m pytest "${CLAUDE_PLUGIN_ROOT}/tests/unit/" -v                        # All unit tests
"$PYTHON" -m pytest "${CLAUDE_PLUGIN_ROOT}/tests/" -m "not slow" -v               # Skip slow tests
```

Pytest catches common issues fast. For deep behavioral tests, use the full test suite below.

## Output Format

```
════════════════════════════════════════
CATEGORY: Test Category Name
════════════════════════════════════════

[PASS] Test name
[SKIP] Test name — reason
[FAIL] Test name
       → Problem: what's wrong
       → File: path/to/file:line
       → Fix: specific fix instruction

────────────────────────────────────────
Category: X passed, Y failed, Z skipped
────────────────────────────────────────
```

At the end:
```
════════════════════════════════════════
FINAL RESULTS
════════════════════════════════════════
config:       X passed, Y failed, Z skipped
skills:       X passed, Y failed, Z skipped
templates:    X passed, Y failed, Z skipped
...
────────────────────────────────────────
TOTAL:        X passed, Y failed, Z skipped
════════════════════════════════════════
```

---


# TEST CATEGORIES

All test definitions are in [test-definitions.md](test-definitions.md).

14 categories: config, skills, templates, workflow, suno, research, mastering, sheet-music, release, consistency, terminology, behavior, quality, e2e.

Read that file before running tests to understand what each test checks.

---

# RUNNING TESTS

## Commands

| Command | Description |
|---------|-------------|
| `/test` or `/test all` | Run all tests |
| `/test quick` | Run Python test runner (fast automated checks) |
| `/test config` | Configuration system tests |
| `/test skills` | Skill definitions and docs |
| `/test templates` | Template file tests |
| `/test workflow` | Album workflow documentation |
| `/test suno` | Suno integration tests |
| `/test research` | Research workflow tests |
| `/test mastering` | Mastering workflow tests |
| `/test sheet-music` | Sheet music generation tests |
| `/test release` | Release workflow tests |
| `/test consistency` | Cross-reference checks |
| `/test terminology` | Consistent language tests |
| `/test behavior` | Scenario-based tests |
| `/test quality` | Code quality checks |
| `/test e2e` | End-to-end integration test |

## Quick Tests via Pytest

Use the same test interpreter for individual pytest commands:

```bash
# Run all tests
"$PYTHON" -m pytest "${CLAUDE_PLUGIN_ROOT}/tests/" -v

# Run specific test modules
"$PYTHON" -m pytest "${CLAUDE_PLUGIN_ROOT}/tests/plugin/test_skills.py" "${CLAUDE_PLUGIN_ROOT}/tests/plugin/test_templates.py" -v

# Verbose with short tracebacks
"$PYTHON" -m pytest "${CLAUDE_PLUGIN_ROOT}/tests/" -v --tb=short

# Quiet mode (for CI/logs)
"$PYTHON" -m pytest "${CLAUDE_PLUGIN_ROOT}/tests/" -q --tb=line
```

Test modules in `tests/plugin/`:
- `test_skills.py` - Frontmatter, required fields, model validation
- `test_templates.py` - Template existence and structure
- `test_references.py` - Reference doc existence
- `test_links.py` - Internal markdown links
- `test_terminology.py` - Deprecated terms check
- `test_consistency.py` - Version sync, skill counts
- `test_config.py` - Config file validation
- `test_state.py` - State cache tool validation
- `test_genres.py` - Genre directory cross-reference
- `test_integration.py` - Cross-skill prerequisite chains

## Adding New Tests

When bugs are found:
1. Identify which category the test belongs to
2. Add a test that would have caught the bug
3. Run `/test [category]` to verify test fails
4. Fix the bug
5. Run `/test [category]` to verify test passes
6. Commit both the fix and the new test

**Rule:** Every bug fix should add a regression test.

---

# EXECUTION TIPS

- Use Grep with `output_mode: content` and `-n` for line numbers
- Use Glob to find files by pattern
- Use Read to check file contents
- Use Bash sparingly (YAML/JSON validation)
- Report exact file:line for failures
- Provide specific, actionable fix instructions
- Group related tests for readability
- Skip tests gracefully if prerequisites missing
