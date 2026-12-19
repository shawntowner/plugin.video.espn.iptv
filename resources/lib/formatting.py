"""Formatting helpers for channel listings, matchups, dates, times, and locations."""

from datetime import datetime, timezone, tzinfo
from typing import Optional, Tuple

try:
    from zoneinfo import ZoneInfo
except ImportError:  # Python < 3.9 fallback
    ZoneInfo = None  # type: ignore

US_AWAY_AT_HOME_LEAGUES = frozenset(
    {"nfl", "nba", "wnba", "mlb", "nhl", "ncaaf", "ncaab", "ncaaw"}
)


def _resolve_tzinfo(tz_name: str = "") -> Optional[tzinfo]:
    """Resolve an optional timezone name into a tzinfo (None = local system timezone)."""
    cleaned = (tz_name or "").strip()
    if not cleaned or cleaned.lower() == "local":
        return None
    if cleaned.upper() in ("UTC", "GMT", "Z"):
        return timezone.utc
    if ZoneInfo is not None:
        try:
            return ZoneInfo(cleaned)
        except Exception:
            return None
    return None


def _short_tz_name(dt: datetime) -> str:
    """Return a compact timezone label (e.g. 'EST', 'UTC') even on Windows."""
    raw = (dt.tzname() or "").strip()
    if not raw:
        return ""
    if len(raw) <= 5 and " " not in raw:
        return raw
    if raw.upper().startswith(("UTC", "GMT")):
        return raw
    words = [w for w in raw.split() if w and w[0].isalpha()]
    if 2 <= len(words) <= 5:
        abbr = "".join(w[0].upper() for w in words)
        if 2 <= len(abbr) <= 5:
            return abbr
    return raw[:5]


def to_display_datetime(dt: datetime, tz_name: str = "") -> datetime:
    """Convert an event datetime into the target display timezone (default: local)."""
    utc_dt = dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    target_tz = _resolve_tzinfo(tz_name)
    if target_tz is not None:
        return utc_dt.astimezone(target_tz)
    return utc_dt.astimezone()


def format_event_time_and_date(dt: datetime, tz_name: str = "") -> Tuple[str, str]:
    """Return (time_str, date_str) such as ('7:30 PM EST', 'Dec 19, 2026')."""
    local_dt = to_display_datetime(dt, tz_name=tz_name)
    hour_12 = local_dt.hour % 12 or 12
    ampm = "AM" if local_dt.hour < 12 else "PM"
    tz_label = _short_tz_name(local_dt)
    time_str = f"{hour_12}:{local_dt.minute:02d} {ampm}"
    if tz_label:
        time_str = f"{time_str} {tz_label}"
    date_str = f"{local_dt.strftime('%b')} {local_dt.day}, {local_dt.year}"
    return time_str, date_str


def format_event_datetime(dt: datetime, tz_name: str = "") -> str:
    """Return a concise human-readable time and date phrase: '7:30 PM EST on Dec 19, 2026'."""
    time_str, date_str = format_event_time_and_date(dt, tz_name=tz_name)
    return f"{time_str} on {date_str}"


def format_event_matchup(
    home_team: str,
    away_team: str,
    league_key: str,
    fallback_name: str,
) -> str:
    """Return 'Team vs Team' for team sports or the event name for non-team sports."""
    home = (home_team or "").strip()
    away = (away_team or "").strip()
    if home and away:
        if (league_key or "").lower() in US_AWAY_AT_HOME_LEAGUES:
            return f"{away} vs {home}"
        return f"{home} vs {away}"
    return (fallback_name or "").strip()


def format_event_listing(
    home_team: str,
    away_team: str,
    league_key: str,
    event_name: str,
    start_utc: datetime,
    venue: str = "",
    tz_name: str = "",
) -> str:
    """Format 'Team vs Team (or event name) at Time on Date at Location'."""
    title = format_event_matchup(home_team, away_team, league_key, event_name)
    time_str, date_str = format_event_time_and_date(start_utc, tz_name=tz_name)
    listing = f"{title} at {time_str} on {date_str}"
    loc = (venue or "").strip()
    if loc:
        listing = f"{listing} at {loc}"
    return listing


def ordered_team_logos(
    home_logo_url: str,
    away_logo_url: str,
    league_key: str,
) -> Tuple[str, str]:
    """Return (left_logo_url, right_logo_url) matching the left-to-right Team vs Team order."""
    home = (home_logo_url or "").strip()
    away = (away_logo_url or "").strip()
    if (league_key or "").lower() in US_AWAY_AT_HOME_LEAGUES:
        return away, home
    return home, away
