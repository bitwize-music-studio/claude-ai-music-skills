# Suno Documentation Changelog

This file tracks all updates to the Suno reference documentation, including new features, behavior changes, and community discoveries.

---

## 2026-12-15 - MCP server: Custom Models, albums, new video models, Platinum

A fresh connection to Suno's MCP server listed 62 tools, three more than in the 2026-11-18 entry, and changed arguments on many of the others. Suno's pricing page added a fourth plan.

### New in the server
- `custom-models-list`, and `custom_model_id` on `audio-create`, `audio-covers-create`, `audio-mashups-create` and `audio-extensions-create`: generate on one of the user's Custom Models in place of `model` (added on 2026-11-30, according to a third-party write-up).
- `albums-list` and `albums-list-clips`: the user's suno.com albums, read only. No tool makes, fills or publishes an album.
- `audio-edit` takes `cover_image_id`, a Visuals image to make the song's cover.
- `video-create` takes `continues_asset_id` (carry a ready clip on from its last frame), `reference_asset_ids` (up to 9 images) and `speed: "standard"` (Non Turbo, 50% off on `video-1` and `video-2`, slower); `sequence-generate` takes `speed` too. Shapes 21:9, 4:3 and 3:4 join 16:9, 1:1 and 9:16.
- Three video models: `video-8` HappyWan, `video-9` Seedance 2.5 and `video-11` Kling 4.5, with takes of up to 30 or 45 seconds and 1080p. See [mcp-api-mapping.md](mcp-api-mapping.md) § Visuals.
- Suno's holiday collection, public-domain holiday songs anyone may cover, is a playlist `playlists-list-clips` reads.

### New on suno.com
- **Edit Lyrics** (2026-12-07, web): "Suno makes a new version of your song that sings your updated lyrics", "designed to keep your original melody, vocals and arrangement"; the original stays. Through the MCP this is `audio-create` with the song in `reference_audio_ids`, which `/bitwize-music:edit-take` uses.
- **Remix the holiday classics** (2026-12-02): more than 40 public-domain holiday songs anyone may remix, the holiday collection above.

### Changed in the server
- `idempotency_key` is required on the 14 tools that make something (songs, covers, mashups, extensions and their joins, stems, sounds, speech, images, clips, assembled videos, and Sequences and their updates). `audio-edit`, `sequence-export`, `playlists-create` and the rest take none. A dry run still needs none.
- Suno's defaults moved to its cheapest models: `image-1` for images (was `image-4`) and `video-1` for clips (was `video-2`).
- One download credit unlocks a song and every stem split from it; a `.mid` from `audio-midi` never uses one.
- Clip data carries `vocal_gender`, play, like and comment counts, and what a song was made from.

### Plans
- **Platinum**: $120 a month ($100 billed yearly), 15,000 song credits, 20,000 Visuals credits and 120 downloads a month, with Studio, the three stem modes and Custom Models. Everything Premier has, plus Visuals credits.

### Measured
- Dry runs that named no model were priced on `image-1` (1 credit) and on `video-1` (5 seconds at 480p, 75 credits): the new defaults. Suno's own music-video prompt still quotes the old ones.
- Priced by dry runs, nothing generated: Non Turbo at half (5 seconds on `video-1`: 37 credits against 75; a 9.94-second Sequence shot: 75 against 150); `video-8` for 5 seconds at 200 (720p, its default) or 100 (480p); a clip from a reference image on `video-8` as `reference_to_video`, 100. Dry runs with no key were priced on `video-create` and `sequence-generate` as on `image-create`.
- `custom-models-list` and `albums-list` answered `{"custom_models": []}` and `{"albums": []}` on an account with neither; a model's and an album's own fields were not measured.
- Ten library songs reported `metadata.vocal_gender` as lowercase `male` where one was set; songs sung in a Voice carried none.
- Every request the plugin's tools build (313 across nine Suno tools, from the test suite) validated against Suno's input schemas, and every argument named in a call written in a skill exists there.
- `image-create` with `dry_run: true` and no `idempotency_key` was priced. Two dry runs with the same key and different prompts were both priced, so a dry run does not keep its key. Nothing was spent.

### Changed in these docs
- Platinum is named beside Premier wherever the docs list plans, downloads or Studio, and `open_in_studio` accepts it.
- [mcp-api-mapping.md](mcp-api-mapping.md): the key rule, the download unlock, the new clip fields, the video model table and Non Turbo; Custom Models moved from "not offered" into the track-file mapping.
- [models.md](models.md): Custom Models are offered through the MCP.
- A track whose Model reads `Custom: <name>` is generated through the MCP: `get_generation_request` returns `custom_model: {name}` and the generate and extend-take skills find its id with `custom-models-list`. It was blocked as `custom_model_unsupported` before.
- The album art made through Suno is recorded as `suno_cover`, and release-director can make it each keeper's cover with `audio-edit`; it also reads the suno.com album with `albums-list` and `albums-list-clips` and compares it with the keepers.
- `audio-lyrics-alignment`'s answer measured (`words: [{word, start_s, end_s, success, p_align}]`, pieces of words); `get_sung_words` turns it into the words sung per shot for singing prompts and `lip_sync: false`. Music videos can join shots as one take, and a promo clip can be made from the album art as a reference image.
- Suno's `audio-create` and `sequence-generate` texts now say a request is the go-ahead; [../plugin-rules.md](../plugin-rules.md) and the generate, edit-take and music-video skills say the plugin's go-ahead still applies.
- `sequence-update` calls carry an idempotency key; a stem's transient `requires_credit` after its song's download is retried for free; Custom Model takes are logged as `Custom: <name>` and edited on that model; check-take compares `vocal_gender`.
- Suno's server offers two MCP prompts, `getting-started` and `music-video`, missed by the tool-list check because it ran without slash commands. From Suno's music-video guide: last shots are planned in whole seconds, a shot cites at most 4 reference images, image prompts name no text (the Suno cover's Avoid line drops such words), and the skills carry its prompt and failure advice.
- Also: the recorded Suno cover is forgotten when a cover is imported; `get_sung_words` uses a shot's place in the song; lyric-video reads the lyric timings before rendering; promo and music-video clips can name a `resolution`; stale Custom Model lines corrected ([models.md](models.md): shareable by Premier users since 2026-10-15).
- After an independent review: a music-video batch and its rate-limited re-send carry everything that was priced; the Custom Model lookup takes an exact name and is never dropped; check-take passes `vocal_gender` on; the idempotency key is said to be required on the 14 creation tools only; album art without `artwork.suno_model` is said to follow Suno's default (`image-1` now, `image-4` before).
- Promo clips and music video clips can go out as Non Turbo when the user asks for it, and a music video can be planned for a clip model with other lengths (`shortest_clip_s`, `longest_clip_s`).

---

## 2026-12-14 - v6.1 and v6.1-wild

Suno released [v6.1](https://suno.com/v6.1) and v6.1-wild, "an update to v6, shaped by community feedback", for Pro, Premier and Platinum. A generation costs 10 credits for two songs, the same as v6. The [v6.1 FAQ](https://help.suno.com/en/articles/15140993) says v6 models "are still available in the model picker"; nothing was retired.

### Changed
- [models.md](models.md): new `v6.1` and `v6.1-wild` sections; How to choose now picks v6.1 for finished tracks and v6.1-wild for first passes, and keeps v6 for albums already made on it. The v6 and v6-wild sections stay.
- The plugin's default model is `v6.1` (track and album templates, `suno-engineer`, [best-practices.md](best-practices.md), [100-expert-tips.md](100-expert-tips.md) § v6.1, [mcp-api-mapping.md](mcp-api-mapping.md)).
- A MIDI score goes out on `v6.1-wild`. Suno's MCP schema says a score plays on `v6.1-wild`, `v6-wild` or `v6.1` and, with no model sent, on the first of those the plan allows.

### Measured
- `account-usage` on a Premier plan listed `allowed_models`: `v6-mini`, `v6`, `v6-wild`, `v6.1`, `v6.1-wild`.

### Not yet known
- Variety's default on v6.1 and v6.1-wild, which model the picker selects by default, whether Custom Models and Voices move to v6.1, and v6.1's internal id. The plugin always sends Variety Off through the MCP, so the first one matters only on suno.com.
- Suno published no test results, and the v6 quirks in [models.md](models.md) are untested on v6.1. A side-by-side test on a few genres would settle them; each generation is 10 credits.

---

## 2026-11-20 - MCP Server Out of Beta

Suno's MCP server is no longer a beta. Its [help article](https://help.suno.com/en/articles/14551361) (now "What is Suno MCP ?") says "Suno MCP is available on all Suno plans, and creations use your available credits. Some features may require a paid subscription plan." [suno.com/mcp](https://suno.com/mcp) marks Visuals "Available on paid plans" and says "some apps only let you add connectors on certain paid plans." Speech is still listed as "(beta)".

### Changed
- [mcp-api-mapping.md](mcp-api-mapping.md), [README.md](README.md) and the plugin's README, FAQ, CLAUDE.md and generate skill drop the beta and invite-only wording. The live tool definitions still win: Suno keeps adding tools and changing arguments.

---

## 2026-11-19 - Music Video

`/bitwize-music:music-video` takes a track's keeper to a music video through Suno's Sequences: shots on the song's sections, a keyframe each, an animatic, then clips for the shots the user picks.

### Features
- New skill and three tools (`get_music_video_plan`, `plan_music_video_shots`, `save_music_video`). [mcp-api-mapping.md](mcp-api-mapping.md) § Visuals has the steps and the answers.

### Measured
- `sequence-create`, `sequence-update` (putting existing images into shots), `sequence-export`, `visuals-wait` and `visuals-download` spent no credit of any kind.
- An export with stills in two shots of six was a 1920x1080 MP4 as long as the song: the stills held for their shots, the empty shots black.
- `audio-analysis` answered `processing` first and was complete a minute later, with sections, beats, the key and a tempo twice the one asked for.
- Dry runs of `sequence-generate`: keyframes on `image-1` are 1 credit a shot; clips are charged by the whole second, rounded up (9.44 seconds as 10, 6.8 as 7), and the answer's `notes` say what a trim would save.

- Six real keyframes on `image-1`: 6 credits, charged when the call was made, all ready in under a minute at 1360x768, the first take in its shot. Swapping in the other take with `sequence-update` is free.
- A set holds: three shots citing one reference image showed the same objects and place. It outweighs the prompt where the two disagree.
- One real clip in a shot of exactly 5 seconds on `video-1`: priced and charged as 5 seconds (75 credits), task `image_to_video`, opening on the shot's keyframe, two takes of 5.167 seconds ready in under a minute.
- An export is 1920x1080 whether its shots hold stills or a 480p clip.

### Not Measured
- Characters, a `failed` shot and its recovery, the `rate_limited`, `refused` and `unknown` answers, `video-2`, and a shot shorter than five seconds.

---

## 2026-11-19 - Promo Clips

`/bitwize-music:promo-director` gains an optional, paid route: a clip Suno's `video-create` generates for a passage of a track's keeper.

### Features
- Two tools (`get_promo_clip_plan`, `save_promo_clip`) and a step in the skill. [mcp-api-mapping.md](mcp-api-mapping.md) § Visuals has the steps.

### Measured
- `video-create` with `dry_run: true` spends nothing and answers with the price, the model, the resolution and the number of takes: 75 credits for five seconds on `video-1` (480p), two takes.
- A first frame makes the task `image_to_video`, at the same price.
- With no model named, the call is priced on `video-2` at 720p: 450 credits for fifteen seconds. The plugin's request always names its model.
- One real clip, five seconds on `video-1`: the 75 credits quoted were charged when the call was made, and both takes were ready in under a minute.
- Each take was an MP4 of 5.167 seconds, H.264 at 24 frames a second, 480x840, with 48 kHz AAC, a little under 1 MB.
- The clip's sound was the song from the second asked for, to within 5 milliseconds, so the same passage of a master lines up under the picture.
- `visuals-wait` and `visuals-download` spent nothing, and no download credit was used.

### Not Measured
- `video-2` and 720p, a longer clip, a first frame, a failed take and a refused prompt.

---

## 2026-11-19 - Lyric Video

`/bitwize-music:lyric-video` has Suno render a lyric video for a track: the album's cover under the keeper, with the words burned in as they are sung. Measured on a Premier account with three takes of a test song, 52, 55 and 97 seconds long.

### Features
- New skill and three tools (`get_lyric_video_plan`, `prepare_lyric_video_still`, `save_lyric_video`). [mcp-api-mapping.md](mcp-api-mapping.md) § Visuals has the steps and the answers.

### Measured
- `video-assemble` with a still and `lyrics: true`, then `visuals-wait` and `visuals-download`: no credit of any kind was spent, and the video was ready in under a minute.
- The MP4 was H.264 at 30 frames a second with 48 kHz AAC: 1080x1080 for 1:1, 1920x1080 for 16:9, about 11 MB.
- All seven sung lines were shown, in order, lit word by word, on both takes watched. One of them is the take whose `audio-lyrics-alignment` transcript had left out two sung lines.
- The 97-second song took two stills and came out 97.17 seconds long.
- A locked song: `audio-download` without `confirm` answered `requires_credit`, the video was rendered all the same, and `visuals-download` answered `403 clip_not_unlocked`. Two `audio-download` calls at once: the second answered `rate_limited` with `retry_after_seconds: 1`.
- A square picture in a 16:9 video sat between black bars. A still held longer than the song left silence at the end.
- The download link was a signed address on `suno-data-uploads.s3.amazonaws.com`, the bucket audio downloads come from too. An image's link is on `cdn1.suno.ai`.
- Each `video-assemble` call leaves a Sequence in the user's Suno library, with an `editor_url`.

### Not Measured
- Uploading the picture. `visuals-upload-create` answered `403 upload_consent_required` until the account accepts Suno's upload notice, which is the user's to accept.
- Watching the 97-second video: its song is locked, and unlocking it costs a download credit.

---

## 2026-11-19 - Album Art Through Suno

`artwork.generator: suno` has Suno's image tool make an album's cover. Measured on a Premier account with the Fast model.

### Features
- `/bitwize-music:album-art-director` sends the art prompt to `image-create`, prices it first with `dry_run`, and saves the two takes as candidates with `save_album_art_candidates`. [mcp-api-mapping.md](mcp-api-mapping.md) § Visuals has the steps and the answers.

### Measured
- `image-create` with `image-1`: two 1024x1024 JPEGs for 1 Visuals credit, taken when the call is made, and ready within seconds. The same request with `dry_run: true` answered `credits: 1`, `takes: 2` and the balance, and spent nothing.
- `visuals-wait`, `visuals-show`, `visuals-download` and `visuals-library` spent nothing, and downloading an image spent no download credit.
- The download link was a plain https address on `cdn1.suno.ai`. The file behind it is made by the `visuals-download` call: the other take's address, built by hand before that call, answered `403`. In Claude Code, `visuals-show` returned the pictures to the model as images.

### Not Measured
- `image-2` and `image-4`: their prices come from `visuals-models`, and their image size is unknown.
- Lettering on a cover, and every video tool.

---

## 2026-11-18 - Visuals Tools and Settings Read-Back

Suno's MCP server grew from 41 tools to 59 with Visuals, its image and video feature (launched 2026-11-17), and song data began to carry the settings a take was made with. Read from a fresh connection on a Premier account; a session that had been open since before the launch still listed 41.

### Features
- [mcp-api-mapping.md](mcp-api-mapping.md) § Visuals: the 18 new tools, which of them spend Visuals credits, and the prices `visuals-models` lists. The plugin does not call them yet.
- The take check holds the model, Variety, Max Mode, exclusions and sliders Suno reports for a take against the track file (§ Take Check).

### Measured
- Song data from `library-list`: two takes of a track that asks for v6, Variety Off, Max Mode on, two exclusions and three sliders carry `metadata.model`, `negative_style`, `max_mode` and `controls` with exactly those values. Takes made as edits carry `model` alone. Song data read before this change had none of the four.
- `account-usage` reports a third balance, `suno_account.visuals_credits_remaining`.
- `visuals-models` is free. It lists `image-1` / `image-2` / `image-4` at 1 / 25 / 50 Visuals credits a generation, and `video-1` (480p) / `video-2` (720p) at 15 / 30 a second, for clips of 5 to 15 seconds.

### Changes
- Skills pre-approve the Suno tools they call by name. `mcp__suno__*` would also have pre-approved the Visuals tools that spend credits.
- The spending rule in CLAUDE.md covers Visuals credits.
- A session lists Suno's tools as they were when it started; § Preflight says to restart it before deciding that a tool is missing.
- No older tool gained, lost or changed an argument. `audio-lyrics-alignment` now starts a run for an older song that was never aligned, at most once a day, where it used to answer `unavailable`.

### Not Measured
- No tool that spends Visuals credits has been called. That `sequence-create`, `sequence-update`, `sequence-export` and `video-assemble` are free is taken from their descriptions.

### Sources
- https://suno.com/mcp · https://help.suno.com/en/articles/14551361 (official — "Create images and build videos from start to finish with Visuals")
- https://suno.com/blog/introducing-visuals · https://help.suno.com/en/articles/14661121 (official — Visuals)

---

## 2026-11-10 - Official MCP Server

Suno's own MCP server (`https://api.suno.com/mcp`, beta since October 2026) is the first sanctioned programmatic route to generation, and the plugin now uses it when it is connected. Tested on a Premier account. The server's tools changed twice while this was being written (nine tools added; `clip_count` removed and `max_mode` added), so the live tool definitions outrank anything recorded here.

### Features
- New [mcp-api-mapping.md](mcp-api-mapping.md): setup, the cost of each action, the track-file to `audio-create` mapping, tool notes, listening, and the clipboard fallback.

### Measured
- One `audio-create` call makes two songs for 10 credits; a 60-second `duration` cost the same.
- `metadata.style` came back identical to the submitted Style Box on both takes. *Corrected the same day:* that field echoes the input, so it proves nothing about Variety. Suno's server then gained `controls.variety` (0 Off to 4 Max; "omit it to keep the model's default", which is Normal on v6). The plugin now always sends it, Off unless the track says otherwise; takes made before that change ran at the model's default.
- An instrumental with tags-only lyrics was accepted and came back with no voice.
- A 12-part stem split cost 50 credits and returned 24 stems (two takes of 12). Stem and full-mix WAVs are 16-bit / 48 kHz.
- One download credit covers a song in MP3 and WAV, and all of its stems. Clip data carries no audio link, so playing a take anywhere but suno.com needs that download.

### Changes
- "There is no official Suno API" removed from `models.md`, `README.md` § API Parameters, `workspace-management.md` and the project FAQ.
- `README.md` § API Parameters lists the official parameters; the reseller names it used to list are called out as not Suno's.

### Refuted / Not Adopted
- Custom Models through the MCP: not offered (`allowed_models` lists `v6`, `v6-wild`, `v6-mini`).
- Free terminal playback by reusing the Suno sign-in outside the MCP, or by fetching the web player's files: neither is a documented route, so neither is used.

### Sources
- https://suno.com/mcp · https://help.suno.com/en/articles/14551361 · https://help.suno.com/en/articles/14551425 · https://help.suno.com/en/articles/14486145 (official)
- https://help.suno.com/en/articles/13614785 (official — downloads)

---

## 2026-09-16 - v6 Hands-on Pass

The maintainer ran the v6 setup on their own account before releasing 0.102.0: Advanced Mode, an engineered Style Box at Variety Off, structure tags and Performance Cues, Exclude Styles, Max Mode On. It behaved as the docs describe. This was a sanity pass, not the itemised list below, so the tags come off and community reports stay attributed as reports.

### Changes
- Every **(unverified)** tag removed: `best-practices.md` (Performance Cues row, late-song muffling, group-vocal excludes, Voice upgrade), `structure-tags.md` § Per-Section Direction (bar-count sentence dropped), `models.md` (muffling), `creative-sliders.md` § Max Mode (the muffling-effect and "nobody has combined it with v6-wild" sentences dropped), `100-expert-tips.md` (intro, tips 20, 27, 41, the `Duet` note) `skills/suno-engineer/SKILL.md` (Duration rows; the Narrow Stereo Image fix no longer calls width-prompting unverified) and `skills/mastering-engineer/SKILL.md` (Create-page WAV sample rate).
- Claims that were only ever community reports keep their "reported" wording; nothing was promoted to a plugin-tested fact.
- `migrations/0.102.0.md` no longer carries a verification-status paragraph.
- The 2026-09-09 entry's **Open verification** list is closed. Still not tried on the maintainer's account and still worded as such in the docs: Max Mode and Variety above Off on `v6-wild`; the `v6-mini` "keep one of two" trigger and Free-tier Advanced Mode availability.

---

## 2026-09-12 - Exclude Styles Format

### Changes
- Exclude Styles values are bare elements (`drums`, not `no drums`) everywhere: suno-engineer skill and genre tables, track template, clipboard skill, the voice-tags autotune row; `best-practices.md` § Negative Prompting now states the rule. The `style` clipboard type no longer appends the section to the Style Box (it would have asked for the excluded elements).

---

## 2026-09-12 - Community Tips Guide (#561)

New `100-expert-tips.md`, contributed by @cbrahms in [#561](https://github.com/bitwize-music-studio/claude-ai-music-skills/pull/561) (their commits preserved) and aligned with the v6 docs before landing.

### Changes
- Intro now names the contributor and states the precedence rule: `best-practices.md`, `models.md` and `tips-and-tricks.md` win where a tip differs; craft opinions without first-hand confirmation carry **(unverified)**.
- Corrected to match the landed docs: artist names are replaced with a notice (tip 13); Exclude Styles field, not inline "no X" (18); descriptor discipline instead of a 200-character cap (19); duet pattern from `voice-tags.md` (43); Personas → Voices, saved from one song, Max Mode On (53, 63, section VI); slider start at defaults with genre ranges (55); Audio Influence bands from `creative-sliders.md` (57); Variety Off + Max Mode On on Covers (59); Replace Section one-change habit (61); Studio seam caveat (65); Suno's real output loudness and the -14 LUFS / -1.0 dBTP target (79, 85); stems for balance not surgery per #553 (81–83); Sep 3 Terms (95).
- v6 addendum rewritten: three models per `models.md`; Variety rewrites the Style Box (not a batch-diversity knob); Max Mode 2× credits; Simple vs Advanced Mode; Personas are now Voices; Remaster/Cover for older songs; the `Duet`-in-Style-Box claim tagged unverified.
- Tagged **(unverified)**: punctuation parsing (20), chorus-variation melodies (27), capitalised-syllable stress (41).

---

## 2026-09-11 - v6 Follow-up Sweep

Second pass two days after launch: official sources re-checked (all six v6 help articles still dated Sep 9; no new release notes, posts or pricing changes), fifteen post-launch creator videos transcribed and read, four web passes (official, v6, v6-wild, v6-mini). Reddit was unreachable for this pass.

### Changes
- **v6 quality is genre-dependent**: independent testers (including a professional mixer) flag grunge, metal, alt-country and synth-pop vocals as weak while pop, drum & bass and UK garage were praised — added to `models.md` and `best-practices.md`.
- **Narrower stereo image** than testers expected (two independent reports) — noted.
- **Covers**: melody and structure hold with Variety Off and drift with Variety on; Max Mode is the other fix — added to `creative-sliders.md`, `best-practices.md`, `tips-and-tricks.md`.
- **v6-wild**: output length is unpredictable (~50 s to ~7 min observed), not "usually short"; in a seven-genre A/B v6 won fidelity and adherence 7/7 while wild won on character in three genres; the Cover-on-v6 step did not clearly preserve wild's character in one attempt; Exclude Styles confirmed working on wild; Max Mode and Variety on wild untested — `models.md` reworded accordingly.
- **v6-mini**: shares the 8-minute cap; the app's "keep one of two" flow confirmed in strings (trigger unknown); Advanced Mode / Voices / Custom Models on Free reported available by a single source — noted as unconfirmed.
- **Ownership section rewritten** for the Sep 3 Terms (paid-download commercial rights, Remixes never commercial, in-audio watermark, distribution) — it still described the pre-launch WMG plan.
- **Studio**: "regenerate section" garbled vocals for two creators; single-instrument generation no longer adds extra parts — noted in `best-practices.md` § Suno Studio.
- Voices migrated with the wording "converted for v6" — advise a short test before an album run.
- **suno-engineer skill folded in**: the Model row lists the genres where v6 is reported weak (grunge, metal, alt-country, synth-pop, generic rock/soul vocals) as v6-wild first-pass candidates and marks the wild-to-Cover step experimental; the Generate step budgets two or three wild takes; Max Mode on wild flagged untested; four Common Issues entries added (slow/sparse/long output, generic vocal timbre, Cover melody drift, narrow stereo image).
- `creative-sliders.md` troubleshooting: "Cover doesn't resemble the source" now checks Variety Off and Max Mode before Audio Influence. `covers-and-personas.md` carries the same rule in its plan note and Cover checklist.
- `tips-and-tricks.md` § Personas renamed to **Voices** (Suno: "Personas are now Voices"); links in `covers-and-personas.md` updated; the dated December 2025 Persona-dominance notes dropped in both files (undated advice kept).
- `skills/mix-engineer/SKILL.md`: narrow-stereo note — a polish/mastering move, not a prompt fix; check `mono_fold_check` after widening.
- `tips-and-tricks.md` § Replace Section: "one change per edit, with a preserve list" habit (adapted from the closed #564), plus the launch-week Studio regenerate-section caveat.

### Refuted / Not Adopted
- "Non-English output degraded on v6" — one scripted video, no example; not adopted.
- "Variety is just the prompt-enhancement wand" — Suno's FAQ says Variety works "by adjusting and updating your style prompts" and the rewritten text was shown on camera; kept.
- "Max Mode cost unconfirmed" — Suno's own tooltip reads "Costs 2x credits per song"; kept.
- Watermark-removal tools (one video is an advertisement for one) — never cite; Terms forbid.

**Sources** (in addition to the 2026-09-10 list): youtu.be/eMi7worlN0Y (Busy Works Beats, wild), youtu.be/LR4af6Gr6Xg (Spasciz, v6 vs wild), youtu.be/8xNVN-KM77k (Jeremiah The Stranger), youtu.be/qIMdlBRpnZk (Busy Works Beats deep test), youtu.be/petSvYWvnIs · youtu.be/5SDKgk5QW5E · youtu.be/R3my_3sXk6A · youtu.be/2XT__Z2jCo8 · youtu.be/8915qrCDKtc (Music Tech Info), youtu.be/7QLHGYEEwhw (The Mix University), youtu.be/gyQVxjkBoy8 (Greg Kocis), youtu.be/Npd4_uGG0iI (Marcus Bell), youtu.be/SGeenRrSsBc (Greg Kocis), suno.com/locales/en/create.json (forcedChoiceModal strings), help.suno.com articles 13924481/13924737/13924801/13924929/13924993/13925185 (re-checked, unchanged).

---

## 2026-09-10 - v6 Launch Sweep

Suno shipped the v6 family (`v6`, `v6-wild`, `v6-mini`) on 2026-09-09 and retired every earlier model the same day. Sweep sources: Suno's blog, release notes, the six new help articles, the live app's UI strings, both official launch videos, the Billboard CEO interview, 37 press pieces, 14 launch-day video transcripts and ~75 r/SunoAI posts (full dossier on #562). Headline: **prompt syntax and limits unchanged; two new controls (Variety, Max Mode) and the Sep 3 download/ToS regime change the workflow.**

### Features
- **Three models.** v6 (flagship, Pro/Premier), v6-wild (exploration, Pro/Premier; Variety default Off), v6-mini (free tier). Custom Models auto-upgraded to v6; Voices get "Upgrade Voice to v6"; "Personas are now Voices". New `models.md` catalog.
- **Variety** (More Options; default Normal on v6/v6-mini): rewrites and expands the style prompt at any setting above Off — Suno: "reduce the Variety slider to 0" to keep your style tags. Plugin rule: Off for engineered Style Boxes.
- **Max Mode**: "Uses more compute to maximize consistency throughout the song. Costs 2x credits per song." Recommended over two minutes, for covers and Voices.
- Simple Mode gained plain-language edits, lyric swaps, mashups, sample/isolate and image/video/voice-memo inputs; it expands supplied lyrics, so the plugin stays in Advanced Mode.

### Changes
- Docs restructured to cover only the models Suno currently offers: `v5-best-practices.md` and the `version-history/` migration guides removed (git history keeps them); version-agnostic `best-practices.md` opens with "The Current Models"; `models.md` catalog with a "Made before v6" note for older songs, Voices and Custom Models.
- Track template gained `### Generation Settings` (Model, Variety, Max Mode, Vocal Gender, Duration, Weirdness, Style Influence); Cover/Persona block renamed Cover/Voice.
- New advisory pre-generation gate "Generation Settings" (WARN on Variety above Off or an unknown model; note when Max Mode is Off on a ≥2:30 target). `update_track_field` accepts `model`, `variety`, `max-mode`.
- Downloads (since 2026-09-03): Free 7 lifetime, Pro 20/month, Premier 60/month; one song = one download including stems; Studio exports uncapped (32-bit float / 48 kHz). ToS: commercial rights need a paid-plan download; Remixes never commercial; watermark/fingerprint removal prohibited. Believe/TuneCore accept only new-model tracks.
- Artist names: still rewritten ("Artist name '…' replaced"), now with a visible notice.

### Refuted / Not Adopted
- "v6 changed prompt syntax or character limits" — no; Style 1,000 / Lyrics 5,000 / Exclude 1,000 / 8 min all measured unchanged.
- "v6 allows artist names for partner artists" — no.
- "v6 was trained exclusively on licensed music" — Suno says "developed with our industry partners"; executives describe Warner data + user-preference data + R&D; BMG not in the launch model. Attributed, not asserted.
- `V6` / `V6_WILD` / `V6_MINI` API identifiers — do not exist; no official API.
- "Personas were removed" — renamed to Voices; legacy option remains.
- "Duration slider is v5.5-only" — present on v6 (10 s–6:00, default 3:00).
- "v6 has fewer artifacts" as a blanket claim — contested (The Verge, Reddit); genre-dependent.

### Open verification (closed 2026-09-16 — see that entry; the tags are gone)
1. Structure tags and Performance Cues honored on v6 at Variety Off.
2. Variety Off vs Normal on an engineered Style Box.
3. Max Mode vs the reported late-song muffling (~2:30+).
4. Exclude Styles still suppressing group vocals.
5. Which v6 models accept a Voice / Custom Model without the upgrade step.
6. Create-page WAV sample rate / bit depth.
7. Duration Custom vs an overlong lyric.
8. v6-mini vs v6 on a nerdcore and a rock track.
9. Single-lyric swap and a chorus-only edit (Simple Mode) — scope bleed.
10. Bar-count tags `[VERSE 1 8]`.
11. Max Mode on v6-wild; Variety above Off on v6-wild.
12. Structure tags and Exclude Styles parity on v6-wild and v6-mini.
13. Studio "regenerate section" garbled-vocal reports — reproducible?

### Documentation
- best-practices.md (new, from v5 guide) · models.md (new) · version-history/ (removed) · creative-sliders.md (Variety, Personalize, Max Mode) · tips-and-tricks.md · structure-tags.md · voice-tags.md · workflows/covers-and-personas.md · README.md · terminology.md · suno-engineer/SKILL.md · pre-generation-check/SKILL.md · templates/track.md, album.md · import-audio, mastering-engineer, mix-engineer, release-director docs · config.example.yaml comments.

**Sources**:
- https://suno.com/blog/introducing-v6 (official — launch)
- https://suno.com/release-notes (official — Sep 9 entry; Jul 20 Duration slider; Aug 7 Voices; Aug 13 Studio 2.0)
- https://help.suno.com/en/articles/13924481 (official — v6 FAQ: Variety, Max Mode, credits, custom-model upgrade, retirement)
- https://help.suno.com/en/articles/13924801 · https://help.suno.com/en/articles/13924737 · https://help.suno.com/en/articles/13924993 · https://help.suno.com/en/articles/13924929 (official — models, length)
- https://help.suno.com/en/articles/13925185 (official — stems and credits)
- https://help.suno.com/en/articles/13614785 · https://help.suno.com/en/articles/13926209 · https://help.suno.com/en/articles/13926081 (official — downloads, formats)
- https://suno.com/blog/suno-updates-tos · https://suno.com/terms (official — ToS effective 2026-09-03)
- https://suno.com/blog/studio-2 (official — 32-bit/48 kHz uncapped exports)
- https://youtu.be/_lHvWn2SNC4 · https://youtu.be/tkKGNBzkHwE (official — launch and transition videos)
- suno.com/locales/en/create.json, voices.json, lyrics.json (official UI strings — Max Mode tooltip, Variety labels, Duration range, artist-name notice, "Personas are now Voices")
- https://hookgenius.app/learn/suno-v6-guide/ · https://hookgenius.app/learn/suno-character-limits/ (community — launch-day limit measurements, section-cue observation)
- https://www.theverge.com/ai-artificial-intelligence/991977/suno-releases-its-first-ai-music-model-made-with-record-industry-help (press — hands-on)
- https://www.musicbusinessworldwide.com/suno-v6-ai-music-models-launch-in-partnership-with-wmg-bmg-and-believe/ · https://musically.com/2026/09/09/suno-launches-its-v6-ai-music-models-heres-what-you-need-to-know/ (press — CPO interviews)
- Billboard "On the Record" with Mikey Shulman, Sep 9 2026 (CEO interview)
- Refuted-claim sources (recorded for traceability): kie.ai/blog/what-is-suno-v6, songmakerai.org/tools/suno-v6, lumimusic.ai/blog/suno-v6

---

## 2026-07-07 - V5.5 Mid-Year Research Sweep

Deep multi-source research pass (Suno primary docs + community guides, adversarially fact-checked). Headline: the genuinely new/vetted material since the April V5.5 update is **feature-driven**, not a new prompt grammar. Most third-party "V5.5 prompt-grammar" tips failed verification and were **not adopted** (see Refuted below).

### Features
- **Stem separation overhauled** (June 11, 2026) into three selectable modes: **Auto Split** (the classic 12-category model), **Split from Mix** (pull one instrument/voice out → 2 stems: the target + everything-else), and **Advanced Split** (extract one instrument chosen from ~100; Premier, per-extraction credit cost). Suno describes the new pipeline as regenerating each stem from its model rather than frequency-carving the mix — that's Suno's own claim, not independently verified. See `v5-best-practices.md` § Stem Extraction for the caveat and the bleed/crosstalk/shared-reverb behavior observed in practice (mainly on Auto Split).

### Changes
- **Descriptor-count guidance reframed.** The "4-7 descriptor sweet spot" is a starting heuristic, **not a Suno-official rule** — real style boxes routinely run ~10 focused descriptors. The advisory pre-generation gate now flags only genuine synonym-pile bloat (**>12**, was >7) and no longer mislabels sparse boxes. The failure mode is *duplication*, not count.
- **Negative prompting clarified.** Suno's dedicated **Exclude Styles** field (Custom Mode → Advanced Options, Pro/Premier) is the reliable path; inline `no X` in the main style prompt is a weaker free-tier fallback. Added group-vocal suppression vocabulary (choir, crowd vocals, backing vocals, gang vocals, call-and-response, vocal harmonies, layered vocals). Exclusion is probabilistic — it shifts odds, not a hard filter.
- **Audio Influence × Voices.** When using Voices (voice cloning), keep Audio Influence high (~0.70–0.85) for voice resemblance.
- **Subtle-descriptor claim softened.** "V5.5 honors subtle descriptors more reliably" is engine-reported, not independently verified — reworded from a factual claim to a hedged one.
- **Performance-Cue formatting.** Cues are now written as a short comma-free phrase: `[Outro - chant fading]`, not `[Outro - chant, fading]`. Convention change only — the gate detects cues by the ` - ` separator, so behavior is unchanged.
- **Corrected V5 release date** in the V4→V5 migration guide (was "October 2024"; now "September 2025" to match the repo's own Suno Studio / v5-generation dating).

### Refuted / Not Adopted
Adversarial verification (majority-refute to kill) rejected these widely-circulated claims; do **not** re-add them:
- **"4-7 descriptors is the optimal/required count"** — traces to a single commercial guide; no evidence-based number exists (reframed as a heuristic).
- **Four-layer style template** ending in 2-3 `no` negatives — unsupported.
- **Per-section parameterized tags** like `[Verse: whispered vocals, acoustic only]` — unsupported (this plugin already rejected them as tag soup).
- **Inline `no autotune`/`no reverb` in the style field** as a reliable mechanism — the dedicated Exclude Styles field is the real one.
- **"V5.5 honors subtle production descriptors better than v4.5"** — refuted for lack of evidence (softened, not removed).
- **"V5.5 follows structural metatags more reliably"** — unsupported.

### Documentation
- v5-best-practices.md: Stem Extraction (3 modes), Keep It Simple (descriptor reframe), V5.5 table (subtle-descriptor hedge), Negative Prompting (dedicated field + group vocals), V5 Key Improvements table (stem row).
- suno-engineer/SKILL.md: descriptor-mix guidance, Exclude Styles, workflow steps, quality checklist.
- creative-sliders.md: Audio Influence × Voices; softened 4-7 cross-refs.
- structure-tags.md, voice-tags.md, templates/track.md: comma-free Performance Cue convention.
- pre-generation-check/SKILL.md + handlers/gates.py: descriptor gate >12 threshold; comma-free cue example.
- mix-engineer/SKILL.md: split-mode cross-reference.
- version-history/v5-changes.md: corrected V5 date.

**Sources**:
- https://suno.com/release-notes (official - stem-separation overhaul, Creative Sliders)
- https://suno.com/blog/stem-separation-updates (official - Advanced Split / Split from Mix / Auto Split)
- https://help.suno.com/en/articles/12702337 (official - stem separation)
- https://help.suno.com/en/articles/6141377 (official - Creative Sliders behavior)
- https://help.suno.com/en/articles/11362369 (official - Voices; "Audio Influence slider up fairly high")
- https://suno.com/release-notes/introducing-v5-5-voices-custom-models-and-my-taste (official - V5.5 launch)
- https://jackrighteous.com/en-us/blogs/guides-using-suno-ai-music-creation/stop-suno-adding-crowd-vocals-choirs-backing-voices (community - group-vocal exclusion)
- https://jackrighteous.com/en-us/blogs/guides-using-suno-ai-music-creation/how-to-use-suno-s-advanced-sliders-weirdness-style-audio-influence (community - sliders)
- Refuted-claim sources (recorded for traceability): blakecrosley.com/guides/suno, songaifarm.com/blog/suno-prompts-v5-5, hookgenius.app/learn/suno-v5-5-guide, learnstemlab.com/suno-ai-song-control-metatags-guide

---

## 2026-04-12 - V5.5 Research Update

### Features
- **Voices** (Pro/Premier, 4 credits/creation, 18+): voice cloning from 15s–4min of singing with spoken-phrase consent verification; activation requires a broad training-consent opt-in
- **Custom Models** (Pro/Premier, up to 3/account): fine-tune private V5.5 on ≥6 original tracks; 2–5 minute build time
- **My Taste** (all tiers including free): passive preference learning that shapes the style autogenerate feature

### Changes
- **Engine**: improved phrasing nuance, instrument separation, dynamic range, vocal expressiveness — subtle descriptors land more reliably
- **Backward compatibility**: style box (1,000 chars), lyrics box (5,000 chars), metatags, structure tags, sliders, negative prompting all unchanged from V5. No deprecated patterns.
- **Optional prompting adjustments**: drop gender/register descriptors when using Voices; drop generic production language when using Custom Models

### Documentation
- Retitled v5-best-practices.md to cover V5 and V5.5
- Added V5.5 Update summary section at top of v5-best-practices.md
- Added Voices & Custom Models section to v5-best-practices.md
- Added V5.5 personalization summary to tips-and-tricks.md
- Updated suno-engineer skill description to reflect V5/V5.5 scope

---

## 2026-02-04 - V5 Best Practices Research Update

### Features
- **Personas**: Documented creation workflow, best practices, Persona+Cover combinations, December 2025 dominance update
- **Song Editor**: Section-level editing (remake, rewrite, extend, reorder, delete) without full regeneration
- **Bar Count Targeting**: Syntax for targeting specific bar counts per section (e.g., `[VERSE 1 8]`)
- **Creative Sliders**: Weirdness, Style Influence, Audio Influence — documented usage guidance

### Community Tips
- **Prompt fatigue / tag soup**: V5 dilutes attention with 8+ descriptors; sweet spot is 4–7
- **Top-Loaded Palette formula**: `[Mood] + [Energy] + [2 Instruments] + [Vocal Identity]`
- **Token biases**: Suno gravitates toward Neon, Echo, Ghost, Silver, Shadow — model preference, not creative choice
- **Producer's Prompt approach**: Narrative descriptions outperform flat tag lists in V5
- **Sustained notes**: `Loooove`, `Ohhhh` for vocal emphasis; ALL CAPS for shouting
- **Emotion arc mapping**: Different vocal qualities per section for dynamic performance
- **Language isolation**: One language per section for multilingual tracks prevents drift
- **Numbers**: Spell out numbers for reliable pronunciation

### Changes
- **V4.5 comparison note**: V4.5 may produce better results for heavy genres (metal, hardcore)
- **Ownership clarification**: Post-WMG deal — "commercial use rights" but not ownership; model deprecation planned for 2026
- **Catalog protection warning**: Download important generations before licensed models launch
- **V5 Voice Gender selector**: Advanced Options selector documented as most reliable gender control
- **IPA not supported**: Confirmed IPA is not natively supported by Suno
- **V5 context sensitivity**: Improved but phonetic spelling still required for homographs

### Documentation
- Updated v5-best-practices.md: Personas, Song Editor, bar count targeting, Creative Sliders, prompt fatigue, token biases, ownership/licensing, V4.5 comparison
- Updated tips-and-tricks.md: Personas workflow, Covers+Personas, Song Editor, Creative Sliders, catalog protection, expanded WMG context
- Updated voice-tags.md: Voice Gender selector, sustained notes, ALL CAPS, emotion arc mapping, Personas reference
- Updated structure-tags.md: Bar count targeting, performance cues rule, V5 reliability improvements
- Updated pronunciation-guide.md: V5 context sensitivity, IPA note, numbers guidance, multilingual track isolation
- Updated instrumental-tags.md: Producer's Prompt approach, tag soup warning, punctuation solo trick

**Sources**:
- https://suno.com/blog/personas (official - Personas)
- https://jackrighteous.com/en-us/blogs/guides-using-suno-ai-music-creation/suno-ai-personas-update-dec-2025-what-changed-how-to-use-it
- https://jackrighteous.com/en-us/blogs/guides-using-suno-ai-music-creation/song-editor-in-suno-v5-workflow
- https://jackrighteous.com/en-us/blogs/guides-using-suno-ai-music-creation/suno-v5-playbook-complete-guide
- https://www.soundverse.ai/blog/article/how-to-write-effective-prompts-for-suno-music-1128
- https://www.jgbeatslab.com/ai-music-lab-blog/suno-v5-vs-v3-prompting-guide
- https://www.digitalmusicnews.com/2025/12/22/suno-warner-music-deal-changes/
- https://www.prnewswire.com/news-releases/warner-music-group-and-suno-forge-groundbreaking-partnership-302626017.html
- https://hookgenius.app/learn/fix-suno-pronunciation/
- https://jackrighteous.com/en-us/blogs/guides-using-suno-ai-music-creation/suno-v5-multilingual-english-pronunciation-guide

---

## 2026-01-07 - Suno Studio, WMG Partnership, and Community Tips

### Official Features
- **Suno Studio** (Sept 25, 2025): Generative audio workstation with multitrack editor, MIDI export, Sample to Song feature (Premier plan)
- **Warner Music Group Partnership** (Nov 25, 2025): Download policy changes, licensed music models
- **Persistent Voice & Instrument Memory**: V5 maintains vocal characters and instruments across project generations
- **Granular Controls**: Tempo, key, dynamics, arrangement with optional automation
- **Style Library Bookmark**: Save and reuse style prompts via bookmark icon

### Community Tips
- **Sound effects in brackets**: Use `[laughter]`, `[whisper]`, `[screaming]` mid-line for vocal effects
- **Atmospheric effects technique**: Mention effects in both lyrics AND style box for stronger recognition
- **Accent simulation**: Phonetic lyrics + accent name in style box (e.g., "Russian accent")
- **Non-human character voices**: Overload style prompts with 5-8 adjectives to override human voice training

### Changes
- **Download limits**: Free plan has no downloads, Pro has monthly limits, Premier unlimited via Studio
- **Sample to Song**: Upload audio snippets and expand to full compositions
- **Pitch transpose**: Adjust pitch by semitones in Studio without regenerating

### Documentation
- Updated v5-best-practices.md: Added Suno Studio section, sound effects, atmosphere effects, V5 improvements table
- Updated tips-and-tricks.md: Added download limits, style bookmark feature
- Updated pronunciation-guide.md: Added accent simulation section
- Updated voice-tags.md: Added non-human character voices section
- Updated CHANGELOG.md: This entry

**Sources**:
- https://suno.com/blog (official - Suno Studio, WMG partnership)
- https://help.suno.com/en/articles/8105153 (official - V5 features)
- https://lilys.ai/en/notes/suno-ai-20260102/suno-ai-tricks-master-music (community)

---

## 2025-12-21 - Documentation Consolidation

### Documentation
- Consolidated Suno reference files: reduced from 2384 to 2039 lines
- Removed ~14% redundancy while maintaining clarity
- Updated v5-best-practices.md with latest guidance
- Updated tips-and-tricks.md with operational best practices

**Context**: Initial comprehensive documentation sprint complete

---

## 2025-12-06 - Initial V5 Documentation

### Documentation
- Created comprehensive V5 documentation suite
- Added pronunciation-guide.md (286 lines - homographs, tech terms, phonetic fixes)
- Added genre-list.md (145 lines - 500+ supported genres)
- Added instrumental-tags.md (192 lines - instruments, soloing, genre-specific)
- Added voice-tags.md (132 lines - vocal manipulation, textures, advanced workflows)
- Added structure-tags.md (172 lines - song sections, reliability notes)
- Added workspace-management.md (75 lines - organization guidance)

### V5 Features Documented
- 12-track stem extraction
- 8-minute generation limit
- V5 key improvements vs V4 (10x faster inference)
- Four-part prompt anatomy
- Genre-specific tips (hip-hop, punk, electronic, folk)
- Vocal control strategies
- Mix & Master targets by genre

**Sources**:
- Suno official announcements
- Community testing and feedback
- Direct usage experience

---

## Template for Future Entries

```markdown
## YYYY-MM-DD - [Title]

### New Version (if applicable)
- [Version] [beta|release] available ([availability])

### Features
- [Feature 1]: [Description]
- [Feature 2]: [Description]

### Changes
- [Behavior change 1]: [Description]
- [Behavior change 2]: [Description]

### Community Tips
- [Tip 1]: [Description]
- [Tip 2]: [Description]

### Bug Fixes / Known Issues
- [Issue]: [Description and workaround]

### Documentation
- [File added/updated]

**Sources**:
- [URL 1]
- [URL 2]
```

---

## How to Update This File

This changelog is maintained by:
1. **Manual updates**: When you discover Suno changes
2. **Community contributions**: Via pull requests

**To check for updates**:
- Monitor official Suno blog/changelog
- Track Reddit r/suno and r/aimusic
- Review YouTube tutorials
- Filter for high-signal updates
- Propose CHANGELOG entries for your review

---

## Changelog Conventions

- **Dates**: YYYY-MM-DD format (ISO 8601)
- **Sections**: New Version, Features, Changes, Community Tips, Bug Fixes, Documentation
- **Sources**: Always list URLs at the end
- **Confidence**: Note if community-reported (needs verification)
- **Order**: Most recent first (prepend new entries at top)

---

## Notes

- This is a living document - expect frequent updates as Suno evolves
- For migration guides between versions, see `/reference/suno/version-history/`
- For current best practices, see the appropriate version file (e.g., `v5-best-practices.md`)
