"""IPTV channel health checker for liveness, latency, and real stream quality verification."""

import concurrent.futures
import gzip
import json
import os
import re
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from .models import ChannelHealth, IPTVChannel

HEALTH_CACHE_FILENAME = "health_cache.json"

_DEFAULT_UA = "Mozilla/5.0 (Kodi SportsDB Live Sports PVR/2.1)"
_PLAYLIST_MAX_BYTES = 65536
_STREAM_SAMPLE_BYTES = 8192
_SEGMENT_SAMPLE_BYTES = 4096

_HLS_BANDWIDTH_RE = re.compile(r"BANDWIDTH=(\d+)", re.IGNORECASE)
_HLS_RES_RE = re.compile(r"RESOLUTION=(\d+)x(\d+)", re.IGNORECASE)
_HLS_FPS_RE = re.compile(r"FRAME-RATE=([0-9]+(?:\.[0-9]+)?)", re.IGNORECASE)

_HTML_PREFIXES = (
    b"<!doctype",
    b"<html",
    b"<head",
    b"<body",
    b"<title",
    b"<script",
    b"<center",
)

_NON_MEDIA_TEXT_HINTS = (
    "404 not found",
    "403 forbidden",
    "unauthorized",
    "access denied",
    "stream offline",
    "channel offline",
    "invalid credentials",
    "account expired",
    "max connections",
)


def _split_kodi_url(raw_url: str) -> Tuple[str, Dict[str, str]]:
    """Split a Kodi-style 'http://url|Header=Val&...' string into (clean_url, headers)."""
    url = (raw_url or "").strip()
    if "|" not in url:
        return url, {}
    base, header_qs = url.split("|", 1)
    headers: Dict[str, str] = {}
    for k, v in urllib.parse.parse_qsl(header_qs, keep_blank_values=False):
        if k.strip():
            headers[k.strip()] = v.strip()
    return base.strip(), headers


def _build_probe_headers(channel: IPTVChannel, default_user_agent: str) -> Tuple[str, Dict[str, str]]:
    """Resolve clean request URL and merged HTTP headers for an IPTVChannel."""
    clean_url, pipe_headers = _split_kodi_url(channel.url)
    headers: Dict[str, str] = {
        "User-Agent": default_user_agent or _DEFAULT_UA,
        "Accept": "*/*",
        "Connection": "close",
    }
    if "http-user-agent" in channel.vlc_opts:
        headers["User-Agent"] = channel.vlc_opts["http-user-agent"]
    if "http-referrer" in channel.vlc_opts:
        headers["Referer"] = channel.vlc_opts["http-referrer"]

    stream_hdrs = channel.kodi_props.get("inputstream.adaptive.stream_headers", "")
    if stream_hdrs:
        for k, v in urllib.parse.parse_qsl(stream_hdrs, keep_blank_values=False):
            if k.strip():
                headers[k.strip()] = v.strip()

    for k, v in pipe_headers.items():
        headers[k] = v
    headers["Connection"] = "close"
    return clean_url, headers


def _looks_like_html_or_error(data: bytes, content_type: str = "") -> bool:
    ct = (content_type or "").lower()
    if "text/html" in ct:
        return True
    sample = data.lstrip(b"\xef\xbb\xbf \t\r\n")[:512]
    lower_b = sample.lower()
    if any(lower_b.startswith(prefix) for prefix in _HTML_PREFIXES):
        return True
    if lower_b.startswith(b"{") and (b'"error"' in lower_b or b'"status":false' in lower_b):
        return True
    if lower_b.startswith(b"<?xml") and b"<mpd" not in lower_b:
        return True
    if "text/plain" in ct or "application/json" in ct:
        text = sample.decode("utf-8", errors="ignore").lower()
        if any(hint in text for hint in _NON_MEDIA_TEXT_HINTS):
            return True
    return False


def _has_mpegts_sync(data: bytes) -> bool:
    """Return True if data exhibits MPEG-TS 0x47 sync bytes at 188- or 192-byte stride."""
    n = len(data)
    if n < 376:
        return False
    for stride in (188, 192):
        limit = min(stride, n - stride)
        for offset in range(limit):
            if data[offset] == 0x47 and data[offset + stride] == 0x47:
                if offset + 2 * stride >= n or data[offset + 2 * stride] == 0x47:
                    return True
    return False


def _has_video_magic(data: bytes) -> bool:
    if len(data) < 12:
        return False
    if data.startswith(b"FLV"):
        return True
    if data.startswith(b"\x1a\x45\xdf\xa3"):  # Matroska / WebM
        return True
    if b"ftyp" in data[:32] or b"moof" in data[:32]:  # MP4 / fMP4
        return True
    if data.startswith(b"OggS"):
        return True
    return False


def _parse_hls_master(text: str) -> Tuple[int, float, int, Optional[str]]:
    """Parse HLS master playlist for max resolution height, fps, bandwidth kbps, and best variant URI."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    best_height = 0
    best_fps = 0.0
    best_bw_kbps = 0
    best_uri: Optional[str] = None
    best_rank = (-1, -1, -1.0)

    i = 0
    while i < len(lines):
        line = lines[i]
        if line.upper().startswith("#EXT-X-STREAM-INF:"):
            height = 0
            fps = 0.0
            bw_kbps = 0

            m_res = _HLS_RES_RE.search(line)
            if m_res:
                height = int(m_res.group(2))
            m_fps = _HLS_FPS_RE.search(line)
            if m_fps:
                fps = float(m_fps.group(1))
            m_bw = _HLS_BANDWIDTH_RE.search(line)
            if m_bw:
                bw_kbps = int(m_bw.group(1)) // 1000

            # Next non-comment line is the variant playlist URI
            uri = None
            j = i + 1
            while j < len(lines):
                if not lines[j].startswith("#"):
                    uri = lines[j]
                    break
                j += 1

            rank = (height, bw_kbps, fps)
            if uri and rank > best_rank:
                best_rank = rank
                best_height = height
                best_fps = fps
                best_bw_kbps = bw_kbps
                best_uri = uri
            i = j + 1 if uri else i + 1
        else:
            i += 1

    return best_height, best_fps, best_bw_kbps, best_uri


def _extract_hls_media_segments(text: str) -> List[str]:
    """Extract segment URIs from an HLS media playlist."""
    segments: List[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        segments.append(line)
    return segments


def compute_health_score(
    alive: bool,
    latency_ms: float = 0.0,
    resolution_height: int = 0,
    fps: float = 0.0,
    bandwidth_kbps: int = 0,
    stream_type: str = "",
) -> float:
    """Compute a 0..100 health/quality score from measured probe metrics."""
    if not alive:
        return 0.0
    if stream_type == "passthrough":
        return 60.0

    score = 50.0

    # Latency (TTFB) component: fast connections strongly preferred
    if latency_ms <= 250:
        score += 25.0
    elif latency_ms <= 600:
        score += 20.0
    elif latency_ms <= 1200:
        score += 14.0
    elif latency_ms <= 2500:
        score += 6.0
    elif latency_ms <= 4000:
        score += 0.0
    else:
        score -= 10.0

    # Real measured resolution/FPS/bitrate component
    if resolution_height >= 2160:
        score += 16.0
    elif resolution_height >= 1080:
        score += 12.0
    elif resolution_height >= 720:
        score += 7.0
    elif resolution_height > 0:
        score -= 4.0
    elif stream_type in ("mpegts", "hls", "dash"):
        score += 4.0

    if fps >= 50.0:
        score += 5.0
    elif fps >= 30.0:
        score += 1.0

    if bandwidth_kbps >= 6000:
        score += 4.0
    elif bandwidth_kbps >= 3000:
        score += 2.0
    elif 0 < bandwidth_kbps < 1200:
        score -= 3.0

    return round(max(1.0, min(100.0, score)), 2)


def _default_http_fetch_prefix(
    url: str,
    headers: Dict[str, str],
    timeout: float,
    max_bytes: int,
) -> Tuple[int, str, str, bytes, float]:
    """Perform a bounded HTTP GET and return (status, final_url, content_type, data, latency_ms)."""
    req = urllib.request.Request(url, headers=headers, method="GET")
    t0 = time.monotonic()
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        status = int(getattr(resp, "status", 200) or 200)
        final_url = resp.geturl() or url
        content_type = resp.headers.get("Content-Type") or ""
        encoding = (resp.headers.get("Content-Encoding") or "").lower()

        chunks: List[bytes] = []
        total = 0
        # Read small bounded prefix then close immediately so live streams don't hang
        while total < max_bytes:
            chunk = resp.read(min(4096, max_bytes - total))
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
            # For continuous live MPEG-TS streams, stop early once we have enough to verify sync
            if total >= 2048 and "mpegurl" not in content_type.lower() and not chunks[0].lstrip().startswith(b"#EXTM3U"):
                if "xml" not in content_type.lower() and "text/" not in content_type.lower():
                    break

        latency_ms = (time.monotonic() - t0) * 1000.0

    raw = b"".join(chunks)
    if encoding == "gzip" or raw[:2] == b"\x1f\x8b":
        try:
            raw = gzip.decompress(raw)
        except OSError:
            pass
    return status, final_url, content_type, raw, latency_ms


def _tcp_probe(host: str, port: int, timeout: float) -> Tuple[bool, float, str]:
    t0 = time.monotonic()
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True, (time.monotonic() - t0) * 1000.0, ""
    except OSError as exc:
        return False, (time.monotonic() - t0) * 1000.0, str(exc)


class ChannelHealthChecker:
    """Probes candidate IPTV streams with caching and per-host concurrency limits."""

    def __init__(
        self,
        timeout: float = 5.0,
        user_agent: str = _DEFAULT_UA,
        max_workers: int = 4,
        per_host_limit: int = 2,
        cache_path: Optional[str] = None,
        cache_minutes: int = 10,
        bypass_cache: bool = False,
        fetch_prefix_fn: Optional[
            Callable[[str, Dict[str, str], float, int], Tuple[int, str, str, bytes, float]]
        ] = None,
    ) -> None:
        self.timeout = max(1.0, float(timeout))
        self.user_agent = user_agent or _DEFAULT_UA
        self.max_workers = max(1, int(max_workers))
        self.per_host_limit = max(1, int(per_host_limit))
        self.cache_path = cache_path
        self.cache_ttl_seconds = max(0, int(cache_minutes)) * 60
        self.bypass_cache = bool(bypass_cache)
        self._fetch_prefix = fetch_prefix_fn or _default_http_fetch_prefix

        self._lock = threading.Lock()
        self._host_sems: Dict[str, threading.Semaphore] = {}
        self._inflight: Dict[str, threading.Event] = {}
        self._cache: Dict[str, ChannelHealth] = {}
        self._probed_urls: set = set()

        if not self.bypass_cache:
            self._load_disk_cache()

    def _load_disk_cache(self) -> None:
        if not self.cache_path or self.cache_ttl_seconds <= 0 or not os.path.isfile(self.cache_path):
            return
        now = time.time()
        try:
            with open(self.cache_path, "r", encoding="utf-8") as f:
                raw = json.load(f)
            if not isinstance(raw, dict):
                return
            for url, entry in raw.items():
                if not isinstance(entry, dict):
                    continue
                checked_at = float(entry.get("checked_at") or 0.0)
                if now - checked_at <= self.cache_ttl_seconds:
                    self._cache[url] = ChannelHealth(
                        url=url,
                        alive=bool(entry.get("alive")),
                        status_code=int(entry.get("status_code") or 0),
                        latency_ms=float(entry.get("latency_ms") or 0.0),
                        stream_type=str(entry.get("stream_type") or ""),
                        resolution_height=int(entry.get("resolution_height") or 0),
                        fps=float(entry.get("fps") or 0.0),
                        bandwidth_kbps=int(entry.get("bandwidth_kbps") or 0),
                        health_score=float(entry.get("health_score") or 0.0),
                        error=str(entry.get("error") or ""),
                        checked_at=checked_at,
                    )
        except (OSError, ValueError, TypeError):
            pass

    def save_disk_cache(self) -> None:
        """Persist recent health results atomically for reuse across rapid syncs."""
        if not self.cache_path or self.cache_ttl_seconds <= 0:
            return
        now = time.time()
        with self._lock:
            payload: Dict[str, Dict[str, Any]] = {}
            for url, h in self._cache.items():
                if now - h.checked_at <= self.cache_ttl_seconds:
                    payload[url] = {
                        "alive": h.alive,
                        "status_code": h.status_code,
                        "latency_ms": round(h.latency_ms, 1),
                        "stream_type": h.stream_type,
                        "resolution_height": h.resolution_height,
                        "fps": h.fps,
                        "bandwidth_kbps": h.bandwidth_kbps,
                        "health_score": h.health_score,
                        "error": h.error,
                        "checked_at": h.checked_at,
                    }
        try:
            parent = os.path.dirname(os.path.abspath(self.cache_path))
            if parent:
                os.makedirs(parent, exist_ok=True)
            tmp = f"{self.cache_path}.{os.getpid()}.tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(payload, f)
            os.replace(tmp, self.cache_path)
        except OSError:
            pass

    def _get_host_semaphore(self, host: str) -> threading.Semaphore:
        key = (host or "_default").lower()
        with self._lock:
            sem = self._host_sems.get(key)
            if sem is None:
                sem = threading.Semaphore(self.per_host_limit)
                self._host_sems[key] = sem
            return sem

    def _probe_http_stream(self, clean_url: str, headers: Dict[str, str], raw_url: str) -> ChannelHealth:
        now = time.time()
        try:
            status, final_url, content_type, data, latency_ms = self._fetch_prefix(
                clean_url, headers, self.timeout, _PLAYLIST_MAX_BYTES
            )
        except urllib.error.HTTPError as exc:
            code = int(exc.code or 0)
            exc.close()
            return ChannelHealth(
                url=raw_url,
                alive=False,
                status_code=code,
                stream_type="error",
                error=f"HTTP {code}",
                checked_at=now,
            )
        except (urllib.error.URLError, TimeoutError, socket.timeout, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            msg = str(reason) or exc.__class__.__name__
            if isinstance(exc, (TimeoutError, socket.timeout)) or "timed out" in msg.lower():
                msg = f"Timeout ({self.timeout:.0f}s)"
            return ChannelHealth(
                url=raw_url,
                alive=False,
                stream_type="error",
                error=msg[:80],
                checked_at=now,
            )

        if not (200 <= status < 300):
            return ChannelHealth(
                url=raw_url,
                alive=False,
                status_code=status,
                latency_ms=latency_ms,
                stream_type="error",
                error=f"HTTP {status}",
                checked_at=now,
            )

        if not data:
            return ChannelHealth(
                url=raw_url,
                alive=False,
                status_code=status,
                latency_ms=latency_ms,
                stream_type="invalid",
                error="Empty response",
                checked_at=now,
            )

        if _looks_like_html_or_error(data, content_type):
            return ChannelHealth(
                url=raw_url,
                alive=False,
                status_code=status,
                latency_ms=latency_ms,
                stream_type="invalid",
                error="HTML/error page instead of stream",
                checked_at=now,
            )

        stripped = data.lstrip(b"\xef\xbb\xbf \t\r\n")
        ct_lower = content_type.lower()

        # 1. HLS Playlist (.m3u8)
        if stripped.startswith(b"#EXTM3U") or ("mpegurl" in ct_lower and b"#EXT" in data[:1024]):
            return self._validate_hls(
                raw_url=raw_url,
                final_url=final_url,
                playlist_text=data.decode("utf-8", errors="replace"),
                headers=headers,
                status=status,
                latency_ms=latency_ms,
                now=now,
            )

        # 2. DASH Manifest (.mpd)
        if b"<MPD" in data[:1024] or b"<mpd" in data[:1024] or "dash+xml" in ct_lower:
            score = compute_health_score(True, latency_ms=latency_ms, stream_type="dash")
            return ChannelHealth(
                url=raw_url,
                alive=True,
                status_code=status,
                latency_ms=latency_ms,
                stream_type="dash",
                health_score=score,
                checked_at=now,
            )

        # 3. Direct MPEG-TS stream
        if _has_mpegts_sync(data):
            score = compute_health_score(True, latency_ms=latency_ms, stream_type="mpegts")
            return ChannelHealth(
                url=raw_url,
                alive=True,
                status_code=status,
                latency_ms=latency_ms,
                stream_type="mpegts",
                health_score=score,
                checked_at=now,
            )

        # 4. Other binary video containers or explicit video/octet-stream payloads
        if _has_video_magic(data) or (
            any(tok in ct_lower for tok in ("video/", "audio/", "application/octet-stream"))
            and len(data) >= 512
        ):
            score = compute_health_score(True, latency_ms=latency_ms, stream_type="video")
            return ChannelHealth(
                url=raw_url,
                alive=True,
                status_code=status,
                latency_ms=latency_ms,
                stream_type="video",
                health_score=score,
                checked_at=now,
            )

        return ChannelHealth(
            url=raw_url,
            alive=False,
            status_code=status,
            latency_ms=latency_ms,
            stream_type="invalid",
            error="Unrecognized non-video response",
            checked_at=now,
        )

    def _validate_hls(
        self,
        raw_url: str,
        final_url: str,
        playlist_text: str,
        headers: Dict[str, str],
        status: int,
        latency_ms: float,
        now: float,
    ) -> ChannelHealth:
        """Validate HLS master/media playlist and verify the latest live media segment."""
        res_height = 0
        fps = 0.0
        bw_kbps = 0
        media_text = playlist_text
        media_base_url = final_url

        if "#EXT-X-STREAM-INF" in playlist_text.upper():
            res_height, fps, bw_kbps, variant_uri = _parse_hls_master(playlist_text)
            if not variant_uri:
                return ChannelHealth(
                    url=raw_url,
                    alive=False,
                    status_code=status,
                    latency_ms=latency_ms,
                    stream_type="invalid",
                    error="HLS master has no playable variants",
                    checked_at=now,
                )
            variant_url = urllib.parse.urljoin(final_url, variant_uri)
            try:
                v_status, v_final, v_ct, v_data, v_lat = self._fetch_prefix(
                    variant_url, headers, self.timeout, _PLAYLIST_MAX_BYTES
                )
            except urllib.error.HTTPError as exc:
                code = int(exc.code or 0)
                exc.close()
                return ChannelHealth(
                    url=raw_url,
                    alive=False,
                    status_code=code,
                    latency_ms=latency_ms,
                    stream_type="error",
                    error=f"HLS variant HTTP {code}",
                    checked_at=now,
                )
            except (urllib.error.URLError, TimeoutError, socket.timeout, OSError) as exc:
                return ChannelHealth(
                    url=raw_url,
                    alive=False,
                    latency_ms=latency_ms,
                    stream_type="error",
                    error=f"HLS variant failed: {str(exc)[:50]}",
                    checked_at=now,
                )

            if not (200 <= v_status < 300) or not v_data or _looks_like_html_or_error(v_data, v_ct):
                return ChannelHealth(
                    url=raw_url,
                    alive=False,
                    status_code=v_status,
                    latency_ms=latency_ms + v_lat,
                    stream_type="invalid",
                    error=f"HLS variant invalid (HTTP {v_status})",
                    checked_at=now,
                )
            media_text = v_data.decode("utf-8", errors="replace")
            media_base_url = v_final
            latency_ms = max(latency_ms, v_lat)

        segments = _extract_hls_media_segments(media_text)
        if not segments or "#EXTINF" not in media_text.upper():
            return ChannelHealth(
                url=raw_url,
                alive=False,
                status_code=status,
                latency_ms=latency_ms,
                stream_type="invalid",
                error="Empty HLS media playlist",
                checked_at=now,
            )

        # Verify the most recent live segment actually serves media bytes
        seg_url = urllib.parse.urljoin(media_base_url, segments[-1])
        try:
            s_status, _s_final, s_ct, s_data, s_lat = self._fetch_prefix(
                seg_url, headers, self.timeout, _SEGMENT_SAMPLE_BYTES
            )
        except urllib.error.HTTPError as exc:
            code = int(exc.code or 0)
            exc.close()
            return ChannelHealth(
                url=raw_url,
                alive=False,
                status_code=code,
                latency_ms=latency_ms,
                stream_type="error",
                error=f"HLS segment HTTP {code}",
                checked_at=now,
            )
        except (urllib.error.URLError, TimeoutError, socket.timeout, OSError) as exc:
            return ChannelHealth(
                url=raw_url,
                alive=False,
                latency_ms=latency_ms,
                stream_type="error",
                error=f"HLS segment failed: {str(exc)[:50]}",
                checked_at=now,
            )

        if not (200 <= s_status < 300) or not s_data or _looks_like_html_or_error(s_data, s_ct):
            return ChannelHealth(
                url=raw_url,
                alive=False,
                status_code=s_status,
                latency_ms=latency_ms,
                stream_type="invalid",
                error=f"HLS segment invalid (HTTP {s_status})",
                checked_at=now,
            )

        effective_latency = round((latency_ms + s_lat) / 2.0, 1)
        score = compute_health_score(
            True,
            latency_ms=effective_latency,
            resolution_height=res_height,
            fps=fps,
            bandwidth_kbps=bw_kbps,
            stream_type="hls",
        )
        return ChannelHealth(
            url=raw_url,
            alive=True,
            status_code=status,
            latency_ms=effective_latency,
            stream_type="hls",
            resolution_height=res_height,
            fps=fps,
            bandwidth_kbps=bw_kbps,
            health_score=score,
            checked_at=now,
        )

    def probe_channel(self, channel: IPTVChannel) -> ChannelHealth:
        """Probe a single IPTVChannel, using thread-safe deduplication and caching."""
        raw_url = (channel.url or "").strip()
        if not raw_url:
            return ChannelHealth(
                url="",
                alive=False,
                stream_type="error",
                error="Missing stream URL",
                checked_at=time.time(),
            )

        # Fast-path cache / in-flight deduplication
        while True:
            with self._lock:
                cached = self._cache.get(raw_url)
                if cached is not None:
                    self._probed_urls.add(raw_url)
                    return cached
                inflight_ev = self._inflight.get(raw_url)
                if inflight_ev is None:
                    inflight_ev = threading.Event()
                    self._inflight[raw_url] = inflight_ev
                    break
            inflight_ev.wait(timeout=self.timeout * 3)

        result = ChannelHealth(
            url=raw_url,
            alive=False,
            stream_type="error",
            error="Probe failed",
            checked_at=time.time(),
        )
        try:
            clean_url, headers = _build_probe_headers(channel, self.user_agent)
            parsed = urllib.parse.urlparse(clean_url)
            scheme = (parsed.scheme or "").lower()

            if scheme in ("http", "https"):
                sem = self._get_host_semaphore(parsed.hostname or "")
                with sem:
                    result = self._probe_http_stream(clean_url, headers, raw_url)
            elif scheme in ("rtmp", "rtmps", "rtsp", "rtsps"):
                default_ports = {"rtmp": 1935, "rtmps": 443, "rtsp": 554, "rtsps": 322}
                host = parsed.hostname or ""
                port = parsed.port or default_ports[scheme]
                if not host:
                    result = ChannelHealth(
                        url=raw_url,
                        alive=False,
                        stream_type="error",
                        error="Missing host",
                        checked_at=time.time(),
                    )
                else:
                    sem = self._get_host_semaphore(host)
                    with sem:
                        ok, lat, err = _tcp_probe(host, port, self.timeout)
                    result = ChannelHealth(
                        url=raw_url,
                        alive=ok,
                        latency_ms=round(lat, 1),
                        stream_type=scheme if ok else "error",
                        health_score=compute_health_score(ok, latency_ms=lat, stream_type="video"),
                        error=err[:80] if not ok else "",
                        checked_at=time.time(),
                    )
            elif scheme in ("udp", "rtp", "plugin", "pvr"):
                result = ChannelHealth(
                    url=raw_url,
                    alive=True,
                    stream_type="passthrough",
                    health_score=60.0,
                    checked_at=time.time(),
                )
            else:
                result = ChannelHealth(
                    url=raw_url,
                    alive=False,
                    stream_type="error",
                    error=f"Unsupported scheme: {scheme or 'none'}",
                    checked_at=time.time(),
                )
        finally:
            with self._lock:
                self._cache[raw_url] = result
                self._probed_urls.add(raw_url)
                ev = self._inflight.pop(raw_url, None)
                if ev is not None:
                    ev.set()

        return result

    def probe_channels(self, channels: Sequence[IPTVChannel]) -> Dict[str, ChannelHealth]:
        """Probe a collection of channels concurrently (respecting per-host limits)."""
        unique_by_url: Dict[str, IPTVChannel] = {}
        for ch in channels:
            u = (ch.url or "").strip()
            if u and u not in unique_by_url:
                unique_by_url[u] = ch

        if not unique_by_url:
            return {}

        ch_list = list(unique_by_url.values())
        workers = min(self.max_workers, len(ch_list))
        results: Dict[str, ChannelHealth] = {}

        if workers <= 1:
            for ch in ch_list:
                results[ch.url] = self.probe_channel(ch)
        else:
            with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
                future_map = {pool.submit(self.probe_channel, ch): ch for ch in ch_list}
                for future in concurrent.futures.as_completed(future_map):
                    ch = future_map[future]
                    try:
                        results[ch.url] = future.result()
                    except Exception as exc:
                        results[ch.url] = ChannelHealth(
                            url=ch.url,
                            alive=False,
                            stream_type="error",
                            error=str(exc)[:80],
                            checked_at=time.time(),
                        )
        return results

    def combined_selection_score(
        self, match_score: float, channel: IPTVChannel, health: ChannelHealth
    ) -> float:
        """Combine matcher relevance score with measured stream health & real quality."""
        if not health.alive:
            return -1000.0 + match_score
        adjusted = match_score
        # When HLS reports actual resolution, discount name-based quality guess so real quality wins
        if health.resolution_height > 0:
            name_guess = max(-3, min(12, channel.quality_score))
            adjusted -= name_guess * 0.4
        adjusted += (health.health_score - 50.0) * 0.35
        return round(adjusted, 2)

    def select_best_candidates(
        self,
        ranked_candidates: Sequence[Tuple[float, IPTVChannel, str, str]],
        max_feeds: int = 1,
        max_candidates: int = 5,
        skip_unhealthy: bool = False,
    ) -> List[Tuple[float, IPTVChannel, str, str, ChannelHealth, str]]:
        """Probe top ranked candidates and return the best healthy feed(s) with diagnostic notes."""
        if not ranked_candidates:
            return []

        probe_count = max(max_feeds, max(1, int(max_candidates)))
        pool = list(ranked_candidates[:probe_count])
        health_map = self.probe_channels([item[1] for item in pool])

        orig_top_ch = pool[0][1]
        orig_top_health = health_map[orig_top_ch.url]

        healthy_ranked: List[Tuple[float, float, IPTVChannel, str, str, ChannelHealth]] = []
        for match_score, ch, b_label, reason in pool:
            h = health_map[ch.url]
            if h.alive:
                comb = self.combined_selection_score(match_score, ch, h)
                healthy_ranked.append((comb, match_score, ch, b_label, reason, h))

        if healthy_ranked:
            healthy_ranked.sort(
                key=lambda x: (-x[0], -x[5].health_score, x[5].latency_ms, x[2].name.lower())
            )
            chosen: List[Tuple[float, IPTVChannel, str, str, ChannelHealth, str]] = []
            for idx, (comb, _mscore, ch, b_label, reason, h) in enumerate(healthy_ranked[:max_feeds]):
                note = ""
                if idx == 0 and ch.url != orig_top_ch.url:
                    if not orig_top_health.alive:
                        note = (
                            f"Promoted over unhealthy '{orig_top_ch.name}' "
                            f"({orig_top_health.summary()})"
                        )
                    else:
                        note = (
                            f"Preferred healthier feed over '{orig_top_ch.name}' "
                            f"(health {int(round(h.health_score))} vs "
                            f"{int(round(orig_top_health.health_score))})"
                        )
                chosen.append((comb, ch, b_label, reason, h, note))
            return chosen

        # No probed candidate passed health check
        if skip_unhealthy:
            return []

        # Safe default: fall back to top matcher candidates with warning note
        fallback: List[Tuple[float, IPTVChannel, str, str, ChannelHealth, str]] = []
        for match_score, ch, b_label, reason in pool[:max_feeds]:
            h = health_map[ch.url]
            fallback.append(
                (
                    match_score,
                    ch,
                    b_label,
                    reason,
                    h,
                    f"Fallback: no healthy candidates found ({h.summary()})",
                )
            )
        return fallback

    def stats(self) -> Tuple[int, int]:
        """Return (unique_checked_count, unique_healthy_count) for this checker instance."""
        with self._lock:
            checked = len(self._probed_urls)
            healthy = sum(
                1 for u in self._probed_urls if u in self._cache and self._cache[u].alive
            )
            return checked, healthy
