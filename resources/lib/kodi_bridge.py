"""Kodi API bridge for settings, logging, notifications, and PVR IPTV Simple Client setup."""

import os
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


def _split_csv(value: str) -> List[str]:
    return [part.strip() for part in (value or "").split(",") if part.strip()]


def load_config_from_kodi(addon: Optional[xbmcaddon.Addon] = None) -> SyncConfig:
    """Read all add-on settings from Kodi into a SyncConfig instance."""
    ad = addon or get_addon()
    addon_data = translate_path(ad.getAddonInfo("profile"))
    os.makedirs(addon_data, exist_ok=True)

    enabled_leagues: List[str] = []
    for league in LEAGUES:
        if ad.getSettingBool(f"league_{league.key}"):
            enabled_leagues.append(league.key)

    raw_m3u_file = ad.getSettingString("m3u_file")
    raw_output_dir = ad.getSettingString("output_dir")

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
        include_finished_hours=max(0, ad.getSettingInt("include_finished_hours")),
        lookahead_days=max(0, ad.getSettingInt("lookahead_days")),
        channel_start_number=max(1, ad.getSettingInt("channel_start_number")),
        group_mode=ad.getSettingInt("group_mode"),
        channel_name_format=ad.getSettingInt("channel_name_format"),
        stream_mode=ad.getSettingInt("stream_mode"),
        iptv_manager_enabled=ad.getSettingBool("iptv_enabled"),
        output_dir=translate_path(raw_output_dir).strip() if raw_output_dir else "",
        addon_data_dir=addon_data,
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


def configure_pvr_iptv_simple(config: SyncConfig) -> Tuple[bool, str]:
    """Configure pvr.iptvsimple directly to consume channels.m3u8 and epg.xml."""
    out_dir = resolve_output_dir(config)
    m3u_path = os.path.join(out_dir, M3U_OUT_FILENAME)
    epg_path = os.path.join(out_dir, EPG_OUT_FILENAME)

    if not xbmc.getCondVisibility("System.HasAddon(pvr.iptvsimple)"):
        return (
            False,
            "PVR IPTV Simple Client (pvr.iptvsimple) is not installed.\n\n"
            "Install it from the official Kodi PVR repository, then point it to:\n"
            f"  M3U:   {m3u_path}\n"
            f"  XMLTV: {epg_path}",
        )

    try:
        pvr = xbmcaddon.Addon("pvr.iptvsimple")
        # Legacy single-instance settings (Kodi 19) or default instance settings (Kodi 20+)
        pvr.setSetting("m3uPathType", "0")  # Local path
        pvr.setSetting("m3uPath", m3u_path)
        pvr.setSetting("epgPathType", "0")  # Local path
        pvr.setSetting("epgPath", epg_path)
        pvr.setSetting("epgCache", "false")
        pvr.setSetting("m3uCache", "false")
        return (
            True,
            "PVR IPTV Simple Client has been configured!\n\n"
            f"M3U Playlist:\n{m3u_path}\n\n"
            f"XMLTV EPG:\n{epg_path}\n\n"
            "Note: On Kodi 20+ (Nexus/Omega/Piers) with multi-instance PVR IPTV Simple Client, "
            "you can also add a dedicated instance pointing to the two local paths above.",
        )
    except Exception as exc:
        log_error(f"Failed to configure pvr.iptvsimple automatically: {exc}")
        return (
            False,
            "Could not write pvr.iptvsimple settings directly (common on Kodi 20+ multi-instance PVR).\n\n"
            "Open PVR IPTV Simple Client -> Configure -> Add-on settings -> Add instance, and set:\n"
            f"  Location: Local path\n"
            f"  M3U Play List Path: {m3u_path}\n"
            f"  EPG Location: Local path\n"
            f"  XMLTV Path: {epg_path}",
        )
