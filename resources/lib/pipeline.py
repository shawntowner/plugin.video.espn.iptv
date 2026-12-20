"""Full three-source sync pipeline: sports PVR + IPTV live TV + VOD library export.

Runs each configured source, then composes a single channels.m3u8 / epg.xml /
IPTV Manager cache combining sports and IPTV live channels, exports VOD items
into Kodi library folders, and writes a combined sync report.

Kodi-independent: no xbmc imports — callers inject a scan_callback to trigger
Kodi's video library scan after VOD export.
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


def is_sports_configured(config: SyncConfig) -> bool:
    """Sports source needs both a TheSportsDB API key and an M3U playlist."""
    return is_api_key_configured(config) and is_source_configured(config)


def is_iptv_configured(config: SyncConfig) -> bool:
    """IPTV live TV source needs its own playlist URL or file."""
    return config.iptv_enabled and bool(
        (config.iptv_url or "").strip() or (config.iptv_file or "").strip()
    )


def is_vod_configured(config: SyncConfig) -> bool:
    """VOD source needs its own playlist URL or file."""
    return config.vod_enabled and bool(
        (config.vod_url or "").strip() or (config.vod_file or "").strip()
    )


def any_source_configured(config: SyncConfig) -> bool:
    return (
        is_sports_configured(config)
        or is_iptv_configured(config)
        or is_vod_configured(config)
    )


def _run_vod_export(
    config: SyncConfig,
    http_get_bytes: Optional[Callable[[str, Dict[str, str]], bytes]] = None,
    http_post_bytes: Optional[Callable[[str, Dict[str, str], bytes], bytes]] = None,
    scan_callback: Optional[Callable[[], None]] = None,
    errors: Optional[List[str]] = None,
) -> Tuple[Dict[str, int], bool]:
    """Load the VOD playlist, enrich with TMDB/StashDB, and export library folders."""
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

    tmdb = (
        TmdbClient(config.tmdb_api_key, http_get_bytes=http_get_bytes)
        if (config.tmdb_api_key or "").strip()
        else None
    )
    stashdb = (
        StashDbClient(config.stashdb_api_key, http_post_bytes=http_post_bytes)
        if (config.stashdb_api_key or "").strip()
        else None
    )

    items, item_errors = build_vod_items(channels, tmdb=tmdb, stashdb=stashdb)
    errors.extend(item_errors)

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
    iptv_channels: List[IptvLiveChannel],
    vod_counts: Dict[str, int],
    library_scanned: bool,
    errors: List[str],
    config: SyncConfig,
    m3u_out_path: str,
    epg_out_path: str,
) -> str:
    """Combined sync report: sports match report plus IPTV and VOD sections."""
    if sports_result is not None:
        text = build_match_report(sports_result, tz_name=config.display_timezone)
    else:
        text = "=== IPTV Suite — Sync Report ===\n(no sports sync configured)\n"

    lines = [
        "",
        "--- IPTV Live TV Channels ---",
        f"  Channels: {len(iptv_channels)}",
    ]
    epg_matched = sum(1 for ch in iptv_channels if ch.programmes)
    lines.append(f"  With EPG Data: {epg_matched}")
    for ch in iptv_channels[:50]:
        lines.append(f"  - {ch.name} (id: {ch.channel_id})")
    if len(iptv_channels) > 50:
        lines.append(f"  ... and {len(iptv_channels) - 50} more")

    lines.append("")
    lines.append("--- VOD Library Export ---")
    if vod_counts:
        lines.append(
            f"  Movies: {vod_counts.get('movie', 0)} | Shows: {vod_counts.get('show', 0)} "
            f"| Adult: {vod_counts.get('adult', 0)}"
        )
        lines.append(f"  Library Folder: {(config.vod_library_dir or '').strip() or 'addon_data/vod'}")
        lines.append(f"  Library Scan Triggered: {'yes' if library_scanned else 'no'}")
    else:
        lines.append("  (no VOD export configured or no items found)")

    if errors:
        lines.append("")
        lines.append("--- Non-fatal Errors ---")
        for err in errors:
            lines.append(f"  {err}")

    lines.append("")
    lines.append(f"Combined M3U8 Output: {m3u_out_path}")
    lines.append(f"Combined XMLTV EPG:   {epg_out_path}")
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
) -> FullSyncResult:
    """Execute the combined sync across all configured sources and write all outputs.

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

    if not any_source_configured(config):
        raise ValueError(
            "No sources configured. Set up a TheSportsDB API key + sports playlist, "
            "an IPTV live TV playlist, and/or a VOD playlist in settings."
        )

    errors: List[str] = []

    # 1. Sports PVR pipeline (legacy run_sync writes its own outputs; we recompose below)
    sports_result: Optional[SyncResult] = None
    sports_matched = []
    if is_sports_configured(config):
        sports_result = run_sync(
            config,
            http_get_bytes=http_get_bytes,
            now_utc=now_utc,
            bypass_health_cache=bypass_health_cache,
            addon_id=addon_id,
        )
        sports_matched = sports_result.matched_channels

    # 2. IPTV live TV channels with cleaned names + XMLTV EPG
    iptv_channels: List[IptvLiveChannel] = []
    if is_iptv_configured(config):
        try:
            from .iptv_live import build_iptv_live_channels

            iptv_channels = build_iptv_live_channels(
                config, http_get_bytes=http_get_bytes
            )
        except Exception as exc:
            errors.append(f"IPTV live TV: {exc}")

    # 3. VOD playlist -> metadata -> Kodi library folders
    vod_counts: Dict[str, int] = {}
    library_scanned = False
    if include_vod and is_vod_configured(config):
        try:
            vod_counts, library_scanned = _run_vod_export(
                config,
                http_get_bytes=http_get_bytes,
                http_post_bytes=http_post_bytes,
                scan_callback=scan_callback,
                errors=errors,
            )
        except Exception as exc:
            errors.append(f"VOD: {exc}")

    # 4. Compose combined PVR outputs (channels.m3u8 + epg.xml)
    m3u_out_path = os.path.join(output_dir, M3U_OUT_FILENAME)
    epg_out_path = os.path.join(output_dir, EPG_OUT_FILENAME)
    atomic_write_text(
        m3u_out_path,
        build_combined_m3u8(
            sports_matched,
            iptv_channels,
            epg_url=epg_out_path,
            stream_mode=config.stream_mode,
            addon_id=addon_id,
        ),
    )
    atomic_write_text(
        epg_out_path,
        build_combined_xmltv(
            sports_matched, iptv_channels, now_utc=now, tz_name=config.display_timezone
        ),
    )

    # 5. Persist combined IPTV Manager + playback proxy snapshot
    cache_obj = {
        "synced_at_ts": time.time(),
        "synced_at_iso": now.isoformat(),
        "channels": build_combined_iptv_manager_channels(
            sports_matched, iptv_channels, stream_mode=config.stream_mode, addon_id=addon_id
        ),
        "epg": build_combined_iptv_manager_epg(
            sports_matched, iptv_channels, now_utc=now, tz_name=config.display_timezone
        ),
        "stream_map": build_combined_stream_map(sports_matched, iptv_channels),
    }
    atomic_write_text(
        os.path.join(addon_data_dir, CACHE_FILENAME),
        json.dumps(cache_obj, ensure_ascii=False),
    )

    # 6. Combined report
    report_path = os.path.join(addon_data_dir, REPORT_FILENAME)
    atomic_write_text(
        report_path,
        _build_full_report(
            sports_result,
            iptv_channels,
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
