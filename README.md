# IPTV Suite PVR (`plugin.video.espn.iptv`)

A Kodi add-on (Kodi 19 Matrix / 20 Nexus / 21 Omega / 22 Piers) that combines **three separate playlist sources** into one unified Kodi setup:

| Source | What it does | Where content appears |
|---|---|---|
| **Sports playlist** | Fetches today's sporting events from **TheSportsDB v2 API**, matches broadcasts against your sports M3U/M3U8 playlist (with stream health checking and dual-team thumbnails), and generates live channels + XMLTV EPG | Kodi Live TV / PVR |
| **IPTV playlist** | Imports your regular IPTV channel playlist, cleans channel names into TV-style names (strips region prefixes, quality tags, and pipes — `US| ESPN HD` → `ESPN`), and merges an **XMLTV EPG** (local file or URL), matched by `tvg-id` or normalized name | Kodi Live TV / PVR |
| **VOD playlist** | Imports VOD entries, classifies them into **Movies / Shows / Adult**, enriches them with **TMDB** (movies & shows) and **StashDB** (adult) metadata, and exports them as **`.strm` + `.nfo`** folders that Kodi's library scanner imports | Movies, TV Shows, and Videos libraries |

Sports and IPTV channels are merged into a **single `channels.m3u8` + `epg.xml`** served to **PVR IPTV Simple Client** (`pvr.iptvsimple`) and **IPTV Manager** (`service.iptv.manager`). VOD items are written to a library folder (default: the add-on data `vod/` folder) and Kodi's video library is rescanned automatically.

> **Zero required external Python dependencies:** Runs on Python 3 standard library modules, and optionally accelerates image compositing when Kodi's `script.module.pil` (Pillow) is installed.
> **Optional API keys:** TheSportsDB v2 (sports), TMDB (movie/show metadata), and a free StashDB app key (adult metadata).

---

## Source 1: Live Sports (TheSportsDB)

All leagues are enabled by default and individually toggleable in add-on settings (all powered by TheSportsDB v2 API):

| Category | Leagues | TheSportsDB League IDs |
|---|---|---|
| **Major US Sports** | NFL, NBA, WNBA, MLB, NHL, NCAAF, NCAAB, NCAAW, NWSL | `4391`, `4387`, `4516`, `4424`, `4380`, `4479`, `4607`, auto-resolved, `4521` |
| **Soccer** | English Premier League (EPL), MLS, Bundesliga, UEFA Champions League | `4328`, `4346`, `4331`, `4480` |
| **Golf** | PGA Tour, LPGA Tour | `4425`, `4553` |
| **Motorsport** | Formula 1 (F1), IndyCar, MotoGP | `4370`, `4373`, `4407` |

*Multi-day Golf tournaments generate active daily Round channels, and Motorsport events automatically classify Practice, Qualifying, Sprint, and Race sessions.*

### TheSportsDB v2 Endpoints Used

All requests authenticate with `X-API-KEY: <your_api_key>` against `https://www.thesportsdb.com/api/v2/json`:

- `GET /filter/tv/day/{YYYY-MM-DD}` — daily TV broadcast listings across networks and regions
- `GET /livescore/all` — real-time scores and live status overlay
- `GET /schedule/next/league/{idLeague}` & `GET /schedule/previous/league/{idLeague}` — upcoming, live, and recently completed league events
- `GET /list/teams/{idLeague}` — lazy team badge lookup when schedule records omit home/away badges
- `GET /all/leagues` — lazy lookup for leagues without a static ID (e.g. NCAAW)

### Matching, Naming & Health Checking

- **Detailed Channel Listings**: Channels default to `Team vs Team (or Event Name) at Time on Date at Location` in local time (e.g. `Los Angeles Lakers vs Boston Celtics at 7:30 PM EST on Dec 19, 2026 at TD Garden (Boston, United States)`), with compact formats still selectable in settings.
- **Dual-Team Matchup Thumbnails**: Automatically downloads and caches both teams' badges, compositing them side-by-side onto a styled 16:9 `"VS"` matchup graphic (`thumbs/matchups/`) using Pillow (`script.module.pil`) when installed or a built-in pure-Python PNG compositor fallback.
- **Channel Health Checker**: Probes top-ranked candidate streams (respecting per-host concurrency limits and caching) to verify HTTP reachability, reject HTML/error pages, validate HLS variants & live segments (extracting actual resolution, FPS, and bitrate) or MPEG-TS sync bytes, and automatically promote healthy/higher-quality feeds over dead or sluggish ones.
- **Combined Channel Groups**: The default layout places every generated channel in **Live Sports** and its individual league group (for example, **NBA** or **Premier League**). The M3U and IPTV Manager outputs use multi-group channel entries rather than duplicating channels. Single-group and legacy prefixed-league layouts remain available in settings.
- **Automatic Expiry**: Channels are removed 90 minutes after their event ends by default, including events whose API status has not yet changed to `final`. The retention window can be adjusted in minutes under **Matching & Channels**.
- **IPTV Manager Reload**: After a successful channel generation, the add-on requests IPTV Manager's **Refresh channels and guide now** action automatically. Requests made by IPTV Manager itself do not trigger a recursive reload.
- **Curated Broadcast Network Rules**: Maps TheSportsDB broadcasters against normalized IPTV channel names while preventing false positives (`ESPN` ≠ `ESPN2`/`ESPNU`, `FOX` ≠ `Fox News`/`FS1`, `NBC` ≠ `MSNBC`/`CNBC`, etc.).
- **Custom Overrides (`aliases.json`)**: An editable `aliases.json` is created in Kodi's `addon_data/plugin.video.espn.iptv/` folder on first run.

---

## Source 2: IPTV Live TV Channels

Configure a **separate IPTV playlist** (URL or local file) under **IPTV Live TV** in settings:

- **Name cleaning** (toggleable): strips region prefixes (`US|`, `UK:`), quality/codec tags (`HD`, `FHD`, `4K`, `60FPS`...), and pipe separators, so `US| ESPN FHD 60FPS` becomes `ESPN` and `UK: Sky Sports | UHD` becomes `Sky Sports`.
- **XMLTV EPG** (optional): point **EPG Source** at a local XMLTV file or remote URL. Channels are matched to EPG data by `tvg-id` first, then by normalized/display name. Matched programmes are merged into the combined `epg.xml` and IPTV Manager EPG payload.
- Original `tvg-id`, logos, channel numbers, groups, `#KODIPROP` and `#EXTVLCOPT` options are preserved.

---

## Source 3: VOD Library Export

Configure a **separate VOD playlist** under **VOD Library** in settings:

1. **Classification** by `group-title` keywords: `Movies`/`Films`/`VOD` → Movies, `Series`/`Shows`/`TV` → TV Shows, `XXX`/`Adult`/`Porn` → Adult.
2. **Metadata enrichment**:
   - Movies & shows: **TMDB** search (enter your free TMDB API key) fills title, plot, year, genres, poster, and fanart.
   - Adult: **StashDB** (public `stashdb.org` GraphQL API — register for a free app key) fills title, details, date, cover image, studio, and performers.
   - Without keys, items are still exported using playlist names.
3. **Library export** as `.strm` shortcuts + `.nfo` metadata + downloaded artwork:
   ```
   <Library Folder>/
   ├── Movies/Great Movie (2020)/Great Movie.strm, Great Movie.nfo, poster.jpg, fanart.jpg
   ├── TV Shows/Great Show/tvshow.nfo
   │   └── Season 01/S01E02 - ....strm, S01E02 - ....nfo
   └── Adult/Scene Title/Scene Title.strm, Scene Title.nfo, poster.jpg
   ```
4. **Library scan**: after export, Kodi's video library is rescanned (`UpdateLibrary(video)`) so items appear in Libraries. A `.iptv_suite_manifest.json` tracks generated files so re-exports only remove stale items it created.

> **Important:** Add the **Library Output Folder** (default `special://profile/addon_data/plugin.video.espn.iptv/vod`) as a video source in Kodi (**Settings → File Manager → Add source**, or right-click in Files) and set its content type so the library scanner imports the `.strm`/`.nfo` files.

---

## Combined PVR Output

After any sync, the add-on writes to `special://profile/addon_data/plugin.video.espn.iptv/`:

- **`channels.m3u8`** — sports channels + cleaned IPTV channels in one playlist
- **`epg.xml`** — sports programmes + IPTV XMLTV programmes in one XMLTV document
- **`iptv_manager_cache.json`** — combined channels/EPG/stream map for IPTV Manager and the playback proxy
- **`match_report.txt`** — combined sync report (matched sports channels, IPTV channel/EPG counts, VOD export counts, errors)

### Integrate with IPTV Manager (`service.iptv.manager`)
1. Install `service.iptv.manager` in Kodi.
2. Ensure **Enable IPTV Manager Integration** is turned on in settings.
3. Open **IPTV Manager → Channels → Refresh channels and guide now**. IPTV Manager queries `plugin://plugin.video.espn.iptv/iptv/channels` and `plugin://plugin.video.espn.iptv/iptv/epg` and merges all live channels into your PVR guide. After each add-on sync, this plug-in also requests that refresh action automatically; you can still use the menu action manually.

### Integrate with PVR IPTV Simple Client (`pvr.iptvsimple`)
1. Run **Refresh Channels, EPG & VOD Now** (the background service also refreshes automatically).
2. The add-on **automatically points PVR IPTV Simple Client** at the generated files (disable via **Auto-configure PVR IPTV Simple Client** if unwanted):
   - **M3U Play List Path**: `channels.m3u8`
   - **XMLTV Path**: `epg.xml`
3. If you prefer manual setup, click **Configure PVR IPTV Simple Client** in the add-on or enter the two paths above in `pvr.iptvsimple` → Configure. Restart Kodi if channels don't appear.

---

## Installation in Kodi

### Option A: Kodi repository via GitHub Pages (auto-updates)

The add-on is published as a Kodi repository at:
`https://shawntowner.github.io/plugin.video.espn.iptv/`

One-time setup (File Manager source — recommended):
1. In Kodi: **Settings → File Manager → Add source** → enter `https://shawntowner.github.io/plugin.video.espn.iptv/` and name it e.g. `ShawnTowner`.
2. In Kodi: **Add-ons → Install from zip file → ShawnTowner → `repository.shawntowner-1.0.1.zip`**.
3. Then **Add-ons → Install from repository → ShawnTowner Kodi Repository → Video add-ons → IPTV Suite PVR → Install**.

To publish a new version: bump `version` in `addon.xml`, then run `python3 scripts/publish_repo.py`, commit the regenerated `docs/`, and push. Kodi will offer the update automatically.

### Option B: Manual zip install
1. Build the installable `.zip` (or use a prebuilt zip in `dist/`):
   ```bash
   python3 scripts/build_zip.py
   ```
2. In Kodi: **Add-ons → Install from zip file** → select the built zip.
3. Open **IPTV Suite PVR → Configure** and set up whichever sources you want:
   - **Sports Playlist & TheSportsDB**: TheSportsDB v2 API key + sports M3U playlist + leagues.
   - **IPTV Live TV**: IPTV playlist + optional XMLTV EPG.
   - **VOD Library**: VOD playlist + TMDB/StashDB keys + library output folder.
   - Then click **Refresh Channels, EPG & VOD Now**.

### Diagnostics
Open **View Last Sync & Match Report** inside the add-on (or read `match_report.txt` in `addon_data`) for the combined sync report.

---

## Testing Outside Kodi (CLI & Unit Tests)

Run the offline unit & integration test suite (90 tests):
```bash
python3 -m unittest discover -s tests -v
```

Test the sports sync against a real M3U file or URL directly from the terminal:
```bash
python3 scripts/cli_sync.py --api-key YOUR_V2_KEY --m3u-file /path/to/playlist.m3u8 --output-dir ./out
# or using environment variable:
SPORTSDB_API_KEY=YOUR_V2_KEY python3 scripts/cli_sync.py --m3u-file /path/to/playlist.m3u8 --output-dir ./out
```
