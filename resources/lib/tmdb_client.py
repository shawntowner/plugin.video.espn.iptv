"""TMDB metadata client for VOD enrichment.

Kodi-independent: uses only the Python standard library (urllib.request, json)
so unit tests run offline. Pass an injectable http_get_bytes callable to avoid
any real network access.
"""

import json
import urllib.parse
import urllib.request
from typing import Any, Callable, Dict, List, Optional

from .models import VodMetadata

TMDB_API_BASE = "https://api.themoviedb.org/3"
TMDB_IMAGE_BASE = "https://image.tmdb.org/t/p/"

_USER_AGENT = "Mozilla/5.0 (Kodi SportsDB Live Sports PVR)"


def tmdb_image_url(path: str, size: str = "w500") -> str:
    """Build a full TMDB image URL from an image path; "" when path is empty."""
    if not path:
        return ""
    return TMDB_IMAGE_BASE + size + path


class TmdbClient:
    """Searches TMDB for movies/TV shows and maps results to VodMetadata.

    All search_* methods swallow network/JSON errors and return None.
    """

    def __init__(
        self,
        api_key: str,
        http_get_bytes: Optional[Callable[[str, Dict[str, str]], bytes]] = None,
    ) -> None:
        self.api_key = api_key
        self.http_get_bytes = http_get_bytes
        self._movie_genres: Optional[Dict[int, str]] = None
        self._tv_genres: Optional[Dict[int, str]] = None

    def _get(self, path: str, params: Dict[str, Any]) -> dict:
        """GET TMDB_API_BASE + path with api_key and params as query string.

        Raises on any transport or JSON failure; callers decide whether to swallow.
        """
        query: Dict[str, Any] = {"api_key": self.api_key}
        query.update(params)
        url = TMDB_API_BASE + path + "?" + urllib.parse.urlencode(query)
        headers = {"User-Agent": _USER_AGENT}
        if self.http_get_bytes is not None:
            raw = self.http_get_bytes(url, headers)
        else:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw = resp.read()
        return json.loads(raw.decode("utf-8"))

    def _load_genres(self, path: str) -> Dict[int, str]:
        try:
            data = self._get(path, {})
            return {int(g["id"]): g["name"] for g in data.get("genres") or []}
        except Exception:
            return {}

    def movie_genres(self) -> Dict[int, str]:
        """Map of TMDB movie genre id -> name, cached per instance; {} on error."""
        if self._movie_genres is None:
            self._movie_genres = self._load_genres("/genre/movie/list")
        return self._movie_genres

    def tv_genres(self) -> Dict[int, str]:
        """Map of TMDB TV genre id -> name, cached per instance; {} on error."""
        if self._tv_genres is None:
            self._tv_genres = self._load_genres("/genre/tv/list")
        return self._tv_genres

    def _resolve_genres(self, genre_ids: List[int], media_type: str) -> List[str]:
        mapping = self.movie_genres() if media_type == "movie" else self.tv_genres()
        return [mapping[gid] for gid in genre_ids if gid in mapping]

    def _search(
        self,
        path: str,
        query: str,
        media_type: str,
        title_key: str,
        date_key: str,
        year: str = "",
    ) -> Optional[VodMetadata]:
        try:
            params: Dict[str, Any] = {"query": query}
            if year and len(year) == 4 and year.isdigit():
                params["primary_release_year"] = year
            data = self._get(path, params)
            results = data.get("results") or []
            if not results:
                return None
            first = results[0]
            date_str = first.get(date_key) or ""
            return VodMetadata(
                media_type=media_type,
                title=first.get(title_key) or "",
                overview=first.get("overview") or "",
                year=date_str[:4] if date_str else "",
                poster_url=tmdb_image_url(first.get("poster_path") or ""),
                fanart_url=tmdb_image_url(first.get("backdrop_path") or "", "original"),
                genres=self._resolve_genres(first.get("genre_ids") or [], media_type),
                external_id="tmdb-%s" % first.get("id", ""),
            )
        except Exception:
            return None

    def search_movie(self, query: str, year: str = "") -> Optional[VodMetadata]:
        """Search TMDB movies; maps the FIRST result only. None on any error."""
        return self._search(
            "/search/movie", query, media_type="movie",
            title_key="title", date_key="release_date", year=year,
        )

    def search_tv(self, query: str) -> Optional[VodMetadata]:
        """Search TMDB TV shows; maps the FIRST result only. None on any error."""
        return self._search(
            "/search/tv", query, media_type="tv",
            title_key="name", date_key="first_air_date",
        )
