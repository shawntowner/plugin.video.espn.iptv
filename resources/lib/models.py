"""Data models for SportsDB Live Sports PVR."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, List, Optional


@dataclass
class BroadcastInfo:
    """A single broadcast outlet listed for a sporting event."""

    name: str
    market: str = "national"  # national, home, away, international, fallback
    media_type: str = "TV"  # TV, Web, Subscription

    @property
    def priority(self) -> int:
        order = {
            "national": 0,
            "home": 1,
            "away": 2,
            "international": 3,
            "fallback": 4,
        }
        return order.get(self.market.lower(), 3)


@dataclass
class IPTVChannel:
    """A channel parsed from the user's M3U/M3U8 playlist."""

    name: str
    url: str
    tvg_id: str = ""
    tvg_name: str = ""
    tvg_logo: str = ""
    group_title: str = ""
    chno: str = ""
    kodi_props: Dict[str, str] = field(default_factory=dict)
    vlc_opts: Dict[str, str] = field(default_factory=dict)
    raw_attrs: Dict[str, str] = field(default_factory=dict)
    # Precomputed normalized fields populated by matcher/parser
    clean_name: str = ""
    region_tag: str = ""
    quality_score: int = 0


@dataclass
class SportEvent:
    """A single sporting event or race/tournament session scheduled for today."""

    event_id: str
    league_key: str
    league_name: str
    sport: str
    name: str
    short_name: str
    start_utc: datetime
    end_utc: datetime
    status: str = "scheduled"  # scheduled, in_progress, final, postponed
    status_detail: str = ""
    venue: str = ""
    home_team: str = ""
    away_team: str = ""
    home_short: str = ""
    away_short: str = ""
    home_abbr: str = ""
    away_abbr: str = ""
    home_score: str = ""
    away_score: str = ""
    broadcasts: List[BroadcastInfo] = field(default_factory=list)
    logo_url: str = ""
    session_name: str = ""
    description: str = ""

    @property
    def broadcast_names(self) -> List[str]:
        seen = set()
        result = []
        for b in sorted(self.broadcasts, key=lambda x: x.priority):
            key = b.name.strip().lower()
            if key and key not in seen:
                seen.add(key)
                result.append(b.name.strip())
        return result


@dataclass
class MatchedEventChannel:
    """A sporting event paired with a concrete IPTV channel ready for PVR output."""

    channel_id: str
    channel_number: int
    display_name: str
    group_name: str
    event: SportEvent
    iptv_channel: IPTVChannel
    matched_broadcast: str = ""
    match_score: float = 0.0
    match_reason: str = ""
    feed_index: int = 1


@dataclass
class SyncConfig:
    """Runtime configuration extracted from Kodi settings or CLI overrides."""

    sportsdb_api_key: str = ""
    m3u_source_type: int = 0  # 0=URL, 1=Local file
    m3u_url: str = ""
    m3u_file: str = ""
    m3u_user_agent: str = "Mozilla/5.0 (Kodi SportsDB Live Sports PVR)"
    m3u_include_groups: List[str] = field(default_factory=list)
    m3u_exclude_groups: List[str] = field(
        default_factory=lambda: ["VOD", "Movies", "Series", "XXX", "Adult", "24/7"]
    )
    m3u_cache_minutes: int = 60

    enabled_leagues: List[str] = field(default_factory=list)

    preferred_regions: List[str] = field(default_factory=lambda: ["US", "CA", "UK"])
    prefer_direct_event_channels: bool = True
    max_feeds_per_event: int = 1
    include_finished_hours: int = 2
    lookahead_days: int = 0
    channel_start_number: int = 900
    group_mode: int = 1  # 0=Single "Live Sports", 1=By League
    channel_name_format: int = 0  # 0=LEAGUE: Matchup (Net), 1=Matchup (Net), 2=LEAGUE: Matchup
    stream_mode: int = 0  # 0=Direct URL, 1=plugin:// proxy

    iptv_manager_enabled: bool = True
    iptvsimple_auto_config: bool = True
    output_dir: str = ""
    addon_data_dir: str = ""
    notify_on_refresh: bool = True


@dataclass
class SyncResult:
    """Outcome summary of a sync run."""

    synced_at_utc: datetime
    total_m3u_channels: int
    total_events: int
    matched_channels: List[MatchedEventChannel]
    unmatched_events: List[SportEvent]
    league_errors: Dict[str, str] = field(default_factory=dict)
    m3u_output_path: Optional[str] = None
    epg_output_path: Optional[str] = None
    report_path: Optional[str] = None
