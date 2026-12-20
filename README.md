# SportsDB Live Sports PVR (`plugin.video.espn.iptv`)

A Kodi add-on (Kodi 19 Matrix / 20 Nexus / 21 Omega / 22 Piers) that queries **TheSportsDB v2 API** (league schedules, daily TV broadcast listings, and live scores), matches today's sporting events against your IPTV M3U/M3U8 channel list, and dynamically generates **Live TV channels + XMLTV EPG** for Kodi PVR via both **PVR IPTV Simple Client** (`pvr.iptvsimple`) and **IPTV Manager** (`service.iptv.manager`).

> **Zero required external Python dependencies:** Runs on Python 3 standard library modules (`urllib`, `json`, `socket`, `xml`, `zlib`, `concurrent.futures`), and optionally accelerates image compositing when Kodi's `script.module.pil` (Pillow) is installed.
> **Requires a paid TheSportsDB v2 API key** (passed via the `X-API-KEY` HTTP header).

---

## Supported Sports & Leagues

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

---

## Channel Appearance, Dual-Team Thumbnails & Health Checker

- **Detailed Channel Listings**: Channels default to `Team vs Team (or Event Name) at Time on Date at Location` in local time (e.g. `Los Angeles Lakers vs Boston Celtics at 7:30 PM EST on Dec 19, 2026 at TD Garden (Boston, United States)`), with compact formats still selectable in settings.
- **Dual-Team Matchup Thumbnails**: Automatically downloads and caches both teams' badges, compositing them side-by-side onto a styled 16:9 `"VS"` matchup graphic (`thumbs/matchups/`) using Pillow (`script.module.pil`) when installed or a built-in pure-Python PNG compositor fallback.
- **Channel Health Checker**: Probes top-ranked candidate streams (respecting per-host concurrency limits and caching) to verify HTTP reachability, reject HTML/error pages, validate HLS variants & live segments (extracting actual resolution, FPS, and bitrate) or MPEG-TS sync bytes, and automatically promote healthy/higher-quality feeds over dead or sluggish ones.
- **Combined Channel Groups**: The default layout places every generated channel in **Live Sports** and its individual league group (for example, **NBA** or **Premier League**). The M3U and IPTV Manager outputs use multi-group channel entries rather than duplicating channels. Single-group and legacy prefixed-league layouts remain available in settings.
- **Automatic Expiry**: Channels are removed 90 minutes after their event ends by default, including events whose API status has not yet changed to `final`. The retention window can be adjusted in minutes under **Matching & Channels**.
- **IPTV Manager Reload**: After a successful channel generation, the add-on requests IPTV Manager's **Refresh channels and guide now** action automatically. Requests made by IPTV Manager itself do not trigger a recursive reload.

---

## How Matching Works

1. **Direct Event / Matchup Channels** *(highest priority when enabled)*: Detects dedicated sports/PPV/League Pass channels whose names include both teams (e.g. `NBA 04: Los Angeles Lakers vs Boston Celtics`) or tournament/GP name.
2. **Curated Broadcast Network Rules**: Maps TheSportsDB's TV broadcast networks (`strChannel` / `strTVStation`) against normalized IPTV channel names while preventing false positives:
   - `ESPN` will **not** match `ESPN2`, `ESPNU`, `ESPNews`, or `ESPN+`.
   - `FOX` will **not** match `Fox News`, `FS1`, or `FS2`.
   - `NBC` will **not** match `MSNBC`, `CNBC`, or `NBC Sports`.
   - `USA Network` will **not** match country prefixes like `US| ESPN`.
   - `TNT` (US) and `TNT Sports 1-4` (UK) are kept distinct.
3. **Quality & Region Ranking**: Automatically prefers higher-quality streams (`4K/UHD` > `FHD/1080p` > `HD/720p` > `SD`, with `60fps`/`RAW` bonus and `BACKUP` penalty) and your preferred region order (`US,CA,UK`).
4. **Dedicated Team Channels**: Falls back to league/team channels (e.g. `NBA Teams: Boston Celtics`) when no national broadcast matches.
5. **Custom Overrides (`aliases.json`)**: On first run, an editable `aliases.json` is created in Kodi's `addon_data/plugin.video.espn.iptv/` folder so you can map any custom IPTV channel naming convention to a SportsDB broadcaster name.

---

## Installation in Kodi

### Option A: Kodi repository via GitHub Pages (auto-updates)

The add-on is published as a Kodi repository at:
`https://shawntowner.github.io/plugin.video.espn.iptv/`

One-time setup (File Manager source — recommended):
1. In Kodi: **Settings → File Manager → Add source** → enter
   `https://shawntowner.github.io/plugin.video.espn.iptv/` and name it e.g. `ShawnTowner`.
2. In Kodi: **Add-ons → Install from zip file → ShawnTowner → `repository.shawntowner-1.0.1.zip`**.
3. Then **Add-ons → Install from repository → ShawnTowner Kodi Repository →
   Video add-ons → SportsDB Live Sports PVR → Install**.

To publish a new version: bump `version` in `addon.xml`, then run
`python3 scripts/publish_repo.py`, commit the regenerated `docs/`, and push.
Kodi will offer the update automatically.

### Option B: Manual zip install

1. Build the installable `.zip` (or use the prebuilt zip in `dist/`):
   ```bash
   python3 scripts/build_zip.py
   ```
2. In Kodi: **Add-ons → Install from zip file** → select `dist/plugin.video.espn.iptv-2.1.0.zip`.
3. Open **SportsDB Live Sports PVR → Configure**:
   - **TheSportsDB v2 API**: Enter your **TheSportsDB API Key (`X-API-KEY`)**.
   - **Source Playlist**: Choose **Remote URL** or **Local File** and point to your `.m3u` / `.m3u8` playlist.
   - **Leagues**: Toggle any leagues you want included.
   - **PVR & Integration**: Click **Refresh Channels & EPG Now**.

### Option A: Integrate with IPTV Manager (`service.iptv.manager`)
1. Install `service.iptv.manager` in Kodi.
2. Ensure **Enable IPTV Manager Integration** is turned on in SportsDB Live Sports PVR settings.
3. IPTV Manager automatically queries `plugin://plugin.video.espn.iptv/iptv/channels` and `plugin://plugin.video.espn.iptv/iptv/epg` over its local TCP socket and merges the live sports channels into your PVR guide. After each add-on sync, this plug-in also requests **IPTV Manager → Channels → Refresh channels and guide now** automatically; you can still use that menu action manually.

### Option B: Direct PVR IPTV Simple Client (`pvr.iptvsimple`)
1. Run **Refresh Channels & EPG Now** (the background service also refreshes automatically every 60 minutes).
2. The add-on **automatically points PVR IPTV Simple Client** at the generated files (disable via **Auto-configure PVR IPTV Simple Client** in settings if unwanted). Files are always written to `special://profile/addon_data/plugin.video.espn.iptv/`:
   - **M3U Play List Path**: `channels.m3u8`
   - **XMLTV Path**: `epg.xml`
3. If you prefer manual setup, click **Configure PVR IPTV Simple Client** in the add-on or enter the two paths above in `pvr.iptvsimple` → Configure. Restart Kodi if channels don't appear.

### Diagnostics
Open **View Last Sync & Match Report** inside the add-on (or read `match_report.txt` in `addon_data`) to see every matched channel, match score, source IPTV channel, and any unmatched events with their SportsDB broadcast names.

---

## Testing Outside Kodi (CLI & Unit Tests)

Run the offline unit & integration test suite:
```bash
python3 -m unittest discover -s tests -v
```

Test against a real M3U file or URL directly from the terminal:
```bash
python3 scripts/cli_sync.py --api-key YOUR_V2_KEY --m3u-file /path/to/playlist.m3u8 --output-dir ./out
# or using environment variable:
SPORTSDB_API_KEY=YOUR_V2_KEY python3 scripts/cli_sync.py --m3u-file /path/to/playlist.m3u8 --output-dir ./out
```
