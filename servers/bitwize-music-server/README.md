# bitwize-music MCP Server

MCP (Model Context Protocol) server for the bitwize-music plugin.

## Overview

This server provides structured access to albums, tracks, sessions, config, paths, and track content. Instead of shelling out to Python, reading JSON files, or globbing for files, skills call these tools directly for instant structured responses.

The server is registered as `bitwize-music-mcp` in Claude Code. Future MCP tools can be added to this same server.

## Requirements

- Python 3.11 to 3.14 (the pinned `scipy` and `numpy` have no wheels for newer versions)
- `mcp[cli]>=1.28.1,<3` — both SDK lines work. mcp 2.x moved `mcp.server.fastmcp`'s `FastMCP` to `mcp.server.mcpserver`'s `MCPServer`; `server.py` imports whichever is present, and the two generate identical tool schemas ([#537](https://github.com/bitwize-music-studio/claude-ai-music-skills/issues/537))
- `pyyaml>=6.0`

## Installation

**Recommended: Virtual environment (all systems)**

macOS/Linux/WSL:
```bash
# Create shared venv for all plugin tools (python3.14 if python3 is newer)
python3 -m venv ~/.bitwize-music/venv

# Install MCP server (required)
~/.bitwize-music/venv/bin/pip install -r requirements.txt

# Optional: Install additional tools
~/.bitwize-music/venv/bin/pip install -r requirements.txt          # Mastering
~/.bitwize-music/venv/bin/pip install -r requirements.txt    # Cloud uploads
~/.bitwize-music/venv/bin/pip install playwright                   # Document hunter
~/.bitwize-music/venv/bin/playwright install chromium
```

Windows (native):
```bat
:: Create shared venv for all plugin tools
py -3.11 -m venv "%USERPROFILE%\.bitwize-music\venv"

:: Install MCP server (required)
"%USERPROFILE%\.bitwize-music\venv\Scripts\python.exe" -m pip install -r requirements.txt

:: Optional: Install additional tools
"%USERPROFILE%\.bitwize-music\venv\Scripts\python.exe" -m pip install playwright
"%USERPROFILE%\.bitwize-music\venv\Scripts\playwright.exe" install chromium
```

The MCP server automatically detects and uses the platform venv (`~/.bitwize-music/venv` on macOS/Linux/WSL, `%USERPROFILE%\.bitwize-music\venv` on native Windows) if it exists. No manual configuration needed.

**Alternative: User install (externally-managed Python)**

```bash
pip install --user "mcp[cli]>=1.28.1,<3" pyyaml
```

**Alternative: System install (user-managed Python)**

```bash
pip install -r requirements.txt
```

After installing, **restart Claude Code** to reload the plugin.

## Tools Available (43)

### Albums & Tracks
| Tool | Description |
|------|-------------|
| `find_album(name)` | Find album by name with fuzzy matching (auto-rebuilds if stale) |
| `list_albums(status_filter?)` | List all albums with summary info |
| `get_track(album_slug, track_slug)` | Get specific track details |
| `list_tracks(album_slug)` | List all tracks for an album |
| `get_album_progress(album_slug)` | Progress breakdown with phase detection |
| `get_album_full(album_slug, include_sections?)` | Combined album + track content query (eliminates N+1) |
| `get_pending_verifications()` | Get tracks needing source verification |
| `search(query, scope?)` | Full-text search across albums/tracks/ideas |
| `set_track_voice(album_slug, voice, track_slug?, saved_from?, vocal_identity?)` | Put a saved Suno Voice on a track, or every vocal track of an album (`"—"` takes it off). Check it with Suno's `voices-list` first |

### Paths & Files
| Tool | Description |
|------|-------------|
| `resolve_path(path_type, album_slug, genre?)` | Resolve content/audio/documents/tracks/overrides path |
| `resolve_track_file(album_slug, track_slug)` | Find track file path with metadata |
| `list_track_files(album_slug, status_filter?)` | List tracks with file paths and status filtering |
| `extract_section(album_slug, track_slug, section)` | Extract section from track markdown (lyrics, style, etc.) |
| `update_track_field(album_slug, track_slug, field, value)` | Update metadata field in track file |
| `load_override(override_name)` | Load user override file by name from overrides directory |
| `get_reference(name, section?)` | Read plugin reference file with optional section extraction |
| `format_for_clipboard(album_slug, track_slug, content_type)` | Extract and format track content for clipboard |
| `extract_links(album_slug, file_name?)` | Extract markdown links from SOURCES.md, RESEARCH.md, or track files |

### Text Analysis
| Tool | Description |
|------|-------------|
| `check_homographs(text)` | Scan lyrics for homograph pronunciation risks |
| `scan_artist_names(text)` | Check text against artist name blocklist |
| `check_explicit_content(text)` | Scan lyrics for explicit/profane words with override support |
| `check_pronunciation_enforcement(album_slug, track_slug)` | Verify pronunciation notes applied in lyrics |
| `get_lyrics_stats(album_slug, track_slug?)` | Word/char counts against the target for the track's duration or genre |
| `check_album_lyrics(album_slug, track_slug?, verbose?)` | Every lyric check (syllables, rhyme, structure, homographs, explicit) across an album; returns only what needs a look |

### Validation & Structure
| Tool | Description |
|------|-------------|
| `validate_album_structure(album_slug, checks?)` | Structural validation of album directories and files |
| `create_album_structure(album_slug, genre, documentary?)` | Create new album directory with templates |
| `run_pre_generation_gates(album_slug, track_slug?)` | Run all 6 pre-generation validation gates |

### Album Art
| Tool | Description |
|------|-------------|
| `get_album_art_plan(album_slug)` | Who makes the cover (`artwork.generator`), the image prompt from the album README, whether Codex is ready or the request for Suno's `image-create`, and the cost. Free |
| `generate_album_art(album_slug, candidates?, open_viewer?)` | Have the Codex CLI make 1-4 cover candidates (one ChatGPT image each); never picks one |
| `save_album_art_candidates(album_slug, links, open_viewer?)` | Save the images Suno made (the links from its `visuals-download`) as cover candidates and open them; never picks one. Free |
| `import_album_art(album_slug, source_path, replace?)` | File the chosen image as `album.png` (3000x3000) and `album-art.png` |

### Lyric Video
| Tool | Description |
|------|-------------|
| `get_lyric_video_plan(album_slug, track_slug, shape?, asset_id?, duration_s?)` | The keeper, the cover, the master and where the video goes; with the image's id and the song's length, the request for Suno's `video-assemble`. Free |
| `prepare_lyric_video_still(album_slug, shape?)` | Write the picture Suno holds under the words, from the album's cover |
| `save_lyric_video(album_slug, track_slug, link, shape?, master_audio?, replace?)` | Save the video Suno made (the link from its `visuals-download`) under `lyric_videos/`, with the mastered audio under it. Free |

### Music Video
| Tool | Description |
|------|-------------|
| `get_music_video_plan(album_slug, track_slug, shape?, shots?, style?, lyrics?, characters?, sets?, longest_clip_s?)` | The keeper, the master and where the files go; with the shots, the request for Suno's `sequence-create`. Free |
| `plan_music_video_shots(duration_s, sections, max_shot_s?, bpm?, time_signature?, first_downbeat_s?, credits_per_second?, shortest_clip_s?, longest_clip_s?)` | Shots on the song's sections, each short enough for one clip of the chosen model (5–15 s unless its lengths are given), and the seconds clips would be charged for |
| `get_sung_words(shots, words)` | The words sung in each shot, from Suno's `audio-lyrics-alignment`, and the shots where no one sings (send `lip_sync: false`). Free |
| `save_music_video(album_slug, track_slug, link, shape?, kind?, master_audio?, replace?)` | Save an export (the link from Suno's `visuals-download`) under `music_videos/`: the animatic, or the finished video with the mastered audio under it. Free |

### Promo Clip
| Tool | Description |
|------|-------------|
| `get_promo_clip_plan(album_slug, track_slug, prompt?, start_s?, duration_s?, aspect?, model?, first_frame_asset_id?, song_duration_s?, singing?, non_turbo?, reference_asset_ids?, resolution?)` | The keeper, the master and where the clip goes; with the prompt and the passage, the request for Suno's `video-create`, which always names its model. Free |
| `save_promo_clip(album_slug, track_slug, link, start_s, song_duration_s?, master_audio?, replace?)` | Save the take the user chose (the link from Suno's `visuals-download`) as `promo_videos/<track>_suno.mp4`, with the master's passage under it. Free |

### Session & Config
| Tool | Description |
|------|-------------|
| `get_session()` | Get current session context |
| `update_session(album?, track?, phase?, action?, clear?)` | Update session context |
| `get_config()` | Get resolved configuration paths |
| `get_ideas(status_filter?)` | Get album ideas with counts |
| `rebuild_state()` | Force full rebuild from markdown files |

### Database (tweet/promo management)
| Tool | Description |
|------|-------------|
| `db_init()` | Initialize database tables (CREATE TABLE IF NOT EXISTS) |
| `db_list_tweets(album_slug?, posted?, enabled?)` | List tweets with optional album/status filtering |
| `db_create_tweet(album_slug, tweet_text, track_number?, media_path?)` | Insert a new tweet linked to an album/track |
| `db_update_tweet(tweet_id, tweet_text?, posted?, enabled?, media_path?, times_posted?)` | Update tweet fields |
| `db_delete_tweet(tweet_id)` | Delete a tweet by ID |
| `db_search_tweets(query, album_slug?)` | Full-text search across tweet content |
| `db_sync_album(album_slug)` | Upsert album + tracks from plugin state to database |
| `db_get_tweet_stats(album_slug?)` | Tweet counts by status for an album or globally |

## Usage

The server starts automatically when the plugin is enabled. It uses stdio transport.

### Manual Testing

```bash
# From plugin root
python3 servers/bitwize-music-server/server.py
```

The server reads JSON-RPC requests from stdin and writes responses to stdout.

## Architecture

```
Claude Code → MCP Protocol → server.py → StateCache → indexer.py → state.json
```

- **StateCache**: In-memory cache with lazy loading and staleness detection
- **Staleness**: Checks file mtimes; auto-refreshes when state.json or config changes
- **Persistence**: Session updates write through to disk via indexer's atomic write

## Development

The server imports from the plugin's existing tools:

- `tools/state/indexer.py` - Core state management functions
- `tools/state/parsers.py` - Markdown parsing (used by indexer)
- `tools/shared/config.py` - Config path resolution

All existing code is reused; the server only adds the MCP interface layer.
