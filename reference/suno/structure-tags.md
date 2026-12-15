# Suno Structure Tags Reference

Complete reference for song structure tags in Suno lyrics.

> **Suno tag/metatag terminology**: "metatag" gets used loosely — here's the actual taxonomy across this plugin's reference docs:
> - **Structure tags** (this file) — `[Verse]`, `[Chorus]`, etc. Define song sections. Go in the Lyrics Box.
> - **Delivery/mood bracket tags** (this file, "Custom Mood/Style Tags" below) — `[Whispered]`, `[Shout]`, etc. Short, standalone Lyrics Box tags that color delivery without defining a section.
> - **Style Box descriptors** ([voice-tags.md](voice-tags.md), [instrumental-tags.md](instrumental-tags.md)) — comma-separated prose in the Style Box (`gravelly, belting, Southern rock vocal`), not bracket tags. This is how Suno actually wants mood/energy/instrumentation — see the "Keep It Simple" guidance in [best-practices.md](best-practices.md).
> - **Inline lyrical metatags** ([tips-and-tricks.md](tips-and-tricks.md#vocal-sounds-too-young-despite-maturedeep-descriptors)) — a per-section descriptor prefixed inside the section tag itself, e.g. `[Verse 1: Raspy older female vocal, husky contralto]`. An escalation technique for stubborn vocal-identity issues, not a default pattern.
>
> Rule of thumb: structure tags are mandatory every section; delivery bracket tags and inline metatags are optional accents (1-3 max per section — see "Performance Cues" below); mood/energy/instrumentation belongs in Style Box prose, not bracket tags.

## Basic Structure Tags

### Intro
```
[Intro]
```
**Note**: The `[Intro]` tag is notoriously unreliable. Better alternatives:
```
[Short Instrumental Intro]
[Intro - Spoken]
```

### Verse
```
[Verse]
[Verse 1]
[Verse 2]
[Catchy Verse]
```

### Chorus
```
[Chorus]
[Catchy Hook]
[Hook]
```

### Bridge
```
[Bridge]
[Pre-Chorus]
[Post-Chorus]
```

### Instrumental Sections
```
[Break]
[Interlude]
[Guitar Solo Interlude]
[Percussion Break]
[melodic interlude]
```

### Endings
```
[Outro]
[End]
[Fade In]
[Fade Out]
[Fade to End]
[Big Finish]
[Refrain]
```

## Custom Mood/Style Tags

These descriptive tags influence delivery. Use 1-3 per section, same discipline as Performance Cues below — stacking many at once causes the "prompt fatigue" described in [best-practices.md](best-practices.md):

```
[Shout]          - Aggressive, shouted delivery
[Whimsical]      - Playful, light tone
[Melancholy]     - Sad, reflective mood
[Spoken]         - Spoken word, not sung
[Whispered]      - Quiet, intimate
[Energetic]      - High energy delivery
[Aggressive]     - Intense, confrontational delivery
[Intimate]       - Personal, close, hushed tone
[Playful]        - Lighthearted, fun energy
[Triumphant]     - Victorious, anthemic delivery
[Vulnerable]     - Raw, exposed emotion
[Haunting]       - Eerie, unsettled mood
```

## Example Song Structure

### Basic Pop/Rock Structure
```
[Short Instrumental Intro]

[Verse 1]
First verse lyrics...

[Chorus]
Hook lyrics...

[Verse 2]
Second verse lyrics...

[Chorus]
Hook lyrics...

[Bridge]
Bridge lyrics...

[Chorus]
Hook lyrics...

[Outro]
Closing lyrics...

[Fade Out]
```

### Hip-Hop Structure
```
[Intro - Spoken]
Intro spoken word...

[Verse 1]
First verse...

[Chorus]
Hook...

[Verse 2]
Second verse...

[Chorus]
Hook...

[Verse 3]
Third verse...

[Outro]
Closing...

[End]
```

### Punk Structure (Short & Fast)
```
[Intro]

[Verse 1]
Fast verse...

[Chorus]
Shout-along chorus...

[Verse 2]
Fast verse...

[Chorus]
Shout-along chorus...

[Break]

[Chorus]
Final chorus...

[Big Finish]
```

## Bar Count Targeting

Suno supports targeting specific bar counts per section by adding numbers after tags:

```
[INTRO 4] [VERSE 1 8] [PRE 4] [CHORUS 8] [VERSE 2 8] [PRE 4] [CHORUS 8] [BRIDGE 8] [CHORUS 8] [OUTRO 4]
```

Numbers represent target bar counts. Results are approximate — Suno treats them as guidance, not strict limits. Useful for controlling intro/outro length and balancing section proportions.

---

## Performance Cues

Add a **brief performance-cue phrase per section** (a word or two after the dash) to influence delivery without overloading:

```
[Verse 1 - quiet intimate]
Lyrics here...

[Chorus - building anthemic]
Lyrics here...

[Bridge - raw exposed]
Lyrics here...
```

**Rule**: Keep the cue short — a word or two. Long cue lists cause noise.

---

## Tag Reliability Notes

Structure tags are reliable when every section carries one — but reliability still varies by tag, so use the tiers below when choosing.

### Reliable Tags
- `[Verse]`, `[Verse 1]`, etc.
- `[Chorus]`
- `[End]`
- `[Fade Out]`
- `[Pre-Chorus]`

### Moderately Reliable
- `[Bridge]`
- `[Break]`
- `[Outro]`

### Less Reliable
- `[Intro]` - Use descriptive alternatives
- `[Post-Chorus]`, `[Fade In]` - Less field-tested than their established counterparts (`[Pre-Chorus]`, `[Fade Out]`) — test before relying on them
- Custom tags - Results vary

## Tips

1. **Use numbered verses** (`[Verse 1]`, `[Verse 2]`) for clarity
2. **Keep intros short** to prevent burying vocals
3. **Combine tags with descriptions**: `[Soft Verse]`, `[Building Chorus]`
4. **End explicitly** with `[End]` or `[Fade Out]` for clean endings
5. **Test variations** - tag effectiveness varies by genre/model

---

## How the Plugin's Checks Read Tags

Suno accepts far more tags than the plugin's own checks know by name. `validate_section_structure`, `analyze_rhyme_scheme` and `check_album_lyrics` (which runs both across an album) sort every tag into a section type, and this is how:

- **The type comes from the tag's name, not its cue.** The name is the text before ` - `, `:`, `|`, `(` or a comma. `[Outro - chorus reprise]` is an outro.
- **The last section word in the name wins.** `[Short Instrumental Intro]` is an intro, and `[Guitar Solo Interlude]` is an interlude. A number written against the word still counts: `[Chorus2]` is a chorus.
- **A singer named first does not hide the section.** In `[Female - Chorus]` or `[Full choir - Chorus - full SATB]` the first part names no section, so the next part that is a section name and nothing more is used. A cue that only mentions a section, as in `[Spoken - over the verse riff]`, names nothing.
- **A tag that names no section is not held to a section's rules.** A voice or delivery tag (`[Spoken]`, `[Male lead]`, `[Whispered]`), a direction (`[Crash]`, `[Silence]`) or a custom name (`[Main Theme]`) is listed with the type `verse` for want of a better one, but it may be empty and it is not compared with the real verses.

| Type | Example tags | Left empty |
|------|--------------|------------|
| verse | `[Verse]`, `[Verse 2]`, `[Soft Verse]` | Reported |
| chorus | `[Chorus]`, `[Final Chorus]` | Reported |
| hook | `[Hook]`, `[Catchy Hook]` | Reported |
| refrain | `[Refrain]` | Reported |
| pre-chorus | `[Pre-Chorus]`, `[PRE 4]` | Reported |
| post-chorus | `[Post-Chorus]` | Reported |
| bridge | `[Bridge]`, `[Bridge - 8 bars]` | Fine |
| intro | `[Intro]`, `[Short Instrumental Intro]` | Fine |
| outro | `[Outro]` | Fine |
| interlude | `[Interlude]`, `[melodic interlude]` | Fine |
| instrumental | `[Instrumental]` | Fine |
| solo | `[Guitar Solo]`, `[Synth Solo]` | Fine |
| break | `[Break]`, `[Percussion Break]` | Fine |
| drop | `[Drop]` | Fine |
| fade | `[Fade Out]`, `[Fade In]` | Fine |
| end | `[End]`, `[Fade to End]`, `[Big Finish]` | Fine |

An empty sung section is reported because Suno improvises words for it. An empty instrumental or ending section is how you ask for one: Suno sings anything written under a tag, so `[Break - sax]` has to be followed by nothing. A bridge may be empty because it is as often played as sung. A sung section whose tag says "instrumental", in its name or its cue (`[Instrumental Chorus]`, `[Chorus - instrumental]`), may also be empty.

Only sections named as verses are compared with each other for length, and an empty one is left out of that comparison.

Repetition is not a self-rhyme. A chorus sung three times under the same tag is three sections, a pass that is word for word the same as an earlier one is reported once, and a line repeated inside a section is a refrain. A self-rhyme is the same word ending two different lines of one section.

The same tag twice in a row is a section sung again (a double chorus) when each has lines under it. It is reported only when nothing sits under the first tag, which means the tag was typed twice, or when the tag is numbered: `[Verse 1]` twice is a slip in the numbering.

---

## Per-Section Direction

Two data points worth knowing: a launch-day test found v6's own description of an output naming details that existed only in a `[Bridge | Female — Whispered …]` cue, i.e. per-section direction is read; and Suno's redesigned lyrics editor now offers a "Melodic instructions" option that "adds one bracketed production note per section (e.g. [half-time drums])" — Suno itself now writes per-section bracketed cues, which is this guide's Performance Cues convention.

## Related Skills

- **`/bitwize-music:lyric-writer`** - Lyric writing with automatic section tagging
  - Automatically adds section tags to lyrics
  - Uses tags from this reference guide
  - Ensures proper song structure

- **`/bitwize-music:suno-engineer`** - Technical Suno prompting (v6.1 and the v6 family)
  - Applies section tags correctly in lyrics boxes
  - Optimizes tag placement for generation results
  - Uses this guide as reference for tag selection

- **`/bitwize-music:lyric-reviewer`** - Pre-generation QC
  - Verifies section tags are present and correct
  - Checks for proper song structure
  - Ensures tags follow Suno best practices

## See Also

- **`${CLAUDE_PLUGIN_ROOT}/reference/suno/best-practices.md`** - Complete Suno prompting guide, style box construction, Sound Effects/Atmospheric tags
- **`${CLAUDE_PLUGIN_ROOT}/reference/suno/pronunciation-guide.md`** - Phonetic spelling and pronunciation fixes for lyrics
- **`${CLAUDE_PLUGIN_ROOT}/reference/suno/voice-tags.md`** - Vocal style descriptors, Duet pattern, Production/Vocal FX descriptors
- **`${CLAUDE_PLUGIN_ROOT}/reference/suno/tips-and-tricks.md`** - Inline lyrical metatags for stubborn vocal-identity issues
- **`${CLAUDE_PLUGIN_ROOT}/skills/lyric-writer/SKILL.md`** - Complete lyric writing workflow and standards
