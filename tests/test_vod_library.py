"""Offline tests for metadata-matched movie/adult VOD export."""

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
    MAX_VOD_M3U_ITEMS,
    build_vod_items,
    classify_vod_item,
    clean_vod_search_name,
    export_vod_library,
    sanitize_folder_name,
)

FAKE_JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00fake-jpeg-payload"


def make_channel(name: str, group_title: str, url: str = "http://iptv.example.com/vod/file.mp4") -> IPTVChannel:
    return IPTVChannel(name=name, url=url, group_title=group_title)


class StubTmdbClient:
    def __init__(self) -> None:
        self.movie_calls = []

    def search_movie(self, query: str, year: str = "") -> VodMetadata:
        self.movie_calls.append((query, year))
        if query == "Unmatched Movie":
            return None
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


class StubStashDbClient:
    def __init__(self) -> None:
        self.scene_calls = []

    def search_scene(self, query: str) -> VodMetadata:
        self.scene_calls.append(query)
        if query == "Unmatched Scene":
            return None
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


def fake_http_get_bytes(calls: list):
    def _fake(url: str, headers: dict) -> bytes:
        calls.append((url, dict(headers)))
        return FAKE_JPEG

    return _fake


def failing_http_get_bytes(_url: str, _headers: dict) -> bytes:
    raise OSError("simulated download failure")


def read_nfo(path: str) -> ET.Element:
    with open(path, "rb") as f:
        return ET.fromstring(f.read())


class TestSanitizeFolderName(unittest.TestCase):
    def test_strips_unsafe_characters_and_whitespace(self) -> None:
        self.assertEqual(sanitize_folder_name('a<b>c:d"e/f\\g|h?i*j'), "abcdefghij")
        self.assertEqual(sanitize_folder_name("  foo \t  bar  "), "foo bar")
        self.assertEqual(sanitize_folder_name("Foo... "), "Foo")
        self.assertEqual(sanitize_folder_name(""), "Untitled")


class TestClassifyVodItem(unittest.TestCase):
    def test_adult_show_and_movie_groups(self) -> None:
        for group in ("XXX", "Adult Movies", "Porn", "18+ VOD", "EROTIC"):
            self.assertEqual(classify_vod_item(make_channel("X", group)), "adult", group)
        for group in ("TV Series", "Shows", "TV", "Series"):
            self.assertEqual(classify_vod_item(make_channel("X", group)), "show", group)
        for group in ("Movies", "VOD", "Films", "Movie", ""):
            self.assertEqual(classify_vod_item(make_channel("X", group)), "movie", group)


class TestCleanVodSearchName(unittest.TestCase):
    def test_strips_brackets_parens_extensions_and_release_noise(self) -> None:
        cases = [
            ("Inception (2010) [1080p] [MULTI-SUB]", "Inception"),
            ("The Matrix (1999) (Extended Cut) 4K HDR", "The Matrix"),
            ("Movie.Name.2021.1080p.WEB-DL.x264.mkv", "Movie Name"),
            ("US | Great Movie [FHD] {H265}", "Great Movie"),
            ("[NEW] Some_Movie_2022_BluRay_REMUX.mp4", "Some Movie"),
            ("Studio - Scene Title (2024) [720p] [XXX]", "Studio - Scene Title"),
            ("1917 (2019) [1080p]", "1917"),
            ("1917", "1917"),
            ("2001 A Space Odyssey (1968)", "2001 A Space Odyssey"),
            ("Spider-Man: No Way Home [2021] (IMAX)", "Spider-Man: No Way Home"),
            ("Nested [(HD)] Title {extra (tag)}", "Nested Title"),
            ("Unclosed [Title (2020)", "Unclosed Title"),
        ]
        for raw, expected in cases:
            self.assertEqual(clean_vod_search_name(raw), expected, raw)


class TestBuildVodItems(unittest.TestCase):
    def test_only_matched_movies_and_adult_are_returned(self) -> None:
        tmdb = StubTmdbClient()
        stashdb = StubStashDbClient()
        channels = [
            make_channel("Some Movie 2020", "Movies", url="http://x/movie.mp4"),
            make_channel("Stub Show S01E02", "TV Series", url="http://x/ep.mp4"),
            make_channel("Stub Scene (2024) [1080p]", "XXX Adult", url="http://x/scene.mp4"),
            make_channel("Unmatched Movie [CAM] (2023)", "Movies"),
            make_channel("Unmatched Scene [720p] {VR}", "XXX"),
        ]
        items, errors = build_vod_items(channels, tmdb=tmdb, stashdb=stashdb)
        self.assertEqual(errors, [])
        self.assertEqual([item.category for item in items], ["movie", "adult"])
        self.assertEqual(items[0].metadata.title, "Stub Movie")
        self.assertEqual(items[1].metadata.title, "Stub Scene")
        self.assertEqual(tmdb.movie_calls, [("Some Movie", "2020"), ("Unmatched Movie", "2023")])
        self.assertEqual(stashdb.scene_calls, ["Stub Scene", "Unmatched Scene"])

    def test_year_extraction_prefers_wrapped_or_last_year(self) -> None:
        tmdb = StubTmdbClient()
        build_vod_items([make_channel("2001 A Space Odyssey (1968) [4K]", "Movies")], tmdb=tmdb)
        self.assertEqual(tmdb.movie_calls, [("2001 A Space Odyssey", "1968")])

    def test_only_last_150_m3u_entries_are_processed(self) -> None:
        tmdb = StubTmdbClient()
        channels = [make_channel(f"Movie {i}", "Movies") for i in range(MAX_VOD_M3U_ITEMS + 10)]
        items, errors = build_vod_items(channels, tmdb=tmdb)
        self.assertEqual(errors, [])
        self.assertEqual(len(items), MAX_VOD_M3U_ITEMS)
        self.assertEqual(tmdb.movie_calls[0][0], "Movie 10")
        self.assertEqual(tmdb.movie_calls[-1][0], f"Movie {MAX_VOD_M3U_ITEMS + 9}")

    def test_lookup_failure_is_collected_and_item_is_skipped(self) -> None:
        items, errors = build_vod_items(
            [make_channel("Some Movie", "Movies")], tmdb=FailingTmdbClient()
        )
        self.assertEqual(items, [])
        self.assertEqual(len(errors), 1)
        self.assertIn("tmdb unreachable", errors[0])

    def test_no_clients_means_no_exportable_items(self) -> None:
        items, errors = build_vod_items(
            [make_channel("Some Movie", "Movies"), make_channel("Some Scene", "XXX")]
        )
        self.assertEqual(items, [])
        self.assertEqual(errors, [])


class TestExportVodLibrary(unittest.TestCase):
    def _sample_items(self) -> list:
        items, errors = build_vod_items(
            [
                make_channel("Some Movie 2020", "Movies", url="http://x/movie.mp4"),
                make_channel("Stub Show S01E02", "TV Series", url="http://x/ep.mp4"),
                make_channel("Stub Scene", "XXX Adult", url="http://x/scene.mp4"),
            ],
            tmdb=StubTmdbClient(),
            stashdb=StubStashDbClient(),
        )
        self.assertEqual(errors, [])
        return items

    def test_movie_and_adult_folder_structure(self) -> None:
        items = self._sample_items()
        with tempfile.TemporaryDirectory() as tmpdir:
            counts = export_vod_library(items, tmpdir, http_get_bytes=fake_http_get_bytes([]))
            self.assertEqual(counts, {"movie": 1, "adult": 1})
            movie_dir = os.path.join(tmpdir, "Movies", "Stub Movie (2020)")
            for name in ("Stub Movie.strm", "Stub Movie.nfo", "poster.jpg", "fanart.jpg"):
                self.assertTrue(os.path.isfile(os.path.join(movie_dir, name)), name)
            root = read_nfo(os.path.join(movie_dir, "Stub Movie.nfo"))
            self.assertEqual(root.tag, "movie")
            self.assertEqual(root.findtext("title"), "Stub Movie")
            self.assertEqual(root.findtext("year"), "2020")
            self.assertEqual(root.find("uniqueid").get("type"), "tmdb")

            adult_dir = os.path.join(tmpdir, "Adult", "Stub Scene")
            for name in ("Stub Scene.strm", "Stub Scene.nfo", "poster.jpg"):
                self.assertTrue(os.path.isfile(os.path.join(adult_dir, name)), name)
            adult_root = read_nfo(os.path.join(adult_dir, "Stub Scene.nfo"))
            self.assertEqual(adult_root.findtext("year"), "2021")
            self.assertEqual(adult_root.find("uniqueid").get("type"), "stashdb")
            self.assertIn("Performer A", adult_root.findtext("plot") or "")
            self.assertFalse(os.path.exists(os.path.join(tmpdir, "TV Shows")))
            with open(os.path.join(tmpdir, ".iptv_suite_manifest.json"), encoding="utf-8") as f:
                manifest = json.load(f)
            self.assertTrue(all(path.startswith(("Movies/", "Adult/")) for path in manifest["files"]))

    def test_direct_unmatched_and_show_items_are_not_written(self) -> None:
        items = [
            VodItem(name="Bare Movie", url="http://x/bare.mp4", category="movie"),
            VodItem(
                name="Show",
                url="http://x/show.mp4",
                category="show",
                metadata=VodMetadata(title="Show"),
            ),
        ]
        with tempfile.TemporaryDirectory() as tmpdir:
            counts = export_vod_library(items, tmpdir, http_get_bytes=fake_http_get_bytes([]))
            self.assertEqual(counts, {"movie": 0, "adult": 0})
            self.assertEqual(os.listdir(tmpdir), [".iptv_suite_manifest.json"])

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
            safe = "Tom & Jerry Special Quoted"
            root = read_nfo(os.path.join(tmpdir, "Movies", f"{safe} (2019)", f"{safe}.nfo"))
            self.assertEqual(root.findtext("title"), 'Tom & Jerry <Special> "Quoted"')
            self.assertEqual(root.findtext("plot"), "5 > 3 & 2 < 4")
            self.assertEqual(root.find("uniqueid").text, "id&1")

    def test_scan_callback_and_manifest_cleanup(self) -> None:
        items = self._sample_items()
        calls = []
        with tempfile.TemporaryDirectory() as tmpdir:
            export_vod_library(
                items,
                tmpdir,
                http_get_bytes=fake_http_get_bytes([]),
                scan_callback=lambda: calls.append("scan"),
            )
            keepme = os.path.join(tmpdir, "keepme.txt")
            with open(keepme, "w", encoding="utf-8") as f:
                f.write("do not delete")
            adult_only = [item for item in items if item.category == "adult"]
            export_vod_library(
                adult_only,
                tmpdir,
                http_get_bytes=fake_http_get_bytes([]),
                scan_callback=lambda: calls.append("scan"),
            )
            self.assertEqual(calls, ["scan", "scan"])
            self.assertFalse(os.path.exists(os.path.join(tmpdir, "Movies")))
            self.assertTrue(os.path.isfile(os.path.join(tmpdir, "Adult", "Stub Scene", "Stub Scene.strm")))
            with open(keepme, encoding="utf-8") as f:
                self.assertEqual(f.read(), "do not delete")

    def test_download_failure_does_not_block_metadata_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            counts = export_vod_library(
                self._sample_items(), tmpdir, http_get_bytes=failing_http_get_bytes
            )
            self.assertEqual(counts, {"movie": 1, "adult": 1})
            self.assertTrue(
                os.path.isfile(os.path.join(tmpdir, "Movies", "Stub Movie (2020)", "Stub Movie.strm"))
            )
            self.assertFalse(
                os.path.exists(os.path.join(tmpdir, "Movies", "Stub Movie (2020)", "poster.jpg"))
            )


if __name__ == "__main__":
    unittest.main()
