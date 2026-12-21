"""Integration tests for sports-only PVR output and matched VOD export."""

import json
import os
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

ADDON_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ADDON_ROOT not in sys.path:
    sys.path.insert(0, ADDON_ROOT)

from resources.lib.models import SyncConfig
from resources.lib.pipeline import is_iptv_configured, run_full_sync

NOW = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)

VOD_M3U = """#EXTM3U
#EXTINF:-1 group-title="Movies",Great Movie 2020
http://vod.example.com/movie/111.mp4
#EXTINF:-1 group-title="TV Series",Great Show S01E02
http://vod.example.com/series/222.mp4
#EXTINF:-1 group-title="XXX",Adult Scene Title
http://vod.example.com/movie/333.mp4
#EXTINF:-1 group-title="Movies",Unmatched Movie
http://vod.example.com/movie/444.mp4
"""

TMDB_MOVIE_RESULT = {
    "results": [
        {
            "id": 555,
            "title": "Great Movie",
            "overview": "A movie.",
            "release_date": "2020-05-01",
            "poster_path": "/p.jpg",
            "backdrop_path": "/b.jpg",
            "genre_ids": [28],
        }
    ]
}
STASHDB_RESULT = {
    "data": {
        "searchScenes": {
            "count": 1,
            "scenes": [
                {
                    "id": "scene1",
                    "title": "Adult Scene Title",
                    "details": "Details here",
                    "date": "2021-06-01",
                    "images": [{"url": "http://stashdb.example.com/cover.jpg"}],
                    "studio": {"name": "Studio X"},
                    "performers": [{"performer": {"name": "Performer A"}}],
                }
            ],
        }
    }
}


def _fake_get(url: str, headers: dict) -> bytes:
    if "iptv.example.com" in url:
        raise AssertionError("regular IPTV source must not be fetched")
    if "vod.example.com/list.m3u" in url:
        return VOD_M3U.encode()
    if "api.themoviedb.org/3/genre/movie/list" in url:
        return json.dumps({"genres": [{"id": 28, "name": "Action"}]}).encode()
    if "api.themoviedb.org/3/search/movie" in url:
        if "Unmatched" in url:
            return json.dumps({"results": []}).encode()
        return json.dumps(TMDB_MOVIE_RESULT).encode()
    if url.endswith(".jpg"):
        return b"\xff\xd8\xff\xe0fake-jpeg"
    raise AssertionError(f"Unexpected URL fetched: {url}")


def _fake_post(url: str, headers: dict, body: bytes) -> bytes:
    if "stashdb.org/graphql" in url:
        assert headers.get("ApiKey") == "stash-key"
        return json.dumps(STASHDB_RESULT).encode()
    raise AssertionError(f"Unexpected POST: {url}")


class TestFullPipeline(unittest.TestCase):
    def _config(self, tmp: str) -> SyncConfig:
        return SyncConfig(
            # Legacy IPTV settings are deliberately present to prove they are ignored.
            iptv_enabled=True,
            iptv_source_type=0,
            iptv_url="http://iptv.example.com/list.m3u",
            iptv_epg_source_type=2,
            iptv_epg_location="http://iptv.example.com/epg.xml",
            vod_enabled=True,
            vod_source_type=0,
            vod_url="http://vod.example.com/list.m3u",
            tmdb_api_key="tmdb-key",
            stashdb_api_key="stash-key",
            vod_library_dir=os.path.join(tmp, "vod"),
            vod_auto_scan=True,
            addon_data_dir=tmp,
            output_dir=tmp,
        )

    def test_no_sources_raises_even_with_legacy_iptv_settings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config = SyncConfig(
                iptv_enabled=True,
                iptv_url="http://iptv.example.com/list.m3u",
                addon_data_dir=tmp,
                output_dir=tmp,
            )
            self.assertFalse(is_iptv_configured(config))
            with self.assertRaises(ValueError):
                run_full_sync(config)

    def test_sports_only_pipeline_excludes_regular_iptv_and_unmatched_vod(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            scans = []
            logs = []
            result = run_full_sync(
                self._config(tmp),
                http_get_bytes=_fake_get,
                http_post_bytes=_fake_post,
                now_utc=NOW,
                scan_callback=lambda: scans.append(True),
                log=logs.append,
            )

            self.assertEqual(result.iptv_channels, [])
            self.assertEqual(result.vod_counts, {"movie": 1, "adult": 1})
            self.assertEqual(result.errors, [])
            self.assertTrue(result.library_scanned)
            self.assertEqual(scans, [True])
            self.assertTrue(any("sports:False vod:True" in message for message in logs))

            with open(result.m3u_output_path, encoding="utf-8") as f:
                m3u = f.read()
            self.assertNotIn("iptv.example.com", m3u)
            self.assertNotIn("Fox News", m3u)
            with open(result.epg_output_path, encoding="utf-8") as f:
                epg_xml = f.read()
            ET.fromstring(epg_xml)
            self.assertNotIn("News Hour", epg_xml)

            with open(os.path.join(tmp, "iptv_manager_cache.json"), encoding="utf-8") as f:
                cache = json.load(f)
            self.assertEqual(cache["channels"]["streams"], [])
            self.assertEqual(cache["stream_map"], {})

            movie_dir = os.path.join(tmp, "vod", "Movies", "Great Movie (2020)")
            self.assertTrue(os.path.isfile(os.path.join(movie_dir, "Great Movie.strm")))
            self.assertTrue(os.path.isfile(os.path.join(movie_dir, "Great Movie.nfo")))
            adult_dir = os.path.join(tmp, "vod", "Adult", "Adult Scene Title")
            self.assertTrue(os.path.isfile(os.path.join(adult_dir, "Adult Scene Title.strm")))
            self.assertFalse(os.path.exists(os.path.join(tmp, "vod", "TV Shows")))
            self.assertFalse(
                os.path.exists(os.path.join(tmp, "vod", "Movies", "Unmatched Movie"))
            )

            with open(result.report_path, encoding="utf-8") as f:
                report = f.read()
            self.assertIn("VOD Library Export", report)
            self.assertNotIn("IPTV Live TV Channels", report)
            self.assertNotIn("Shows:", report)

    def test_metadata_budget_skips_items_without_matches(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            result = run_full_sync(
                self._config(tmp),
                http_get_bytes=_fake_get,
                http_post_bytes=_fake_post,
                now_utc=NOW,
                metadata_budget_seconds=0,
            )
            self.assertEqual(result.vod_counts, {"movie": 0, "adult": 0})
            self.assertTrue(any("time budget exhausted" in error for error in result.errors))
            self.assertFalse(os.path.exists(os.path.join(tmp, "vod", "Movies")))
            self.assertFalse(os.path.exists(os.path.join(tmp, "vod", "Adult")))

    def test_vod_failure_is_non_fatal_and_sports_outputs_remain_valid(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config = self._config(tmp)
            config.vod_url = "http://vod.example.com/missing.m3u"

            def failing_get(url: str, headers: dict) -> bytes:
                raise OSError("network down")

            result = run_full_sync(config, http_get_bytes=failing_get, now_utc=NOW)
            self.assertEqual(result.vod_counts, {})
            self.assertEqual(len(result.errors), 1)
            self.assertIn("VOD", result.errors[0])
            self.assertTrue(os.path.isfile(result.m3u_output_path))
            ET.parse(result.epg_output_path)


if __name__ == "__main__":
    unittest.main()
