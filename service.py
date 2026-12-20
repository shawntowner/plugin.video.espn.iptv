"""Background Kodi service that periodically refreshes dynamic sports M3U8 and XMLTV EPG."""

import time

import xbmc

from resources.lib.kodi_bridge import (
    auto_configure_iptvsimple,
    get_addon,
    load_config_from_kodi,
    log,
    log_error,
    notify,
    reload_iptv_manager,
)
from resources.lib.sync import is_api_key_configured, is_source_configured, run_sync


class SportsDBMonitor(xbmc.Monitor):
    """Tracks Kodi settings changes so the service reacts immediately."""

    def __init__(self) -> None:
        super().__init__()
        self.settings_changed = False

    def onSettingsChanged(self) -> None:
        self.settings_changed = True


def _run_background_sync(notify_user: bool = True) -> None:
    config = load_config_from_kodi()
    if not is_api_key_configured(config):
        log("Skipping background sync: no TheSportsDB v2 API key configured yet.")
        return
    if not is_source_configured(config):
        log("Skipping background sync: no M3U playlist URL or local file configured yet.")
        return
    try:
        result = run_sync(
            config,
            on_generated=lambda: reload_iptv_manager(config),
        )
        extra = ""
        if result.health_checked_count > 0:
            extra = f" ({result.health_healthy_count}/{result.health_checked_count} healthy"
            if result.health_promoted_count > 0:
                extra += f", {result.health_promoted_count} upgraded"
            extra += ")"
        msg = (
            f"Synced {len(result.matched_channels)} live sports channels "
            f"from {result.total_events} events{extra}."
        )
        log(msg)
        if notify_user and config.notify_on_refresh:
            notify(msg)
        auto_configure_iptvsimple(config)
    except Exception as exc:
        log_error(f"Background sync failed: {exc}")


def main() -> None:
    monitor = SportsDBMonitor()
    addon = get_addon()
    startup_delay = max(0, addon.getSettingInt("startup_delay_seconds"))
    log(f"Service starting (startup delay: {startup_delay}s).")

    if startup_delay > 0 and monitor.waitForAbort(startup_delay):
        return

    last_sync_ts = 0.0

    while not monitor.abortRequested():
        addon = get_addon()
        auto_refresh = addon.getSettingBool("auto_refresh_enabled")
        interval_seconds = max(15, addon.getSettingInt("refresh_interval_minutes")) * 60

        now = time.monotonic()
        due = auto_refresh and (last_sync_ts == 0.0 or (now - last_sync_ts) >= interval_seconds)

        if monitor.settings_changed:
            monitor.settings_changed = False
            log("Settings changed; triggering sync.")
            _run_background_sync(notify_user=True)
            last_sync_ts = time.monotonic()
        elif due:
            _run_background_sync(notify_user=(last_sync_ts == 0.0))
            last_sync_ts = time.monotonic()

        # Sleep in short slices so shutdown and settings changes remain responsive
        if monitor.waitForAbort(5):
            break

    log("Service stopped.")


if __name__ == "__main__":
    main()
