"""VOD classification, metadata enrichment, and Kodi library export.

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

# Filesystem-unsafe characters plus control characters.
_UNSAFE_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]')
_WHITESPACE_RE = re.compile(r"\s+")
_TRAILING_DOTS_SPACES_RE = re.compile(r"[. ]+$")
_EDGE_SEPARATORS = " |:-•·"

_ADULT_KEYWORDS = ("xxx", "adult", "porn", "18+", "erotic")
_SHOW_KEYWORDS = ("series", "show", "shows", "tv")
_MOVIE_KEYWORDS = ("movie", "movies", "film", "films", "vod")

# Season/episode patterns: S01E02, 1x02, "Season 1 Episode 2"
_SxxEyy_RE = re.compile(r"\bS(\d{1,2})E(\d{1,3})\b", re.IGNORECASE)
_NxNN_RE = re.compile(r"\b(\d{1,2})x(\d{1,3})\b")
_SEASON_EPISODE_RE = re.compile(
    r"\bSeason\s+(\d{1,2})\s+Episode\s+(\d{1,3})\b", re.IGNORECASE
)
_YEAR_RE = re.compile(r"\b((?:19|20)\d{2})\b")
_DATE_YEAR_RE = re.compile(r"^(\d{4})")

_DOWNLOAD_HEADERS = {"User-Agent": "Mozilla/5.0 (Kodi VOD Library Export)"}


def sanitize_folder_name(name: str) -> str:
    """Make a string safe for use as a file/folder name.

    Strips filesystem-unsafe characters (< > : " / \\ | ? * and control chars),
    collapses whitespace, and strips trailing dots/spaces. Falls back to
    "Untitled" when nothing usable remains.
    """
    text = _UNSAFE_CHARS_RE.sub("", name or "")
    text = _WHITESPACE_RE.sub(" ", text).strip()
    text = _TRAILING_DOTS_SPACES_RE.sub("", text)
    return text or "Untitled"


def classify_vod_item(channel: IPTVChannel) -> str:
    """Classify a VOD playlist entry by group_title keywords.

    Returns "adult", "show", or "movie" (default). Adult is checked first,
    then show, then movie.
    """
    group = (channel.group_title or "").lower()
    if any(keyword in group for keyword in _ADULT_KEYWORDS):
        return "adult"
    if any(keyword in group for keyword in _SHOW_KEYWORDS):
        return "show"
    if any(keyword in group for keyword in _MOVIE_KEYWORDS):
        return "movie"
    return "movie"


def detect_season_episode(name: str) -> Tuple[int, int, str]:
    """Detect S01E02 / 1x02 / "Season 1 Episode 2" patterns in a VOD entry name.

    Returns (season, episode, title_with_code_removed), or (0, 0, name) when
    no pattern is present.
    """
    text = name or ""
    for pattern in (_SxxEyy_RE, _NxNN_RE, _SEASON_EPISODE_RE):
        match = pattern.search(text)
        if match:
            season = int(match.group(1))
            episode = int(match.group(2))
            remainder = text[: match.start()] + " " + text[match.end() :]
            remainder = _WHITESPACE_RE.sub(" ", remainder).strip()
            remainder = remainder.strip(_EDGE_SEPARATORS).strip()
            return season, episode, remainder or text
    return 0, 0, text


def _extract_year(name: str) -> str:
    """Extract a 4-digit year (19xx/20xx) from a VOD entry name, if present."""
    match = _YEAR_RE.search(name or "")
    return match.group(1) if match else ""


def build_vod_items(
    channels: List[IPTVChannel],
    tmdb: "Optional[TmdbClient]" = None,
    stashdb: "Optional[StashDbClient]" = None,
) -> Tuple[List[VodItem], List[str]]:
    """Build classified VodItems from playlist channels and enrich metadata.

    Adult entries are looked up via stashdb.search_scene, movies via
    tmdb.search_movie (with a year extracted from the name when present), and
    shows via tmdb.search_tv. The query is the cleaned item name with any
    SxxEyy code removed. Metadata lookup failures never raise; unexpected
    exception messages are collected into the returned errors list.
    """
    items: List[VodItem] = []
    errors: List[str] = []
    for channel in channels:
        cleaned = normalize_channel_name(channel.name) or channel.name
        category = classify_vod_item(channel)
        item = VodItem(
            name=cleaned,
            url=channel.url,
            group_title=channel.group_title,
            tvg_logo=channel.tvg_logo,
            category=category,
        )
        season, episode, base_title = detect_season_episode(cleaned)
        if category == "show" and (season or episode):
            item.season = season
            item.episode = episode
            item.episode_title = base_title
        query = base_title or cleaned
        try:
            metadata: Optional[VodMetadata] = None
            if category == "adult":
                if stashdb is not None:
                    metadata = stashdb.search_scene(query)
            elif category == "show":
                if tmdb is not None:
                    metadata = tmdb.search_tv(query)
            else:
                if tmdb is not None:
                    metadata = tmdb.search_movie(query, _extract_year(cleaned))
            if metadata is not None:
                item.metadata = metadata
        except Exception as exc:  # never raise on metadata lookup failure
            errors.append(f"{cleaned}: {exc}")
        items.append(item)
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


def _tvshow_nfo(title: str, metadata: Optional[VodMetadata]) -> str:
    lines = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>', "<tvshow>"]
    lines.append(f"  <title>{escape(title)}</title>")
    if metadata is not None:
        if metadata.overview:
            lines.append(f"  <plot>{escape(metadata.overview)}</plot>")
        lines.extend(_genres_xml(metadata))
        uniqueid = _uniqueid_xml(metadata, "tmdb")
        if uniqueid:
            lines.append(uniqueid)
    lines.append("</tvshow>")
    return "\n".join(lines) + "\n"


def _episodedetails_nfo(
    title: str, season: int, episode: int, metadata: Optional[VodMetadata]
) -> str:
    lines = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        "<episodedetails>",
    ]
    lines.append(f"  <title>{escape(title)}</title>")
    if metadata is not None and metadata.overview:
        lines.append(f"  <plot>{escape(metadata.overview)}</plot>")
    lines.append(f"  <season>{season}</season>")
    lines.append(f"  <episode>{episode}</episode>")
    if metadata is not None:
        uniqueid = _uniqueid_xml(metadata, "tmdb")
        if uniqueid:
            lines.append(uniqueid)
    lines.append("</episodedetails>")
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


def _export_show_item(
    item: VodItem,
    library_dir: str,
    http_get_bytes: Optional[Callable[[str, Dict[str, str]], bytes]],
    generated: set,
    finalized_shows: set,
) -> None:
    metadata = item.metadata
    title = _item_title(item)
    safe_show = sanitize_folder_name(title)
    show_dir = f"TV Shows/{safe_show}"

    if item.season and item.episode:
        ep_title = item.episode_title or item.name or f"Episode {item.episode:02d}"
        ep_base = f"S{item.season:02d}E{item.episode:02d} - {sanitize_folder_name(ep_title)}"
        season_dir = f"{show_dir}/Season {item.season:02d}"
        _write_text(library_dir, f"{season_dir}/{ep_base}.strm", item.url, generated)
        _write_text(
            library_dir,
            f"{season_dir}/{ep_base}.nfo",
            _episodedetails_nfo(ep_title, item.season, item.episode, metadata),
            generated,
        )
    else:
        _write_text(library_dir, f"{show_dir}/{safe_show}.strm", item.url, generated)

    # tvshow.nfo and show-level art are written once per show
    if show_dir not in finalized_shows:
        finalized_shows.add(show_dir)
        _write_text(
            library_dir, f"{show_dir}/tvshow.nfo", _tvshow_nfo(title, metadata), generated
        )
        if metadata is not None:
            _download_art(metadata.poster_url, library_dir, f"{show_dir}/poster.jpg", http_get_bytes, generated)
            _download_art(metadata.fanart_url, library_dir, f"{show_dir}/fanart.jpg", http_get_bytes, generated)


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
    """Export VodItems as a Kodi library of .strm/.nfo files under library_dir.

    Layout:
      Movies/<Title> (Year)/<Title>.strm|.nfo + poster.jpg/fanart.jpg
      TV Shows/<Show>/Season XX/SXXEXX - <Episode>.strm|.nfo + tvshow.nfo
      TV Shows/<Show>/<Show>.strm + tvshow.nfo + art (shows without episodes)
      Adult/<Title>/<Title>.strm|.nfo + poster.jpg

    Maintains .iptv_suite_manifest.json so stale files from previous exports
    are removed on re-export. Returns per-category export counts.
    """
    os.makedirs(library_dir, exist_ok=True)
    generated: set = set()
    counts = {"movie": 0, "show": 0, "adult": 0}
    finalized_shows: set = set()

    for item in items:
        category = item.category if item.category in counts else "movie"
        counts[category] += 1
        if category == "adult":
            _export_adult_item(item, library_dir, http_get_bytes, generated)
        elif category == "show":
            _export_show_item(item, library_dir, http_get_bytes, generated, finalized_shows)
        else:
            _export_movie_item(item, library_dir, http_get_bytes, generated)

    _sync_manifest(library_dir, generated)
    if scan_callback is not None:
        scan_callback()
    return counts
