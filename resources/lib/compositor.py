"""Combine sports PVR channels and cleaned IPTV live channels into unified PVR outputs.

Produces a single channels.m3u8, a single XMLTV epg.xml, IPTV Manager JSON
payloads, and the playback stream map — merging MatchedEventChannel (sports)
with IptvLiveChannel (IPTV live TV) entries.
"""

import dataclasses
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from xml.sax.saxutils import escape as xml_escape

from .generators import (
    ADDON_ID,
    _build_programmes_for_channel,
    _escape_m3u_attr,
    _iso_utc,
    _resolve_logo,
    _resolve_stream_url,
    _xmltv_time,
    build_iptv_manager_channels,
    build_iptv_manager_epg,
    build_m3u8,
    build_xmltv,
)
from .models import IptvLiveChannel, MatchedEventChannel


def _dedupe_iptv_channels(
    sports: List[MatchedEventChannel], iptv: List[IptvLiveChannel]
) -> List[IptvLiveChannel]:
    """Ensure IPTV channel ids never collide with sports channel ids."""
    used = {mc.channel_id for mc in sports}
    result: List[IptvLiveChannel] = []
    for ch in iptv:
        if ch.channel_id in used:
            new_id = f"iptv_{ch.channel_id}"
            suffix = 2
            while new_id in used:
                new_id = f"iptv_{ch.channel_id}_{suffix}"
                suffix += 1
            ch = dataclasses.replace(
                ch,
                channel_id=new_id,
                programmes=[
                    dataclasses.replace(p, channel_id=new_id) for p in ch.programmes
                ],
            )
        used.add(ch.channel_id)
        result.append(ch)
    return result


def _iptv_m3u_entries(
    iptv: List[IptvLiveChannel], stream_mode: int = 0, addon_id: str = ADDON_ID
) -> str:
    """Render #EXTINF entries for IPTV live channels (each terminated by newline)."""
    lines: List[str] = []
    for ch in iptv:
        logo = _escape_m3u_attr(ch.tvg_logo)
        name = _escape_m3u_attr(ch.name)
        group = _escape_m3u_attr(ch.group_title or "IPTV")
        cid = _escape_m3u_attr(ch.channel_id)
        chno = _escape_m3u_attr(ch.chno)

        attrs = f'tvg-id="{cid}" tvg-name="{name}"'
        if logo:
            attrs += f' tvg-logo="{logo}"'
        if chno:
            attrs += f' tvg-chno="{chno}"'
        lines.append(f'#EXTINF:-1 {attrs} group-title="{group}",{name}')

        if stream_mode == 0:
            for k, v in ch.kodi_props.items():
                lines.append(f"#KODIPROP:{k}={v}")
            for k, v in ch.vlc_opts.items():
                lines.append(f"#EXTVLCOPT:{k}={v}")
            lines.append(ch.url)
        else:
            import urllib.parse

            qs = urllib.parse.urlencode({"channel_id": ch.channel_id})
            lines.append(f"plugin://{addon_id}/play?{qs}")
    return "\n".join(lines) + "\n" if lines else ""


def build_combined_m3u8(
    sports: List[MatchedEventChannel],
    iptv: List[IptvLiveChannel],
    epg_url: str = "",
    stream_mode: int = 0,
    addon_id: str = ADDON_ID,
) -> str:
    """Generate one M3U8 playlist containing sports channels then IPTV channels."""
    iptv = _dedupe_iptv_channels(sports, iptv)
    # build_m3u8 already emits the #EXTM3U header (with url-tvg) and sports entries
    text = build_m3u8(sports, epg_url=epg_url, stream_mode=stream_mode, addon_id=addon_id)
    if iptv:
        text += _iptv_m3u_entries(iptv, stream_mode=stream_mode, addon_id=addon_id)
    return text


def _iptv_xmltv_channels(iptv: List[IptvLiveChannel]) -> List[str]:
    lines: List[str] = []
    for ch in iptv:
        cid = xml_escape(ch.channel_id, {'"': "&quot;"})
        name = xml_escape(ch.name)
        lines.append(f'  <channel id="{cid}">')
        lines.append(f'    <display-name lang="en">{name}</display-name>')
        if ch.tvg_logo:
            logo = xml_escape(ch.tvg_logo, {'"': "&quot;"})
            lines.append(f'    <icon src="{logo}"/>')
        lines.append("  </channel>")
    return lines


def _iptv_xmltv_programmes(iptv: List[IptvLiveChannel]) -> List[str]:
    lines: List[str] = []
    for ch in iptv:
        for prog in ch.programmes:
            if not prog.start:
                continue
            cid = xml_escape(prog.channel_id or ch.channel_id, {'"': "&quot;"})
            start = xml_escape(prog.start, {'"': "&quot;"})
            stop_attr = ""
            if prog.stop:
                stop_attr = f' stop="{xml_escape(prog.stop, {chr(34): "&quot;"})}"'
            lines.append(f'  <programme start="{start}"{stop_attr} channel="{cid}">')
            if prog.title:
                lines.append(f'    <title lang="en">{xml_escape(prog.title)}</title>')
            if prog.sub_title:
                lines.append(
                    f'    <sub-title lang="en">{xml_escape(prog.sub_title)}</sub-title>'
                )
            if prog.desc:
                lines.append(f'    <desc lang="en">{xml_escape(prog.desc)}</desc>')
            for category in prog.categories:
                lines.append(f'    <category lang="en">{xml_escape(category)}</category>')
            if prog.icon:
                icon = xml_escape(prog.icon, {'"': "&quot;"})
                lines.append(f'    <icon src="{icon}"/>')
            lines.append("  </programme>")
    return lines


def build_combined_xmltv(
    sports: List[MatchedEventChannel],
    iptv: List[IptvLiveChannel],
    now_utc: Optional[datetime] = None,
    tz_name: str = "",
) -> str:
    """Generate one XMLTV document with sports programmes and IPTV EPG programmes."""
    iptv = _dedupe_iptv_channels(sports, iptv)
    if not iptv:
        # Preserve the exact legacy output when no IPTV channels are involved
        return build_xmltv(sports, now_utc=now_utc, tz_name=tz_name)

    now = now_utc or datetime.now(timezone.utc)
    lines: List[str] = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<!DOCTYPE tv SYSTEM "xmltv.dtd">',
        '<tv generator-info-name="SportsDB Live Sports PVR" generator-info-url="https://github.com/townhaus/plugin.video.espn.iptv">',
    ]

    # Channel elements must precede programme elements per the XMLTV DTD
    for mc in sports:
        cid = xml_escape(mc.channel_id, {'"': "&quot;"})
        dname = xml_escape(mc.display_name)
        logo = _resolve_logo(mc)
        lines.append(f'  <channel id="{cid}">')
        lines.append(f'    <display-name lang="en">{dname}</display-name>')
        if logo:
            lines.append(f'    <icon src="{xml_escape(logo, {chr(34): "&quot;"})}"/>')
        lines.append("  </channel>")
    lines.extend(_iptv_xmltv_channels(iptv))

    for mc in sports:
        cid = xml_escape(mc.channel_id, {'"': "&quot;"})
        for prog in _build_programmes_for_channel(mc, now, tz_name=tz_name):
            start_s = _xmltv_time(prog["start_dt"])
            stop_s = _xmltv_time(prog["stop_dt"])
            lines.append(f'  <programme start="{start_s}" stop="{stop_s}" channel="{cid}">')
            lines.append(f'    <title lang="en">{xml_escape(prog["title"])}</title>')
            if prog.get("subtitle"):
                lines.append(
                    f'    <sub-title lang="en">{xml_escape(prog["subtitle"])}</sub-title>'
                )
            if prog.get("description"):
                lines.append(
                    f'    <desc lang="en">{xml_escape(prog["description"])}</desc>'
                )
            for genre in prog.get("genre") or []:
                lines.append(f'    <category lang="en">{xml_escape(genre)}</category>')
            if prog.get("image"):
                lines.append(
                    f'    <icon src="{xml_escape(prog["image"], {chr(34): "&quot;"})}"/>'
                )
            lines.append("  </programme>")

    lines.extend(_iptv_xmltv_programmes(iptv))
    lines.append("</tv>\n")
    return "\n".join(lines)


def build_combined_iptv_manager_channels(
    sports: List[MatchedEventChannel],
    iptv: List[IptvLiveChannel],
    stream_mode: int = 0,
    addon_id: str = ADDON_ID,
) -> Dict[str, Any]:
    """Combined IPTV Manager (service.iptv.manager) channels payload (v1)."""
    payload = build_iptv_manager_channels(sports, stream_mode=stream_mode, addon_id=addon_id)
    iptv = _dedupe_iptv_channels(sports, iptv)

    streams: List[Dict[str, Any]] = payload["streams"]
    next_preset = max((s.get("preset") or 0 for s in streams), default=0) + 1
    for ch in iptv:
        preset = int(ch.chno) if ch.chno.isdigit() else next_preset
        next_preset = max(next_preset, preset) + 1
        kodiprops = dict(ch.kodi_props)
        if "http-user-agent" in ch.vlc_opts and "http-user-agent" not in kodiprops:
            kodiprops["http-user-agent"] = ch.vlc_opts["http-user-agent"]
        if "http-referrer" in ch.vlc_opts and "http-referrer" not in kodiprops:
            kodiprops["http-referrer"] = ch.vlc_opts["http-referrer"]

        if stream_mode == 1:
            import urllib.parse

            qs = urllib.parse.urlencode({"channel_id": ch.channel_id})
            stream_url = f"plugin://{addon_id}/play?{qs}"
        else:
            stream_url = ch.url

        entry: Dict[str, Any] = {
            "id": ch.channel_id,
            "name": ch.name,
            "preset": preset,
            "stream": stream_url,
            "logo": ch.tvg_logo,
            "group": [ch.group_title or "IPTV"],
        }
        if kodiprops:
            entry["kodiprops"] = kodiprops
        streams.append(entry)

    return payload


def _xmltv_to_iso(value: str) -> str:
    """Convert an XMLTV timestamp ('20241219193000 +0000') to ISO 8601."""
    text = (value or "").strip()
    for fmt in ("%Y%m%d%H%M%S %z", "%Y%m%d%H%M%S"):
        try:
            dt = datetime.strptime(text, fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.isoformat()
        except ValueError:
            continue
    return text


def build_combined_iptv_manager_epg(
    sports: List[MatchedEventChannel],
    iptv: List[IptvLiveChannel],
    now_utc: Optional[datetime] = None,
    tz_name: str = "",
) -> Dict[str, Any]:
    """Combined IPTV Manager EPG payload (v1) including IPTV live channel programmes."""
    payload = build_iptv_manager_epg(sports, now_utc=now_utc, tz_name=tz_name)
    iptv = _dedupe_iptv_channels(sports, iptv)

    epg: Dict[str, List[Dict[str, Any]]] = payload["epg"]
    for ch in iptv:
        progs: List[Dict[str, Any]] = []
        for prog in ch.programmes:
            if not prog.start:
                continue
            item: Dict[str, Any] = {
                "start": _xmltv_to_iso(prog.start),
                "stop": _xmltv_to_iso(prog.stop) if prog.stop else "",
                "title": prog.title,
                "subtitle": prog.sub_title,
                "description": prog.desc,
                "genre": prog.categories or ["IPTV"],
            }
            if prog.icon:
                item["image"] = prog.icon
            progs.append(item)
        epg[ch.channel_id] = progs
    return payload


def build_combined_stream_map(
    sports: List[MatchedEventChannel], iptv: List[IptvLiveChannel]
) -> Dict[str, Dict[str, Any]]:
    """Playback proxy stream map keyed by channel id (sports + IPTV channels)."""
    from .generators import resolve_channel_logo

    stream_map: Dict[str, Dict[str, Any]] = {}
    for mc in sports:
        stream_map[mc.channel_id] = {
            "url": mc.iptv_channel.url,
            "name": mc.display_name,
            "logo": resolve_channel_logo(mc),
            "kodi_props": mc.iptv_channel.kodi_props,
            "vlc_opts": mc.iptv_channel.vlc_opts,
        }
    for ch in _dedupe_iptv_channels(sports, iptv):
        stream_map[ch.channel_id] = {
            "url": ch.url,
            "name": ch.name,
            "logo": ch.tvg_logo,
            "kodi_props": ch.kodi_props,
            "vlc_opts": ch.vlc_opts,
        }
    return stream_map
