"""Generators for M3U8 playlists, XMLTV EPG, IPTV Manager JSON payloads, and match reports."""

import os
import urllib.parse
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional
from xml.sax.saxutils import escape as xml_escape

from .formatting import (
    format_event_datetime,
    format_event_listing,
    format_event_time_and_date,
)
from .models import MatchedEventChannel, SyncResult

ADDON_ID = "plugin.video.espn.iptv"


def _escape_m3u_attr(value: str) -> str:
    return (value or "").replace('"', "'").replace("\r", " ").replace("\n", " ").strip()


def _xmltv_time(dt: datetime) -> str:
    utc_dt = dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    return utc_dt.strftime("%Y%m%d%H%M%S +0000")


def _iso_utc(dt: datetime) -> str:
    utc_dt = dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    return utc_dt.isoformat()


def _format_event_datetime(dt: datetime, tz_name: str = "") -> str:
    """Format a datetime as a human-readable time + date string for EPG/description text."""
    return format_event_datetime(dt, tz_name=tz_name)


def _resolve_stream_url(
    mc: MatchedEventChannel,
    stream_mode: int,
    addon_id: str = ADDON_ID,
) -> str:
    if stream_mode == 1:
        qs = urllib.parse.urlencode({"channel_id": mc.channel_id})
        return f"plugin://{addon_id}/play?{qs}"
    return mc.iptv_channel.url


def resolve_channel_logo(mc: MatchedEventChannel) -> str:
    """Resolve best channel thumbnail/logo (preferring dual-team matchup graphic)."""
    return (
        mc.thumbnail_url
        or mc.event.thumb_url
        or mc.event.logo_url
        or mc.iptv_channel.tvg_logo
        or ""
    )


def _resolve_logo(mc: MatchedEventChannel) -> str:
    return resolve_channel_logo(mc)


def _channel_groups(mc: MatchedEventChannel) -> List[str]:
    """Return all groups for a channel, preserving their display order."""
    configured_groups = list(getattr(mc, "group_names", []) or [])
    if configured_groups:
        candidates = configured_groups
    elif mc.group_name and mc.group_name != "Live Sports":
        # Compatibility for MatchedEventChannel objects created by older code.
        candidates = [mc.group_name]
    else:
        league_name = (mc.event.league_name or mc.event.league_key or "").strip()
        candidates = [league_name] if league_name else []

    groups: List[str] = ["Live Sports"]
    for candidate in candidates:
        group = (candidate or "").strip()
        if group and group not in groups:
            groups.append(group)
    return groups


def _build_event_description(mc: MatchedEventChannel, tz_name: str = "") -> str:
    ev = mc.event
    listing = format_event_listing(
        home_team=ev.home_team,
        away_team=ev.away_team,
        league_key=ev.league_key,
        event_name=ev.name or ev.short_name or f"{ev.league_name} Event",
        start_utc=ev.start_utc,
        venue=ev.venue,
        tz_name=tz_name,
    )
    parts: List[str] = [listing, f"League: {ev.league_name}"]
    if mc.matched_broadcast:
        parts.append(f"Broadcast: {mc.matched_broadcast}")
    elif ev.broadcast_names:
        parts.append(f"Broadcast: {', '.join(ev.broadcast_names[:3])}")

    if ev.status == "in_progress" and (ev.away_score or ev.home_score):
        parts.append(
            f"Live: {ev.away_short or ev.away_team} {ev.away_score} - "
            f"{ev.home_short or ev.home_team} {ev.home_score} ({ev.status_detail})"
        )
    elif ev.status_detail:
        parts.append(f"Status: {ev.status_detail}")

    parts.append(f"IPTV Feed: {mc.iptv_channel.name}")
    if mc.health is not None:
        parts.append(f"Health: {mc.health.summary()}")
    if ev.description and ev.description not in " | ".join(parts):
        parts.append(ev.description)
    return " | ".join(parts)


def _build_event_subtitle(mc: MatchedEventChannel, tz_name: str = "") -> str:
    ev = mc.event
    dt_str = _format_event_datetime(ev.start_utc, tz_name=tz_name)
    bits = [dt_str]
    if ev.venue:
        bits.append(ev.venue)
    bits.append(ev.league_name)
    if mc.matched_broadcast:
        bits.append(mc.matched_broadcast)
    return " • ".join(bits)


def _build_programmes_for_channel(
    mc: MatchedEventChannel,
    now_utc: datetime,
    tz_name: str = "",
) -> List[Dict[str, Any]]:
    """Build Pre-Game, Live Event, and Post-Game EPG slots so the guide is never empty."""
    ev = mc.event
    logo = _resolve_logo(mc)
    genres = ["Sports", ev.league_name]
    programmes: List[Dict[str, Any]] = []
    title_label = ev.matchup_title

    # 1. Pre-game placeholder from start of UTC day (or now - 1h) until event start
    day_anchor = min(
        now_utc.replace(minute=0, second=0, microsecond=0) - timedelta(hours=1),
        ev.start_utc - timedelta(hours=1),
    )
    if ev.start_utc - day_anchor >= timedelta(minutes=15):
        pre_start = max(day_anchor, ev.start_utc - timedelta(hours=12))
        if ev.start_utc > pre_start:
            time_str, date_str = format_event_time_and_date(ev.start_utc, tz_name=tz_name)
            pre_sub = f"Starts at {time_str} on {date_str}"
            if ev.venue:
                pre_sub = f"{pre_sub} at {ev.venue}"
            pre_sub = f"{pre_sub} • {ev.league_name}"
            programmes.append(
                {
                    "start_dt": pre_start,
                    "stop_dt": ev.start_utc,
                    "title": f"Upcoming: {title_label}",
                    "subtitle": pre_sub,
                    "description": f"Scheduled {ev.league_name} coverage on {mc.matched_broadcast or 'IPTV'}. "
                    + _build_event_description(mc, tz_name=tz_name),
                    "genre": genres,
                    "image": logo,
                }
            )

    # 2. Main live event block
    programmes.append(
        {
            "start_dt": ev.start_utc,
            "stop_dt": ev.end_utc,
            "title": title_label,
            "subtitle": _build_event_subtitle(mc, tz_name=tz_name),
            "description": _build_event_description(mc, tz_name=tz_name),
            "genre": genres,
            "image": logo,
        }
    )

    # 3. Post-game / overtime buffer block (2 hours)
    programmes.append(
        {
            "start_dt": ev.end_utc,
            "stop_dt": ev.end_utc + timedelta(hours=2),
            "title": f"Post-Game / Extra Time: {title_label}",
            "subtitle": _build_event_subtitle(mc, tz_name=tz_name),
            "description": f"Post-game coverage and overtime window for {title_label}. "
            + _build_event_description(mc, tz_name=tz_name),
            "genre": genres,
            "image": logo,
        }
    )
    return programmes


def build_m3u8(
    matched_channels: List[MatchedEventChannel],
    epg_url: str = "",
    stream_mode: int = 0,
    addon_id: str = ADDON_ID,
) -> str:
    """Generate an M3U8 playlist string for PVR IPTV Simple Client."""
    header = "#EXTM3U"
    if epg_url:
        escaped_epg = _escape_m3u_attr(epg_url)
        header = f'#EXTM3U url-tvg="{escaped_epg}" x-tvg-url="{escaped_epg}"'

    lines: List[str] = [header]
    for mc in matched_channels:
        logo = _escape_m3u_attr(_resolve_logo(mc))
        name = _escape_m3u_attr(mc.display_name)
        # PVR IPTV Simple Client and IPTV Manager use semicolons to represent
        # multiple groups without duplicating the channel in the playlist.
        group = _escape_m3u_attr(";".join(_channel_groups(mc)))
        cid = _escape_m3u_attr(mc.channel_id)

        extinf = (
            f'#EXTINF:-1 tvg-id="{cid}" tvg-name="{name}" '
            f'tvg-logo="{logo}" tvg-chno="{mc.channel_number}" '
            f'group-title="{group}",{name}'
        )
        lines.append(extinf)

        # Preserve Kodi/VLC stream properties for direct playback
        if stream_mode == 0:
            for k, v in mc.iptv_channel.kodi_props.items():
                lines.append(f"#KODIPROP:{k}={v}")
            for k, v in mc.iptv_channel.vlc_opts.items():
                lines.append(f"#EXTVLCOPT:{k}={v}")

        lines.append(_resolve_stream_url(mc, stream_mode=stream_mode, addon_id=addon_id))

    return "\n".join(lines) + "\n"


def build_xmltv(
    matched_channels: List[MatchedEventChannel],
    now_utc: Optional[datetime] = None,
    tz_name: str = "",
) -> str:
    """Generate a standards-compliant XMLTV EPG document."""
    now = now_utc or datetime.now(timezone.utc)
    lines: List[str] = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<!DOCTYPE tv SYSTEM "xmltv.dtd">',
        '<tv generator-info-name="SportsDB Live Sports PVR" generator-info-url="https://github.com/townhaus/plugin.video.espn.iptv">',
    ]

    for mc in matched_channels:
        cid = xml_escape(mc.channel_id, {'"': "&quot;"})
        dname = xml_escape(mc.display_name)
        logo = _resolve_logo(mc)
        lines.append(f'  <channel id="{cid}">')
        lines.append(f'    <display-name lang="en">{dname}</display-name>')
        if logo:
            lines.append(f'    <icon src="{xml_escape(logo, {chr(34): "&quot;"})}"/>')
        lines.append("  </channel>")

    for mc in matched_channels:
        cid = xml_escape(mc.channel_id, {'"': "&quot;"})
        for prog in _build_programmes_for_channel(mc, now, tz_name=tz_name):
            start_s = _xmltv_time(prog["start_dt"])
            stop_s = _xmltv_time(prog["stop_dt"])
            lines.append(f'  <programme start="{start_s}" stop="{stop_s}" channel="{cid}">')
            lines.append(f'    <title lang="en">{xml_escape(prog["title"])}</title>')
            if prog.get("subtitle"):
                lines.append(f'    <sub-title lang="en">{xml_escape(prog["subtitle"])}</sub-title>')
            if prog.get("description"):
                lines.append(f'    <desc lang="en">{xml_escape(prog["description"])}</desc>')
            for genre in prog.get("genre") or []:
                lines.append(f'    <category lang="en">{xml_escape(genre)}</category>')
            if prog.get("image"):
                lines.append(
                    f'    <icon src="{xml_escape(prog["image"], {chr(34): "&quot;"})}"/>'
                )
            lines.append("  </programme>")

    lines.append("</tv>\n")
    return "\n".join(lines)


def build_iptv_manager_channels(
    matched_channels: List[MatchedEventChannel],
    stream_mode: int = 0,
    addon_id: str = ADDON_ID,
) -> Dict[str, Any]:
    """Build JSON payload for service.iptv.manager channels socket protocol (v1)."""
    streams: List[Dict[str, Any]] = []
    for mc in matched_channels:
        groups = _channel_groups(mc)

        kodiprops = dict(mc.iptv_channel.kodi_props)
        # Map common #EXTVLCOPT headers into kodiprops if not already present
        if "http-user-agent" in mc.iptv_channel.vlc_opts and "http-user-agent" not in kodiprops:
            kodiprops["http-user-agent"] = mc.iptv_channel.vlc_opts["http-user-agent"]
        if "http-referrer" in mc.iptv_channel.vlc_opts and "http-referrer" not in kodiprops:
            kodiprops["http-referrer"] = mc.iptv_channel.vlc_opts["http-referrer"]

        entry: Dict[str, Any] = {
            "id": mc.channel_id,
            "name": mc.display_name,
            "preset": mc.channel_number,
            "stream": _resolve_stream_url(mc, stream_mode=stream_mode, addon_id=addon_id),
            "logo": _resolve_logo(mc),
            "group": groups,
        }
        if kodiprops:
            entry["kodiprops"] = kodiprops
        streams.append(entry)

    return {"version": 1, "streams": streams}


def build_iptv_manager_epg(
    matched_channels: List[MatchedEventChannel],
    now_utc: Optional[datetime] = None,
    tz_name: str = "",
) -> Dict[str, Any]:
    """Build JSON payload for service.iptv.manager EPG socket protocol (v1)."""
    now = now_utc or datetime.now(timezone.utc)
    epg: Dict[str, List[Dict[str, Any]]] = {}

    for mc in matched_channels:
        progs: List[Dict[str, Any]] = []
        for prog in _build_programmes_for_channel(mc, now, tz_name=tz_name):
            item: Dict[str, Any] = {
                "start": _iso_utc(prog["start_dt"]),
                "stop": _iso_utc(prog["stop_dt"]),
                "title": prog["title"],
                "subtitle": prog.get("subtitle", ""),
                "description": prog.get("description", ""),
                "genre": prog.get("genre", ["Sports"]),
            }
            if prog.get("image"):
                item["image"] = prog["image"]
            progs.append(item)
        epg[mc.channel_id] = progs

    return {"version": 1, "epg": epg}


def build_match_report(result: SyncResult, tz_name: str = "") -> str:
    """Create a diagnostic report showing matched channels, health checks, unmatched events, and errors."""
    lines: List[str] = [
        "=== SportsDB Live Sports PVR — Sync Report ===",
        f"Synced (UTC):         {result.synced_at_utc.strftime('%Y-%m-%d %H:%M:%S UTC')}",
        f"Source M3U Channels:  {result.total_m3u_channels}",
        f"Events Discovered:    {result.total_events}",
        f"Matched Channels:     {len(result.matched_channels)}",
        f"Unmatched Events:     {len(result.unmatched_events)}",
        f"Dual-Team Thumbnails: {result.thumbnails_generated_count}",
    ]
    if result.health_checked_count > 0:
        lines.append(
            f"Health Checked:       {result.health_healthy_count}/{result.health_checked_count} "
            f"unique streams healthy ({result.health_promoted_count} upgraded by health check)"
        )
    if result.m3u_output_path:
        lines.append(f"M3U8 Output:          {result.m3u_output_path}")
    if result.epg_output_path:
        lines.append(f"XMLTV EPG Output:     {result.epg_output_path}")

    if result.league_errors:
        lines.append("")
        lines.append("--- League Fetch Errors ---")
        for league_key, err in sorted(result.league_errors.items()):
            lines.append(f"  [{league_key}] {err}")

    lines.append("")
    lines.append("--- Matched Live Channels ---")
    if not result.matched_channels:
        lines.append("  (none)")
    for mc in result.matched_channels:
        dt_s = _format_event_datetime(mc.event.start_utc, tz_name=tz_name)
        health_txt = f" | Health: {mc.health.summary()}" if mc.health is not None else ""
        thumb_txt = " | Dual-Thumb" if mc.thumbnail_url else ""
        lines.append(
            f"  #{mc.channel_number:04d} | {mc.display_name} "
            f"| {dt_s} | Source: '{mc.iptv_channel.name}' "
            f"({mc.match_reason}, score={mc.match_score}){health_txt}{thumb_txt}"
        )
        if mc.health_note:
            lines.append(f"         -> {mc.health_note}")

    lines.append("")
    lines.append("--- Unmatched Events (add custom mappings in aliases.json if needed) ---")
    if not result.unmatched_events:
        lines.append("  (none)")
    for ev in result.unmatched_events:
        dt_s = _format_event_datetime(ev.start_utc, tz_name=tz_name)
        bcasts = ", ".join(ev.broadcast_names) if ev.broadcast_names else "none listed"
        lines.append(f"  [{ev.league_name}] {ev.matchup_title} ({dt_s}) | Broadcasts: {bcasts}")

    return "\n".join(lines) + "\n"


def atomic_write_text(path: str, content: str) -> None:
    """Atomically write UTF-8 text to disk so Kodi PVR never reads partial output."""
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp_path = f"{path}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        f.write(content)
    os.replace(tmp_path, path)
