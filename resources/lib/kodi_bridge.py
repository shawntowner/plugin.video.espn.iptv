"""Kodi API bridge for settings, logging, notifications, and PVR IPTV Simple Client setup."""

import json
import os
import shutil
import urllib.parse
from typing import Any, Dict, List, Optional, Tuple

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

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

    iptv_epg_source_type = ad.getSettingInt("iptv_epg_source_type")
    raw_iptv_epg_location = ad.getSettingString("iptv_epg_location").strip()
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
        # IPTV live TV source (separate playlist + XMLTV EPG)
        iptv_enabled=ad.getSettingBool("iptv_source_enabled"),
        iptv_source_type=ad.getSettingInt("iptv_source_type"),
        iptv_url=ad.getSettingString("iptv_url").strip(),
        iptv_file=translate_path(ad.getSettingString("iptv_file")).strip(),
        iptv_clean_names=ad.getSettingBool("iptv_clean_names"),
        iptv_epg_source_type=iptv_epg_source_type,
        iptv_epg_location=(
            translate_path(raw_iptv_epg_location)
            if iptv_epg_source_type == 1
            else raw_iptv_epg_location
        ),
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


def _read_iptvsimple_marker(config: SyncConfig) -> Dict[str, str]:
    path = os.path.join(config.addon_data_dir, IPTV_SIMPLE_MARKER)
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            return {str(k): str(v) for k, v in data.items()}
    except (OSError, ValueError):
        pass
    return {}


def _write_iptvsimple_marker(config: SyncConfig, m3u_path: str, epg_path: str) -> None:
    try:
        path = os.path.join(config.addon_data_dir, IPTV_SIMPLE_MARKER)
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"m3u_path": m3u_path, "epg_path": epg_path}, f)
    except OSError:
        pass


def _apply_iptvsimple_settings(m3u_path: str, epg_path: str) -> bool:
    """Write M3U/EPG paths into pvr.iptvsimple, covering multi-instance setups."""
    pvr = xbmcaddon.Addon(IPTV_SIMPLE_ID)
    pvr.setSetting("m3uPathType", "0")  # Local path
    pvr.setSetting("m3uPath", m3u_path)
    pvr.setSetting("epgPathType", "0")  # Local path
    pvr.setSetting("epgPath", epg_path)
    pvr.setSetting("m3uCache", "false")
    pvr.setSetting("epgCache", "false")

    # Kodi 20+ multi-instance keeps per-instance XML files alongside settings.xml;
    # mirror the default instance onto them so no manual instance setup is needed.
    profile = translate_path(pvr.getAddonInfo("profile"))
    settings_xml = os.path.join(profile, "settings.xml")
    if os.path.isfile(settings_xml):
        for name in os.listdir(profile):
            if name.endswith(".xml") and name != "settings.xml":
                try:
                    shutil.copyfile(settings_xml, os.path.join(profile, name))
                except OSError:
                    pass

    return pvr.getSetting("m3uPath") == m3u_path and pvr.getSetting("epgPath") == epg_path


def ensure_iptvsimple_configured(
    config: SyncConfig, force: bool = False
) -> Tuple[bool, bool, str]:
    """Point PVR IPTV Simple Client at the generated channels.m3u8/epg.xml.

    Returns (ok, changed, message). Idempotent: the output location is fixed, so
    once configured, later calls are no-ops unless force=True.
    """
    m3u_path, epg_path = _iptvsimple_paths(config)
    if not xbmc.getCondVisibility(f"System.HasAddon({IPTV_SIMPLE_ID})"):
        return False, False, (
            "PVR IPTV Simple Client (pvr.iptvsimple) is not installed.\n\n"
            "Install it from the official Kodi PVR repository, then run this action again.\n\n"
            f"M3U:   {m3u_path}\nXMLTV: {epg_path}"
        )

    marker = _read_iptvsimple_marker(config)
    if (
        not force
        and marker.get("m3u_path") == m3u_path
        and marker.get("epg_path") == epg_path
    ):
        return True, False, "already configured"

    try:
        ok = _apply_iptvsimple_settings(m3u_path, epg_path)
    except Exception as exc:  # Kodi API behaviour varies by version
        log_error(f"Failed to configure {IPTV_SIMPLE_ID}: {exc}")
        ok = False

    if not ok:
        return False, False, (
            "Could not write PVR IPTV Simple Client settings automatically.\n\n"
            "Open PVR IPTV Simple Client -> Configure and set:\n"
            "  Location: Local path\n"
            f"  M3U Play List Path: {m3u_path}\n"
            "  EPG Location: Local path\n"
            f"  XMLTV Path: {epg_path}"
        )

    _write_iptvsimple_marker(config, m3u_path, epg_path)
    return True, True, (
        "PVR IPTV Simple Client is now pointed at the generated sports channels:\n\n"
        f"M3U:   {m3u_path}\n"
        f"XMLTV: {epg_path}\n\n"
        "Enable Live TV in Kodi settings (or restart Kodi) to load the channels."
    )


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
    """Post-sync hook: configure IPTV Simple Client once, then no-op."""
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
