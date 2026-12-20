"""Robust M3U / M3U8 playlist loader, parser, and channel normalizer."""

import gzip
import os
import re
import time
import urllib.request
from typing import Callable, Dict, List, Optional, Tuple

from .models import IPTVChannel

# Attribute key="value" or key=value pairs in #EXTINF lines
_ATTR_RE = re.compile(r'([A-Za-z0-9_-]+)\s*=\s*(?:"([^"]*)"|\'([^\']*)\'|([^\s,]+))')

# Leading region prefixes on IPTV channel names: "US|", "[USA]", "UK:", "CA -", "|US|", "(US)"
_LEADING_REGION_RE = re.compile(
    r"^\s*(?:[\[\(\|]?\s*"
    r"(USA|US|UK|GB|CA|CAN|DE|GER|FR|ES|IT|AU|AUS|NZ|IE|NL|BE|ZA|BR|MX|INT|INTL|EN)"
    r"\s*[\]\)\|:\-]+\s*)+",
    re.IGNORECASE,
)

# Region hints inside group-title like "US | SPORTS" or "UK: SKY SPORTS"
_GROUP_REGION_RE = re.compile(
    r"(?:^|[\s\|\[\(\-:/])(USA|US|UK|GB|CA|CAN|DE|GER|FR|ES|IT|AU|AUS|NZ|IE|ZA)(?:$|[\s\|\]\)\-:/])",
    re.IGNORECASE,
)

_REGION_CANONICAL = {
    "USA": "US",
    "US": "US",
    "UK": "UK",
    "GB": "UK",
    "CA": "CA",
    "CAN": "CA",
    "DE": "DE",
    "GER": "DE",
    "AU": "AU",
    "AUS": "AU",
    "INTL": "INT",
    "INT": "INT",
}

# Leading numeric indices like "01 | ", "123 - ", "#04 "
_LEADING_NUM_RE = re.compile(r"^\s*#?\d{1,4}\s*[\|\-:\.]\s*")

# Quality, codec, and noise tokens to strip from clean_name
_QUALITY_TOKENS_RE = re.compile(
    r"(?:^|[\s\|\[\(\-_/])("
    r"4K|UHD|2160P|FHD|1080P|1080I|HD|720P|SD|576P|480P|LQ|"
    r"60FPS|50FPS|30FPS|RAW|HEVC|H265|H\.265|H264|H\.264|X265|AAC|5\.1|"
    r"VIP|BACKUP|BK|BKUP|ALT|LOW|HIGH|PRIME|MULTI|SUB|"
    r"EAST|WEST|NATIONAL|NATL|FEED"
    r")(?=$|[\s\|\]\)\-_/])",
    re.IGNORECASE,
)

_TRAILING_BRACKETS_RE = re.compile(r"[\[\(\{]\s*[\]\)\}]")
_MULTI_SPACE_RE = re.compile(r"\s+")


def extract_region_tag(name: str, group_title: str = "") -> str:
    """Detect canonical country/region code from channel name or group title."""
    m = _LEADING_REGION_RE.match(name or "")
    if m:
        code = m.group(1).upper()
        return _REGION_CANONICAL.get(code, code)

    gm = _GROUP_REGION_RE.search(group_title or "")
    if gm:
        code = gm.group(1).upper()
        return _REGION_CANONICAL.get(code, code)
    return ""


def compute_quality_score(name: str, group_title: str = "") -> int:
    """Score channel stream quality based on standard IPTV naming markers."""
    haystack = f" {name} {group_title} ".upper()
    score = 0
    if re.search(r"\b(4K|UHD|2160P)\b", haystack):
        score += 12
    elif re.search(r"\b(FHD|1080P)\b", haystack):
        score += 8
    elif re.search(r"\b(HD|720P)\b", haystack):
        score += 5
    elif re.search(r"\b(SD|480P|LOW|LQ)\b", haystack):
        score -= 3

    if re.search(r"\b(60FPS|50FPS|RAW)\b", haystack):
        score += 6
    if re.search(r"\b(HEVC|H265|H\.265)\b", haystack):
        score += 1
    if re.search(r"\b(BACKUP|BK|BKUP|TEST|BROKEN)\b", haystack):
        score -= 5
    return score


def normalize_channel_name(name: str) -> str:
    """Strip country prefixes, stream quality tags, and noise while keeping core network identity."""
    text = (name or "").strip()
    text = _LEADING_REGION_RE.sub("", text)
    text = _LEADING_NUM_RE.sub("", text)
    # Remove bracketed region/quality wrappers like [US], (HD), (East)
    text = re.sub(
        r"[\[\(]\s*(?:US|USA|UK|CA|HD|FHD|UHD|4K|SD|60FPS|50FPS|RAW|HEVC|H265|EAST|WEST|BACKUP|VIP|1080P|720P)\s*[\]\)]",
        " ",
        text,
        flags=re.IGNORECASE,
    )
    # Strip quality/noise tokens iteratively in case two appear back-to-back
    for _ in range(3):
        updated = _QUALITY_TOKENS_RE.sub(" ", text)
        if updated == text:
            break
        text = updated

    text = _TRAILING_BRACKETS_RE.sub(" ", text)
    # Strip dangling separators at start/end
    text = re.sub(r"^[\s\|\-:/•·]+|[\s\|\-:/•·]+$", "", text)
    text = _MULTI_SPACE_RE.sub(" ", text).strip()
    return text


def _split_extinf_header(line: str) -> Tuple[str, str]:
    """Split '#EXTINF:-1 attr="val,with,comma",Display Name' into (header, display_name)."""
    in_double = False
    in_single = False
    split_idx = -1
    for i, ch in enumerate(line):
        if ch == '"' and not in_single:
            in_double = not in_double
        elif ch == "'" and not in_double:
            in_single = not in_single
        elif ch == "," and not in_double and not in_single:
            split_idx = i
            break
    if split_idx == -1:
        return line, ""
    return line[:split_idx], line[split_idx + 1 :].strip()


def _parse_attrs(header: str) -> Dict[str, str]:
    attrs: Dict[str, str] = {}
    for m in _ATTR_RE.finditer(header):
        key = m.group(1).lower()
        val = m.group(2) if m.group(2) is not None else (
            m.group(3) if m.group(3) is not None else (m.group(4) or "")
        )
        attrs[key] = val.strip()
    return attrs


def parse_m3u_content(
    content: str,
    include_groups: Optional[List[str]] = None,
    exclude_groups: Optional[List[str]] = None,
    allow_vod_urls: bool = False,
) -> List[IPTVChannel]:
    """Parse raw M3U/M3U8 text into filtered and normalized IPTVChannel objects.

    When allow_vod_urls is True, stream URLs containing '/movie/' or '/series/' are
    kept (needed for VOD playlists, which would otherwise be filtered out).
    """
    inc = [g.strip().lower() for g in (include_groups or []) if g.strip()]
    exc = [g.strip().lower() for g in (exclude_groups or []) if g.strip()]

    channels: List[IPTVChannel] = []
    pending_attrs: Optional[Dict[str, str]] = None
    pending_name: str = ""
    pending_group: str = ""
    pending_kodi_props: Dict[str, str] = {}
    pending_vlc_opts: Dict[str, str] = {}

    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line:
            continue

        upper = line.upper()
        if upper.startswith("#EXTM3U"):
            continue

        if upper.startswith("#EXTINF:"):
            header, display_name = _split_extinf_header(line[8:])
            pending_attrs = _parse_attrs(header)
            pending_name = display_name or pending_attrs.get("tvg-name", "")
            pending_group = pending_attrs.get("group-title", "")
            pending_kodi_props = {}
            pending_vlc_opts = {}
            continue

        if upper.startswith("#EXTGRP:"):
            grp = line[8:].strip()
            if grp and not pending_group:
                pending_group = grp
            continue

        if upper.startswith("#KODIPROP:"):
            kv = line[10:].strip()
            if "=" in kv:
                k, v = kv.split("=", 1)
                pending_kodi_props[k.strip()] = v.strip()
            continue

        if upper.startswith("#EXTVLCOPT:"):
            kv = line[11:].strip()
            if "=" in kv:
                k, v = kv.split("=", 1)
                pending_vlc_opts[k.strip()] = v.strip()
            continue

        if line.startswith("#"):
            continue

        # Stream URL line
        if pending_attrs is None:
            continue

        url = line
        group_lower = pending_group.lower()
        name_lower = pending_name.lower()

        if inc and not any(tok in group_lower for tok in inc):
            pending_attrs = None
            continue

        if exc and any(tok in group_lower for tok in exc):
            pending_attrs = None
            continue

        # Skip obvious non-live movie/VOD URLs if group didn't catch them
        if not allow_vod_urls and ("/movie/" in url.lower() or "/series/" in url.lower()):
            pending_attrs = None
            continue

        tvg_name = pending_attrs.get("tvg-name", "")
        display = pending_name or tvg_name or url
        region = extract_region_tag(display, pending_group)
        if not region and tvg_name:
            region = extract_region_tag(tvg_name, pending_group)

        clean = normalize_channel_name(display)
        if not clean and tvg_name:
            clean = normalize_channel_name(tvg_name)

        quality = compute_quality_score(display, pending_group)

        channels.append(
            IPTVChannel(
                name=display,
                url=url,
                tvg_id=pending_attrs.get("tvg-id", ""),
                tvg_name=tvg_name,
                tvg_logo=pending_attrs.get("tvg-logo", ""),
                group_title=pending_group,
                chno=pending_attrs.get("tvg-chno") or pending_attrs.get("channel-id", ""),
                kodi_props=dict(pending_kodi_props),
                vlc_opts=dict(pending_vlc_opts),
                raw_attrs=dict(pending_attrs),
                clean_name=clean,
                region_tag=region,
                quality_score=quality,
            )
        )
        pending_attrs = None

    return channels


def load_m3u_text(
    source_type: int,
    m3u_url: str = "",
    m3u_file: str = "",
    user_agent: str = "Mozilla/5.0 (Kodi SportsDB Live Sports PVR)",
    cache_path: Optional[str] = None,
    cache_minutes: int = 60,
    http_get_bytes: Optional[Callable[[str, Dict[str, str]], bytes]] = None,
) -> str:
    """Load M3U playlist content from URL (with optional disk cache) or local file."""
    if source_type == 1:
        if not m3u_file:
            raise ValueError("Local M3U playlist file path is not configured.")
        if not os.path.isfile(m3u_file):
            raise FileNotFoundError(f"M3U file not found: {m3u_file}")
        with open(m3u_file, "rb") as f:
            raw = f.read()
        if raw[:2] == b"\x1f\x8b":
            raw = gzip.decompress(raw)
        return raw.decode("utf-8", errors="replace")

    # Remote URL
    if not m3u_url:
        raise ValueError("Remote M3U playlist URL is not configured.")

    if cache_path and cache_minutes > 0 and os.path.isfile(cache_path):
        age_seconds = time.time() - os.path.getmtime(cache_path)
        if age_seconds <= cache_minutes * 60:
            with open(cache_path, "r", encoding="utf-8", errors="replace") as f:
                cached = f.read()
            if cached.strip():
                return cached

    headers = {
        "User-Agent": user_agent or "Mozilla/5.0 (Kodi SportsDB Live Sports PVR)",
        "Accept": "*/*",
        "Accept-Encoding": "gzip",
    }

    if http_get_bytes is not None:
        raw = http_get_bytes(m3u_url, headers)
    else:
        req = urllib.request.Request(m3u_url, headers=headers)
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read()
            encoding = (resp.headers.get("Content-Encoding") or "").lower()
            if encoding == "gzip" or raw[:2] == b"\x1f\x8b":
                raw = gzip.decompress(raw)

    if raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    text = raw.decode("utf-8", errors="replace")

    if cache_path and cache_minutes > 0 and text.strip():
        os.makedirs(os.path.dirname(cache_path), exist_ok=True)
        tmp = cache_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, cache_path)

    return text
