"""Offline unit tests for the TMDB and StashDB metadata clients (no network)."""

import json
import os
import sys
import unittest
import urllib.parse

ADDON_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ADDON_ROOT not in sys.path:
    sys.path.insert(0, ADDON_ROOT)

from resources.lib.models import VodMetadata
from resources.lib.stashdb_client import STASHDB_ENDPOINT, StashDbClient
from resources.lib.tmdb_client import (
    TMDB_API_BASE,
    TMDB_IMAGE_BASE,
    TmdbClient,
    tmdb_image_url,
)

MOVIE_SEARCH = {
    "results": [
        {
            "id": 550,
            "title": "Fight Club",
            "overview": "A ticking-time-bomb insomniac...",
            "release_date": "1999-10-15",
            "poster_path": "/pB8BM7pdSp6B6Ih7QZ4DrQ3JkOD.jpg",
            "backdrop_path": "/hZkgoQYus5vegHoetLkCJzb17zJ.jpg",
            "genre_ids": [18, 53],
        },
        {"id": 551, "title": "Second Result Should Be Ignored"},
    ]
}
TV_SEARCH = {
    "results": [
        {
            "id": 1399,
            "name": "Game of Thrones",
            "overview": "Seven noble families fight...",
            "first_air_date": "2011-04-17",
            "poster_path": "/got_poster.jpg",
            "backdrop_path": "/got_backdrop.jpg",
            "genre_ids": [10765],
        }
    ]
}
MOVIE_GENRES = {"genres": [{"id": 18, "name": "Drama"}, {"id": 53, "name": "Thriller"}]}
TV_GENRES = {"genres": [{"id": 10765, "name": "Sci-Fi & Fantasy"}]}

SCENE_RESPONSE = {
    "data": {
        "searchScenes": {
            "count": 1,
            "scenes": [
                {
                    "id": "abc123",
                    "title": "Example Scene",
                    "details": "A detailed description.",
                    "date": "2024-05-06",
                    "images": [
                        {"url": "https://cdn.stashdb.org/images/ab/cd/abc123-cover.jpg"}
                    ],
                    "studio": {"name": "Example Studio"},
                    "performers": [
                        {"performer": {"name": "Performer One"}},
                        {"performer": {"name": "Performer Two"}},
                    ],
                }
            ],
        }
    }
}


def _tmdb_fake(calls, responses, fail_suffixes=(), raw_override=None):
    """Fake http_get_bytes: responses is a list of (path_suffix, payload) pairs."""

    def fake_get(url, headers):
        calls.append((url, dict(headers)))
        path = urllib.parse.urlparse(url).path
        for suffix in fail_suffixes:
            if path.endswith(suffix):
                raise OSError("simulated network failure")
        if raw_override is not None:
            return raw_override
        for suffix, payload in responses:
            if path.endswith(suffix):
                return json.dumps(payload).encode("utf-8")
        raise AssertionError("unexpected URL: " + url)

    return fake_get


def _stashdb_fake(calls, payload=None, fail=False, raw_override=None):
    """Fake http_post_bytes(url, headers, body) -> bytes."""

    def fake_post(url, headers, body):
        calls.append((url, dict(headers), body))
        if fail:
            raise OSError("simulated network failure")
        if raw_override is not None:
            return raw_override
        return json.dumps(payload).encode("utf-8")

    return fake_post


def _query_params(url):
    return urllib.parse.parse_qs(urllib.parse.urlparse(url).query)


class TestTmdbImageUrl(unittest.TestCase):
    def test_empty_path_returns_empty(self) -> None:
        self.assertEqual(tmdb_image_url(""), "")

    def test_builds_url_with_default_and_custom_size(self) -> None:
        self.assertEqual(
            tmdb_image_url("/abc.jpg"), TMDB_IMAGE_BASE + "w500/abc.jpg"
        )
        self.assertEqual(
            tmdb_image_url("/abc.jpg", "original"),
            TMDB_IMAGE_BASE + "original/abc.jpg",
        )


class TestTmdbSearch(unittest.TestCase):
    def setUp(self) -> None:
        self.calls = []

    def _client(self, responses, **kwargs):
        return TmdbClient(
            api_key="test-key",
            http_get_bytes=_tmdb_fake(self.calls, responses, **kwargs),
        )

    def test_search_movie_url_construction_and_mapping(self) -> None:
        client = self._client(
            [("/search/movie", MOVIE_SEARCH), ("/genre/movie/list", MOVIE_GENRES)]
        )
        md = client.search_movie("fight club", year="1999")

        self.assertIsInstance(md, VodMetadata)
        # Request URL: base + path + api_key + query + primary_release_year
        search_url = self.calls[0][0]
        self.assertTrue(search_url.startswith(TMDB_API_BASE + "/search/movie?"))
        params = _query_params(search_url)
        self.assertEqual(params["api_key"], ["test-key"])
        self.assertEqual(params["query"], ["fight club"])
        self.assertEqual(params["primary_release_year"], ["1999"])
        self.assertIn("User-Agent", self.calls[0][1])

        # Mapping of the FIRST result only
        self.assertEqual(md.media_type, "movie")
        self.assertEqual(md.title, "Fight Club")
        self.assertEqual(md.overview, "A ticking-time-bomb insomniac...")
        self.assertEqual(md.year, "1999")
        self.assertEqual(
            md.poster_url, TMDB_IMAGE_BASE + "w500/pB8BM7pdSp6B6Ih7QZ4DrQ3JkOD.jpg"
        )
        self.assertEqual(
            md.fanart_url, TMDB_IMAGE_BASE + "original/hZkgoQYus5vegHoetLkCJzb17zJ.jpg"
        )
        self.assertEqual(md.genres, ["Drama", "Thriller"])
        self.assertEqual(md.external_id, "tmdb-550")

    def test_primary_release_year_only_for_four_digit_year(self) -> None:
        for year, expected in (("", False), ("99", False), ("19999", False), ("1999", True)):
            with self.subTest(year=year):
                self.calls.clear()
                client = self._client(
                    [("/search/movie", MOVIE_SEARCH), ("/genre/movie/list", MOVIE_GENRES)]
                )
                client.search_movie("fight club", year=year)
                params = _query_params(self.calls[0][0])
                self.assertEqual("primary_release_year" in params, expected)

    def test_search_tv_mapping(self) -> None:
        client = self._client(
            [("/search/tv", TV_SEARCH), ("/genre/tv/list", TV_GENRES)]
        )
        md = client.search_tv("game of thrones")

        self.assertIsInstance(md, VodMetadata)
        search_url = self.calls[0][0]
        self.assertTrue(search_url.startswith(TMDB_API_BASE + "/search/tv?"))
        self.assertEqual(_query_params(search_url)["query"], ["game of thrones"])

        self.assertEqual(md.media_type, "tv")
        self.assertEqual(md.title, "Game of Thrones")
        self.assertEqual(md.year, "2011")
        self.assertEqual(md.poster_url, TMDB_IMAGE_BASE + "w500/got_poster.jpg")
        self.assertEqual(md.fanart_url, TMDB_IMAGE_BASE + "original/got_backdrop.jpg")
        self.assertEqual(md.genres, ["Sci-Fi & Fantasy"])
        self.assertEqual(md.external_id, "tmdb-1399")

    def test_missing_images_yield_empty_urls(self) -> None:
        payload = {
            "results": [
                {
                    "id": 1,
                    "title": "No Art",
                    "release_date": "2020-01-01",
                    "poster_path": None,
                    "backdrop_path": None,
                    "genre_ids": [],
                }
            ]
        }
        client = self._client(
            [("/search/movie", payload), ("/genre/movie/list", MOVIE_GENRES)]
        )
        md = client.search_movie("no art")
        self.assertIsNotNone(md)
        self.assertEqual(md.poster_url, "")
        self.assertEqual(md.fanart_url, "")
        self.assertEqual(md.genres, [])

    def test_empty_results_return_none(self) -> None:
        client = self._client([("/search/movie", {"results": []})])
        self.assertIsNone(client.search_movie("nothing"))

    def test_network_error_returns_none_and_does_not_raise(self) -> None:
        client = self._client([], fail_suffixes=("/search/movie",))
        self.assertIsNone(client.search_movie("boom"))
        client_tv = self._client([], fail_suffixes=("/search/tv",))
        self.assertIsNone(client_tv.search_tv("boom"))

    def test_invalid_json_returns_none(self) -> None:
        client = self._client([], raw_override=b"<html>not json</html>")
        self.assertIsNone(client.search_movie("boom"))


class TestTmdbGenres(unittest.TestCase):
    def test_genre_caching_per_instance(self) -> None:
        calls = []
        client = TmdbClient(
            api_key="k",
            http_get_bytes=_tmdb_fake(
                calls,
                [("/genre/movie/list", MOVIE_GENRES), ("/genre/tv/list", TV_GENRES)],
            ),
        )
        self.assertEqual(client.movie_genres(), {18: "Drama", 53: "Thriller"})
        self.assertEqual(client.movie_genres(), {18: "Drama", 53: "Thriller"})
        self.assertEqual(client.tv_genres(), {10765: "Sci-Fi & Fantasy"})
        self.assertEqual(client.tv_genres(), {10765: "Sci-Fi & Fantasy"})
        # Each genre list fetched exactly once despite four calls
        movie_fetches = [c for c in calls if c[0].split("?")[0].endswith("/genre/movie/list")]
        tv_fetches = [c for c in calls if c[0].split("?")[0].endswith("/genre/tv/list")]
        self.assertEqual(len(movie_fetches), 1)
        self.assertEqual(len(tv_fetches), 1)

    def test_genre_error_returns_empty_dict(self) -> None:
        calls = []
        client = TmdbClient(
            api_key="k",
            http_get_bytes=_tmdb_fake(calls, [], fail_suffixes=("/genre/movie/list",)),
        )
        self.assertEqual(client.movie_genres(), {})
        self.assertEqual(client.movie_genres(), {})
        self.assertEqual(len(calls), 1)  # failure cached, no re-fetch


class TestStashDbClient(unittest.TestCase):
    def setUp(self) -> None:
        self.calls = []

    def _client(self, payload=None, **kwargs):
        return StashDbClient(
            api_key="secret",
            http_post_bytes=_stashdb_fake(self.calls, payload, **kwargs),
        )

    def test_request_body_headers_and_response_mapping(self) -> None:
        client = self._client(SCENE_RESPONSE)
        md = client.search_scene("example scene")

        self.assertIsInstance(md, VodMetadata)
        url, headers, body = self.calls[0]
        self.assertEqual(url, STASHDB_ENDPOINT)
        self.assertEqual(headers["ApiKey"], "secret")
        self.assertEqual(headers["Content-Type"], "application/json")

        payload = json.loads(body.decode("utf-8"))
        self.assertEqual(payload["variables"], {"search": "example scene"})
        self.assertIn("searchScenes", payload["query"])
        self.assertIn("per_page: 5", payload["query"])
        self.assertIn("images", payload["query"])

        self.assertEqual(md.media_type, "adult")
        self.assertEqual(md.title, "Example Scene")
        self.assertEqual(md.overview, "A detailed description.")
        self.assertEqual(md.date, "2024-05-06")
        self.assertEqual(md.year, "2024")
        self.assertEqual(
            md.poster_url, "https://cdn.stashdb.org/images/ab/cd/abc123-cover.jpg"
        )
        self.assertEqual(md.studio, "Example Studio")
        self.assertEqual(md.performers, ["Performer One", "Performer Two"])
        self.assertEqual(md.external_id, "stashdb-abc123")

    def test_custom_endpoint_is_used(self) -> None:
        client = StashDbClient(
            api_key="k",
            endpoint="https://stash.example.org/graphql",
            http_post_bytes=_stashdb_fake(self.calls, SCENE_RESPONSE),
        )
        client.search_scene("x")
        self.assertEqual(self.calls[0][0], "https://stash.example.org/graphql")

    def test_first_scene_only(self) -> None:
        payload = {
            "data": {
                "searchScenes": {
                    "count": 2,
                    "scenes": [
                        {"id": "first", "title": "First Scene"},
                        {"id": "second", "title": "Second Scene"},
                    ],
                }
            }
        }
        client = self._client(payload)
        md = client.search_scene("x")
        self.assertEqual(md.title, "First Scene")
        self.assertEqual(md.external_id, "stashdb-first")

    def test_missing_images_studio_and_performers(self) -> None:
        payload = {
            "data": {
                "searchScenes": {
                    "count": 1,
                    "scenes": [{"id": "s1", "title": "Bare", "date": "2023-01-02"}],
                }
            }
        }
        client = self._client(payload)
        md = client.search_scene("x")
        self.assertEqual(md.poster_url, "")
        self.assertEqual(md.studio, "")
        self.assertEqual(md.performers, [])
        self.assertEqual(md.year, "2023")

    def test_graphql_errors_return_none(self) -> None:
        client = self._client({"errors": [{"message": "bad query"}]})
        self.assertIsNone(client.search_scene("x"))

    def test_empty_scenes_return_none(self) -> None:
        client = self._client({"data": {"searchScenes": {"count": 0, "scenes": []}}})
        self.assertIsNone(client.search_scene("x"))

    def test_network_error_returns_none_and_does_not_raise(self) -> None:
        client = self._client(fail=True)
        self.assertIsNone(client.search_scene("x"))

    def test_invalid_json_returns_none(self) -> None:
        client = self._client(raw_override=b"<html>bad gateway</html>")
        self.assertIsNone(client.search_scene("x"))


if __name__ == "__main__":
    unittest.main()
