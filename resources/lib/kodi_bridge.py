"""Kodi API bridge for settings, logging, notifications, and PVR IPTV Simple Client setup."""

import gzip
import json
import os
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

from .generators import atomic_write_text
from .iptvsimple_config import (
    discover_config_paths,
    extract_m3u_epg_location,
    merge_epg_text,
    merge_m3u_text,
    merged_output_paths,
    read_setting,
    write_settings,
)
from .leagues import LEAGUES
from .models import SyncConfig
from .sync import EPG_OUT_FILENAME, M3U_OUT_FILENAME, resolve_output_dir

ADDON_ID = "plugin.video.espn.iptv"
IPTV_SIMPLE_ID = "pvr.iptvsimple"
IPTV_MANAGER_ID = "service.iptv.manager"
IPTV_SIMPLE_MARKER = "iptvsimple_config.json"


def get_addon() -> xbmcaddon.Addon:
    return xbmcaddon.Addon(ADDON_ID)


def translate_path(path: str) -> str:
    if not path:
        return ""
    return xbmcvfs.translatePath(path)


def log(message: str, level: int = xbmc.LOGINFO) -> None:
    xbmc.log(f"[{ADDON_ID}] {message}", level)


def log_error(message: str) -> None:
    log(message, xbmc.LOGERROR)


def notify(message: str, heading: str = "SportsDB Live Sports PVR", error: bool = False) -> None:
    icon = xbmcgui.NOTIFICATION_ERROR if error else xbmcgui.NOTIFICATION_INFO
    xbmcgui.Dialog().notification(heading, message, icon, 4500)


def scan_video_library() -> None:
    """Trigger Kodi's video library scan so exported VOD .strm/.nfo files are imported."""
    xbmc.executebuiltin("UpdateLibrary(video)")


def _split_csv(value: str) -> List[str]:
    return [part.strip() for part in (value or "").split(",") if part.strip()]


def load_config_from_kodi(addon: Optional[xbmcaddon.Addon] = None) -> SyncConfig:
    """Read all add-on settings from Kodi into a SyncConfig instance."""
    ad = addon or get_addon()
    profile_uri = ad.getAddonInfo("profile")
    addon_data = translate_path(profile_uri)
    os.makedirs(addon_data, exist_ok=True)

    enabled_leagues: List[str] = []
    for league in LEAGUES:
        if ad.getSettingBool(f"league_{league.key}"):
            enabled_leagues.append(league.key)

    raw_m3u_file = ad.getSettingString("m3u_file")
    hc_timeout = ad.getSettingInt("health_check_timeout")
    hc_max_candidates = ad.getSettingInt("health_check_max_candidates")

    vod_library_dir = ad.getSettingString("vod_library_dir").strip()

    return SyncConfig(
        sportsdb_api_key=ad.getSettingString("sportsdb_api_key").strip(),
        m3u_source_type=ad.getSettingInt("m3u_source_type"),
        m3u_url=ad.getSettingString("m3u_url").strip(),
        m3u_file=translate_path(raw_m3u_file).strip() if raw_m3u_file else "",
        m3u_user_agent=ad.getSettingString("m3u_user_agent").strip()
        or "Mozilla/5.0 (Kodi SportsDB Live Sports PVR)",
        m3u_include_groups=_split_csv(ad.getSettingString("m3u_include_groups")),
        m3u_exclude_groups=_split_csv(ad.getSettingString("m3u_exclude_groups")),
        m3u_cache_minutes=ad.getSettingInt("m3u_cache_minutes"),
        enabled_leagues=enabled_leagues,
        preferred_regions=_split_csv(ad.getSettingString("preferred_regions")),
        prefer_direct_event_channels=ad.getSettingBool("prefer_direct_event_channels"),
        max_feeds_per_event=max(1, ad.getSettingInt("max_feeds_per_event")),
        finished_event_retention_minutes=max(
            0, ad.getSettingInt("finished_event_retention_minutes")
        ),
        lookahead_days=max(0, ad.getSettingInt("lookahead_days")),
        channel_start_number=max(1, ad.getSettingInt("channel_start_number")),
        group_mode=ad.getSettingInt("group_mode"),
        channel_name_format=ad.getSettingInt("channel_name_format"),
        stream_mode=ad.getSettingInt("stream_mode"),
        generate_matchup_thumbnails=ad.getSettingBool("generate_matchup_thumbnails"),
        health_check_enabled=ad.getSettingBool("health_check_enabled"),
        health_check_timeout=max(2, hc_timeout if hc_timeout > 0 else 5),
        health_check_max_candidates=max(1, hc_max_candidates if hc_max_candidates > 0 else 5),
        health_check_skip_unhealthy=ad.getSettingBool("health_check_skip_unhealthy"),
        health_check_cache_minutes=max(0, ad.getSettingInt("health_check_cache_minutes")),
        iptv_manager_enabled=ad.getSettingBool("iptv_enabled"),
        # VOD source, metadata providers, and library export
        vod_enabled=ad.getSettingBool("vod_enabled"),
        vod_source_type=ad.getSettingInt("vod_source_type"),
        vod_url=ad.getSettingString("vod_url").strip(),
        vod_file=translate_path(ad.getSettingString("vod_file")).strip(),
        tmdb_api_key=ad.getSettingString("tmdb_api_key").strip(),
        stashdb_api_key=ad.getSettingString("stashdb_api_key").strip(),
        vod_library_dir=translate_path(vod_library_dir) if vod_library_dir else "",
        vod_auto_scan=ad.getSettingBool("vod_auto_scan"),
        # Output always goes to the add-on data folder so PVR IPTV Simple Client
        # can be pointed at a fixed, known location automatically.
        output_dir="",
        addon_data_dir=addon_data,
        addon_profile_uri=profile_uri,
        iptvsimple_auto_config=ad.getSettingBool("iptvsimple_auto_config"),
        notify_on_refresh=ad.getSettingBool("notify_on_refresh"),
    )


def build_playable_list_item(stream_entry: Dict[str, Any]) -> xbmcgui.ListItem:
    """Create a Kodi ListItem with preserved KODIPROP / HTTP header options."""
    url = stream_entry["url"]
    kodi_props: Dict[str, str] = dict(stream_entry.get("kodi_props") or {})
    vlc_opts: Dict[str, str] = dict(stream_entry.get("vlc_opts") or {})

    # Append HTTP headers via Kodi URL pipe syntax if present in EXTVLCOPT
    headers: Dict[str, str] = {}
    if "http-user-agent" in vlc_opts:
        headers["User-Agent"] = vlc_opts["http-user-agent"]
    if "http-referrer" in vlc_opts:
        headers["Referer"] = vlc_opts["http-referrer"]
    if headers and "|" not in url:
        url = url + "|" + urllib.parse.urlencode(headers)

    item = xbmcgui.ListItem(label=stream_entry.get("name", ""), path=url)
    logo = stream_entry.get("logo")
    if logo:
        item.setArt({"icon": logo, "thumb": logo})
    for k, v in kodi_props.items():
        item.setProperty(k, v)
    item.setProperty("IsPlayable", "true")
    return item


def _iptvsimple_paths(config: SyncConfig) -> Tuple[str, str]:
    out_dir = resolve_output_dir(config)
    return (
        os.path.join(out_dir, M3U_OUT_FILENAME),
        os.path.join(out_dir, EPG_OUT_FILENAME),
    )


def _read_iptvsimple_marker(config: SyncConfig) -> Dict[str, Any]:
    path = os.path.join(config.addon_data_dir, IPTV_SIMPLE_MARKER)
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            return data
    except (OSError, ValueError):
        pass
    return {}


def _write_iptvsimple_marker(
    config: SyncConfig,
    m3u_path: str,
    epg_path: str,
    configs: Optional[Dict[str, Any]] = None,
) -> None:
    try:
        path = os.path.join(config.addon_data_dir, IPTV_SIMPLE_MARKER)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "version": 2,
                    "m3u_path": m3u_path,
                    "epg_path": epg_path,
                    "configs": configs or {},
                },
                f,
                indent=2,
            )
    except OSError:
        pass


def _apply_iptvsimple_settings(m3u_path: str, epg_path: str) -> bool:
    """Create/configure the default IPTV Simple instance when none exists."""
    pvr = xbmcaddon.Addon(IPTV_SIMPLE_ID)
    pvr.setSetting("m3uPathType", "0")  # Local path
    pvr.setSetting("m3uPath", m3u_path)
    pvr.setSetting("epgPathType", "0")  # Local path
    pvr.setSetting("epgPath", epg_path)
    pvr.setSetting("m3uCache", "false")
    pvr.setSetting("epgCache", "false")
    return pvr.getSetting("m3uPath") == m3u_path and pvr.getSetting("epgPath") == epg_path


def _read_text_location(location: str) -> str:
    """Read a local or HTTP(S) playlist/EPG without changing the source."""
    location = translate_path((location or "").strip())
    if not location:
        return ""
    if location.lower().startswith(("http://", "https://")):
        request = urllib.request.Request(
            location, headers={"User-Agent": "Mozilla/5.0 (Kodi IPTV Simple Merge)"}
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            raw = response.read()
    else:
        with open(location, "rb") as f:
            raw = f.read()
    if raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    return raw.decode("utf-8", errors="replace")


def _same_location(first: str, second: str) -> bool:
    if not first or not second:
        return False
    first = translate_path(first)
    second = translate_path(second)
    if first.lower().startswith(("http://", "https://")) or second.lower().startswith(
        ("http://", "https://")
    ):
        return first == second
    return os.path.normpath(first) == os.path.normpath(second)


def _resolve_source_epg(source_m3u: str, source_epg: str, base_m3u: str) -> str:
    """Resolve an EPG setting or M3U-header EPG relative to its playlist."""
    location = source_epg or extract_m3u_epg_location(base_m3u)
    if not location or location.lower().startswith(("http://", "https://", "special://")):
        return location
    if os.path.isabs(location):
        return location
    if source_m3u.lower().startswith(("http://", "https://")):
        return urllib.parse.urljoin(source_m3u, location)
    return os.path.join(os.path.dirname(translate_path(source_m3u)), location)


def _merge_existing_iptvsimple_configs(
    config: SyncConfig,
    marker: Dict[str, Any],
    generated_m3u_path: str,
    generated_epg_path: str,
    profile_dir: str,
) -> Tuple[bool, Dict[str, Any], List[str], bool]:
    """Merge sports into every existing instance, preserving its source files."""
    changed = False
    generated_m3u = _read_text_location(generated_m3u_path)
    generated_epg = _read_text_location(generated_epg_path)
    previous_configs = marker.get("configs") if isinstance(marker.get("configs"), dict) else {}
    records: Dict[str, Any] = {}
    errors: List[str] = []

    def _write_merged(path: str, text: str) -> None:
        nonlocal changed
        try:
            with open(path, "r", encoding="utf-8") as f:
                if f.read() == text:
                    return
        except OSError:
            pass
        atomic_write_text(path, text)
        changed = True

    for config_path in discover_config_paths(profile_dir):
        try:
            current_m3u = read_setting(config_path, "m3uPath")
            current_epg = read_setting(config_path, "epgPath")
            previous = previous_configs.get(config_path) or {}
            if not isinstance(previous, dict):
                previous = {}

            # On subsequent syncs, rebuild from the original source rather than
            # appending to our own merged output.
            if previous and _same_location(
                current_m3u, str(previous.get("merged_m3u_path") or "")
            ):
                source_m3u = str(previous.get("source_m3u_path") or "")
                source_epg = str(previous.get("source_epg_path") or "")
            else:
                source_m3u = current_m3u
                source_epg = current_epg

            if not source_m3u or _same_location(source_m3u, generated_m3u_path):
                # An empty/already-generated config needs no merge.
                values = {
                    "m3uPathType": "0",
                    "m3uPath": generated_m3u_path,
                    "epgPathType": "0",
                    "epgPath": generated_epg_path,
                    "m3uCache": "false",
                    "epgCache": "false",
                }
                if any(read_setting(config_path, key) != value for key, value in values.items()):
                    changed = True
                    write_settings(config_path, values)
                records[config_path] = {
                    "source_m3u_path": source_m3u,
                    "source_epg_path": source_epg,
                    "merged_m3u_path": generated_m3u_path,
                    "merged_epg_path": generated_epg_path,
                }
                continue

            base_m3u = _read_text_location(source_m3u)
            source_epg = _resolve_source_epg(source_m3u, source_epg, base_m3u)
            base_epg = ""
            if source_epg and not _same_location(source_epg, generated_epg_path):
                base_epg = _read_text_location(source_epg)

            merged_m3u_path, merged_epg_path = merged_output_paths(
                config_path, config.addon_data_dir
            )
            os.makedirs(os.path.dirname(merged_m3u_path), exist_ok=True)
            _write_merged(
                merged_m3u_path,
                merge_m3u_text(base_m3u, generated_m3u, merged_epg_path),
            )
            _write_merged(
                merged_epg_path,
                merge_epg_text(base_epg, generated_epg),
            )
            values = {
                "m3uPathType": "0",
                "m3uPath": merged_m3u_path,
                "epgPathType": "0",
                "epgPath": merged_epg_path,
                "m3uCache": "false",
                "epgCache": "false",
            }
            if any(read_setting(config_path, key) != value for key, value in values.items()):
                changed = True
                write_settings(config_path, values)
            records[config_path] = {
                "source_m3u_path": source_m3u,
                "source_epg_path": source_epg,
                "merged_m3u_path": merged_m3u_path,
                "merged_epg_path": merged_epg_path,
            }
        except Exception as exc:
            errors.append(f"{os.path.basename(config_path)}: {exc}")
            log_error(f"Could not merge IPTV Simple config {config_path}: {exc}")

    return bool(records), records, errors, changed


def ensure_iptvsimple_configured(
    config: SyncConfig, force: bool = False
) -> Tuple[bool, bool, str]:
    """Add sports to existing IPTV Simple configs, or create a default config.

    Existing playlists are preserved in merged copies under the add-on data
    directory. Returns (ok, changed, message), and is idempotent after the first
    successful merge unless force=True.
    """
    m3u_path, epg_path = _iptvsimple_paths(config)
    if not xbmc.getCondVisibility(f"System.HasAddon({IPTV_SIMPLE_ID})"):
        return False, False, (
            "PVR IPTV Simple Client (pvr.iptvsimple) is not installed.\n\n"
            "Install it from the official Kodi PVR repository, then run this action again.\n\n"
            f"M3U:   {m3u_path}\nXMLTV: {epg_path}"
        )

    marker = _read_iptvsimple_marker(config)
    pvr = xbmcaddon.Addon(IPTV_SIMPLE_ID)
    profile_dir = translate_path(pvr.getAddonInfo("profile"))
    config_paths = discover_config_paths(profile_dir)
    marker_current = (
        marker.get("version") == 2
        and marker.get("m3u_path") == m3u_path
        and marker.get("epg_path") == epg_path
    )
    # A default config can keep pointing at the same files across syncs. Existing
    # instances need their merged copies regenerated whenever sports change.
    if not force and marker_current and not config_paths:
        return True, False, "already configured"

    if not config_paths:
        try:
            ok = _apply_iptvsimple_settings(m3u_path, epg_path)
        except Exception as exc:  # Kodi API behaviour varies by version
            log_error(f"Failed to configure {IPTV_SIMPLE_ID}: {exc}")
            ok = False
        if not ok:
            return False, False, (
                "Could not create PVR IPTV Simple Client settings automatically.\n\n"
                "Open PVR IPTV Simple Client -> Configure and set:\n"
                "  Location: Local path\n"
                f"  M3U Play List Path: {m3u_path}\n"
                "  EPG Location: Local path\n"
                f"  XMLTV Path: {epg_path}"
            )
        _write_iptvsimple_marker(config, m3u_path, epg_path, {})
        return True, True, (
            "Created a PVR IPTV Simple Client config for the generated sports channels:\n\n"
            f"M3U:   {m3u_path}\nXMLTV: {epg_path}\n\n"
            "Enable Live TV in Kodi settings (or restart Kodi) to load the channels."
        )

    try:
        ok, records, errors, changed = _merge_existing_iptvsimple_configs(
            config, marker, m3u_path, epg_path, profile_dir
        )
    except Exception as exc:
        log_error(f"Failed to merge {IPTV_SIMPLE_ID} configs: {exc}")
        return False, False, (
            "Could not merge the generated sports channels into the existing "
            "IPTV Simple Client configs. Run Refresh again after checking the log.\n\n"
            + str(exc)
        )

    if not ok:
        detail = "\n".join(errors) if errors else "No readable playlist configs were found."
        return False, False, (
            "Could not merge the generated sports channels into existing IPTV Simple "
            f"Client configs.\n\n{detail}"
        )

    _write_iptvsimple_marker(config, m3u_path, epg_path, records)
    if not force and marker_current and not changed and not errors:
        return True, False, "already configured"
    message = (
        f"Added sports groups and channels to {len(records)} existing IPTV Simple "
        "Client config(s). Your original playlists were preserved in merged copies.\n\n"
        "Enable Live TV in Kodi settings (or restart Kodi) to load the channels."
    )
    if errors:
        message += "\n\nSome configs were skipped:\n" + "\n".join(errors)
    return True, True, message


def configure_pvr_iptv_simple(config: SyncConfig) -> Tuple[bool, bool, str]:
    """Manual 'Configure PVR IPTV Simple Client' action: always reapply."""
    return ensure_iptvsimple_configured(config, force=True)


def reload_iptv_manager(config: Optional[SyncConfig] = None) -> bool:
    """Ask IPTV Manager to re-poll add-ons after new channels are generated.

    IPTV Manager exposes its forced refresh through RunScript rather than a
    socket command. Failure to refresh is deliberately non-fatal: the generated
    files and cache are already valid and can be picked up on its next refresh.
    """
    if config is not None and not config.iptv_manager_enabled:
        return False
    try:
        if not xbmc.getCondVisibility(f"System.HasAddon({IPTV_MANAGER_ID})"):
            return False
        xbmc.executebuiltin(f"RunScript({IPTV_MANAGER_ID},refresh)")
        log("Requested IPTV Manager channel and EPG reload.")
        return True
    except Exception as exc:
        log_error(f"IPTV Manager reload failed: {exc}")
        return False


def auto_configure_iptvsimple(config: SyncConfig, notify_on_change: bool = False) -> None:
    """Post-sync hook: create a default config or refresh existing merged playlists."""
    if not config.iptvsimple_auto_config:
        return
    try:
        ok, changed, message = ensure_iptvsimple_configured(config)
        if changed:
            log(f"IPTV Simple Client configured: {message}")
            if notify_on_change and ok:
                notify("PVR IPTV Simple Client configured for the generated channels.")
        elif not ok:
            log(f"IPTV Simple Client auto-configuration unavailable: {message}")
    except Exception as exc:
        log_error(f"IPTV Simple Client auto-configuration failed: {exc}")
