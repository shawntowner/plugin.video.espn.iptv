# IPTV Suite PVR (`plugin.video.espn.iptv`)

A Kodi add-on (Kodi 19 Matrix / 20 Nexus / 21 Omega / 22 Piers) with two content sources:

| Source | What it does | Where content appears |
|---|---|---|
| **Sports playlist** | Fetches sporting events through **TheSportsDB v2**, matches broadcasts against your sports M3U/M3U8 playlist, checks stream health, and generates live channels plus XMLTV EPG | Kodi Live TV / PVR and IPTV Manager |
| **VOD playlist** | Processes the **last 150 entries** in the VOD M3U, keeps **Movies** and **Adult** items, and exports only items with a **TMDB** or **StashDB** metadata match | Kodi Movies and Videos libraries |

Regular IPTV live-TV playlists and TV-show VOD are not imported. Sports channels are written to a sports-only `channels.m3u8` + `epg.xml` and can be merged into existing PVR IPTV Simple Client playlists.

> **Optional API keys:** TheSportsDB v2 (sports), TMDB (movie metadata), and a free StashDB app key (adult metadata).

---

## Source 1: Live Sports (TheSportsDB)

Enable leagues under **Sports & Leagues** in the add-on settings. The add-on supports major US sports, soccer, golf, and motorsport leagues through TheSportsDB v2.

- **Channel matching and naming:** broadcasts are matched to your sports playlist, with configurable channel names, regions, feed limits, and channel groups.
- **Dual-team thumbnails:** supported for team events when image compositing is available, with a built-in fallback.
- **Health checking:** candidate streams can be probed for availability, latency, resolution, frame rate, and bandwidth; unhealthy feeds can be skipped or demoted.
- **Channel groups:** the default layout places generated channels in **Live Sports** and their individual league group. The M3U and IPTV Manager outputs support multi-group entries.
- **Automatic expiry:** finished events are removed after the configured retention period (90 minutes by default).
- **IPTV Manager reload:** after a successful sync, the add-on requests IPTV Manager's **Refresh channels and guide now** action automatically when integration is enabled.
- **Custom aliases:** an editable `aliases.json` is created in the add-on data folder for broadcast-name overrides.

---

## Source 2: Metadata-Matched VOD Library

Configure a VOD playlist and the desired metadata keys under **VOD Library** in settings.

1. **Recent-entry limit:** only the last 150 entries in the M3U are processed, assuming new items are appended to the playlist.
2. **Classification:** `Movies`/`Films`/`VOD` groups become Movies; `XXX`/`Adult`/`Porn` groups become Adult. TV-series/show groups are skipped.
3. **Metadata matching:**
   - Movies must match **TMDB**; the match supplies title, plot, year, genres, poster, fanart, and TMDB ID.
   - Adult items must match **StashDB**; the match supplies title, details, date, cover image, studio, performers, and StashDB ID.
   - Items without the required metadata match are not written to the library folder.
4. **Library export:** matched items are written as `.strm` shortcuts and `.nfo` metadata:
   ```
   <Library Folder>/
   ├── Movies/Great Movie (2020)/Great Movie.strm, Great Movie.nfo, poster.jpg, fanart.jpg
   └── Adult/Scene Title/Scene Title.strm, Scene Title.nfo, poster.jpg
   ```
5. **Library scan:** after export, Kodi's video library is rescanned when **Scan Video Library After Export** is enabled. A `.iptv_suite_manifest.json` tracks generated files so later exports remove stale files only when it is safe to do so.

> Add the **Library Output Folder** (default `special://profile/addon_data/plugin.video.espn.iptv/vod`) as a video source in Kodi and set its content type so the scanner imports the `.strm`/`.nfo` files.

---

## PVR Output and IPTV Simple Client

After a sync, the add-on writes to `special://profile/addon_data/plugin.video.espn.iptv/`:

- **`channels.m3u8`** — generated sports channels only
- **`epg.xml`** — generated sports programmes only
- **`iptv_manager_cache.json`** — sports channels/EPG/stream map for IPTV Manager and the playback proxy
- **`match_report.txt`** — sports and VOD sync results and non-fatal errors

### Integrate with IPTV Manager

1. Install `service.iptv.manager` in Kodi.
2. Enable **IPTV Manager Integration** in the add-on settings.
3. Use **IPTV Manager → Channels → Refresh channels and guide now**, or allow the add-on's automatic refresh request.

### Integrate with PVR IPTV Simple Client

The add-on preserves existing IPTV Simple Client playlists:

- For each existing `settings.xml` / `instance-settings-*.xml` config with a playlist, it reads that playlist and XMLTV EPG, adds the generated sports groups/channels and programmes, and writes merged copies under the add-on data folder in `iptvsimple_merged/`.
- The original playlist and EPG files are not modified. Repeat syncs rebuild from the original source, so sports entries are not duplicated.
- If no IPTV Simple Client config exists, the add-on creates/configures the default instance with the generated sports `channels.m3u8` and `epg.xml`.
- Disable **Auto-configure PVR IPTV Simple Client** if you want to manage these configs manually. You can also use **Configure PVR IPTV Simple Client** to reapply the merge.

Restart Kodi or reload Live TV after changing configs if channels do not appear immediately.

---

## Installation

### Option A: Kodi repository

The add-on is published at:
`https://shawntowner.github.io/plugin.video.espn.iptv/`

Install `repository.shawntowner-1.0.1.zip`, then install **IPTV Suite PVR** from the repository. To publish a new version, bump `version` in `addon.xml`, run `python3 scripts/publish_repo.py`, and commit the regenerated `docs/`.

### Option B: Manual zip

```bash
python3 scripts/build_zip.py
```

Install the resulting zip from `dist/`, open **IPTV Suite PVR → Configure**, and set up the sports playlist and/or VOD playlist.

---

## Testing

Run the offline unit and integration tests:

```bash
python3 -m unittest discover -s tests -v
```

Test a sports sync directly from the terminal:

```bash
python3 scripts/cli_sync.py --api-key YOUR_V2_KEY --m3u-file /path/to/playlist.m3u8 --output-dir ./out
# or using environment variables:
SPORTSDB_API_KEY=YOUR_V2_KEY python3 scripts/cli_sync.py --m3u-file /path/to/playlist.m3u8 --output-dir ./out
```
