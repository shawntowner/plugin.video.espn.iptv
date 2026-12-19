"""Client for TheSportsDB v2 API (schedules, TV broadcast listings, and live scores)."""

import concurrent.futures
import gzip
import json
import re
import threading
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from .leagues import LEAGUES_BY_KEY, LeagueConfig
from .models import BroadcastInfo, SportEvent

SPORTSDB_V2_BASE = "https://www.thesportsdb.com/api/v2/json"

DEFAULT_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Kodi SportsDB Live Sports PVR/2.0)",
    "Accept": "application/json",
    "Accept-Encoding": "gzip",
}

_COUNTRY_TO_REGION = {
    "united states": "US",
    "usa": "US",
    "us": "US",
    "united kingdom": "UK",
    "uk": "UK",
    "great britain": "UK",
    "england": "UK",
    "scotland": "UK",
    "wales": "UK",
    "northern ireland": "UK",
    "canada": "CA",
    "ca": "CA",
    "germany": "DE",
    "de": "DE",
    "australia": "AU",
    "au": "AU",
    "ireland": "IE",
    "ie": "IE",
    "france": "FR",
    "spain": "ES",
    "italy": "IT",
    "mexico": "MX",
    "brazil": "BR",
    "netherlands": "NL",
    "new zealand": "NZ",
    "worldwide": "",
    "international": "",
}

_POSTPONED_STATUSES = {
    "POST",
    "PST",
    "CANC",
    "CANCELLED",
    "CANCELED",
    "POSTPONED",
    "ABD",
    "ABANDONED",
    "SUSP",
    "SUSPENDED",
    "AWD",
}

_FINAL_STATUSES = {
    "FT",
    "AOT",
    "AET",
    "AP",
    "PEN",
    "FINAL",
    "MATCH FINISHED",
    "FINISHED",
    "ENDED",
    "COMPLETE",
    "COMPLETED",
    "F",
    "F/OT",
    "F/SO",
}

_NOT_STARTED_STATUSES = {
    "",
    "NS",
    "NOT STARTED",
    "TBD",
    "TIME TO BE DEFINED",
    "SCHEDULED",
    "PRE",
    "UPCOMING",
}

_US_AWAY_AT_HOME_LEAGUES = {"nfl", "nba", "wnba", "mlb", "nhl", "ncaaf", "ncaab", "ncaaw"}

_SOCCER_PREFIXES = {"fc", "sc", "cf", "ac", "afc", "sv", "vfb", "vfl", "rb", "tsg", "fsv"}


def parse_iso_utc(value: str) -> Optional[datetime]:
    """Parse ISO-8601 or space-delimited UTC timestamps into aware UTC datetimes."""
    if not value:
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        dt = None
        for fmt in (
            "%Y-%m-%dT%H:%M:%S%z",
            "%Y-%m-%dT%H:%M%z",
            "%Y-%m-%d %H:%M:%S%z",
            "%Y-%m-%d %H:%M:%S",
            "%Y-%m-%d %H:%M",
            "%Y-%m-%d",
        ):
            try:
                dt = datetime.strptime(text, fmt)
                break
            except ValueError:
                dt = None
        if dt is None:
            return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def parse_sportsdb_datetime(event_obj: Dict[str, Any]) -> Optional[datetime]:
    """Extract an aware UTC start datetime from a TheSportsDB v2 event object."""
    ts = (event_obj.get("strTimestamp") or "").strip()
    if ts:
        parsed = parse_iso_utc(ts)
        if parsed is not None:
            return parsed

    date_str = (event_obj.get("dateEvent") or event_obj.get("dateEventLocal") or "").strip()
    if not date_str:
        return None

    time_str = (event_obj.get("strTime") or event_obj.get("strTimeLocal") or "").strip()
    if time_str:
        # Strip trailing timezone text like "GMT" or "UTC" if present
        cleaned_time = re.sub(r"\s*(?:UTC|GMT)$", "", time_str, flags=re.IGNORECASE).strip()
        if re.match(r"^\d{2}:\d{2}$", cleaned_time):
            cleaned_time = f"{cleaned_time}:00"
        combined = f"{date_str}T{cleaned_time}"
        parsed = parse_iso_utc(combined)
        if parsed is not None:
            return parsed

    return parse_iso_utc(date_str)


def parse_event_date(value: str) -> Optional[date]:
    """Parse a YYYY-MM-DD calendar date string."""
    text = (value or "").strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def default_http_get_json(
    url: str,
    headers: Optional[Dict[str, str]] = None,
    timeout: int = 15,
) -> Any:
    """Fetch JSON over HTTP(S) using Python stdlib urllib with custom headers."""
    req_headers = dict(DEFAULT_HEADERS)
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, headers=req_headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
        encoding = (resp.headers.get("Content-Encoding") or "").lower()
        if encoding == "gzip" or raw[:2] == b"\x1f\x8b":
            raw = gzip.decompress(raw)
        return json.loads(raw.decode("utf-8"))


def _extract_v2_list(payload: Any, preferred_keys: Sequence[str]) -> List[Dict[str, Any]]:
    """Extract a list of dicts from a TheSportsDB v2 response regardless of wrapper key."""
    if isinstance(payload, list):
        return [x for x in payload if isinstance(x, dict)]
    if not isinstance(payload, dict):
        return []
    for key in preferred_keys:
        val = payload.get(key)
        if isinstance(val, list):
            return [x for x in val if isinstance(x, dict)]
    for val in payload.values():
        if isinstance(val, list):
            return [x for x in val if isinstance(x, dict)]
    return []


def _map_status(event_obj: Dict[str, Any]) -> Tuple[str, str]:
    """Map TheSportsDB strStatus / strProgress fields to internal event status."""
    raw_status = str(event_obj.get("strStatus") or "").strip()
    progress = str(event_obj.get("strProgress") or "").strip()
    upper = raw_status.upper()

    detail = progress or raw_status

    if upper in _POSTPONED_STATUSES or any(
        tok in upper for tok in ("POSTPON", "CANCEL", "ABANDON", "SUSPEND")
    ):
        return "postponed", detail or "Postponed"

    if upper in _FINAL_STATUSES or upper.startswith("FT") or "FINISHED" in upper or "FINAL" in upper:
        return "final", detail or "Final"

    if upper in _NOT_STARTED_STATUSES:
        if progress and progress.upper() not in _NOT_STARTED_STATUSES:
            return "in_progress", progress
        return "scheduled", raw_status

    # Any other non-empty status (e.g., 1H, 2H, HT, Q1-Q4, P1-P3, OT, In Progress, Live, 45')
    return "in_progress", detail


def _country_to_region(country: str) -> str:
    cleaned = (country or "").strip().lower()
    return _COUNTRY_TO_REGION.get(cleaned, "")


def _split_tv_stations(value: str) -> List[str]:
    if not value:
        return []
    parts = re.split(r"[,;/|]+", value)
    return [p.strip() for p in parts if p.strip() and p.strip().lower() not in ("null", "none", "tbd")]


def _extract_broadcasts(
    event_obj: Dict[str, Any],
    tv_entries: Optional[List[Dict[str, Any]]] = None,
    fallback_broadcasts: Optional[List[str]] = None,
    preferred_regions: Optional[Sequence[str]] = None,
) -> List[BroadcastInfo]:
    """Combine broadcasts from /filter/tv/day entries, event TV fields, and league fallbacks."""
    found: List[BroadcastInfo] = []
    seen = set()
    pref_set = {r.strip().upper() for r in (preferred_regions or ("US", "CA", "UK")) if r.strip()}

    def _add(name: str, market: str, media_type: str = "TV") -> None:
        cleaned = (name or "").strip()
        if not cleaned:
            return
        key = (cleaned.lower(), market.lower())
        if key not in seen:
            seen.add(key)
            found.append(BroadcastInfo(name=cleaned, market=market, media_type=media_type))

    # 1. TV broadcast entries from /filter/tv/day/{date} (or /lookup/event_tv/{idEvent})
    for entry in tv_entries or []:
        channel_name = (
            entry.get("strChannel")
            or entry.get("strTVStation")
            or entry.get("strTV")
            or ""
        )
        country = entry.get("strCountry") or ""
        region = _country_to_region(country)
        market = "national" if (not region or region in pref_set) else "international"
        for station in _split_tv_stations(str(channel_name)):
            _add(station, market, "TV")

    # 2. Inline TV fields on the event object itself (strTVStation / strTV)
    for field_name in ("strTVStation", "strTV"):
        raw_tv = event_obj.get(field_name)
        if isinstance(raw_tv, str) and raw_tv.strip():
            for station in _split_tv_stations(raw_tv):
                _add(station, "national", "TV")

    # 3. League fallback broadcasts at lowest priority
    for fb in fallback_broadcasts or []:
        _add(fb, "fallback", "TV")

    return found


def _extract_venue(event_obj: Dict[str, Any]) -> str:
    venue = (event_obj.get("strVenue") or "").strip()
    city = (event_obj.get("strCity") or "").strip()
    country = (event_obj.get("strCountry") or "").strip()
    loc = ", ".join(p for p in (city, country) if p)
    if venue and loc:
        return f"{venue} ({loc})"
    return venue or loc


def _extract_logo(event_obj: Dict[str, Any], league: LeagueConfig) -> str:
    for key in (
        "strHomeTeamBadge",
        "strAwayTeamBadge",
        "strLeagueBadge",
        "strSquare",
        "strThumb",
        "strPoster",
    ):
        val = (event_obj.get(key) or "").strip()
        if val:
            return val
    return league.logo_url


def _extract_thumb(event_obj: Dict[str, Any]) -> str:
    for key in ("strThumb", "strSquare", "strPoster"):
        val = (event_obj.get(key) or "").strip()
        if val:
            return val
    return ""


def _derive_short_team_name(team_name: str, sport: str) -> str:
    """Create a concise team label while keeping soccer club names natural."""
    cleaned = (team_name or "").strip()
    if not cleaned:
        return ""
    if sport == "soccer":
        # Strip trailing/leading generic prefixes like FC/SC only if multi-word
        words = cleaned.split()
        if len(words) >= 2 and words[-1].lower() in _SOCCER_PREFIXES:
            return " ".join(words[:-1])
        return cleaned

    words = cleaned.split()
    if len(words) <= 1:
        return cleaned
    # Multi-word nicknames like "Red Sox", "White Sox", "Blue Jays", "Trail Blazers", "Maple Leafs", "Golden Knights", "Blue Jackets", "Red Wings"
    if len(words) >= 3 and " ".join(words[-2:]).lower() in {
        "red sox",
        "white sox",
        "blue jays",
        "trail blazers",
        "maple leafs",
        "golden knights",
        "blue jackets",
        "red wings",
        "tar heels",
        "blue devils",
        "fighting irish",
        "crimson tide",
        "sun devils",
        "golden gophers",
        "scarlet knights",
        "horned frogs",
        "nittany lions",
        "yellow jackets",
        "demon deacons",
    }:
        return " ".join(words[-2:])
    return words[-1]


def _score_str(value: Any) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    return "" if text.lower() in ("null", "none") else text


def _detect_motorsport_session(event_name: str, default_duration_minutes: int) -> Tuple[str, timedelta]:
    lower = (event_name or "").lower()
    if "sprint shootout" in lower or "sprint qualifying" in lower:
        return "Sprint Qualifying", timedelta(minutes=60)
    if "sprint" in lower:
        return "Sprint Race", timedelta(minutes=60)
    if "qualifying" in lower or re.search(r"\bqual\b|\bq[123]\b", lower):
        return "Qualifying", timedelta(minutes=75)
    m_fp = re.search(r"(?:free\s+practice|practice|fp)\s*(\d)?", lower)
    if m_fp:
        num = m_fp.group(1)
        label = f"Practice {num}" if num else "Practice"
        return label, timedelta(minutes=75)
    if "warm up" in lower or "warmup" in lower:
        return "Warm Up", timedelta(minutes=45)
    return "Race", timedelta(minutes=default_duration_minutes)


def _date_window_for_targets(target_dates: Sequence[date]) -> Tuple[datetime, datetime]:
    min_day = min(target_dates)
    max_day = max(target_dates)
    # Allow +/- 6h around target UTC dates so late US evening games stay on "today"
    window_start = datetime.combine(min_day, time(0, 0), tzinfo=timezone.utc) - timedelta(hours=6)
    window_end = datetime.combine(max_day + timedelta(days=1), time(6, 0), tzinfo=timezone.utc)
    return window_start, window_end


def _event_matches_target_dates(
    event_obj: Dict[str, Any],
    start_utc: datetime,
    target_dates: Sequence[date],
) -> bool:
    target_set = set(target_dates)
    window_start, window_end = _date_window_for_targets(target_dates)
    if window_start <= start_utc <= window_end:
        return True
    raw_d = parse_event_date(event_obj.get("dateEvent") or "")
    if raw_d and raw_d in target_set:
        return True
    return False


def parse_sportsdb_team_events(
    raw_events: Sequence[Dict[str, Any]],
    league: LeagueConfig,
    target_dates: List[date],
    tv_by_event_id: Optional[Dict[str, List[Dict[str, Any]]]] = None,
    preferred_regions: Optional[Sequence[str]] = None,
) -> List[SportEvent]:
    """Parse TheSportsDB v2 team sport events into SportEvent instances."""
    events: List[SportEvent] = []
    if not target_dates:
        return events

    duration = timedelta(minutes=league.default_duration_minutes)
    tv_map = tv_by_event_id or {}

    for ev in raw_events:
        ev_id = str(ev.get("idEvent") or "").strip()
        if not ev_id:
            continue

        start_utc = parse_sportsdb_datetime(ev)
        if start_utc is None or not _event_matches_target_dates(ev, start_utc, target_dates):
            continue

        status, status_detail = _map_status(ev)
        if status == "postponed":
            continue

        home_team = (ev.get("strHomeTeam") or "").strip()
        away_team = (ev.get("strAwayTeam") or "").strip()
        home_short = _derive_short_team_name(home_team, league.sport)
        away_short = _derive_short_team_name(away_team, league.sport)
        home_score = _score_str(ev.get("intHomeScore"))
        away_score = _score_str(ev.get("intAwayScore"))

        raw_name = (ev.get("strEvent") or "").strip()
        if league.key in _US_AWAY_AT_HOME_LEAGUES and away_team and home_team:
            name = f"{away_team} at {home_team}"
            short_name = f"{away_short} @ {home_short}"
        elif home_team and away_team:
            name = raw_name or f"{home_team} vs {away_team}"
            short_name = f"{home_short} vs {away_short}"
        else:
            name = raw_name or f"{league.name} Event"
            short_name = name

        broadcasts = _extract_broadcasts(
            ev,
            tv_entries=tv_map.get(ev_id),
            fallback_broadcasts=league.fallback_broadcasts,
            preferred_regions=preferred_regions,
        )
        venue = _extract_venue(ev)
        logo_url = _extract_logo(ev, league)
        home_logo_url = (ev.get("strHomeTeamBadge") or "").strip()
        away_logo_url = (ev.get("strAwayTeamBadge") or "").strip()
        thumb_url = _extract_thumb(ev)
        home_team_id = str(ev.get("idHomeTeam") or "").strip()
        away_team_id = str(ev.get("idAwayTeam") or "").strip()

        desc_en = (ev.get("strDescriptionEN") or "").strip()
        round_num = _score_str(ev.get("intRound"))
        round_txt = f"Round {round_num}" if round_num and round_num != "0" else ""
        desc_parts = [
            p
            for p in (
                round_txt,
                f"Venue: {venue}" if venue else "",
                status_detail,
                desc_en[:180] if desc_en else "",
            )
            if p
        ]

        events.append(
            SportEvent(
                event_id=f"{league.key}_{ev_id}",
                league_key=league.key,
                league_name=league.short_name,
                sport=league.sport,
                name=name,
                short_name=short_name,
                start_utc=start_utc,
                end_utc=start_utc + duration,
                status=status,
                status_detail=status_detail,
                venue=venue,
                home_team=home_team,
                away_team=away_team,
                home_short=home_short,
                away_short=away_short,
                home_score=home_score,
                away_score=away_score,
                broadcasts=broadcasts,
                logo_url=logo_url,
                home_logo_url=home_logo_url,
                away_logo_url=away_logo_url,
                thumb_url=thumb_url,
                home_team_id=home_team_id,
                away_team_id=away_team_id,
                description=" | ".join(desc_parts),
            )
        )

    return events


def parse_sportsdb_golf_events(
    raw_events: Sequence[Dict[str, Any]],
    league: LeagueConfig,
    target_dates: List[date],
    tv_by_event_id: Optional[Dict[str, List[Dict[str, Any]]]] = None,
    preferred_regions: Optional[Sequence[str]] = None,
) -> List[SportEvent]:
    """Parse TheSportsDB v2 golf tournaments active on the requested dates."""
    events: List[SportEvent] = []
    if not target_dates:
        return events

    target_set = set(target_dates)
    duration = timedelta(minutes=league.default_duration_minutes)
    tv_map = tv_by_event_id or {}

    for ev in raw_events:
        ev_id = str(ev.get("idEvent") or "").strip()
        if not ev_id:
            continue

        start_dt = parse_sportsdb_datetime(ev)
        start_d = parse_event_date(ev.get("dateEvent") or "") or (
            start_dt.date() if start_dt else None
        )
        if start_d is None:
            continue

        end_d = parse_event_date(ev.get("dateEventEnd") or "")
        if end_d is None:
            # Standard 4-day golf tournament span (Thu-Sun) unless already marked final
            end_d = start_d + timedelta(days=3)

        status, status_detail = _map_status(ev)
        if status == "postponed":
            continue

        matching_dates = [d for d in sorted(target_set) if start_d <= d <= end_d]
        if not matching_dates:
            continue

        t_name = (ev.get("strEvent") or f"{league.name} Tournament").strip()
        broadcasts = _extract_broadcasts(
            ev,
            tv_entries=tv_map.get(ev_id),
            fallback_broadcasts=league.fallback_broadcasts,
            preferred_regions=preferred_regions,
        )
        venue = _extract_venue(ev)
        logo_url = _extract_logo(ev, league)
        thumb_url = _extract_thumb(ev)

        for day in matching_dates:
            round_num = (day - start_d).days + 1
            session_label = f"Round {round_num}"
            session_start = datetime.combine(day, time(15, 0), tzinfo=timezone.utc)
            if day == start_d and start_dt and start_dt.hour >= 10:
                session_start = start_dt
            session_end = session_start + duration

            events.append(
                SportEvent(
                    event_id=f"{league.key}_{ev_id}_{day.strftime('%Y%m%d')}",
                    league_key=league.key,
                    league_name=league.short_name,
                    sport=league.sport,
                    name=f"{t_name} - {session_label}",
                    short_name=f"{t_name} ({session_label})",
                    start_utc=session_start,
                    end_utc=session_end,
                    status=status,
                    status_detail=status_detail or session_label,
                    venue=venue,
                    broadcasts=broadcasts,
                    logo_url=logo_url,
                    thumb_url=thumb_url,
                    session_name=session_label,
                    description=f"{league.name}: {t_name} ({session_label})"
                    + (f" at {venue}" if venue else ""),
                )
            )

    return events


def parse_sportsdb_motorsport_events(
    raw_events: Sequence[Dict[str, Any]],
    league: LeagueConfig,
    target_dates: List[date],
    tv_by_event_id: Optional[Dict[str, List[Dict[str, Any]]]] = None,
    preferred_regions: Optional[Sequence[str]] = None,
) -> List[SportEvent]:
    """Parse TheSportsDB v2 F1, IndyCar, and MotoGP events/sessions."""
    events: List[SportEvent] = []
    if not target_dates:
        return events

    tv_map = tv_by_event_id or {}

    for ev in raw_events:
        ev_id = str(ev.get("idEvent") or "").strip()
        if not ev_id:
            continue

        start_utc = parse_sportsdb_datetime(ev)
        if start_utc is None or not _event_matches_target_dates(ev, start_utc, target_dates):
            continue

        status, status_detail = _map_status(ev)
        if status == "postponed":
            continue

        raw_name = (ev.get("strEvent") or league.name).strip()
        session_label, sess_duration = _detect_motorsport_session(
            raw_name, league.default_duration_minutes
        )

        # Avoid duplicating the session suffix if the event name already contains it
        if session_label.lower() in raw_name.lower():
            display_name = raw_name
            short_name = raw_name
        else:
            display_name = f"{raw_name} - {session_label}"
            short_name = f"{raw_name} ({session_label})"

        broadcasts = _extract_broadcasts(
            ev,
            tv_entries=tv_map.get(ev_id),
            fallback_broadcasts=league.fallback_broadcasts,
            preferred_regions=preferred_regions,
        )
        venue = _extract_venue(ev)
        logo_url = _extract_logo(ev, league)
        thumb_url = _extract_thumb(ev)

        events.append(
            SportEvent(
                event_id=f"{league.key}_{ev_id}",
                league_key=league.key,
                league_name=league.short_name,
                sport=league.sport,
                name=display_name,
                short_name=short_name,
                start_utc=start_utc,
                end_utc=start_utc + sess_duration,
                status=status,
                status_detail=status_detail or session_label,
                venue=venue,
                broadcasts=broadcasts,
                logo_url=logo_url,
                thumb_url=thumb_url,
                session_name=session_label,
                description=f"{league.name}: {display_name}"
                + (f" at {venue}" if venue else ""),
            )
        )

    return events


def _merge_event_records(
    records: Sequence[Dict[str, Any]],
    livescores_by_id: Optional[Dict[str, Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """Deduplicate event records by idEvent and overlay live score status/scores."""
    merged: Dict[str, Dict[str, Any]] = {}
    for rec in records:
        ev_id = str(rec.get("idEvent") or "").strip()
        if not ev_id:
            continue
        existing = merged.get(ev_id)
        if existing is None:
            merged[ev_id] = dict(rec)
        else:
            # Fill any missing fields from secondary record
            for k, v in rec.items():
                if v not in (None, "") and existing.get(k) in (None, ""):
                    existing[k] = v

    if livescores_by_id:
        for ev_id, ev in merged.items():
            live = livescores_by_id.get(ev_id)
            if not live:
                continue
            for field_name in (
                "strStatus",
                "strProgress",
                "intHomeScore",
                "intAwayScore",
                "strHomeTeamBadge",
                "strAwayTeamBadge",
            ):
                if live.get(field_name) not in (None, ""):
                    ev[field_name] = live[field_name]

    return list(merged.values())


class ScheduleClient:
    """Fetches daily sporting event schedules and TV broadcasts from TheSportsDB v2 API."""

    def __init__(
        self,
        api_key: str = "",
        http_get_json: Callable[[str, Dict[str, str]], Any] = default_http_get_json,
        max_workers: int = 4,
        preferred_regions: Optional[Sequence[str]] = None,
    ) -> None:
        self._api_key = (api_key or "").strip()
        self._http_get_json = http_get_json
        self._max_workers = max(1, int(max_workers))
        self._preferred_regions = list(preferred_regions or ("US", "CA", "UK"))
        self._resolved_league_ids: Dict[str, str] = {}
        self._all_leagues_cache: Optional[List[Dict[str, Any]]] = None
        self._team_badge_lock = threading.Lock()
        self._league_team_badges: Dict[str, Tuple[Dict[str, str], Dict[str, str]]] = {}

    def _auth_headers(self) -> Dict[str, str]:
        if not self._api_key:
            raise ValueError(
                "TheSportsDB v2 API key is not configured. "
                "Enter your X-API-KEY in add-on settings or pass --api-key."
            )
        return {"X-API-KEY": self._api_key}

    def _get_v2(self, endpoint_path: str) -> Any:
        url = f"{SPORTSDB_V2_BASE}/{endpoint_path.lstrip('/')}"
        return self._http_get_json(url, self._auth_headers())

    def _resolve_league_id(self, league: LeagueConfig) -> str:
        """Return static or dynamically discovered TheSportsDB idLeague."""
        if league.sportsdb_league_id:
            return league.sportsdb_league_id
        if league.key in self._resolved_league_ids:
            return self._resolved_league_ids[league.key]

        if self._all_leagues_cache is None:
            try:
                payload = self._get_v2("all/leagues")
                self._all_leagues_cache = _extract_v2_list(payload, ("all", "leagues"))
            except (urllib.error.URLError, TimeoutError, ValueError, KeyError, OSError):
                self._all_leagues_cache = []

        target_name = league.sportsdb_league_name.lower().strip()
        target_sport = league.sportsdb_sport.lower().strip()

        for item in self._all_leagues_cache:
            sport = str(item.get("strSport") or "").strip().lower()
            if target_sport and sport and sport != target_sport:
                continue
            name = str(item.get("strLeague") or "").strip().lower()
            alt = str(item.get("strLeagueAlternate") or "").strip().lower()
            if target_name and (
                name == target_name
                or target_name in name
                or (alt and target_name in alt)
            ):
                found_id = str(item.get("idLeague") or "").strip()
                if found_id:
                    self._resolved_league_ids[league.key] = found_id
                    return found_id

        self._resolved_league_ids[league.key] = ""
        return ""

    def fetch_tv_schedule_map(
        self,
        target_dates: Sequence[date],
    ) -> Dict[str, List[Dict[str, Any]]]:
        """Fetch daily TV broadcast listings via /filter/tv/day/{date}, keyed by idEvent."""
        tv_map: Dict[str, List[Dict[str, Any]]] = {}
        for day in target_dates:
            day_str = day.strftime("%Y-%m-%d")
            try:
                payload = self._get_v2(f"filter/tv/day/{day_str}")
            except (urllib.error.URLError, TimeoutError, ValueError, KeyError, OSError):
                continue
            entries = _extract_v2_list(payload, ("filter", "tvevents", "tv", "events"))
            for item in entries:
                ev_id = str(item.get("idEvent") or "").strip()
                if ev_id:
                    tv_map.setdefault(ev_id, []).append(item)
        return tv_map

    def fetch_livescores_map(self) -> Dict[str, Dict[str, Any]]:
        """Fetch currently live scores via /livescore/all, keyed by idEvent."""
        try:
            payload = self._get_v2("livescore/all")
        except (urllib.error.URLError, TimeoutError, ValueError, KeyError, OSError):
            return {}
        entries = _extract_v2_list(payload, ("livescore", "events"))
        return {
            str(item.get("idEvent")).strip(): item
            for item in entries
            if item.get("idEvent")
        }

    def _fetch_league_team_badges(
        self, league_id: str
    ) -> Tuple[Dict[str, str], Dict[str, str]]:
        """Lazily fetch team badge URLs for a league via /list/teams/{idLeague}.

        Returns (badges_by_team_id, badges_by_lowercase_team_name).
        """
        with self._team_badge_lock:
            cached = self._league_team_badges.get(league_id)
            if cached is not None:
                return cached

        by_id: Dict[str, str] = {}
        by_name: Dict[str, str] = {}
        try:
            payload = self._get_v2(f"list/teams/{urllib.parse.quote(league_id)}")
            entries = _extract_v2_list(payload, ("list", "teams"))
            for team in entries:
                badge = (
                    team.get("strBadge")
                    or team.get("strTeamBadge")
                    or team.get("strLogo")
                    or ""
                ).strip()
                if not badge:
                    continue
                tid = str(team.get("idTeam") or "").strip()
                if tid:
                    by_id[tid] = badge
                for name_key in ("strTeam", "strTeamShort", "strTeamAlternate", "strAlternate"):
                    raw_n = (team.get(name_key) or "").strip()
                    if not raw_n:
                        continue
                    for part in re.split(r"[,;/]+", raw_n):
                        cleaned = part.strip().lower()
                        if cleaned and cleaned not in by_name:
                            by_name[cleaned] = badge
        except (urllib.error.URLError, TimeoutError, ValueError, KeyError, OSError):
            pass

        result = (by_id, by_name)
        with self._team_badge_lock:
            self._league_team_badges[league_id] = result
        return result

    def _backfill_missing_team_badges(
        self, league_id: str, events: List[SportEvent]
    ) -> None:
        """Populate missing home/away badge URLs from /list/teams/{idLeague} when needed."""
        needs_badges = [
            ev
            for ev in events
            if (ev.home_team and not ev.home_logo_url) or (ev.away_team and not ev.away_logo_url)
        ]
        if not needs_badges:
            return
        by_id, by_name = self._fetch_league_team_badges(league_id)
        if not by_id and not by_name:
            return
        for ev in needs_badges:
            if not ev.home_logo_url:
                ev.home_logo_url = (
                    by_id.get(ev.home_team_id, "")
                    or by_name.get(ev.home_team.lower(), "")
                )
            if not ev.away_logo_url:
                ev.away_logo_url = (
                    by_id.get(ev.away_team_id, "")
                    or by_name.get(ev.away_team.lower(), "")
                )
            if not ev.logo_url:
                ev.logo_url = ev.home_logo_url or ev.away_logo_url

    def fetch_league_events(
        self,
        league: LeagueConfig,
        target_dates: List[date],
        tv_by_event_id: Optional[Dict[str, List[Dict[str, Any]]]] = None,
        livescores_by_id: Optional[Dict[str, Dict[str, Any]]] = None,
    ) -> List[SportEvent]:
        """Fetch next and previous schedule pages for a single league and parse matching events."""
        if not target_dates:
            return []

        league_id = self._resolve_league_id(league)
        if not league_id:
            return []

        raw_records: List[Dict[str, Any]] = []
        fetch_errors: List[Exception] = []

        for endpoint in (
            f"schedule/next/league/{urllib.parse.quote(league_id)}",
            f"schedule/previous/league/{urllib.parse.quote(league_id)}",
        ):
            try:
                payload = self._get_v2(endpoint)
                raw_records.extend(_extract_v2_list(payload, ("schedule", "events")))
            except (urllib.error.URLError, TimeoutError, ValueError, KeyError, OSError) as exc:
                fetch_errors.append(exc)

        if not raw_records and len(fetch_errors) == 2:
            raise fetch_errors[0]

        merged = _merge_event_records(raw_records, livescores_by_id=livescores_by_id)

        if league.kind == "golf":
            return parse_sportsdb_golf_events(
                merged,
                league,
                target_dates,
                tv_by_event_id=tv_by_event_id,
                preferred_regions=self._preferred_regions,
            )
        if league.kind == "motorsport":
            return parse_sportsdb_motorsport_events(
                merged,
                league,
                target_dates,
                tv_by_event_id=tv_by_event_id,
                preferred_regions=self._preferred_regions,
            )
        parsed = parse_sportsdb_team_events(
            merged,
            league,
            target_dates,
            tv_by_event_id=tv_by_event_id,
            preferred_regions=self._preferred_regions,
        )
        self._backfill_missing_team_badges(league_id, parsed)
        return parsed

    def fetch_all(
        self,
        league_keys: List[str],
        target_dates: List[date],
    ) -> Tuple[List[SportEvent], Dict[str, str]]:
        """Fetch TV listings, live scores, and schedules for all enabled leagues."""
        # Validate API key up front so callers get an immediate, clear error
        self._auth_headers()

        valid_leagues = [LEAGUES_BY_KEY[k] for k in league_keys if k in LEAGUES_BY_KEY]
        all_events: List[SportEvent] = []
        errors: Dict[str, str] = {}

        if not valid_leagues or not target_dates:
            return all_events, errors

        # Resolve any dynamic league IDs before worker fan-out to avoid duplicate /all/leagues calls
        for league in valid_leagues:
            if not league.sportsdb_league_id:
                self._resolve_league_id(league)

        # Fetch daily TV schedules and live scores once for all leagues
        tv_by_event_id = self.fetch_tv_schedule_map(target_dates)
        livescores_by_id = self.fetch_livescores_map()

        workers = min(self._max_workers, len(valid_leagues))
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            future_map = {
                pool.submit(
                    self.fetch_league_events,
                    league,
                    target_dates,
                    tv_by_event_id,
                    livescores_by_id,
                ): league
                for league in valid_leagues
            }
            for future in concurrent.futures.as_completed(future_map):
                league = future_map[future]
                try:
                    league_events = future.result()
                    all_events.extend(league_events)
                except (urllib.error.URLError, TimeoutError, ValueError, KeyError, OSError) as exc:
                    errors[league.key] = str(exc)

        all_events.sort(key=lambda e: (e.start_utc, e.league_name, e.name))
        return all_events, errors
