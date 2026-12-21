"""Data models for SportsDB Live Sports PVR."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, List, Optional

from .formatting import format_event_matchup


@dataclass
class ChannelHealth:
    """Measured liveness, latency, and stream quality for an IPTV stream URL."""

    url: str
    alive: bool
    status_code: int = 0
    latency_ms: float = 0.0
    stream_type: str = ""  # hls, mpegts, dash, video, passthrough, invalid, error
    resolution_height: int = 0  # e.g. 2160, 1080, 720, 480 (from HLS when available)
    fps: float = 0.0
    bandwidth_kbps: int = 0
    health_score: float = 0.0  # 0..100
    error: str = ""
    checked_at: float = 0.0

    def summary(self) -> str:
        """Compact human-readable health summary for reports and EPG info."""
        if not self.alive:
            return f"FAIL ({self.error or f'HTTP {self.status_code}' if self.status_code else 'unreachable'})"
        parts = ["OK"]
        if self.latency_ms > 0:
            parts.append(f"{int(round(self.latency_ms))}ms")
        if self.stream_type:
            parts.append(self.stream_type.upper())
        if self.resolution_height > 0:
            parts.append(f"{self.resolution_height}p")
        if self.fps >= 45:
            parts.append(f"{int(round(self.fps))}fps")
        return " ".join(parts)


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
    home_logo_url: str = ""
    away_logo_url: str = ""
    thumb_url: str = ""
    home_team_id: str = ""
    away_team_id: str = ""
    session_name: str = ""
    description: str = ""

    @property
    def matchup_title(self) -> str:
        """Return 'Team vs Team' for team matchups or event name for non-team events."""
        return format_event_matchup(
            self.home_team,
            self.away_team,
            self.league_key,
            self.name or self.short_name or f"{self.league_name} Event",
        )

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
    thumbnail_url: str = ""
    health: Optional[ChannelHealth] = None
    health_note: str = ""
    # All groups for outputs that support multi-group channels. Kept separate
    # from group_name for compatibility with the original single-group field.
    group_names: List[str] = field(default_factory=list)


@dataclass
class VodMetadata:
    """Normalized metadata for one VOD item, from TMDB (movies) or StashDB (adult)."""

    title: str = ""
    overview: str = ""
    year: str = ""
    poster_url: str = ""
    fanart_url: str = ""
    genres: List[str] = field(default_factory=list)
    studio: str = ""
    external_id: str = ""
    media_type: str = ""  # movie, tv, adult
    # StashDB-specific fields
    date: str = ""
    performers: List[str] = field(default_factory=list)


@dataclass
class VodItem:
    """A single VOD playlist entry, classified and optionally enriched with metadata."""

    name: str
    url: str
    group_title: str = ""
    tvg_logo: str = ""
    category: str = "movie"  # movie or adult; show entries are skipped
    metadata: Optional[VodMetadata] = None
    season: int = 0
    episode: int = 0
    episode_title: str = ""

    @property
    def display_title(self) -> str:
        return (self.metadata.title if self.metadata and self.metadata.title else "") or self.name


@dataclass
class IptvProgram:
    """One XMLTV programme entry for a live IPTV channel."""

    channel_id: str = ""
    start: str = ""
    stop: str = ""
    title: str = ""
    sub_title: str = ""
    desc: str = ""
    categories: List[str] = field(default_factory=list)
    icon: str = ""


@dataclass
class IptvLiveChannel:
    """A live IPTV playlist channel with a cleaned display name and matched EPG data."""

    channel_id: str
    name: str
    url: str
    original_name: str = ""
    tvg_logo: str = ""
    group_title: str = ""
    chno: str = ""
    kodi_props: Dict[str, str] = field(default_factory=dict)
    vlc_opts: Dict[str, str] = field(default_factory=dict)
    programmes: List[IptvProgram] = field(default_factory=list)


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

    # Deprecated legacy IPTV live-TV settings; retained for config compatibility.
    # The sync pipeline no longer processes this separate source.
    iptv_enabled: bool = False
    iptv_source_type: int = 0  # 0=URL, 1=Local file
    iptv_url: str = ""
    iptv_file: str = ""
    iptv_clean_names: bool = True
    iptv_epg_source_type: int = 0  # 0=None, 1=Local file, 2=Remote URL
    iptv_epg_location: str = ""

    # VOD source, metadata providers, and Kodi library export
    vod_enabled: bool = False
    vod_source_type: int = 0  # 0=URL, 1=Local file
    vod_url: str = ""
    vod_file: str = ""
    tmdb_api_key: str = ""
    stashdb_api_key: str = ""
    vod_library_dir: str = ""  # special:// or absolute path; default <addon_data>/vod
    vod_auto_scan: bool = True

    enabled_leagues: List[str] = field(default_factory=list)

    preferred_regions: List[str] = field(default_factory=lambda: ["US", "CA", "UK"])
    prefer_direct_event_channels: bool = True
    max_feeds_per_event: int = 1
    # Deprecated: retained so older integrations can still construct SyncConfig.
    include_finished_hours: int = 2
    lookahead_days: int = 0
    channel_start_number: int = 900
    # 0=Single "Live Sports", 1=Legacy prefixed league groups,
    # 2=Live Sports + individual league groups (default).
    group_mode: int = 2
    # 0=Detailed (Team vs Team at Time on Date at Location)
    # 1=LEAGUE: Matchup (Net), 2=Matchup (Net), 3=LEAGUE: Matchup
    channel_name_format: int = 0
    stream_mode: int = 0  # 0=Direct URL, 1=plugin:// proxy
    display_timezone: str = ""  # "" = local system timezone, "UTC", or IANA zone name

    generate_matchup_thumbnails: bool = True
    health_check_enabled: bool = True
    health_check_timeout: int = 5
    health_check_max_candidates: int = 5
    health_check_skip_unhealthy: bool = False
    health_check_cache_minutes: int = 10

    iptv_manager_enabled: bool = True
    iptvsimple_auto_config: bool = True
    output_dir: str = ""
    addon_data_dir: str = ""
    addon_profile_uri: str = ""
    notify_on_refresh: bool = True
    # New retention setting; include_finished_hours above is deprecated.
    finished_event_retention_minutes: int = 90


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
    health_checked_count: int = 0
    health_healthy_count: int = 0
    health_promoted_count: int = 0
    thumbnails_generated_count: int = 0


@dataclass
class FullSyncResult:
    """Outcome of the sports + metadata-matched VOD sync."""

    synced_at_utc: datetime
    sports_result: Optional[SyncResult] = None
    iptv_channels: List[IptvLiveChannel] = field(default_factory=list)
    vod_counts: Dict[str, int] = field(default_factory=dict)  # movie/adult counts exported
    errors: List[str] = field(default_factory=list)  # non-fatal per-source errors (IPTV/VOD)
    m3u_output_path: Optional[str] = None
    epg_output_path: Optional[str] = None
    report_path: Optional[str] = None
    library_scanned: bool = False
