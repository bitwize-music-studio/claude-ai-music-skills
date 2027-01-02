# Resume an album in Codex

Read the [runtime guide](../../reference/runtime-compatibility.md) and
[plugin rules](../../reference/plugin-rules.md) from the installed plugin.
Use the album named in the request.

## When MCP is connected

Follow the [direct-entry guide](../../reference/runtime-compatibility.md#direct-entry-in-codex)
before looking up an album. It checks that the config and cached state agree
and loads the workspace instructions. If a check fails, stop as the guide says;
do not switch to the offline procedure to bypass the error.

Use the album lookup and no-argument procedure in [resume](SKILL.md).
Follow Steps 1–3.
Use `get_album_progress(album_slug).phase` as `detected_phase` for
`update_session(album=album_slug, phase=detected_phase)` and as the phase
in the report.

## When MCP is unavailable

Use this read-only procedure, then go directly to the [report](#report).
Read `~/.bitwize-music/config.yaml`. If it's missing, recommend
`$bitwize-music:configure` and stop. Load `CLAUDE.md` only from the resolved
`paths.overrides` directory (default `{content_root}/overrides`) if it exists.

1. Look for the named album under `{content_root}/artists/{artist}/albums/`.
   If the user omitted the name, use `session.last_album` from
   `~/.bitwize-music/cache/state.json` only when its artist and content root
   match the config. Ask for the name if there is no match, or ask the user
   to choose when several albums match.
2. Open the album's README and `tracks/*.md` files. Read the current status
   and each track's `Sources Verified` row. The cache supplies only the
   album name.
3. Use the first matching row below. A track clears the source check when
   its `Sources Verified` value is blank, missing, `N/A`, or `Verified`
   (including `✅ Verified` and dated values). Every other value, including
   `TBD` and partial verification, needs human review. Leave the album files
   and session cache untouched. Saving session context requires MCP.

| First matching condition | Current phase |
|--------------------------|---------------|
| Album is Released | Released |
| Album is Complete | Mastering |
| Album is Concept or has no tracks | Planning |
| Any track has uncleared sources | Verification |
| Any track is Not Started or In Progress | Writing |
| No track is Generated or Final | Ready to Write |
| All tracks are Final | Mastering |
| Some tracks are Generated and others are neither Generated nor Final | Generating |
| All tracks are Generated or Final, with at least one Generated | Review & Approve |
| Otherwise | In Progress |

## Report

Use the format in Step 5 with one priority action. Name the skill and use
its advertised Codex name in invocation examples, such as
`$bitwize-music:verify-sources`. Use the first applicable action.

- Released: use `promo-director`.
- Complete: import missing keepers with `import-audio`, master with
  `mastering-engineer`, or use `release-director` if the masters are ready.
- Concept or no tracks: use `album-conceptualizer`.
- Verification: use `verify-sources` before writing or generating. If MCP is
  unavailable, name the pending track and recommend reconnecting before
  verification.
- For other phases, use Step 6's guidance for writing, generation, and
  approval.
