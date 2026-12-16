# Suno Model Catalog

One section per model you can pick in Suno's model picker (top-right of the Create form). Prompting mechanics that are the same on every model live in [best-practices.md](best-practices.md); this file holds what differs. The catalog covers whatever is selectable today. When Suno ships a new model, add a section here — nothing needs renaming, and older models keep their sections for as long as Suno keeps offering them. When Suno retires a model, delete its section and fold anything users still need (how to carry old songs, Voices or Custom Models forward) into the "Made before …" note at the end.

> **Related skill**: `/bitwize-music:suno-engineer` (fills the track's Generation Settings table from this catalog)
> **Related docs**: [best-practices.md](best-practices.md), [creative-sliders.md](creative-sliders.md)

---

## How to choose

v6.1 and v6.1-wild (2026-12-14) are updates to v6 and v6-wild. The v6 models stay in the picker (Suno: "v6 models are still available in the model picker, so you can keep using them whenever you like").

| Situation | Model | Settings |
|---|---|---|
| Finished album track with engineered lyrics and Style Box (the default) | **v6.1** | Variety Off · Max Mode On if over ~2:00 · Duration Auto |
| Exploring a sound, or an "attitude" genre where the precise model plays it safe (rock, metal, punk, era-specific soul, anything drifting to a generic voice) | **v6.1-wild**, then Cover the keeper on v6.1 | Variety Off · listen to both takes |
| Album already under way on v6, where new tracks must match the earlier ones | **v6** (or v6-wild) | Switching models mid-album changes the sound; record the choice in the album's Suno Settings |
| Album-wide brand or vocal consistency | **Custom Model** (or v6.1 + a Voice) | Max Mode On (Suno's recommendation for Voices) |
| Free account | **v6-mini** (only option) | downloads are trial-only and non-commercial — not releasable |
| Quick sketch, high-volume idea generation | **v6-mini** | Variety Normal is fine here |

Record the choice in the track file's `### Generation Settings` table; the Generation Log's Model column shows what each attempt actually ran on.

---

## v6.1

- **Suno's positioning**: "an update to v6, shaped by community feedback, with clearer sound and closer adherence to your direction … v6.1 sticks to the plan." Its FAQ calls it "a new model built on the same foundation as v6", made to fix the muffled sound and the loss of quality late in a song that users reported on v6.
- **Tier**: Pro, Premier, Platinum ("the newest versions of Suno's premium models"). Released 2026-12-14.
- **Variety default**: not published. Set **Off** for an engineered Style Box; `/bitwize-music:generate` always sends Off unless the track asks for more.
- **Credits**: 10 per generation (two songs), "the same as before"; Max Mode is offered at a higher cost.
- **What Suno says changed** (Suno's claims; it published no test results): clearer vocals and instrumentals, with more accurate pronunciation across languages; quality that holds to the end of longer songs; less stem bleed; closer adherence to detailed prompts, MIDI and [bracket] production cues; better duets and remixes.
- **When to use**: every finished track. The plugin's default since 0.108.0. The v6 quirks below were reported on v6 and are untested on v6.1, so keep the same habits: state tempo and density, and use Exclude Styles rather than inline "no X".
- Plays a MIDI score through Suno's MCP server, as do v6.1-wild and v6-wild.

## v6.1-wild

- **Suno's positioning**: "v6.1-wild has a wider sonic palette with more variety in every take." Its FAQ says it has the same upgrades as v6.1 but "trades a bit of predictability for range", going further than v6-wild with more varied melodies and stronger results in niche genres.
- **Tier**: Pro, Premier, Platinum. Released 2026-12-14.
- **Variety default**: not published (v6-wild's is Off). Set **Off** for an engineered Style Box.
- **Credits**: 10 per generation.
- **When to use**: a first pass on a sound you haven't pinned down, or on a genre where v6.1 is too polite. Cover the keeper on v6.1 to polish it, as with v6-wild. The plugin also plays MIDI scores on it (`/bitwize-music:generate --midi`), because Suno's MCP server picks it first for a score.

## v6

- **Suno's positioning**: "our flagship model … reliable, precise and consistently delivers polished music across every genre and style. When you know what you want, v6 helps you get there."
- **Tier**: Pro, Premier, Platinum. Picker label "v6 · Pro" ("Powerful. Versatile. Refined. Our best model yet."). Selected by default at launch; still in the picker after v6.1.
- **Variety default**: Normal — set **Off** for an engineered Style Box.
- **Credits**: 10 per generation (two songs); 20 with Max Mode.
- **Max Mode**: supported; recommended over ~2:00, for covers, Voices and style transfer.
- **When to use**: tracks that must match an album already made on v6; otherwise v6.1. It follows the brief closely and adds few unrequested elements, but output quality varies by genre — reported strong on pop, drum & bass and UK garage; weak on grunge, metal, alt-country and synth-pop.
- **Known quirks** (reported, launch week): on Duration Auto, outputs often run slower, sparser and longer than the prompt implies — state tempo and density explicitly; rock, metal, grunge and alt-country vocals drift to a generic or artifact-laden timbre (reported independently by several testers, including a professional mixer); the stereo image is narrower than testers expected (two independent reports); Covers hold the source melody and structure well with Variety Off, and drift with Variety on; mixes reported going muffled after ~2:30 on standard mode.
- Internal id (for reading payloads only): `chirp-hawk`.

## v6-wild

- **Suno's positioning**: "built for exploration … less predictable and more varied, producing unexpected, textured and ambitious results. It gives you new ideas to riff on, build from or bring back into v6 for further refinement." CEO: "maybe a verse, maybe even 5 seconds, V6 Wild makes incredible stuff … it's not going to be perfect for the whole song."
- **Tier**: Pro, Premier, Platinum. Picker label "v6-wild · Pro" ("Best for experimental ideas.").
- **Variety default**: **Off** (the only model whose default is Off).
- **Credits**: 10 per generation; Max Mode supported.
- **When to use**: superseded by v6.1-wild for first passes; keep it for an album already started on it. Workflow: generate on v6-wild, pick the take with the character you want, **Cover it on v6** to polish. Two Generation Log rows. Reported: one attempt at the Cover step did not clearly preserve wild's character, and nobody has published Cover settings that do — treat the second step as experimental.
- **Known quirks** (reported): less polish; output length is unpredictable (from ~50 s to ~7 min observed on similar prompts) — generate several takes before judging; drifts from the brief by design. In a seven-genre A/B, v6 won vocal fidelity and prompt adherence 7/7 while wild won on character in indie rock, R&B/soul and metal; one tester found it not always distinguishable from v6. Exclude Styles works on wild (one confirmation); Max Mode on wild and Variety above Off on wild are untested. Built with outside producers and tuned less toward average user preference, so niche genres skew less "poppy".
- Internal id: `chirp-hawk-wild`.

## v6-mini

- **Suno's positioning**: "a faster, more efficient version available to everyone … better, faster results than any free model on any music creation platform."
- **Tier**: all plans, including Free. Picker label "v6-mini" ("A free, more efficient version of premium v6 models.").
- **Variety default**: Normal.
- **Credits**: 10 per generation; Max Mode supported in the app (plan-gated).
- **When to use**: sketches and high-volume idea generation; the only model on a Free account.
- **Known quirks** (reported): The Verge found "simpler and often more artifacts". **Free-tier output is not releasable**: trial downloads (7 lifetime) are personal-use only and carry no commercial rights. The app contains a "keep one of two" flow ("Choose one to keep for free" / "Keep both for N credits"); when it triggers is unconfirmed. Advanced Mode controls, Voices and Custom Models on a Free account are reported available (single source, unconfirmed).
- Internal id: `chirp-goose`.

## Custom Models

- **What it is**: a private model fine-tuned on your own catalog. Upload **at least 6** original tracks ("Upload 24+ songs for best results"); **100 credits** to create; 2–5 minutes to build; up to **3 per account**; private to your account unless you share it: since 2026-10-15 a Premier user can share a Custom Model with collaborators ([release notes](https://suno.com/release-notes), "Collaboration on Suno"; Suno's [Custom Models page](https://suno.com/custom-models) still says they can't be shared), and Suno's MCP server lists the ones shared with you. Appears in the model picker as `Custom: <name>`.
- **Created before v6?** Upgraded automatically — nothing to rebuild. Suno hasn't said whether Custom Models move to v6.1.
- **Variety default**: Normal (treated as a v6 model) — set Off.
- **When to use**: album-wide consistency of voice and aesthetic; also the reported workaround for the rock "southern voice" drift. Can be stacked with a Voice.
- **Prompting**: drop generic production language; keep genre and section-level direction. See [best-practices.md § Custom Models](best-practices.md#custom-models-fine-tuning).

---

## Made before v6

Suno retired every earlier model on **2026-09-09**; nothing you generate today runs on anything but the v6 family. What that means for things already in your library:

- **Songs** stay playable and shareable. Extend, Cover and Remaster of them run on v6 — **Remaster** when you like the song and only want better audio, **Cover** when you want v6 to reinterpret it while following the melody. Suno warns the result "may sound different from the original generation."
- **Prompts** written for earlier generations do not transfer: expect different tempo, density and length. Re-prompt; don't rerun.
- **Voices** keep working and offer a one-click **Upgrade Voice to v6** for better consistency.
- **Custom Models** were upgraded automatically — nothing to rebuild.
- **Generation Logs** that name a model other than those above refer to a retired model.

Through Suno's official MCP server the model labels are the lowercase names used here — `v6.1`, `v6.1-wild`, `v6`, `v6-wild`, `v6-mini` — and Custom Models are offered since 2026-11-30: `custom-models-list` lists them and `custom_model_id` generates on one in place of `model`. A track whose Model reads `Custom: <name>` is generated on that model by `/bitwize-music:generate` (see [mcp-api-mapping.md](mcp-api-mapping.md)). `account-usage` lists the labels a plan may send as `allowed_models`; a Premier plan listed all five on 2026-12-14. Upper-case `V6` / `V6_WILD` / `V6_MINI` identifiers come from third-party resellers; they do not exist, so do not write them anywhere.

---

## Sources

- [Suno v6.1](https://suno.com/v6.1) · [v6.1 FAQ](https://help.suno.com/en/articles/15140993) (Dec 14, 2026)
- [Introducing v6 — Suno Blog](https://suno.com/blog/introducing-v6) · [v6 FAQ](https://help.suno.com/en/articles/13924481) · [Current Models: v6](https://help.suno.com/en/articles/13924737) · [What's new in v6?](https://help.suno.com/en/articles/13924801) · [How do I change models?](https://help.suno.com/en/articles/13924993)
- [Suno v6 Is Here — Suno (YouTube)](https://youtu.be/_lHvWn2SNC4) · [How to Transition Your Workflow — Suno (YouTube)](https://youtu.be/tkKGNBzkHwE)
- Launch-week hands-on: HookGenius, The AI Musicpreneur (27-generation A/B), The Verge, Busy Works Beats, Hit Songwriter Meets AI; r/SunoAI (first 24 h). Follow-up (Sep 10–11): Spasciz "V6 vs V6 WILD" (youtu.be/LR4af6Gr6Xg), Busy Works Beats "v6-Wild is Over Powered" (youtu.be/eMi7worlN0Y), Jeremiah The Stranger (youtu.be/8xNVN-KM77k), Music Tech Info issue videos (youtu.be/petSvYWvnIs, youtu.be/5SDKgk5QW5E, youtu.be/R3my_3sXk6A), The Mix University (youtu.be/7QLHGYEEwhw), Greg Kocis on Cover melody drift (youtu.be/gyQVxjkBoy8). See `CHANGELOG.md` § 2026-09-10 and § 2026-09-11 for the full list.
