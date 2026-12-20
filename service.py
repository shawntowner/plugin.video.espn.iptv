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
    scan_video_library,
)
from resources.lib.pipeline import any_source_configured, run_full_sync


class SportsDBMonitor(xbmc.Monitor):
    """Tracks Kodi settings changes so the service reacts immediately."""

    def __init__(self) -> None:
        super().__init__()
        self.settings_changed = False

    def onSettingsChanged(self) -> None:
        self.settings_changed = True


def _run_background_sync(notify_user: bool = True) -> None:
    config = load_config_from_kodi()
    if not any_source_configured(config):
        log("Skipping background sync: no sources configured yet (sports, IPTV, or VOD).")
        return
    try:
        result = run_full_sync(
            config,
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
                f"{sum(result.vod_counts.values())} VOD items exported"
                + (" + library scan" if result.library_scanned else "")
            )
        msg = "Synced " + " • ".join(parts) if parts else "Sync completed."
        if result.errors:
            msg += f" ({len(result.errors)} non-fatal errors)"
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
