"""Integration tests for the combined compositor and three-source sync pipeline."""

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

from resources.lib.compositor import (
    build_combined_iptv_manager_channels,
    build_combined_iptv_manager_epg,
    build_combined_m3u8,
    build_combined_stream_map,
    build_combined_xmltv,
)
from resources.lib.generators import build_m3u8, build_xmltv
from resources.lib.models import (
    IPTVChannel,
    IptvLiveChannel,
    IptvProgram,
    MatchedEventChannel,
    SportEvent,
    SyncConfig,
)
from resources.lib.pipeline import run_full_sync

NOW = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)

IPTV_M3U = """#EXTM3U
#EXTINF:-1 tvg-id="ESPN.us" tvg-name="US| ESPN HD" tvg-logo="http://img/espn.png" group-title="Sports",US| ESPN HD
http://iptv.example.com/live/espn.m3u8
#EXTINF:-1 tvg-id="FOX.us" group-title="News",US| Fox News | HD
http://iptv.example.com/live/fox.m3u8
"""

XMLTV_EPG = """<?xml version="1.0" encoding="UTF-8"?>
<tv>
  <channel id="ESPN.us"><display-name lang="en">ESPN</display-name></channel>
  <channel id="FOX.us"><display-name lang="en">Fox News</display-name></channel>
  <programme start="20261219180000 +0000" stop="20261219190000 +0000" channel="ESPN.us">
    <title lang="en">Sports Center</title>
    <category lang="en">Sports</category>
  </programme>
  <programme start="20261219180000 +0000" stop="20261219190000 +0000" channel="FOX.us">
    <title lang="en">News Hour</title>
  </programme>
</tv>
"""

VOD_M3U = """#EXTM3U
#EXTINF:-1 group-title="Movies",Great Movie 2020
http://vod.example.com/movie/111.mp4
#EXTINF:-1 group-title="TV Series",Great Show S01E02
http://vod.example.com/series/222.mp4
#EXTINF:-1 group-title="XXX",Adult Scene Title
http://vod.example.com/movie/333.mp4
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
TMDB_TV_RESULT = {
    "results": [
        {
            "id": 777,
            "name": "Great Show",
            "overview": "A show.",
            "first_air_date": "2019-01-01",
            "poster_path": "/sp.jpg",
            "backdrop_path": "/sb.jpg",
            "genre_ids": [10759],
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
    if "iptv.example.com/list.m3u" in url:
        return IPTV_M3U.encode()
    if "iptv.example.com/epg.xml" in url:
        return XMLTV_EPG.encode()
    if "vod.example.com/list.m3u" in url:
        return VOD_M3U.encode()
    if "api.themoviedb.org/3/genre/movie/list" in url:
        return json.dumps({"genres": [{"id": 28, "name": "Action"}]}).encode()
    if "api.themoviedb.org/3/genre/tv/list" in url:
        return json.dumps({"genres": [{"id": 10759, "name": "Drama"}]}).encode()
    if "api.themoviedb.org/3/search/movie" in url:
        return json.dumps(TMDB_MOVIE_RESULT).encode()
    if "api.themoviedb.org/3/search/tv" in url:
        return json.dumps(TMDB_TV_RESULT).encode()
    if url.endswith(".jpg"):
        return b"\xff\xd8\xff\xe0fake-jpeg"
    raise AssertionError(f"Unexpected URL fetched: {url}")


def _fake_post(url: str, headers: dict, body: bytes) -> bytes:
    if "stashdb.org/graphql" in url:
        assert headers.get("ApiKey") == "stash-key"
        return json.dumps(STASHDB_RESULT).encode()
    raise AssertionError(f"Unexpected POST: {url}")


def _make_sports_matched() -> MatchedEventChannel:
    event = SportEvent(
        event_id="ev1",
        league_key="nba",
        league_name="NBA",
        sport="Basketball",
        name="Los Angeles Lakers vs Boston Celtics",
        short_name="Lakers vs Celtics",
        start_utc=datetime(2026, 12, 19, 19, 30, tzinfo=timezone.utc),
        end_utc=datetime(2026, 12, 19, 22, 0, tzinfo=timezone.utc),
        home_team="Los Angeles Lakers",
        away_team="Boston Celtics",
    )
    chan = IPTVChannel(
        name="NBA 04: Lakers vs Celtics",
        url="http://iptv.example.com/live/nba.m3u8",
        tvg_id="NBA04",
        group_title="NBA",
    )
    return MatchedEventChannel(
        channel_id="sports_ev1_1",
        channel_number=900,
        display_name="Lakers vs Celtics",
        group_name="NBA",
        event=event,
        iptv_channel=chan,
    )


def _make_iptv_channel() -> IptvLiveChannel:
    return IptvLiveChannel(
        channel_id="FOX.us",
        name="Fox News",
        url="http://iptv.example.com/live/fox.m3u8",
        tvg_logo="http://img/fox.png",
        group_title="News",
        programmes=[
            IptvProgram(
                channel_id="FOX.us",
                start="20261219180000 +0000",
                stop="20261219190000 +0000",
                title="News Hour",
                categories=["News"],
            )
        ],
    )


class TestCompositor(unittest.TestCase):
    def test_sports_only_matches_legacy_output(self) -> None:
        mc = _make_sports_matched()
        self.assertEqual(
            build_combined_m3u8([mc], [], epg_url="epg.xml"),
            build_m3u8([mc], epg_url="epg.xml"),
        )
        self.assertEqual(
            build_combined_xmltv([mc], [], now_utc=NOW),
            build_xmltv([mc], now_utc=NOW),
        )

    def test_combined_m3u8_contains_both_sources(self) -> None:
        mc = _make_sports_matched()
        ch = _make_iptv_channel()
        text = build_combined_m3u8([mc], [ch], epg_url="epg.xml")
        self.assertIn('url-tvg="epg.xml"', text)
        self.assertIn("Lakers vs Celtics", text)
        self.assertIn('tvg-id="FOX.us"', text)
        self.assertIn(",Fox News", text)
        self.assertIn("http://iptv.example.com/live/fox.m3u8", text)

    def test_combined_xmltv_valid_and_ordered(self) -> None:
        mc = _make_sports_matched()
        ch = _make_iptv_channel()
        text = build_combined_xmltv([mc], [ch], now_utc=NOW)
        root = ET.fromstring(text)
        tags = [el.tag for el in root]
        # XMLTV DTD requires all channel elements before programme elements
        self.assertEqual(tags, sorted(tags, key=lambda t: 0 if t == "channel" else 1))
        ids = {c.get("id") for c in root.findall("channel")}
        self.assertIn("sports_ev1_1", ids)
        self.assertIn("FOX.us", ids)
        titles = [t.text for t in root.findall(".//title")]
        self.assertIn("News Hour", titles)

    def test_iptv_manager_payloads_combined(self) -> None:
        mc = _make_sports_matched()
        ch = _make_iptv_channel()
        channels = build_combined_iptv_manager_channels([mc], [ch])
        self.assertEqual(len(channels["streams"]), 2)
        fox = [s for s in channels["streams"] if s["id"] == "FOX.us"][0]
        self.assertEqual(fox["group"], ["News"])

        epg = build_combined_iptv_manager_epg([mc], [ch], now_utc=NOW)
        self.assertIn("sports_ev1_1", epg["epg"])
        self.assertEqual(
            epg["epg"]["FOX.us"][0]["start"], "2026-12-19T18:00:00+00:00"
        )

    def test_stream_map_and_id_collision(self) -> None:
        mc = _make_sports_matched()
        ch = _make_iptv_channel()
        ch.channel_id = mc.channel_id  # force a collision
        ch.programmes[0].channel_id = mc.channel_id
        stream_map = build_combined_stream_map([mc], [ch])
        self.assertIn(mc.channel_id, stream_map)
        iptv_keys = [k for k in stream_map if k.startswith("iptv_")]
        self.assertEqual(len(iptv_keys), 1)

        text = build_combined_m3u8([mc], [ch])
        self.assertIn(f'tvg-id="{iptv_keys[0]}"', text)


class TestFullPipeline(unittest.TestCase):
    def _config(self, tmp: str) -> SyncConfig:
        return SyncConfig(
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

    def test_no_sources_raises(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                run_full_sync(SyncConfig(addon_data_dir=tmp, output_dir=tmp))

    def test_full_iptv_and_vod_sync(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            scans = []
            result = run_full_sync(
                self._config(tmp),
                http_get_bytes=_fake_get,
                http_post_bytes=_fake_post,
                now_utc=NOW,
                scan_callback=lambda: scans.append(True),
            )

            # IPTV live channels: cleaned names + EPG matched
            self.assertEqual(len(result.iptv_channels), 2)
            names = {ch.name for ch in result.iptv_channels}
            self.assertEqual(names, {"ESPN", "Fox News"})
            self.assertTrue(all(ch.programmes for ch in result.iptv_channels))
            self.assertEqual(result.errors, [])

            # Combined PVR outputs written
            with open(result.m3u_output_path, encoding="utf-8") as f:
                m3u = f.read()
            self.assertIn('tvg-id="ESPN.us"', m3u)
            self.assertIn(",ESPN", m3u)
            with open(result.epg_output_path, encoding="utf-8") as f:
                epg_xml = f.read()
            ET.fromstring(epg_xml)
            self.assertIn("Sports Center", epg_xml)
            self.assertIn("News Hour", epg_xml)

            # IPTV Manager cache combines channels + EPG + stream map
            with open(os.path.join(tmp, "iptv_manager_cache.json"), encoding="utf-8") as f:
                cache = json.load(f)
            self.assertEqual(len(cache["channels"]["streams"]), 2)
            self.assertIn("FOX.us", cache["epg"]["epg"])
            self.assertIn("FOX.us", cache["stream_map"])

            # VOD library export: movies, shows (season folder), adult
            self.assertEqual(
                result.vod_counts, {"movie": 1, "show": 1, "adult": 1}
            )
            self.assertTrue(result.library_scanned)
            self.assertEqual(scans, [True])

            movie_dir = os.path.join(tmp, "vod", "Movies", "Great Movie (2020)")
            self.assertTrue(
                os.path.isfile(os.path.join(movie_dir, "Great Movie.nfo"))
            )
            self.assertTrue(
                os.path.isfile(os.path.join(movie_dir, "Great Movie.strm"))
            )
            self.assertTrue(os.path.isfile(os.path.join(movie_dir, "poster.jpg")))

            show_dir = os.path.join(tmp, "vod", "TV Shows", "Great Show")
            self.assertTrue(os.path.isfile(os.path.join(show_dir, "tvshow.nfo")))
            season_dir = os.path.join(show_dir, "Season 01")
            self.assertTrue(os.path.isdir(season_dir))
            self.assertEqual(len([f for f in os.listdir(season_dir) if f.endswith(".strm")]), 1)

            adult_dir = os.path.join(tmp, "vod", "Adult", "Adult Scene Title")
            self.assertTrue(
                os.path.isfile(os.path.join(adult_dir, "Adult Scene Title.nfo"))
            )

            # Combined report mentions all sections
            with open(result.report_path, encoding="utf-8") as f:
                report = f.read()
            self.assertIn("IPTV Live TV Channels", report)
            self.assertIn("VOD Library Export", report)

    def test_iptv_failure_is_non_fatal(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config = self._config(tmp)
            config.vod_enabled = False

            def failing_get(url: str, headers: dict) -> bytes:
                raise OSError("network down")

            result = run_full_sync(config, http_get_bytes=failing_get, now_utc=NOW)
            self.assertEqual(result.iptv_channels, [])
            self.assertEqual(len(result.errors), 1)
            self.assertIn("IPTV live TV", result.errors[0])
            # Outputs are still written (empty but valid)
            self.assertTrue(os.path.isfile(result.m3u_output_path))
            ET.parse(result.epg_output_path)

    def test_log_reports_source_detection_and_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config = self._config(tmp)
            logs: list = []

            def failing_get(url: str, headers: dict) -> bytes:
                raise OSError("network down")

            run_full_sync(
                config,
                http_get_bytes=failing_get,
                now_utc=NOW,
                log=logs.append,
            )
            self.assertTrue(
                any("Sync sources detected -> sports:False iptv:True vod:True" in m for m in logs)
            )
            self.assertTrue(any("Sync error: IPTV live TV" in m for m in logs))
            self.assertTrue(any("Sync error: VOD" in m for m in logs))

    def test_metadata_budget_skips_lookups_but_exports(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config = self._config(tmp)
            config.iptv_enabled = False
            result = run_full_sync(
                config,
                http_get_bytes=_fake_get,
                http_post_bytes=_fake_post,
                now_utc=NOW,
                metadata_budget_seconds=0,
            )
            # All items still exported, but without metadata and with a notice
            self.assertEqual(result.vod_counts, {"movie": 1, "show": 1, "adult": 1})
            self.assertTrue(
                any("time budget exhausted" in e for e in result.errors)
            )
            movie_dir = os.path.join(tmp, "vod", "Movies")
            self.assertTrue(os.path.isdir(movie_dir))
            # Without metadata the folder uses the playlist name (no TMDB title)
            self.assertFalse(os.path.isdir(os.path.join(movie_dir, "Great Movie (2020)")))


if __name__ == "__main__":
    unittest.main()
