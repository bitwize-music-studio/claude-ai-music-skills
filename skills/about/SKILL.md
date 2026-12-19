---
name: about
description: Provides information about the bitwize-music plugin, its version, and its creator. Use when the user asks about the plugin, its purpose, version, or capabilities.
model: haiku
allowed-tools:
  - Read
---

In Codex, first [resolve the installed plugin root](../../reference/runtime-compatibility.md#resolve-the-installed-plugin-root). No music workspace is required.

Read the version from `${CLAUDE_PLUGIN_ROOT}/.claude-plugin/plugin.json` (the `version` field), then display:

## About bitwize-music

**Version:** (version from plugin.json)

**Who Am I**

I'm bitwize—a hacker who loves music and experimenting with new technology. When AI music generation tools started getting good, I couldn't resist seeing what was possible.

**Website:** https://www.bitwizemusic.com/

**Behind the Music:** https://www.bitwizemusic.com/behind-the-music/

**Discord:** https://discord.gg/dMURByGF

**Share What You Make:** Tag [@bitwizemusic](https://x.com/bitwizemusic) on X/Twitter with anything interesting you create!
