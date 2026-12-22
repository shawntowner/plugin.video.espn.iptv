"""VOD classification, metadata enrichment, and Kodi library export.

Only movies and adult VOD are exported. Movies must match TMDB and adult items
must match StashDB; unmatched items are deliberately left out of the library.

Kodi-independent: never imports xbmc/xbmcaddon/xbmcgui/xbmcvfs at module top
level so unit tests run offline. Metadata clients (TmdbClient, StashDbClient)
are accessed via duck typing; see the TYPE_CHECKING imports for their interfaces.
"""

import json
import os
import re
import urllib.request
from typing import TYPE_CHECKING, Callable, Dict, List, Optional, Tuple
from xml.sax.saxutils import escape

from .m3u_parser import normalize_channel_name
from .models import IPTVChannel, VodItem, VodMetadata

if TYPE_CHECKING:
    from .stashdb_client import StashDbClient
    from .tmdb_client import TmdbClient

MANIFEST_NAME = ".iptv_suite_manifest.json"
MAX_VOD_M3U_ITEMS = 150

# Filesystem-unsafe characters plus control characters.
_UNSAFE_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]')
_WHITESPACE_RE = re.compile(r"\s+")
_TRAILING_DOTS_SPACES_RE = re.compile(r"[. ]+$")

_ADULT_KEYWORDS = ("xxx", "adult", "porn", "18+", "erotic")
_SHOW_KEYWORDS = ("series", "show", "shows", "tv")
_MOVIE_KEYWORDS = ("movie", "movies", "film", "films", "vod")
_YEAR_RE = re.compile(r"\b((?:19|20)\d{2})\b")
_WRAPPED_YEAR_RE = re.compile(r"[\(\[\{]\s*((?:19|20)\d{2})\s*[\)\]\}]")
_TRAILING_YEAR_RE = re.compile(r"(?:\s+|[-|:/•·]+)((?:19|20)\d{2})\s*$")
_DATE_YEAR_RE = re.compile(r"^(\d{4})")
_BRACKETED_CONTENT_RE = re.compile(r"\([^()]*\)|\[[^\[\]]*\]|\{[^{}]*\}")
_STRAY_BRACKETS_RE = re.compile(r"[\(\)\[\]\{\}]")
_FILE_EXT_RE = re.compile(
    r"\.(?:mp4|mkv|avi|mov|wmv|flv|ts|m3u8|m4v|webm|mpg|mpeg|iso)$",
    re.IGNORECASE,
)
_DOT_UNDERSCORE_RE = re.compile(r"[_.]+")
_DANGLING_SEP_RE = re.compile(r"^[\s\|\-:/•·,]+|[\s\|\-:/•·,]+$")
_VOD_NOISE_RE = re.compile(
    r"\b("
    r"WEB[\s\-]?DL|WEB[\s\-]?RIP|BLU[\s\-]?RAY|BD[\s\-]?RIP|BR[\s\-]?RIP|"
    r"DVD[\s\-]?RIP|DVD[\s\-]?SCR|HD[\s\-]?RIP|HDTV|PDTV|TELESYNC|CAM|"
    r"SCREENER|REMUX|PROPER|REPACK|EXTENDED|UNRATED|THEATRICAL|IMAX|"
    r"DIRECTOR'?S?\s+CUT|HDR(?:10\+?)?|DOLBY\s+VISION|ATMOS|DTS[\s\-]?HD|DTS|"
    r"TRUEHD|EAC3|AC3|DDP?\s?5\s?1|AAC|FLAC|MP3|"
    r"X264|X265|H\s?264|H\s?265|HEVC|AVC|AV1|10BIT|8BIT|"
    r"2160P|1080P|1080I|720P|576P|480P|4K|UHD|FHD|HD|SD|LQ|"
    r"60FPS|50FPS|30FPS|RAW|MULTI|DUAL|DUBBED|SUBBED|VOSTFR|UNCUT|3D|XXX|VR"
    r")\b",
    re.IGNORECASE,
)

_DOWNLOAD_HEADERS = {"User-Agent": "Mozilla/5.0 (Kodi VOD Library Export)"}


def sanitize_folder_name(name: str) -> str:
    """Make a string safe for use as a file/folder name."""
    text = _UNSAFE_CHARS_RE.sub("", name or "")
    text = _WHITESPACE_RE.sub(" ", text).strip()
    text = _TRAILING_DOTS_SPACES_RE.sub("", text)
    return text or "Untitled"


def classify_vod_item(channel: IPTVChannel) -> str:
    """Return ``adult``, ``show``, or ``movie`` for a playlist group.

    Shows are still identified so the builder can skip them explicitly rather
    than accidentally treating a TV-series group as a movie group.
    """
    group = (channel.group_title or "").lower()
    if any(keyword in group for keyword in _ADULT_KEYWORDS):
        return "adult"
    if any(keyword in group for keyword in _SHOW_KEYWORDS):
        return "show"
    if any(keyword in group for keyword in _MOVIE_KEYWORDS):
        return "movie"
    return "movie"


def _extract_year(name: str) -> str:
    text = name or ""
    wrapped = _WRAPPED_YEAR_RE.findall(text)
    if wrapped:
        return wrapped[-1]
    matches = _YEAR_RE.findall(text)
    return matches[-1] if matches else ""


def clean_vod_search_name(name: str) -> str:
    """Clean an IPTV VOD stream name for TMDB/StashDB metadata search.

    Removes file extensions, anything inside brackets/parentheses/braces,
    leading region/number prefixes, quality/release/codec tags, dots/underscores,
    dangling separators, and trailing release years (when other text remains).
    """
    text = (name or "").strip()
    text = _FILE_EXT_RE.sub("", text)
    # Iteratively strip nested (...), [...], and {...} groups.
    for _ in range(5):
        updated = _BRACKETED_CONTENT_RE.sub(" ", text)
        if updated == text:
            break
        text = updated
    text = _STRAY_BRACKETS_RE.sub(" ", text)
    text = normalize_channel_name(text)
    text = _DOT_UNDERSCORE_RE.sub(" ", text)
    text = _VOD_NOISE_RE.sub(" ", text)
    text = _DANGLING_SEP_RE.sub("", text)
    text = _WHITESPACE_RE.sub(" ", text).strip()

    without_year = _TRAILING_YEAR_RE.sub("", text)
    without_year = _DANGLING_SEP_RE.sub("", without_year).strip()
    if without_year:
        text = without_year
    return text


def build_vod_items(
    channels: List[IPTVChannel],
    tmdb: "Optional[TmdbClient]" = None,
    stashdb: "Optional[StashDbClient]" = None,
) -> Tuple[List[VodItem], List[str]]:
    """Build metadata-matched movie and adult items from the newest M3U entries.

    The M3U is treated as append-ordered, so only its last 150 entries are
    processed. TV shows and entries without a TMDB/StashDB match are skipped;
    metadata lookup failures are collected without aborting the export.
    """
    items: List[VodItem] = []
    errors: List[str] = []
    for channel in channels[-MAX_VOD_M3U_ITEMS:]:
        category = classify_vod_item(channel)
        if category == "show":
            continue

        year = _extract_year(channel.name)
        cleaned = (
            clean_vod_search_name(channel.name)
            or normalize_channel_name(channel.name)
            or channel.name
        )
        item = VodItem(
            name=cleaned,
            url=channel.url,
            group_title=channel.group_title,
            tvg_logo=channel.tvg_logo,
            category=category,
        )
        try:
            metadata: Optional[VodMetadata] = None
            if category == "adult":
                if stashdb is not None:
                    metadata = stashdb.search_scene(cleaned)
            elif tmdb is not None:
                metadata = tmdb.search_movie(cleaned, year)
            if metadata is not None:
                item.metadata = metadata
                items.append(item)
        except Exception as exc:  # never raise on metadata lookup failure
            errors.append(f"{cleaned}: {exc}")
    return items, errors


def _metadata_year(metadata: Optional[VodMetadata]) -> str:
    """Best-effort release year: metadata.year, else leading year of date."""
    if metadata is None:
        return ""
    if metadata.year:
        return str(metadata.year)
    match = _DATE_YEAR_RE.match(metadata.date or "")
    return match.group(1) if match else ""


def _write_bytes(
    library_dir: str, rel_path: str, data: bytes, generated: set
) -> None:
    abs_path = os.path.join(library_dir, rel_path.replace("/", os.sep))
    os.makedirs(os.path.dirname(abs_path), exist_ok=True)
    with open(abs_path, "wb") as f:
        f.write(data)
    generated.add(rel_path)


def _write_text(library_dir: str, rel_path: str, text: str, generated: set) -> None:
    _write_bytes(library_dir, rel_path, text.encode("utf-8"), generated)


def _download_art(
    url: str,
    library_dir: str,
    rel_path: str,
    http_get_bytes: Optional[Callable[[str, Dict[str, str]], bytes]],
    generated: set,
) -> None:
    """Download an image to rel_path; silently ignore any failure."""
    if not url:
        return
    try:
        if http_get_bytes is not None:
            data = http_get_bytes(url, dict(_DOWNLOAD_HEADERS))
        else:
            req = urllib.request.Request(url, headers=dict(_DOWNLOAD_HEADERS))
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = resp.read()
        if data:
            _write_bytes(library_dir, rel_path, data, generated)
    except Exception:
        pass


def _genres_xml(metadata: Optional[VodMetadata]) -> List[str]:
    if metadata is None:
        return []
    return [f"  <genre>{escape(g)}</genre>" for g in (metadata.genres or []) if g]


def _uniqueid_xml(metadata: Optional[VodMetadata], id_type: str) -> str:
    if metadata is not None and metadata.external_id:
        return (
            f'  <uniqueid type="{id_type}" default="true">'
            f"{escape(metadata.external_id)}</uniqueid>"
        )
    return ""


def _movie_nfo(
    title: str,
    year: str,
    metadata: Optional[VodMetadata],
    id_type: str,
    plot_extra: Optional[List[str]] = None,
) -> str:
    lines = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>', "<movie>"]
    lines.append(f"  <title>{escape(title)}</title>")
    if year:
        lines.append(f"  <year>{escape(year)}</year>")
    plot_parts: List[str] = []
    if metadata is not None and metadata.overview:
        plot_parts.append(metadata.overview)
    if plot_extra:
        plot_parts.extend(plot_extra)
    if plot_parts:
        lines.append(f"  <plot>{escape(' | '.join(plot_parts))}</plot>")
    if metadata is not None:
        lines.extend(_genres_xml(metadata))
        if metadata.studio:
            lines.append(f"  <studio>{escape(metadata.studio)}</studio>")
        uniqueid = _uniqueid_xml(metadata, id_type)
        if uniqueid:
            lines.append(uniqueid)
    lines.append("</movie>")
    return "\n".join(lines) + "\n"


def _item_title(item: VodItem) -> str:
    if item.metadata is not None and item.metadata.title:
        return item.metadata.title
    return item.name


def _export_movie_item(
    item: VodItem,
    library_dir: str,
    http_get_bytes: Optional[Callable[[str, Dict[str, str]], bytes]],
    generated: set,
) -> None:
    metadata = item.metadata
    title = _item_title(item)
    year = _metadata_year(metadata)
    safe_title = sanitize_folder_name(title)
    folder_name = f"{safe_title} ({sanitize_folder_name(year)})" if year else safe_title
    base = f"Movies/{folder_name}"
    _write_text(library_dir, f"{base}/{safe_title}.strm", item.url, generated)
    _write_text(
        library_dir,
        f"{base}/{safe_title}.nfo",
        _movie_nfo(title, year, metadata, "tmdb"),
        generated,
    )
    if metadata is not None:
        _download_art(metadata.poster_url, library_dir, f"{base}/poster.jpg", http_get_bytes, generated)
        _download_art(metadata.fanart_url, library_dir, f"{base}/fanart.jpg", http_get_bytes, generated)


def _export_adult_item(
    item: VodItem,
    library_dir: str,
    http_get_bytes: Optional[Callable[[str, Dict[str, str]], bytes]],
    generated: set,
) -> None:
    metadata = item.metadata
    title = _item_title(item)
    year = _metadata_year(metadata)
    safe_title = sanitize_folder_name(title)
    base = f"Adult/{safe_title}"
    _write_text(library_dir, f"{base}/{safe_title}.strm", item.url, generated)
    plot_extra = None
    if metadata is not None and metadata.performers:
        performers = [p for p in metadata.performers if p]
        if performers:
            plot_extra = ["Performers: " + ", ".join(performers)]
    _write_text(
        library_dir,
        f"{base}/{safe_title}.nfo",
        _movie_nfo(title, year, metadata, "stashdb", plot_extra=plot_extra),
        generated,
    )
    if metadata is not None:
        _download_art(metadata.poster_url, library_dir, f"{base}/poster.jpg", http_get_bytes, generated)


def _sync_manifest(library_dir: str, generated: set) -> None:
    """Delete files from the previous manifest that are not regenerated.

    Only files listed in the previous manifest are ever deleted, and only
    when they resolve inside library_dir; all other files are left untouched.
    """
    manifest_path = os.path.join(library_dir, MANIFEST_NAME)
    previous: set = set()
    if os.path.isfile(manifest_path):
        try:
            with open(manifest_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                previous = {str(p) for p in data.get("files", [])}
        except (OSError, ValueError):
            previous = set()

    root = os.path.normpath(library_dir)
    for rel in sorted(previous - generated):
        abs_path = os.path.normpath(os.path.join(root, rel.replace("/", os.sep)))
        if abs_path == root or not abs_path.startswith(root + os.sep):
            continue  # never touch anything outside library_dir
        try:
            if os.path.isfile(abs_path):
                os.remove(abs_path)
        except OSError:
            pass

    # Prune directories left empty by the cleanup above.
    for dirpath, _dirnames, _filenames in os.walk(root, topdown=False):
        if os.path.normpath(dirpath) == root:
            continue
        try:
            if not os.listdir(dirpath):
                os.rmdir(dirpath)
        except OSError:
            pass

    tmp_path = manifest_path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump({"version": 1, "files": sorted(generated)}, f, indent=2)
    os.replace(tmp_path, manifest_path)


def export_vod_library(
    items: List[VodItem],
    library_dir: str,
    http_get_bytes: Optional[Callable[[str, Dict[str, str]], bytes]] = None,
    scan_callback: Optional[Callable[[], None]] = None,
) -> Dict[str, int]:
    """Export only metadata-matched movies and adult items as Kodi library files.

    Layout:
      Movies/<Title> (Year)/<Title>.strm|.nfo + poster.jpg/fanart.jpg
      Adult/<Title>/<Title>.strm|.nfo + poster.jpg

    The manifest removes stale files from earlier exports, including files from
    the old TV-show layout, without touching unrelated user files.
    """
    os.makedirs(library_dir, exist_ok=True)
    generated: set = set()
    counts = {"movie": 0, "adult": 0}

    for item in items:
        category = item.category
        # Keep this guard here as well as in build_vod_items so direct callers
        # cannot accidentally write unmatched or TV-show items to disk.
        if item.metadata is None or category not in counts:
            continue
        counts[category] += 1
        if category == "adult":
            _export_adult_item(item, library_dir, http_get_bytes, generated)
        else:
            _export_movie_item(item, library_dir, http_get_bytes, generated)

    _sync_manifest(library_dir, generated)
    if scan_callback is not None:
        scan_callback()
    return counts
