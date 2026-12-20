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
)
from resources.lib.sync import (
    REPORT_FILENAME,
    is_api_key_configured,
    is_source_configured,
    load_iptv_cache,
    run_sync,
)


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
    if not is_api_key_configured(config):
        notify("Please enter your TheSportsDB v2 API key in settings first.", error=True)
        get_addon().openSettings()
        return
    if not is_source_configured(config):
        notify("Please configure your M3U playlist URL or file in settings first.", error=True)
        get_addon().openSettings()
        return

    notify("Syncing today's sports schedules and checking IPTV channel health...")
    try:
        result = run_sync(
            config,
            bypass_health_cache=True,
            on_generated=lambda: reload_iptv_manager(config),
        )
        extra = ""
        if result.health_checked_count > 0:
            extra = f" • {result.health_healthy_count}/{result.health_checked_count} healthy"
            if result.health_promoted_count > 0:
                extra += f" ({result.health_promoted_count} upgraded)"
        msg = (
            f"Generated {len(result.matched_channels)} live channels "
            f"({result.total_events} events scanned){extra}"
        )
        log(msg)
        notify(msg)
        auto_configure_iptvsimple(config, notify_on_change=True)
    except Exception as exc:
        log_error(f"Manual refresh failed: {exc}")
        notify(f"Sync failed: {exc}", error=True)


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
        ("Refresh Channels & EPG Now", f"plugin://{ADDON_ID}/?action=refresh"),
        ("View Last Sync & Match Report", f"plugin://{ADDON_ID}/?action=view_report"),
        ("Configure PVR IPTV Simple Client", f"plugin://{ADDON_ID}/?action=configure_iptvsimple"),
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
    if action == "settings":
        get_addon().openSettings()
        return

    _show_utility_menu(handle)


if __name__ == "__main__":
    router(sys.argv)
