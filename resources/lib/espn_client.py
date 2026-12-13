"""Clients for ESPN public Scoreboard API and MotoGP PulseLive schedule API."""

import concurrent.futures
import gzip
import json
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from .leagues import LEAGUES_BY_KEY, LeagueConfig
from .models import BroadcastInfo, SportEvent

ESPN_SCOREBOARD_URL = (
    "https://site.api.espn.com/apis/site/v2/sports/{slug}/scoreboard"
)
MOTOGP_API_BASE = "https://api.motogp.pulselive.com/motogp/v1/results"

DEFAULT_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Kodi ESPN Live Sports PVR/1.0)",
    "Accept": "application/json",
    "Accept-Encoding": "gzip",
}


def parse_iso_utc(value: str) -> Optional[datetime]:
    """Parse ISO-8601 timestamps returned by ESPN or MotoGP into aware UTC datetimes."""
    if not value:
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        # Handle timestamps missing seconds like 2026-12-13T18:00+00:00
        for fmt in ("%Y-%m-%dT%H:%M%z", "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%d"):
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


def default_http_get_json(url: str, timeout: int = 15) -> Any:
    """Fetch JSON over HTTP(S) using Python stdlib urllib."""
    req = urllib.request.Request(url, headers=DEFAULT_HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
        encoding = (resp.headers.get("Content-Encoding") or "").lower()
        if encoding == "gzip" or raw[:2] == b"\x1f\x8b":
            raw = gzip.decompress(raw)
        return json.loads(raw.decode("utf-8"))


def _map_status(status_obj: Dict[str, Any]) -> Tuple[str, str]:
    status_type = (status_obj or {}).get("type") or {}
    state = (status_type.get("state") or "pre").lower()
    detail = (
        status_type.get("shortDetail")
        or status_type.get("detail")
        or status_type.get("description")
        or ""
    )
    name = (status_type.get("name") or "").upper()
    if "POSTPONED" in name or "CANCELED" in name or "CANCELLED" in name:
        return "postponed", detail
    if state == "in":
        return "in_progress", detail
    if state == "post" or status_type.get("completed"):
        return "final", detail
    return "scheduled", detail


def _extract_broadcasts(
    competition: Dict[str, Any],
    fallback_broadcasts: Optional[List[str]] = None,
) -> List[BroadcastInfo]:
    """Extract broadcast networks from both broadcasts and geoBroadcasts arrays."""
    found: List[BroadcastInfo] = []
    seen = set()

    def _add(name: str, market: str, media_type: str = "TV") -> None:
        cleaned = (name or "").strip()
        if not cleaned:
            return
        key = (cleaned.lower(), market.lower())
        if key not in seen:
            seen.add(key)
            found.append(BroadcastInfo(name=cleaned, market=market, media_type=media_type))

    # 1. Standard broadcasts: [{"market": "national", "names": ["ESPN", "ABC"]}]
    for b in competition.get("broadcasts") or []:
        market = (b.get("market") or "national").lower()
        for name in b.get("names") or []:
            _add(name, market, "TV")

    # 2. geoBroadcasts: [{"type": {"shortName": "TV"}, "market": {"type": "National"}, "media": {"shortName": "ESPN"}}]
    for gb in competition.get("geoBroadcasts") or []:
        media = gb.get("media") or {}
        name = media.get("shortName") or media.get("name") or ""
        market_obj = gb.get("market") or {}
        market = (market_obj.get("type") or "national").lower()
        type_obj = gb.get("type") or {}
        media_type = type_obj.get("shortName") or "TV"
        _add(name, market, media_type)

    # 3. Competition-level broadcast string (occasionally present)
    if isinstance(competition.get("broadcast"), str) and competition["broadcast"].strip():
        for part in competition["broadcast"].split("/"):
            _add(part, "national", "TV")

    # 4. Add fallback broadcasts at lowest priority if none were provided (or for golf/motorsport/international)
    if fallback_broadcasts:
        if not found:
            for fb in fallback_broadcasts:
                _add(fb, "fallback", "TV")
        else:
            # Keep fallbacks at lowest priority so international/backup IPTV channels can still match
            # if the primary US broadcast isn't in the user's M3U.
            for fb in fallback_broadcasts:
                _add(fb, "fallback", "TV")

    return found


def _extract_venue(competition: Dict[str, Any]) -> str:
    venue = competition.get("venue") or {}
    full_name = venue.get("fullName") or ""
    addr = venue.get("address") or {}
    city = addr.get("city") or ""
    state = addr.get("state") or addr.get("country") or ""
    loc = ", ".join(p for p in (city, state) if p)
    if full_name and loc:
        return f"{full_name} ({loc})"
    return full_name or loc


def parse_espn_team_events(
    payload: Dict[str, Any],
    league: LeagueConfig,
    target_dates: List[date],
) -> List[SportEvent]:
    """Parse team sport events (NFL, NBA, WNBA, MLB, NHL, NCAA, Soccer)."""
    events: List[SportEvent] = []
    duration = timedelta(minutes=league.default_duration_minutes)

    for ev in payload.get("events") or []:
        ev_id = str(ev.get("id") or "")
        competitions = ev.get("competitions") or []
        if not competitions:
            continue
        comp = competitions[0]

        start_utc = parse_iso_utc(comp.get("date") or ev.get("date") or "")
        if start_utc is None:
            continue
        end_utc = start_utc + duration

        status, status_detail = _map_status(comp.get("status") or ev.get("status") or {})
        if status == "postponed":
            continue

        home_team = away_team = ""
        home_short = away_short = ""
        home_abbr = away_abbr = ""
        home_score = away_score = ""
        logo_url = league.logo_url

        for competitor in comp.get("competitors") or []:
            team = competitor.get("team") or {}
            side = (competitor.get("homeAway") or "").lower()
            display_name = team.get("displayName") or team.get("name") or ""
            short_display = team.get("shortDisplayName") or team.get("name") or display_name
            abbr = team.get("abbreviation") or ""
            score = str(competitor.get("score") or "")
            team_logo = team.get("logo") or ""

            if side == "home":
                home_team = display_name
                home_short = short_display
                home_abbr = abbr
                home_score = score
                if team_logo:
                    logo_url = team_logo
            elif side == "away":
                away_team = display_name
                away_short = short_display
                away_abbr = abbr
                away_score = score

        name = ev.get("name") or (
            f"{away_team} at {home_team}" if away_team and home_team else ""
        )
        short_name = ev.get("shortName") or (
            f"{away_short} @ {home_short}" if away_short and home_short else name
        )
        broadcasts = _extract_broadcasts(comp, league.fallback_broadcasts)
        venue = _extract_venue(comp)

        notes = comp.get("notes") or []
        headline = notes[0].get("headline", "") if notes and isinstance(notes[0], dict) else ""
        desc_parts = [p for p in (headline, f"Venue: {venue}" if venue else "", status_detail) if p]

        events.append(
            SportEvent(
                event_id=f"{league.key}_{ev_id}",
                league_key=league.key,
                league_name=league.short_name,
                sport=league.sport,
                name=name,
                short_name=short_name,
                start_utc=start_utc,
                end_utc=end_utc,
                status=status,
                status_detail=status_detail,
                venue=venue,
                home_team=home_team,
                away_team=away_team,
                home_short=home_short,
                away_short=away_short,
                home_abbr=home_abbr,
                away_abbr=away_abbr,
                home_score=home_score,
                away_score=away_score,
                broadcasts=broadcasts,
                logo_url=logo_url,
                description=" | ".join(desc_parts),
            )
        )
    return events


def parse_espn_golf_events(
    payload: Dict[str, Any],
    league: LeagueConfig,
    target_dates: List[date],
) -> List[SportEvent]:
    """Parse golf tournaments active on the requested dates."""
    events: List[SportEvent] = []
    target_set = set(target_dates)
    duration = timedelta(minutes=league.default_duration_minutes)

    for ev in payload.get("events") or []:
        ev_id = str(ev.get("id") or "")
        t_name = ev.get("name") or ev.get("shortName") or f"{league.name} Tournament"
        start_dt = parse_iso_utc(ev.get("date") or "")
        end_dt = parse_iso_utc(ev.get("endDate") or "")
        if start_dt is None:
            continue
        if end_dt is None:
            end_dt = start_dt + timedelta(days=3)

        competitions = ev.get("competitions") or []
        comp = competitions[0] if competitions else {}
        status, status_detail = _map_status(comp.get("status") or ev.get("status") or {})
        if status == "postponed":
            continue

        # Check which target dates fall inside the tournament span
        start_d = start_dt.date()
        end_d = end_dt.date()
        matching_dates = [d for d in sorted(target_set) if start_d <= d <= end_d]
        if not matching_dates:
            continue

        broadcasts = _extract_broadcasts(comp, league.fallback_broadcasts)
        venue = _extract_venue(comp)
        if not venue:
            courses = ev.get("courses") or []
            if courses and isinstance(courses[0], dict):
                venue = courses[0].get("name") or ""

        period = (comp.get("status") or {}).get("period")
        for day in matching_dates:
            round_num = (day - start_d).days + 1
            session_label = f"Round {period or round_num}"
            # Default TV broadcast window: 15:00 UTC (10:00 AM EST / 11:00 AM EDT)
            session_start = datetime.combine(day, time(15, 0), tzinfo=timezone.utc)
            if day == start_d and start_dt.hour >= 10:
                session_start = start_dt
            session_end = session_start + duration

            events.append(
                SportEvent(
                    event_id=f"{league.key}_{ev_id}_{day.strftime('%Y%m%d')}",
                    league_key=league.key,
                    league_name=league.short_name,
                    sport=league.sport,
                    name=f"{t_name} - {session_label}",
                    short_name=f"{ev.get('shortName') or t_name} ({session_label})",
                    start_utc=session_start,
                    end_utc=session_end,
                    status=status,
                    status_detail=status_detail or session_label,
                    venue=venue,
                    broadcasts=broadcasts,
                    logo_url=league.logo_url,
                    session_name=session_label,
                    description=f"{league.name}: {t_name} ({session_label})"
                    + (f" at {venue}" if venue else ""),
                )
            )
    return events


def parse_espn_motorsport_events(
    payload: Dict[str, Any],
    league: LeagueConfig,
    target_dates: List[date],
) -> List[SportEvent]:
    """Parse F1 and IndyCar race weekends into individual daily sessions."""
    events: List[SportEvent] = []
    if not target_dates:
        return events

    min_day = min(target_dates)
    max_day = max(target_dates)
    # Allow +/- 8h around target dates to avoid timezone midnight cutoffs
    window_start = datetime.combine(min_day, time(0, 0), tzinfo=timezone.utc) - timedelta(hours=6)
    window_end = datetime.combine(max_day + timedelta(days=1), time(6, 0), tzinfo=timezone.utc)
    duration = timedelta(minutes=league.default_duration_minutes)

    for ev in payload.get("events") or []:
        ev_id = str(ev.get("id") or "")
        gp_name = ev.get("name") or ev.get("shortName") or league.name
        gp_short = ev.get("shortName") or gp_name
        ev_venue = ""
        circuit = ev.get("circuit") or {}
        if circuit.get("fullName"):
            ev_venue = circuit["fullName"]

        competitions = ev.get("competitions") or []
        if not competitions:
            # Fallback to top-level event if no session competitions exist
            start_utc = parse_iso_utc(ev.get("date") or "")
            if start_utc and window_start <= start_utc <= window_end:
                status, status_detail = _map_status(ev.get("status") or {})
                broadcasts = _extract_broadcasts(ev, league.fallback_broadcasts)
                events.append(
                    SportEvent(
                        event_id=f"{league.key}_{ev_id}",
                        league_key=league.key,
                        league_name=league.short_name,
                        sport=league.sport,
                        name=gp_name,
                        short_name=gp_short,
                        start_utc=start_utc,
                        end_utc=start_utc + duration,
                        status=status,
                        status_detail=status_detail,
                        venue=ev_venue,
                        broadcasts=broadcasts,
                        logo_url=league.logo_url,
                        session_name="Race",
                        description=f"{league.name}: {gp_name}",
                    )
                )
            continue

        for idx, comp in enumerate(competitions):
            comp_start = parse_iso_utc(comp.get("date") or "")
            if comp_start is None or not (window_start <= comp_start <= window_end):
                continue

            status, status_detail = _map_status(comp.get("status") or ev.get("status") or {})
            if status == "postponed":
                continue

            comp_type = comp.get("type") or {}
            session_label = (
                comp_type.get("text")
                or comp_type.get("abbreviation")
                or (f"Session {idx + 1}")
            )
            comp_id = str(comp.get("id") or f"{ev_id}_{idx}")
            broadcasts = _extract_broadcasts(comp, league.fallback_broadcasts)
            venue = _extract_venue(comp) or ev_venue

            # Practice/Qualifying sessions are shorter than full Grand Prix races
            sess_lower = session_label.lower()
            if "practice" in sess_lower or "fp" in sess_lower or "qual" in sess_lower:
                sess_duration = timedelta(minutes=75)
            elif "sprint" in sess_lower:
                sess_duration = timedelta(minutes=60)
            else:
                sess_duration = duration

            events.append(
                SportEvent(
                    event_id=f"{league.key}_{comp_id}",
                    league_key=league.key,
                    league_name=league.short_name,
                    sport=league.sport,
                    name=f"{gp_name} - {session_label}",
                    short_name=f"{gp_short} ({session_label})",
                    start_utc=comp_start,
                    end_utc=comp_start + sess_duration,
                    status=status,
                    status_detail=status_detail or session_label,
                    venue=venue,
                    broadcasts=broadcasts,
                    logo_url=league.logo_url,
                    session_name=session_label,
                    description=f"{league.name}: {gp_name} — {session_label}"
                    + (f" at {venue}" if venue else ""),
                )
            )
    return events


def parse_motogp_sessions(
    event_obj: Dict[str, Any],
    sessions: List[Dict[str, Any]],
    league: LeagueConfig,
    target_dates: List[date],
) -> List[SportEvent]:
    """Parse MotoGP PulseLive event + sessions payload into SportEvents."""
    events: List[SportEvent] = []
    if not target_dates:
        return events

    min_day = min(target_dates)
    max_day = max(target_dates)
    window_start = datetime.combine(min_day, time(0, 0), tzinfo=timezone.utc) - timedelta(hours=6)
    window_end = datetime.combine(max_day + timedelta(days=1), time(6, 0), tzinfo=timezone.utc)

    gp_name = event_obj.get("name") or event_obj.get("sponsored_name") or "MotoGP Grand Prix"
    gp_short = event_obj.get("short_name") or gp_name
    circuit = event_obj.get("circuit") or {}
    venue = circuit.get("name") or ""
    broadcasts = [
        BroadcastInfo(name=b, market="fallback", media_type="TV")
        for b in league.fallback_broadcasts
    ]

    for sess in sessions:
        cat = (sess.get("category") or {}).get("name") or "MotoGP"
        # Focus on premier MotoGP class (still keep if category unspecified)
        if cat and "motogp" not in cat.lower():
            continue

        start_utc = parse_iso_utc(sess.get("date") or "")
        if start_utc is None or not (window_start <= start_utc <= window_end):
            continue

        sess_type = sess.get("type") or ""
        sess_num = sess.get("number")
        type_map = {
            "FP": "Free Practice",
            "PR": "Practice",
            "Q": "Qualifying",
            "SPR": "Sprint Race",
            "RAC": "Grand Prix Race",
            "WUP": "Warm Up",
        }
        sess_label = type_map.get(sess_type.upper(), sess.get("shortname") or sess_type or "Session")
        if sess_num and sess_type.upper() in ("FP", "Q"):
            sess_label = f"{sess_label} {sess_num}"

        status_raw = (sess.get("status") or "").upper()
        if status_raw in ("FINISHED", "OFFICIAL"):
            status = "final"
        elif status_raw in ("LIVE", "IN_PROGRESS", "STARTED"):
            status = "in_progress"
        else:
            status = "scheduled"

        duration_mins = 90 if sess_type.upper() == "RAC" else 60
        sess_id = str(sess.get("id") or f"{event_obj.get('id', 'gp')}_{sess_type}_{sess_num or 0}")

        events.append(
            SportEvent(
                event_id=f"{league.key}_{sess_id}",
                league_key=league.key,
                league_name=league.short_name,
                sport=league.sport,
                name=f"{gp_name} - {sess_label}",
                short_name=f"{gp_short} ({sess_label})",
                start_utc=start_utc,
                end_utc=start_utc + timedelta(minutes=duration_mins),
                status=status,
                status_detail=sess_label,
                venue=venue,
                broadcasts=broadcasts,
                logo_url=league.logo_url,
                session_name=sess_label,
                description=f"MotoGP: {gp_name} — {sess_label}"
                + (f" at {venue}" if venue else ""),
            )
        )
    return events


class ScheduleClient:
    """Fetches daily sporting event schedules from ESPN and MotoGP APIs."""

    def __init__(
        self,
        http_get_json: Callable[[str], Any] = default_http_get_json,
        max_workers: int = 6,
    ) -> None:
        self._http_get_json = http_get_json
        self._max_workers = max_workers

    def fetch_league_events(
        self,
        league: LeagueConfig,
        target_dates: List[date],
    ) -> List[SportEvent]:
        if league.source == "motogp_pulselive":
            return self._fetch_motogp_events(league, target_dates)
        return self._fetch_espn_events(league, target_dates)

    def _fetch_espn_events(
        self,
        league: LeagueConfig,
        target_dates: List[date],
    ) -> List[SportEvent]:
        if not target_dates:
            return []
        start_str = min(target_dates).strftime("%Y%m%d")
        end_str = max(target_dates).strftime("%Y%m%d")
        date_param = start_str if start_str == end_str else f"{start_str}-{end_str}"

        url = (
            ESPN_SCOREBOARD_URL.format(slug=league.espn_slug)
            + "?"
            + urllib.parse.urlencode({"dates": date_param, "limit": 300})
        )
        payload = self._http_get_json(url)
        if not isinstance(payload, dict):
            return []

        if league.kind == "golf":
            return parse_espn_golf_events(payload, league, target_dates)
        if league.kind == "motorsport":
            return parse_espn_motorsport_events(payload, league, target_dates)
        return parse_espn_team_events(payload, league, target_dates)

    def _fetch_motogp_events(
        self,
        league: LeagueConfig,
        target_dates: List[date],
    ) -> List[SportEvent]:
        if not target_dates:
            return []
        target_year = target_dates[0].year
        seasons = self._http_get_json(f"{MOTOGP_API_BASE}/seasons")
        if not isinstance(seasons, list):
            return []

        season_id = None
        for s in seasons:
            if s.get("year") == target_year:
                season_id = s.get("id")
                break
        if not season_id:
            for s in seasons:
                if s.get("current"):
                    season_id = s.get("id")
                    break
        if not season_id:
            return []

        gp_events = self._http_get_json(
            f"{MOTOGP_API_BASE}/events?{urllib.parse.urlencode({'seasonUuid': season_id})}"
        )
        if not isinstance(gp_events, list):
            return []

        min_day = min(target_dates)
        max_day = max(target_dates)
        collected: List[SportEvent] = []

        for gp in gp_events:
            if gp.get("test"):
                continue
            ds = parse_iso_utc(gp.get("date_start") or "")
            de = parse_iso_utc(gp.get("date_end") or "")
            if not ds or not de:
                continue
            if de.date() < min_day or ds.date() > max_day:
                continue

            event_uuid = gp.get("id")
            if not event_uuid:
                continue

            # Find MotoGP category UUID if available, else query all sessions for event
            cat_uuid = None
            categories = self._http_get_json(
                f"{MOTOGP_API_BASE}/categories?{urllib.parse.urlencode({'eventUuid': event_uuid})}"
            )
            if isinstance(categories, list):
                for c in categories:
                    if "motogp" in (c.get("name") or "").lower():
                        cat_uuid = c.get("id")
                        break

            params = {"eventUuid": event_uuid}
            if cat_uuid:
                params["categoryUuid"] = cat_uuid
            sessions = self._http_get_json(
                f"{MOTOGP_API_BASE}/sessions?{urllib.parse.urlencode(params)}"
            )
            if isinstance(sessions, list):
                collected.extend(parse_motogp_sessions(gp, sessions, league, target_dates))

        return collected

    def fetch_all(
        self,
        league_keys: List[str],
        target_dates: List[date],
    ) -> Tuple[List[SportEvent], Dict[str, str]]:
        """Fetch schedules for all enabled leagues concurrently."""
        valid_leagues = [LEAGUES_BY_KEY[k] for k in league_keys if k in LEAGUES_BY_KEY]
        all_events: List[SportEvent] = []
        errors: Dict[str, str] = {}

        if not valid_leagues:
            return all_events, errors

        workers = min(self._max_workers, len(valid_leagues))
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            future_map = {
                pool.submit(self.fetch_league_events, league, target_dates): league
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
