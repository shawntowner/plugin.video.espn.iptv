"""End-to-end sync orchestrator tying M3U parsing, TheSportsDB v2 schedules, matching, and PVR output."""

import json
import os
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional

from .sportsdb_client import ScheduleClient
from .generators import (
    ADDON_ID,
    atomic_write_text,
    build_iptv_manager_channels,
    build_iptv_manager_epg,
    build_m3u8,
    build_match_report,
    build_xmltv,
)
from .leagues import DEFAULT_LEAGUE_KEYS
from .m3u_parser import load_m3u_text, parse_m3u_content
from .matcher import EventMatcher, load_custom_aliases
from .models import SyncConfig, SyncResult

CACHE_FILENAME = "iptv_manager_cache.json"
M3U_OUT_FILENAME = "channels.m3u8"
EPG_OUT_FILENAME = "epg.xml"
REPORT_FILENAME = "match_report.txt"
SOURCE_CACHE_FILENAME = "source_playlist_cache.m3u8"


def resolve_output_dir(config: SyncConfig) -> str:
    """Return directory where channels.m3u8 and epg.xml are written."""
    out = (config.output_dir or "").strip()
    if out:
        return out
    return config.addon_data_dir or "."


def resolve_target_dates(
    lookahead_days: int = 0,
    now_utc: Optional[datetime] = None,
) -> List[date]:
    """Compute list of calendar dates to query (today + lookahead_days)."""
    if now_utc is not None:
        base_day = now_utc.date()
    else:
        # Use local calendar date so late-evening US games remain on "today"
        base_day = datetime.now().date()
    days = max(0, min(int(lookahead_days), 7))
    return [base_day + timedelta(days=offset) for offset in range(days + 1)]


def run_sync(
    config: SyncConfig,
    schedule_client: Optional[ScheduleClient] = None,
    m3u_text_override: Optional[str] = None,
    http_get_bytes: Optional[Callable[[str, Dict[str, str]], bytes]] = None,
    now_utc: Optional[datetime] = None,
    addon_id: str = ADDON_ID,
) -> SyncResult:
    """Execute full sync pipeline and write M3U8, XMLTV EPG, IPTV Manager cache, and report."""
    now = now_utc or datetime.now(timezone.utc)
    addon_data_dir = config.addon_data_dir or "."
    output_dir = resolve_output_dir(config)
    os.makedirs(addon_data_dir, exist_ok=True)
    os.makedirs(output_dir, exist_ok=True)

    # 1. Load & parse IPTV M3U playlist
    if m3u_text_override is not None:
        m3u_text = m3u_text_override
    else:
        source_cache_path = os.path.join(addon_data_dir, SOURCE_CACHE_FILENAME)
        m3u_text = load_m3u_text(
            source_type=config.m3u_source_type,
            m3u_url=config.m3u_url,
            m3u_file=config.m3u_file,
            user_agent=config.m3u_user_agent,
            cache_path=source_cache_path,
            cache_minutes=config.m3u_cache_minutes,
            http_get_bytes=http_get_bytes,
        )

    iptv_channels = parse_m3u_content(
        m3u_text,
        include_groups=config.m3u_include_groups,
        exclude_groups=config.m3u_exclude_groups,
    )

    # 2. Fetch today's (and lookahead) events from TheSportsDB v2 API
    leagues = config.enabled_leagues or list(DEFAULT_LEAGUE_KEYS)
    target_dates = resolve_target_dates(config.lookahead_days, now_utc=now_utc)
    client = schedule_client or ScheduleClient(
        api_key=config.sportsdb_api_key,
        preferred_regions=config.preferred_regions,
    )
    events, league_errors = client.fetch_all(leagues, target_dates)

    # 3. Match events against IPTV channels
    custom_aliases = load_custom_aliases(addon_data_dir)
    matcher = EventMatcher(iptv_channels, config, custom_aliases=custom_aliases)
    matched, unmatched = matcher.match_all(events, now_utc=now)

    # 4. Generate & write M3U8 and XMLTV EPG atomically
    m3u_out_path = os.path.join(output_dir, M3U_OUT_FILENAME)
    epg_out_path = os.path.join(output_dir, EPG_OUT_FILENAME)
    report_path = os.path.join(addon_data_dir, REPORT_FILENAME)
    cache_path = os.path.join(addon_data_dir, CACHE_FILENAME)

    m3u_content = build_m3u8(
        matched,
        epg_url=epg_out_path,
        stream_mode=config.stream_mode,
        addon_id=addon_id,
    )
    xmltv_content = build_xmltv(matched, now_utc=now)
    atomic_write_text(m3u_out_path, m3u_content)
    atomic_write_text(epg_out_path, xmltv_content)

    # 5. Persist IPTV Manager & playback proxy snapshot
    iptv_channels_payload = build_iptv_manager_channels(
        matched, stream_mode=config.stream_mode, addon_id=addon_id
    )
    iptv_epg_payload = build_iptv_manager_epg(matched, now_utc=now)
    stream_map: Dict[str, Dict[str, Any]] = {}
    for mc in matched:
        stream_map[mc.channel_id] = {
            "url": mc.iptv_channel.url,
            "name": mc.display_name,
            "logo": mc.event.logo_url or mc.iptv_channel.tvg_logo,
            "kodi_props": mc.iptv_channel.kodi_props,
            "vlc_opts": mc.iptv_channel.vlc_opts,
        }

    cache_obj = {
        "synced_at_ts": time.time(),
        "synced_at_iso": now.isoformat(),
        "channels": iptv_channels_payload,
        "epg": iptv_epg_payload,
        "stream_map": stream_map,
    }
    atomic_write_text(cache_path, json.dumps(cache_obj, ensure_ascii=False))

    result = SyncResult(
        synced_at_utc=now,
        total_m3u_channels=len(iptv_channels),
        total_events=len(events),
        matched_channels=matched,
        unmatched_events=unmatched,
        league_errors=league_errors,
        m3u_output_path=m3u_out_path,
        epg_output_path=epg_out_path,
        report_path=report_path,
    )
    atomic_write_text(report_path, build_match_report(result))
    return result


def load_iptv_cache(
    config: SyncConfig,
    max_age_seconds: int = 300,
    refresh_if_stale: bool = True,
) -> Dict[str, Any]:
    """Load cached IPTV Manager payloads, triggering a fresh sync when stale or missing."""
    cache_path = os.path.join(config.addon_data_dir or ".", CACHE_FILENAME)
    if os.path.isfile(cache_path):
        try:
            with open(cache_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            ts = float(data.get("synced_at_ts") or 0)
            if not refresh_if_stale or (time.time() - ts <= max_age_seconds):
                return data
        except (OSError, ValueError):
            pass

    if refresh_if_stale and is_source_configured(config) and is_api_key_configured(config):
        run_sync(config)
        if os.path.isfile(cache_path):
            with open(cache_path, "r", encoding="utf-8") as f:
                return json.load(f)

    return {
        "channels": {"version": 1, "streams": []},
        "epg": {"version": 1, "epg": {}},
        "stream_map": {},
    }


def is_source_configured(config: SyncConfig) -> bool:
    """Return True if an M3U URL or local file path has been configured."""
    if config.m3u_source_type == 1:
        return bool((config.m3u_file or "").strip())
    return bool((config.m3u_url or "").strip())


def is_api_key_configured(config: SyncConfig) -> bool:
    """Return True if a TheSportsDB v2 API key has been configured."""
    return bool((config.sportsdb_api_key or "").strip())
