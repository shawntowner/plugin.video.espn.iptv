"""Sports PVR and metadata-matched VOD sync pipeline.

Runs the configured sports source and VOD source, writes a sports-only
channels.m3u8 / epg.xml / IPTV Manager cache, and exports matched Movies and
Adult VOD items into Kodi library folders. Regular IPTV channels and TV-show
VOD are intentionally not processed.

Kodi-independent: no xbmc imports — callers inject a scan_callback to trigger
Kodi's video library scan after VOD export, and a log callback for diagnostics.
"""

import json
import os
import time
from datetime import datetime, timezone
from typing import Callable, Dict, List, Optional, Tuple

from .compositor import (
    build_combined_iptv_manager_channels,
    build_combined_iptv_manager_epg,
    build_combined_m3u8,
    build_combined_stream_map,
    build_combined_xmltv,
)
from .generators import ADDON_ID, atomic_write_text, build_match_report
from .models import FullSyncResult, IptvLiveChannel, SyncConfig, SyncResult
from .sync import (
    CACHE_FILENAME,
    EPG_OUT_FILENAME,
    M3U_OUT_FILENAME,
    REPORT_FILENAME,
    is_api_key_configured,
    is_source_configured,
    resolve_output_dir,
    run_sync,
)

DEFAULT_METADATA_BUDGET_SECONDS = 180.0


def is_sports_configured(config: SyncConfig) -> bool:
    """Sports source needs both a TheSportsDB API key and an M3U playlist."""
    return is_api_key_configured(config) and is_source_configured(config)


def is_iptv_configured(config: SyncConfig) -> bool:
    """Deprecated compatibility shim: regular IPTV live TV is no longer a source."""
    return False


def is_vod_configured(config: SyncConfig) -> bool:
    """VOD source needs its own playlist URL or file."""
    return config.vod_enabled and bool(
        (config.vod_url or "").strip() or (config.vod_file or "").strip()
    )


def any_source_configured(config: SyncConfig) -> bool:
    return is_sports_configured(config) or is_vod_configured(config)


class _MetadataBudget:
    """Shared deadline for TMDB/StashDB lookups during one VOD export."""

    def __init__(self, seconds: float) -> None:
        self.deadline = time.monotonic() + max(0.0, seconds)
        self.exhausted = False

    def allow(self) -> bool:
        if not self.exhausted and time.monotonic() >= self.deadline:
            self.exhausted = True
        return not self.exhausted


class _BudgetedTmdb:
    """TMDB client proxy that stops searching once the metadata budget is spent."""

    def __init__(self, client, budget: _MetadataBudget) -> None:
        self.client = client
        self.budget = budget

    def search_movie(self, query: str, year: str = ""):
        if not self.budget.allow():
            return None
        return self.client.search_movie(query, year)


class _BudgetedStashDb:
    """StashDB client proxy that stops searching once the metadata budget is spent."""

    def __init__(self, client, budget: _MetadataBudget) -> None:
        self.client = client
        self.budget = budget

    def search_scene(self, query: str):
        if not self.budget.allow():
            return None
        return self.client.search_scene(query)


def _run_vod_export(
    config: SyncConfig,
    http_get_bytes: Optional[Callable[[str, Dict[str, str]], bytes]] = None,
    http_post_bytes: Optional[Callable[[str, Dict[str, str], bytes], bytes]] = None,
    scan_callback: Optional[Callable[[], None]] = None,
    errors: Optional[List[str]] = None,
    metadata_budget_seconds: float = DEFAULT_METADATA_BUDGET_SECONDS,
) -> Tuple[Dict[str, int], bool]:
    """Load the newest VOD entries, enrich them, and export matched library items."""
    from .m3u_parser import load_m3u_text, parse_m3u_content
    from .stashdb_client import StashDbClient
    from .tmdb_client import TmdbClient
    from .vod_library import build_vod_items, export_vod_library

    errors = errors if errors is not None else []
    addon_data_dir = config.addon_data_dir or "."

    m3u_text = load_m3u_text(
        source_type=config.vod_source_type,
        m3u_url=config.vod_url,
        m3u_file=config.vod_file,
        user_agent=config.m3u_user_agent,
        cache_path=os.path.join(addon_data_dir, "vod_source_cache.m3u8"),
        cache_minutes=config.m3u_cache_minutes,
        http_get_bytes=http_get_bytes,
    )
    channels = parse_m3u_content(m3u_text, allow_vod_urls=True)

    budget = _MetadataBudget(metadata_budget_seconds)
    tmdb_client = (
        TmdbClient(config.tmdb_api_key, http_get_bytes=http_get_bytes)
        if (config.tmdb_api_key or "").strip()
        else None
    )
    stashdb_client = (
        StashDbClient(config.stashdb_api_key, http_post_bytes=http_post_bytes)
        if (config.stashdb_api_key or "").strip()
        else None
    )
    tmdb = _BudgetedTmdb(tmdb_client, budget) if tmdb_client is not None else None
    stashdb = (
        _BudgetedStashDb(stashdb_client, budget) if stashdb_client is not None else None
    )

    items, item_errors = build_vod_items(channels, tmdb=tmdb, stashdb=stashdb)
    errors.extend(item_errors)
    if budget.exhausted:
        errors.append(
            "TMDB/StashDB metadata time budget exhausted — remaining VOD items "
            "were skipped because they have no metadata match."
        )

    library_dir = (config.vod_library_dir or "").strip() or os.path.join(
        addon_data_dir, "vod"
    )
    callback = scan_callback if (config.vod_auto_scan and scan_callback) else None
    counts = export_vod_library(
        items, library_dir, http_get_bytes=http_get_bytes, scan_callback=callback
    )
    return counts, callback is not None


def _build_full_report(
    sports_result: Optional[SyncResult],
    vod_counts: Dict[str, int],
    library_scanned: bool,
    errors: List[str],
    config: SyncConfig,
    m3u_out_path: str,
    epg_out_path: str,
) -> str:
    """Combined sync report for sports PVR and the matched VOD library."""
    if sports_result is not None:
        text = build_match_report(sports_result, tz_name=config.display_timezone)
    else:
        text = "=== IPTV Suite — Sync Report ===\n(no sports sync configured)\n"

    lines = ["", "--- VOD Library Export ---"]
    if vod_counts:
        lines.append(
            f"  Movies: {vod_counts.get('movie', 0)} | Adult: {vod_counts.get('adult', 0)}"
        )
        lines.append(f"  Library Folder: {(config.vod_library_dir or '').strip() or 'addon_data/vod'}")
        lines.append(f"  Library Scan Triggered: {'yes' if library_scanned else 'no'}")
    else:
        lines.append("  (no VOD export configured or no metadata-matched items found)")

    if errors:
        lines.append("")
        lines.append("--- Non-fatal Errors ---")
        for err in errors:
            lines.append(f"  {err}")

    lines.append("")
    lines.append(f"Sports M3U8 Output: {m3u_out_path}")
    lines.append(f"Sports XMLTV EPG:   {epg_out_path}")
    return text.rstrip("\n") + "\n" + "\n".join(lines) + "\n"


def run_full_sync(
    config: SyncConfig,
    http_get_bytes: Optional[Callable[[str, Dict[str, str]], bytes]] = None,
    http_post_bytes: Optional[Callable[[str, Dict[str, str], bytes], bytes]] = None,
    now_utc: Optional[datetime] = None,
    bypass_health_cache: bool = False,
    scan_callback: Optional[Callable[[], None]] = None,
    addon_id: str = ADDON_ID,
    include_vod: bool = True,
    on_generated: Optional[Callable[[], object]] = None,
    log: Optional[Callable[[str], None]] = None,
    metadata_budget_seconds: float = DEFAULT_METADATA_BUDGET_SECONDS,
) -> FullSyncResult:
    """Execute the sports and VOD pipelines and write all outputs.

    include_vod=False skips the VOD library export — used by IPTV Manager cache
    polls, which should only regenerate PVR channels/EPG, not re-query metadata.
    on_generated runs only after every output file and the cache have been
    written, so IPTV Manager reloads always pick up the combined snapshot.
    """
    now = now_utc or datetime.now(timezone.utc)
    addon_data_dir = config.addon_data_dir or "."
    output_dir = resolve_output_dir(config)
    os.makedirs(addon_data_dir, exist_ok=True)
    os.makedirs(output_dir, exist_ok=True)

    sports_on = is_sports_configured(config)
    vod_on = is_vod_configured(config)
    if log is not None:
        log(f"Sync sources detected -> sports:{sports_on} vod:{vod_on}")

    if not (sports_on or vod_on):
        raise ValueError(
            "No sources configured. Set up a TheSportsDB API key + sports playlist, "
            "and/or a VOD playlist in settings."
        )

    errors: List[str] = []

    def _record_error(message: str) -> None:
        errors.append(message)
        if log is not None:
            log(f"Sync error: {message}")

    # 1. Sports PVR pipeline (legacy run_sync writes its own outputs; we recompose below)
    sports_result: Optional[SyncResult] = None
    sports_matched = []
    if sports_on:
        sports_result = run_sync(
            config,
            http_get_bytes=http_get_bytes,
            now_utc=now_utc,
            bypass_health_cache=bypass_health_cache,
            addon_id=addon_id,
        )
        sports_matched = sports_result.matched_channels
        if log is not None:
            log(f"Sports: {len(sports_matched)} live channels matched")

    # Regular IPTV live TV is intentionally excluded from every output.
    iptv_channels: List[IptvLiveChannel] = []

    # 2. Compose sports-only PVR outputs BEFORE VOD export, so a slow or failing
    #    VOD pipeline can never block Live TV updates.
    m3u_out_path = os.path.join(output_dir, M3U_OUT_FILENAME)
    epg_out_path = os.path.join(output_dir, EPG_OUT_FILENAME)
    atomic_write_text(
        m3u_out_path,
        build_combined_m3u8(
            sports_matched,
            [],
            epg_url=epg_out_path,
            stream_mode=config.stream_mode,
            addon_id=addon_id,
        ),
    )
    atomic_write_text(
        epg_out_path,
        build_combined_xmltv(sports_matched, [], now_utc=now, tz_name=config.display_timezone),
    )

    # 3. Persist sports-only IPTV Manager + playback proxy snapshot
    cache_obj = {
        "synced_at_ts": time.time(),
        "synced_at_iso": now.isoformat(),
        "channels": build_combined_iptv_manager_channels(
            sports_matched, [], stream_mode=config.stream_mode, addon_id=addon_id
        ),
        "epg": build_combined_iptv_manager_epg(
            sports_matched, [], now_utc=now, tz_name=config.display_timezone
        ),
        "stream_map": build_combined_stream_map(sports_matched, []),
    }
    atomic_write_text(
        os.path.join(addon_data_dir, CACHE_FILENAME),
        json.dumps(cache_obj, ensure_ascii=False),
    )

    # 4. VOD playlist -> metadata matches -> Kodi library folders
    vod_counts: Dict[str, int] = {}
    library_scanned = False
    if include_vod and vod_on:
        try:
            vod_counts, library_scanned = _run_vod_export(
                config,
                http_get_bytes=http_get_bytes,
                http_post_bytes=http_post_bytes,
                scan_callback=scan_callback,
                errors=errors,
                metadata_budget_seconds=metadata_budget_seconds,
            )
            if log is not None:
                log(
                    "VOD export: "
                    f"{vod_counts.get('movie', 0)} movies, "
                    f"{vod_counts.get('adult', 0)} adult"
                )
        except Exception as exc:
            _record_error(f"VOD: {exc}")

    # 5. Combined report
    report_path = os.path.join(addon_data_dir, REPORT_FILENAME)
    atomic_write_text(
        report_path,
        _build_full_report(
            sports_result,
            vod_counts,
            library_scanned,
            errors,
            config,
            m3u_out_path,
            epg_out_path,
        ),
    )

    if on_generated is not None:
        on_generated()

    return FullSyncResult(
        synced_at_utc=now,
        sports_result=sports_result,
        iptv_channels=iptv_channels,
        vod_counts=vod_counts,
        errors=errors,
        m3u_output_path=m3u_out_path,
        epg_output_path=epg_out_path,
        report_path=report_path,
        library_scanned=library_scanned,
    )
