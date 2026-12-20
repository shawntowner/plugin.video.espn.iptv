"""Main Kodi plugin entrypoint (IPTV Manager socket routes, playback proxy, and PVR actions)."""

import os
import sys
from urllib.parse import parse_qsl, urlparse

import xbmc
import xbmcgui
import xbmcplugin

from resources.lib.iptv_manager import IPTVManagerInterface
from resources.lib.kodi_bridge import (
    ADDON_ID,
    auto_configure_iptvsimple,
    build_playable_list_item,
    configure_pvr_iptv_simple,
    get_addon,
    load_config_from_kodi,
    log,
    log_error,
    notify,
    reload_iptv_manager,
    scan_video_library,
)
from resources.lib.pipeline import (
    is_iptv_configured,
    is_sports_configured,
    is_vod_configured,
    run_full_sync,
)
from resources.lib.sync import REPORT_FILENAME, load_iptv_cache


def _handle_iptv_channels(port: int) -> None:
    config = load_config_from_kodi()
    log(f"IPTV Manager requested channels on port {port}")

    def _get_channels():
        cache = load_iptv_cache(config, max_age_seconds=300, refresh_if_stale=True)
        return cache.get("channels") or {"version": 1, "streams": []}

    def _get_epg():
        cache = load_iptv_cache(config, max_age_seconds=300, refresh_if_stale=False)
        return cache.get("epg") or {"version": 1, "epg": {}}

    IPTVManagerInterface(port, _get_channels, _get_epg).send_channels()


def _handle_iptv_epg(port: int) -> None:
    config = load_config_from_kodi()
    log(f"IPTV Manager requested EPG on port {port}")

    def _get_channels():
        cache = load_iptv_cache(config, max_age_seconds=300, refresh_if_stale=False)
        return cache.get("channels") or {"version": 1, "streams": []}

    def _get_epg():
        # Reuse the snapshot generated during send_channels() so IDs always align
        cache = load_iptv_cache(config, max_age_seconds=600, refresh_if_stale=True)
        return cache.get("epg") or {"version": 1, "epg": {}}

    IPTVManagerInterface(port, _get_channels, _get_epg).send_epg()


def _handle_play(handle: int, channel_id: str) -> None:
    config = load_config_from_kodi()
    cache = load_iptv_cache(config, max_age_seconds=3600, refresh_if_stale=False)
    stream_map = cache.get("stream_map") or {}
    entry = stream_map.get(channel_id)
    if not entry:
        # Try a fresh sync in case the channel was just regenerated
        cache = load_iptv_cache(
            config,
            max_age_seconds=0,
            refresh_if_stale=True,
            on_generated=lambda: reload_iptv_manager(config),
        )
        entry = (cache.get("stream_map") or {}).get(channel_id)

    if not entry:
        notify(f"Stream not found for {channel_id}. Try refreshing.", error=True)
        xbmcplugin.setResolvedUrl(handle, False, xbmcgui.ListItem())
        return

    item = build_playable_list_item(entry)
    xbmcplugin.setResolvedUrl(handle, True, item)


def _handle_refresh() -> None:
    config = load_config_from_kodi()
    if not (
        is_sports_configured(config)
        or is_iptv_configured(config)
        or is_vod_configured(config)
    ):
        notify(
            "Please configure at least one source in settings: a sports playlist with "
            "TheSportsDB API key, an IPTV live TV playlist, or a VOD playlist.",
            error=True,
        )
        get_addon().openSettings()
        return

    notify("Syncing all configured sources (sports, IPTV, VOD)...")
    try:
        result = run_full_sync(
            config,
            bypass_health_cache=True,
            scan_callback=scan_video_library,
            on_generated=lambda: reload_iptv_manager(config),
            log=log,
        )
        parts = []
        if result.sports_result is not None:
            sr = result.sports_result
            extra = ""
            if sr.health_checked_count > 0:
                extra = f" ({sr.health_healthy_count}/{sr.health_checked_count} healthy"
                if sr.health_promoted_count > 0:
                    extra += f", {sr.health_promoted_count} upgraded"
                extra += ")"
            parts.append(f"{len(sr.matched_channels)} sports channels{extra}")
        if result.iptv_channels:
            parts.append(f"{len(result.iptv_channels)} IPTV channels")
        if result.vod_counts:
            parts.append(
                f"{result.vod_counts.get('movie', 0)} movies / "
                f"{result.vod_counts.get('show', 0)} shows / "
                f"{result.vod_counts.get('adult', 0)} adult exported to library"
            )
        msg = "Generated " + " • ".join(parts) if parts else "Sync completed"
        if result.errors:
            msg += f" ({len(result.errors)} non-fatal errors — see sync report)"
        log(msg)
        notify(msg)
        auto_configure_iptvsimple(config, notify_on_change=True)
    except Exception as exc:
        log_error(f"Manual refresh failed: {exc}")
        notify(f"Sync failed: {exc}", error=True)


def _handle_rescan_library() -> None:
    scan_video_library()
    notify("Kodi video library scan started.")


def _handle_configure_iptvsimple() -> None:
    config = load_config_from_kodi()
    ok, _changed, message = configure_pvr_iptv_simple(config)
    heading = "PVR IPTV Simple Client Configured" if ok else "Manual PVR Setup Instructions"
    xbmcgui.Dialog().ok(heading, message)


def _handle_view_report() -> None:
    config = load_config_from_kodi()
    report_path = os.path.join(config.addon_data_dir, REPORT_FILENAME)
    if not os.path.isfile(report_path):
        xbmcgui.Dialog().ok(
            "SportsDB Live Sports PVR",
            "No sync report found yet. Run 'Refresh Channels & EPG Now' first.",
        )
        return
    with open(report_path, "r", encoding="utf-8", errors="replace") as f:
        content = f.read()
    xbmcgui.Dialog().textviewer("SportsDB Live Sports PVR — Last Sync Report", content)


def _show_utility_menu(handle: int) -> None:
    """Minimal PVR utility menu when the user opens the add-on directly."""
    xbmcplugin.setPluginCategory(handle, "SportsDB Live Sports PVR")
    items = [
        ("Refresh Channels, EPG & VOD Now", f"plugin://{ADDON_ID}/?action=refresh"),
        ("View Last Sync & Match Report", f"plugin://{ADDON_ID}/?action=view_report"),
        ("Configure PVR IPTV Simple Client", f"plugin://{ADDON_ID}/?action=configure_iptvsimple"),
        ("Rescan Video Library (VOD)", f"plugin://{ADDON_ID}/?action=rescan_library"),
        ("Open Add-on Settings", f"plugin://{ADDON_ID}/?action=settings"),
    ]
    for label, url in items:
        li = xbmcgui.ListItem(label=label)
        li.setProperty("IsPlayable", "false")
        xbmcplugin.addDirectoryItem(handle, url, li, isFolder=False)
    xbmcplugin.endOfDirectory(handle)


def router(argv) -> None:
    base_url = argv[0]
    handle = int(argv[1]) if len(argv) > 1 else -1
    query = argv[2] if len(argv) > 2 else ""

    parsed = urlparse(base_url)
    path = (parsed.path or "/").rstrip("/")
    params = dict(parse_qsl(query.lstrip("?")))

    if path == "/iptv/channels" and "port" in params:
        _handle_iptv_channels(int(params["port"]))
        return

    if path == "/iptv/epg" and "port" in params:
        _handle_iptv_epg(int(params["port"]))
        return

    if path == "/play" and "channel_id" in params:
        _handle_play(handle, params["channel_id"])
        return

    action = params.get("action")
    if action == "refresh":
        _handle_refresh()
        return
    if action == "configure_iptvsimple":
        _handle_configure_iptvsimple()
        return
    if action == "view_report":
        _handle_view_report()
        return
    if action == "rescan_library":
        _handle_rescan_library()
        return
    if action == "settings":
        get_addon().openSettings()
        return

    _show_utility_menu(handle)


if __name__ == "__main__":
    router(sys.argv)
