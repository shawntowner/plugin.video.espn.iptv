"""Offline unit tests for VOD classification and Kodi library export."""

import json
import os
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

ADDON_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ADDON_ROOT not in sys.path:
    sys.path.insert(0, ADDON_ROOT)

from resources.lib.models import IPTVChannel, VodItem, VodMetadata
from resources.lib.vod_library import (
    build_vod_items,
    classify_vod_item,
    detect_season_episode,
    export_vod_library,
    sanitize_folder_name,
)

FAKE_JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00fake-jpeg-payload"


def make_channel(
    name: str, group_title: str, url: str = "http://iptv.example.com/vod/file.mp4"
) -> IPTVChannel:
    return IPTVChannel(name=name, url=url, group_title=group_title)


class StubTmdbClient:
    """Canned TmdbClient stand-in recording its calls."""

    def __init__(self) -> None:
        self.movie_calls = []
        self.tv_calls = []

    def search_movie(self, query: str, year: str = "") -> VodMetadata:
        self.movie_calls.append((query, year))
        return VodMetadata(
            title="Stub Movie",
            overview="A stub movie plot.",
            year="2020",
            poster_url="https://img.example/poster.jpg",
            fanart_url="https://img.example/fanart.jpg",
            genres=["Drama", "Action"],
            studio="Stub Studios",
            external_id="tmdb-123",
            media_type="movie",
        )

    def search_tv(self, query: str) -> VodMetadata:
        self.tv_calls.append(query)
        return VodMetadata(
            title="Stub Show",
            overview="A stub show plot.",
            poster_url="https://img.example/show_poster.jpg",
            fanart_url="https://img.example/show_fanart.jpg",
            genres=["Comedy"],
            external_id="tmdb-456",
            media_type="tv",
        )


class StubStashDbClient:
    """Canned StashDbClient stand-in recording its calls."""

    def __init__(self) -> None:
        self.scene_calls = []

    def search_scene(self, query: str) -> VodMetadata:
        self.scene_calls.append(query)
        return VodMetadata(
            title="Stub Scene",
            overview="A stub scene plot.",
            poster_url="https://img.example/scene_poster.jpg",
            genres=["Adult"],
            studio="Stub Studio X",
            external_id="scene-789",
            media_type="adult",
            date="2021-05-06",
            performers=["Performer A", "Performer B"],
        )


class FailingTmdbClient:
    def search_movie(self, query: str, year: str = "") -> VodMetadata:
        raise RuntimeError("tmdb unreachable")

    def search_tv(self, query: str) -> VodMetadata:
        raise RuntimeError("tmdb unreachable")


def fake_http_get_bytes(calls: list):
    def _fake(url: str, headers: dict) -> bytes:
        calls.append((url, dict(headers)))
        return FAKE_JPEG

    return _fake


def failing_http_get_bytes(_url: str, _headers: dict) -> bytes:
    raise OSError("simulated download failure")


def read_nfo(path: str) -> ET.Element:
    # Parse as bytes so the XML encoding declaration is accepted.
    with open(path, "rb") as f:
        return ET.fromstring(f.read())


class TestSanitizeFolderName(unittest.TestCase):
    def test_strips_filesystem_unsafe_characters(self) -> None:
        self.assertEqual(sanitize_folder_name('a<b>c:d"e/f\\g|h?i*j'), "abcdefghij")

    def test_strips_control_characters(self) -> None:
        self.assertEqual(sanitize_folder_name("ab\x00\x1f\x7fc"), "abc")

    def test_collapses_whitespace(self) -> None:
        self.assertEqual(sanitize_folder_name("  foo \t  bar  "), "foo bar")

    def test_strips_trailing_dots_and_spaces(self) -> None:
        self.assertEqual(sanitize_folder_name("Foo..."), "Foo")
        self.assertEqual(sanitize_folder_name("Foo. "), "Foo")

    def test_fallback_untitled(self) -> None:
        self.assertEqual(sanitize_folder_name(""), "Untitled")
        self.assertEqual(sanitize_folder_name('<>:"/\\|?*'), "Untitled")
        self.assertEqual(sanitize_folder_name("..."), "Untitled")


class TestClassifyVodItem(unittest.TestCase):
    def test_adult_keywords(self) -> None:
        for group in ("XXX", "Adult Movies", "Porn", "18+ VOD", "EROTIC"):
            self.assertEqual(
                classify_vod_item(make_channel("X", group)), "adult", group
            )

    def test_show_keywords(self) -> None:
        for group in ("TV Series", "Shows", "TV", "Series"):
            self.assertEqual(
                classify_vod_item(make_channel("X", group)), "show", group
            )

    def test_movie_keywords(self) -> None:
        for group in ("Movies", "VOD", "Films", "Movie"):
            self.assertEqual(
                classify_vod_item(make_channel("X", group)), "movie", group
            )

    def test_default_is_movie(self) -> None:
        self.assertEqual(classify_vod_item(make_channel("X", "")), "movie")
        self.assertEqual(classify_vod_item(make_channel("X", "Sports")), "movie")

    def test_precedence_adult_then_show_then_movie(self) -> None:
        self.assertEqual(classify_vod_item(make_channel("X", "XXX TV Shows")), "adult")
        self.assertEqual(classify_vod_item(make_channel("X", "TV Movies")), "show")


class TestDetectSeasonEpisode(unittest.TestCase):
    def test_sxxeyy_pattern(self) -> None:
        self.assertEqual(detect_season_episode("My Show S01E02"), (1, 2, "My Show"))
        self.assertEqual(detect_season_episode("My Show s02e10"), (2, 10, "My Show"))

    def test_nxnn_pattern(self) -> None:
        self.assertEqual(detect_season_episode("My Show 1x02"), (1, 2, "My Show"))

    def test_season_episode_words_pattern(self) -> None:
        self.assertEqual(
            detect_season_episode("My Show Season 1 Episode 2"), (1, 2, "My Show")
        )

    def test_code_removed_keeps_episode_title(self) -> None:
        self.assertEqual(
            detect_season_episode("My Show S02E10 - Pilot"),
            (2, 10, "My Show - Pilot"),
        )

    def test_no_pattern_returns_zeroes(self) -> None:
        self.assertEqual(
            detect_season_episode("Just A Movie"), (0, 0, "Just A Movie")
        )


class TestBuildVodItems(unittest.TestCase):
    def test_enrichment_routing(self) -> None:
        tmdb = StubTmdbClient()
        stashdb = StubStashDbClient()
        channels = [
            make_channel("Some Movie 2020", "VOD | Movies", url="http://x/movie.mp4"),
            make_channel("Stub Show S01E02", "TV Series", url="http://x/ep.mp4"),
            make_channel("Stub Scene", "XXX Adult", url="http://x/scene.mp4"),
        ]
        items, errors = build_vod_items(channels, tmdb=tmdb, stashdb=stashdb)
        self.assertEqual(errors, [])
        self.assertEqual(len(items), 3)

        movie, show, adult = items
        self.assertEqual(movie.category, "movie")
        self.assertEqual(movie.metadata.title, "Stub Movie")
        # Year extracted from the name and passed to search_movie
        self.assertEqual(tmdb.movie_calls, [("Some Movie 2020", "2020")])
        self.assertEqual(stashdb.scene_calls, ["Stub Scene"])

        self.assertEqual(show.category, "show")
        self.assertEqual((show.season, show.episode), (1, 2))
        self.assertEqual(show.episode_title, "Stub Show")
        self.assertEqual(show.metadata.title, "Stub Show")
        self.assertEqual(tmdb.tv_calls, ["Stub Show"])

        self.assertEqual(adult.category, "adult")
        self.assertEqual(adult.metadata.title, "Stub Scene")
        self.assertEqual(adult.metadata.performers, ["Performer A", "Performer B"])

    def test_cleaned_name_used_for_item_and_query(self) -> None:
        tmdb = StubTmdbClient()
        channels = [make_channel("US| Some Movie HD", "Movies")]
        items, errors = build_vod_items(channels, tmdb=tmdb)
        self.assertEqual(errors, [])
        self.assertEqual(items[0].name, "Some Movie")
        self.assertEqual(tmdb.movie_calls, [("Some Movie", "")])

    def test_lookup_failure_collected_not_raised(self) -> None:
        channels = [make_channel("Some Movie", "Movies")]
        items, errors = build_vod_items(channels, tmdb=FailingTmdbClient())
        self.assertEqual(len(items), 1)
        self.assertIsNone(items[0].metadata)
        self.assertEqual(len(errors), 1)
        self.assertIn("tmdb unreachable", errors[0])

    def test_no_clients_no_metadata_but_episode_detected(self) -> None:
        channels = [
            make_channel("Some Movie", "Movies"),
            make_channel("Some Show S01E01", "Series"),
            make_channel("Some Scene", "XXX"),
        ]
        items, errors = build_vod_items(channels)
        self.assertEqual(errors, [])
        self.assertTrue(all(item.metadata is None for item in items))
        self.assertEqual((items[1].season, items[1].episode), (1, 1))


class TestExportVodLibrary(unittest.TestCase):
    def _sample_items(self) -> list:
        tmdb = StubTmdbClient()
        stashdb = StubStashDbClient()
        channels = [
            make_channel(
                "Some Movie 2020", "VOD | Movies", url="http://iptv.example.com/vod/movie.mp4"
            ),
            make_channel(
                "Stub Show S01E02", "TV Series", url="http://iptv.example.com/vod/ep.mp4"
            ),
            make_channel(
                "Stub Scene", "XXX Adult", url="http://iptv.example.com/vod/scene.mp4"
            ),
        ]
        items, errors = build_vod_items(channels, tmdb=tmdb, stashdb=stashdb)
        self.assertEqual(errors, [])
        return items

    def test_movie_show_adult_folder_structure(self) -> None:
        items = self._sample_items()
        calls = []
        with tempfile.TemporaryDirectory() as tmpdir:
            counts = export_vod_library(
                items, tmpdir, http_get_bytes=fake_http_get_bytes(calls)
            )
            self.assertEqual(counts, {"movie": 1, "show": 1, "adult": 1})

            # Movie: Movies/<Title> (Year)/ with strm, nfo, poster, fanart
            movie_dir = os.path.join(tmpdir, "Movies", "Stub Movie (2020)")
            strm = os.path.join(movie_dir, "Stub Movie.strm")
            nfo = os.path.join(movie_dir, "Stub Movie.nfo")
            poster = os.path.join(movie_dir, "poster.jpg")
            fanart = os.path.join(movie_dir, "fanart.jpg")
            for path in (strm, nfo, poster, fanart):
                self.assertTrue(os.path.isfile(path), path)
            with open(strm, "r", encoding="utf-8") as f:
                self.assertEqual(f.read(), "http://iptv.example.com/vod/movie.mp4")
            with open(poster, "rb") as f:
                self.assertEqual(f.read(), FAKE_JPEG)
            with open(fanart, "rb") as f:
                self.assertEqual(f.read(), FAKE_JPEG)
            root = read_nfo(nfo)
            self.assertEqual(root.tag, "movie")
            self.assertEqual(root.findtext("title"), "Stub Movie")
            self.assertEqual(root.findtext("year"), "2020")
            self.assertEqual(root.findtext("plot"), "A stub movie plot.")
            self.assertEqual(
                [g.text for g in root.findall("genre")], ["Drama", "Action"]
            )
            self.assertEqual(root.findtext("studio"), "Stub Studios")
            uid = root.find("uniqueid")
            self.assertEqual(uid.get("type"), "tmdb")
            self.assertEqual(uid.get("default"), "true")
            self.assertEqual(uid.text, "tmdb-123")

            # Show with episode info: TV Shows/<Show>/Season XX/ + tvshow.nfo
            show_dir = os.path.join(tmpdir, "TV Shows", "Stub Show")
            ep_dir = os.path.join(show_dir, "Season 01")
            ep_strm = os.path.join(ep_dir, "S01E02 - Stub Show.strm")
            ep_nfo = os.path.join(ep_dir, "S01E02 - Stub Show.nfo")
            tvshow_nfo = os.path.join(show_dir, "tvshow.nfo")
            for path in (ep_strm, ep_nfo, tvshow_nfo):
                self.assertTrue(os.path.isfile(path), path)
            with open(ep_strm, "r", encoding="utf-8") as f:
                self.assertEqual(f.read(), "http://iptv.example.com/vod/ep.mp4")
            ep_root = read_nfo(ep_nfo)
            self.assertEqual(ep_root.tag, "episodedetails")
            self.assertEqual(ep_root.findtext("title"), "Stub Show")
            self.assertEqual(ep_root.findtext("season"), "1")
            self.assertEqual(ep_root.findtext("episode"), "2")
            self.assertEqual(ep_root.find("uniqueid").get("type"), "tmdb")
            tv_root = read_nfo(tvshow_nfo)
            self.assertEqual(tv_root.tag, "tvshow")
            self.assertEqual(tv_root.findtext("title"), "Stub Show")
            self.assertEqual(tv_root.find("uniqueid").text, "tmdb-456")
            self.assertTrue(os.path.isfile(os.path.join(show_dir, "poster.jpg")))
            self.assertTrue(os.path.isfile(os.path.join(show_dir, "fanart.jpg")))

            # Adult: Adult/<Title>/ with movie-style nfo incl. studio/performers
            adult_dir = os.path.join(tmpdir, "Adult", "Stub Scene")
            adult_strm = os.path.join(adult_dir, "Stub Scene.strm")
            adult_nfo = os.path.join(adult_dir, "Stub Scene.nfo")
            adult_poster = os.path.join(adult_dir, "poster.jpg")
            for path in (adult_strm, adult_nfo, adult_poster):
                self.assertTrue(os.path.isfile(path), path)
            with open(adult_strm, "r", encoding="utf-8") as f:
                self.assertEqual(f.read(), "http://iptv.example.com/vod/scene.mp4")
            adult_root = read_nfo(adult_nfo)
            self.assertEqual(adult_root.tag, "movie")
            self.assertEqual(adult_root.findtext("title"), "Stub Scene")
            self.assertEqual(adult_root.findtext("studio"), "Stub Studio X")
            # Year derived from the StashDB date when metadata.year is empty
            self.assertEqual(adult_root.findtext("year"), "2021")
            plot = adult_root.findtext("plot") or ""
            self.assertIn("Performer A", plot)
            self.assertIn("Performer B", plot)
            adult_uid = adult_root.find("uniqueid")
            self.assertEqual(adult_uid.get("type"), "stashdb")
            self.assertEqual(adult_uid.get("default"), "true")
            self.assertEqual(adult_uid.text, "scene-789")

            # Manifest lists every generated file
            with open(
                os.path.join(tmpdir, ".iptv_suite_manifest.json"), "r", encoding="utf-8"
            ) as f:
                manifest = json.load(f)
            self.assertIn("Movies/Stub Movie (2020)/Stub Movie.strm", manifest["files"])
            self.assertIn(
                "TV Shows/Stub Show/Season 01/S01E02 - Stub Show.strm",
                manifest["files"],
            )
            self.assertIn("Adult/Stub Scene/Stub Scene.nfo", manifest["files"])

    def test_show_without_episode_info(self) -> None:
        channels = [make_channel("Plain Show", "Series", url="http://x/plain.mp4")]
        items, errors = build_vod_items(channels)  # no metadata clients
        self.assertEqual(errors, [])
        with tempfile.TemporaryDirectory() as tmpdir:
            counts = export_vod_library(
                items, tmpdir, http_get_bytes=fake_http_get_bytes([])
            )
            self.assertEqual(counts, {"movie": 0, "show": 1, "adult": 0})
            show_dir = os.path.join(tmpdir, "TV Shows", "Plain Show")
            self.assertTrue(os.path.isfile(os.path.join(show_dir, "Plain Show.strm")))
            self.assertTrue(os.path.isfile(os.path.join(show_dir, "tvshow.nfo")))
            root = read_nfo(os.path.join(show_dir, "tvshow.nfo"))
            self.assertEqual(root.tag, "tvshow")
            self.assertEqual(root.findtext("title"), "Plain Show")

    def test_movie_without_metadata_omits_year(self) -> None:
        channels = [make_channel("Bare Movie", "Movies")]
        items, _ = build_vod_items(channels)
        with tempfile.TemporaryDirectory() as tmpdir:
            export_vod_library(items, tmpdir, http_get_bytes=fake_http_get_bytes([]))
            movie_dir = os.path.join(tmpdir, "Movies", "Bare Movie")
            self.assertTrue(os.path.isfile(os.path.join(movie_dir, "Bare Movie.strm")))
            self.assertTrue(os.path.isfile(os.path.join(movie_dir, "Bare Movie.nfo")))
            root = read_nfo(os.path.join(movie_dir, "Bare Movie.nfo"))
            self.assertIsNone(root.find("year"))

    def test_nfo_escapes_xml_special_chars(self) -> None:
        item = VodItem(
            name="Raw",
            url="http://x/raw.mp4",
            category="movie",
            metadata=VodMetadata(
                title='Tom & Jerry <Special> "Quoted"',
                overview="5 > 3 & 2 < 4",
                year="2019",
                external_id="id&1",
            ),
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            export_vod_library([item], tmpdir, http_get_bytes=fake_http_get_bytes([]))
            # Folder/file names sanitized: < > " removed, & kept
            safe = "Tom & Jerry Special Quoted"
            nfo = os.path.join(tmpdir, "Movies", f"{safe} (2019)", f"{safe}.nfo")
            self.assertTrue(os.path.isfile(nfo))
            root = read_nfo(nfo)
            self.assertEqual(root.findtext("title"), 'Tom & Jerry <Special> "Quoted"')
            self.assertEqual(root.findtext("plot"), "5 > 3 & 2 < 4")
            self.assertEqual(root.find("uniqueid").text, "id&1")

    def test_scan_callback_invoked_once(self) -> None:
        items = self._sample_items()
        calls = []
        with tempfile.TemporaryDirectory() as tmpdir:
            export_vod_library(
                items,
                tmpdir,
                http_get_bytes=fake_http_get_bytes([]),
                scan_callback=lambda: calls.append("scan"),
            )
            self.assertEqual(calls, ["scan"])

    def test_manifest_cleanup_removes_stale_files_only(self) -> None:
        items = self._sample_items()
        with tempfile.TemporaryDirectory() as tmpdir:
            export_vod_library(items, tmpdir, http_get_bytes=fake_http_get_bytes([]))
            keepme = os.path.join(tmpdir, "keepme.txt")
            with open(keepme, "w", encoding="utf-8") as f:
                f.write("do not delete")

            # Re-export with only the adult item: movie/show files are stale
            adult_only = [item for item in items if item.category == "adult"]
            export_vod_library(adult_only, tmpdir, http_get_bytes=fake_http_get_bytes([]))

            # Stale movie/show files and their now-empty dirs are removed
            self.assertFalse(os.path.exists(os.path.join(tmpdir, "Movies")))
            self.assertFalse(os.path.exists(os.path.join(tmpdir, "TV Shows")))
            # Adult files regenerated
            self.assertTrue(
                os.path.isfile(
                    os.path.join(tmpdir, "Adult", "Stub Scene", "Stub Scene.strm")
                )
            )
            # Unrelated file never touched
            with open(keepme, "r", encoding="utf-8") as f:
                self.assertEqual(f.read(), "do not delete")
            # Manifest now lists only adult files
            with open(
                os.path.join(tmpdir, ".iptv_suite_manifest.json"), "r", encoding="utf-8"
            ) as f:
                manifest = json.load(f)
            self.assertTrue(manifest["files"])
            self.assertTrue(all(p.startswith("Adult/") for p in manifest["files"]))

    def test_download_failure_ignored(self) -> None:
        items = self._sample_items()
        with tempfile.TemporaryDirectory() as tmpdir:
            counts = export_vod_library(
                items, tmpdir, http_get_bytes=failing_http_get_bytes
            )
            self.assertEqual(counts, {"movie": 1, "show": 1, "adult": 1})
            self.assertFalse(
                os.path.exists(
                    os.path.join(tmpdir, "Movies", "Stub Movie (2020)", "poster.jpg")
                )
            )
            # strm/nfo still written despite art download failure
            self.assertTrue(
                os.path.isfile(
                    os.path.join(
                        tmpdir, "Movies", "Stub Movie (2020)", "Stub Movie.strm"
                    )
                )
            )

    def test_urllib_fallback_downloads_art(self) -> None:
        # file:// URLs let the urllib fallback path run fully offline
        with tempfile.TemporaryDirectory() as tmpdir:
            src_poster = os.path.join(tmpdir, "src_poster.jpg")
            with open(src_poster, "wb") as f:
                f.write(FAKE_JPEG)
            item = VodItem(
                name="File Movie",
                url="http://x/file.mp4",
                category="movie",
                metadata=VodMetadata(
                    title="File Movie", poster_url="file://" + src_poster
                ),
            )
            libdir = os.path.join(tmpdir, "lib")
            export_vod_library([item], libdir)  # no http_get_bytes -> urllib
            poster = os.path.join(libdir, "Movies", "File Movie", "poster.jpg")
            self.assertTrue(os.path.isfile(poster))
            with open(poster, "rb") as f:
                self.assertEqual(f.read(), FAKE_JPEG)


if __name__ == "__main__":
    unittest.main()
