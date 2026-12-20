"""Live IPTV channel module: name cleaning, playlist loading, and XMLTV EPG matching.

Kodi-independent: never imports xbmc/xbmcaddon/xbmcgui/xbmcvfs at module top level
so unit tests run offline.
"""

import gzip
import os
import re
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import replace
from typing import Callable, Dict, List, Optional, Tuple

from .m3u_parser import (
    _LEADING_REGION_RE,
    _QUALITY_TOKENS_RE,
    load_m3u_text,
    normalize_channel_name,
    parse_m3u_content,
)
from .models import IPTVChannel, IptvLiveChannel, IptvProgram, SyncConfig

_DEFAULT_USER_AGENT = "Mozilla/5.0 (Kodi SportsDB Live Sports PVR)"


def _segment_is_noise(segment: str) -> bool:
    """True when a pipe-delimited name segment is empty or only region/quality noise.

    Reuses the region-prefix and quality-token regexes from m3u_parser. A sentinel
    "|" is appended because _LEADING_REGION_RE expects a trailing separator after
    a region code (normally supplied by the pipe we split on).
    """
    text = segment.strip()
    if not text:
        return True
    text = _LEADING_REGION_RE.sub("", text + "|")
    text = _QUALITY_TOKENS_RE.sub(" ", text)
    text = re.sub(r"[\[\]\(\)]", " ", text)
    text = re.sub(r"[\s\-:./•·|]+", "", text)
    return not text


def clean_channel_name(name: str) -> str:
    """Produce a clean TV-style channel name from a raw playlist display name.

    Starts from normalize_channel_name() (strips region prefixes like "US|" and
    quality tokens like HD/FHD/60FPS), then drops leftover pipe-delimited segments
    that are empty or consist solely of region codes / quality-noise tokens, joins
    the rest with " ", and normalizes again. Falls back to the original name
    (stripped) when nothing meaningful remains.
    """
    original = (name or "").strip()
    text = normalize_channel_name(name)
    if "|" in text:
        kept = [
            seg
            for seg in (part.strip() for part in text.split("|"))
            if not _segment_is_noise(seg)
        ]
        text = normalize_channel_name(" ".join(kept))
    return text or original


def load_iptv_playlist(
    config: SyncConfig,
    http_get_bytes: Optional[Callable[[str, Dict[str, str]], bytes]] = None,
) -> List[IPTVChannel]:
    """Load and parse the IPTV live-TV M3U playlist configured in config.

    No group include/exclude filters are applied; VOD URLs are kept.
    """
    text = load_m3u_text(
        config.iptv_source_type,
        config.iptv_url,
        config.iptv_file,
        user_agent=config.m3u_user_agent,
        cache_path=os.path.join(config.addon_data_dir or ".", "iptv_source_cache.m3u8"),
        cache_minutes=config.m3u_cache_minutes,
        http_get_bytes=http_get_bytes,
    )
    return parse_m3u_content(text, allow_vod_urls=True)


def load_xmltv_epg(
    config: SyncConfig,
    http_get_bytes: Optional[Callable[[str, Dict[str, str]], bytes]] = None,
) -> Optional[str]:
    """Load raw XMLTV EPG text per config, or None when unavailable.

    iptv_epg_source_type: 0=None, 1=Local file (gzip-aware), 2=Remote URL.
    All errors are swallowed and reported as None.
    """
    try:
        source_type = config.iptv_epg_source_type
        if source_type == 0:
            return None
        location = config.iptv_epg_location
        if not location:
            return None

        if source_type == 1:
            if not os.path.isfile(location):
                return None
            with open(location, "rb") as f:
                raw = f.read()
            if raw[:2] == b"\x1f\x8b":
                raw = gzip.decompress(raw)
            return raw.decode("utf-8", errors="replace")

        # Remote URL (source_type == 2), mirroring load_m3u_text gzip handling
        headers = {
            "User-Agent": config.m3u_user_agent or _DEFAULT_USER_AGENT,
            "Accept": "*/*",
            "Accept-Encoding": "gzip",
        }
        if http_get_bytes is not None:
            raw = http_get_bytes(location, headers)
        else:
            req = urllib.request.Request(location, headers=headers)
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw = resp.read()
                encoding = (resp.headers.get("Content-Encoding") or "").lower()
                if encoding == "gzip" or raw[:2] == b"\x1f\x8b":
                    raw = gzip.decompress(raw)
        if raw[:2] == b"\x1f\x8b":
            raw = gzip.decompress(raw)
        return raw.decode("utf-8", errors="replace")
    except Exception:
        return None


def _element_text(parent: ET.Element, tag: str) -> str:
    el = parent.find(tag)
    if el is not None and el.text:
        return el.text.strip()
    return ""


def parse_xmltv(content: str) -> Tuple[Dict[str, List[str]], Dict[str, List[IptvProgram]]]:
    """Parse XMLTV EPG text into (channel_names, programmes).

    channel_names maps channel id -> list of <display-name> texts.
    programmes maps channel id -> list of IptvProgram (start, stop, title,
    sub_title, desc, categories, icon). Malformed XML -> ({}, {}).
    """
    channel_names: Dict[str, List[str]] = {}
    programmes: Dict[str, List[IptvProgram]] = {}
    if not content:
        return channel_names, programmes
    try:
        # Encode to bytes so an XML encoding declaration (e.g. encoding="UTF-8")
        # is honored instead of raising "unicode strings with encoding declaration".
        root = ET.fromstring(content.encode("utf-8", errors="replace"))
    except ET.ParseError:
        return {}, {}

    for channel_el in root.findall("channel"):
        cid = (channel_el.get("id") or "").strip()
        if not cid:
            continue
        names = [
            (dn.text or "").strip()
            for dn in channel_el.findall("display-name")
            if (dn.text or "").strip()
        ]
        channel_names.setdefault(cid, []).extend(names)

    for prog_el in root.findall("programme"):
        cid = (prog_el.get("channel") or "").strip()
        if not cid:
            continue
        icon_el = prog_el.find("icon")
        programme = IptvProgram(
            channel_id=cid,
            start=prog_el.get("start") or "",
            stop=prog_el.get("stop") or "",
            title=_element_text(prog_el, "title"),
            sub_title=_element_text(prog_el, "sub-title"),
            desc=_element_text(prog_el, "desc"),
            categories=[
                (c.text or "").strip()
                for c in prog_el.findall("category")
                if (c.text or "").strip()
            ],
            icon=(icon_el.get("src") or "") if icon_el is not None else "",
        )
        programmes.setdefault(cid, []).append(programme)

    return channel_names, programmes


def match_iptv_channels(
    channels: List[IPTVChannel],
    channel_names: Dict[str, List[str]],
    programmes: Dict[str, List[IptvProgram]],
    clean_names: bool = True,
) -> List[IptvLiveChannel]:
    """Pair playlist channels with XMLTV EPG programmes.

    EPG matching priority: (1) tvg_id exact match against programme channel ids;
    (2) normalized-name match built from XMLTV <display-name> texts (both raw
    lowercased and normalize_channel_name-lowercased forms), trying channel.tvg_name
    then channel.name. Channels without a URL are skipped.
    """
    name_lookup: Dict[str, str] = {}
    for cid, display_names in channel_names.items():
        for display in display_names:
            if not display:
                continue
            raw_key = display.strip().lower()
            if raw_key:
                name_lookup.setdefault(raw_key, cid)
            norm_key = normalize_channel_name(display).lower()
            if norm_key:
                name_lookup.setdefault(norm_key, cid)

    live_channels: List[IptvLiveChannel] = []
    for index, channel in enumerate(channels):
        if not channel.url:
            continue
        channel_id = channel.tvg_id or f"iptv_{index}"
        display_name = clean_channel_name(channel.name) if clean_names else channel.name

        matched: List[IptvProgram] = []
        if channel.tvg_id and channel.tvg_id in programmes:
            matched = programmes[channel.tvg_id]
        else:
            for candidate in (channel.tvg_name, channel.name):
                if not candidate:
                    continue
                keys = (candidate.strip().lower(), normalize_channel_name(candidate).lower())
                for key in keys:
                    cid = name_lookup.get(key)
                    if cid and cid in programmes:
                        matched = programmes[cid]
                        break
                if matched:
                    break

        # Copy programmes so each live channel owns its channel_id binding
        attached = [replace(p, channel_id=channel_id) for p in matched]

        live_channels.append(
            IptvLiveChannel(
                channel_id=channel_id,
                name=display_name,
                url=channel.url,
                original_name=channel.name,
                tvg_logo=channel.tvg_logo,
                group_title=channel.group_title,
                chno=channel.chno,
                kodi_props=dict(channel.kodi_props),
                vlc_opts=dict(channel.vlc_opts),
                programmes=attached,
            )
        )
    return live_channels


def build_iptv_live_channels(
    config: SyncConfig,
    http_get_bytes: Optional[Callable[[str, Dict[str, str]], bytes]] = None,
) -> List[IptvLiveChannel]:
    """Orchestrate playlist load + XMLTV EPG load/parse + channel matching."""
    channels = load_iptv_playlist(config, http_get_bytes=http_get_bytes)
    epg_text = load_xmltv_epg(config, http_get_bytes=http_get_bytes)
    if epg_text:
        channel_names, programmes = parse_xmltv(epg_text)
    else:
        channel_names, programmes = {}, {}
    return match_iptv_channels(
        channels, channel_names, programmes, clean_names=config.iptv_clean_names
    )
