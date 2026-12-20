"""Offline unit tests for the live IPTV channel module (resources.lib.iptv_live)."""

import gzip
import os
import sys
import tempfile
import unittest

ADDON_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ADDON_ROOT not in sys.path:
    sys.path.insert(0, ADDON_ROOT)

from resources.lib.iptv_live import (
    build_iptv_live_channels,
    clean_channel_name,
    load_iptv_playlist,
    load_xmltv_epg,
    match_iptv_channels,
    parse_xmltv,
)
from resources.lib.models import IPTVChannel, SyncConfig

SAMPLE_XMLTV = """<?xml version="1.0" encoding="UTF-8"?>
<tv>
  <channel id="ESPN.us">
    <display-name>ESPN</display-name>
    <display-name>US| ESPN FHD 60FPS</display-name>
    <icon src="https://img/espn-epg.png"/>
  </channel>
  <channel id="SkySports.uk">
    <display-name>Sky Sports</display-name>
  </channel>
  <programme channel="ESPN.us" start="20261213203000 +0000" stop="20261213223000 +0000">
    <title>NBA: Lakers vs Celtics</title>
    <sub-title>Game 7</sub-title>
    <desc>Basketball playoff game at TD Garden</desc>
    <category>Sports</category>
    <category>Basketball</category>
    <icon src="https://www.example.com/lakers-celtics.png"/>
  </programme>
  <programme channel="ESPN.us" start="20261213230000 +0000" stop="20261214010000 +0000">
    <title>NHL Weekly Highlights</title>
    <category>Sports</category>
  </programme>
  <programme channel="SkySports.uk" start="20261213180000 +0000" stop="20261213200000 +0000">
    <title>Premier League: Liverpool vs Arsenal</title>
    <category>Sports</category>
    <category>Soccer</category>
  </programme>
</tv>
"""

SAMPLE_M3U = """#EXTM3U
#EXTINF:-1 tvg-id="ESPN.us" tvg-name="US| ESPN FHD 60FPS" tvg-logo="https://img/espn.png" group-title="US | SPORTS",US| ESPN FHD 60FPS
#KODIPROP:inputstream=inputstream.adaptive
#EXTVLCOPT:http-user-agent=CustomAgent/1.0
http://iptv.example.com/live/espn.m3u8
#EXTINF:-1 tvg-name="Sky Sports" tvg-logo="https://img/sky.png" group-title="UK | SPORTS",UK: Sky Sports | UHD
http://iptv.example.com/live/sky.m3u8
#EXTINF:-1 group-title="VOD | MOVIES",Some Movie Part 2
http://iptv.example.com/movie/12345.mp4
"""


class TestCleanChannelName(unittest.TestCase):
    def test_spec_examples(self) -> None:
        self.assertEqual(clean_channel_name("US| ESPN FHD 60FPS"), "ESPN")
        self.assertEqual(clean_channel_name("ESPN HD | 1080p"), "ESPN")
        self.assertEqual(clean_channel_name("UK: Sky Sports | UHD"), "Sky Sports")
        self.assertEqual(clean_channel_name("Fox News"), "Fox News")

    def test_pipe_segments_dropped_and_joined(self) -> None:
        # Leftover middle pipes are split; noise-only segments are dropped
        self.assertEqual(clean_channel_name("Sky | Sports HD"), "Sky Sports")
        self.assertEqual(clean_channel_name("ESPN | US HD"), "ESPN")
        self.assertEqual(clean_channel_name("ESPN | HD | 1080p"), "ESPN")

    def test_fallback_to_original_when_nothing_meaningful(self) -> None:
        self.assertEqual(clean_channel_name("US| HD"), "US| HD")
        self.assertEqual(clean_channel_name(""), "")
        self.assertEqual(clean_channel_name("   "), "")


class TestParseXmltv(unittest.TestCase):
    def test_channels_and_programmes(self) -> None:
        channel_names, programmes = parse_xmltv(SAMPLE_XMLTV)

        self.assertEqual(channel_names["ESPN.us"], ["ESPN", "US| ESPN FHD 60FPS"])
        self.assertEqual(channel_names["SkySports.uk"], ["Sky Sports"])

        espn_progs = programmes["ESPN.us"]
        self.assertEqual(len(espn_progs), 2)
        first = espn_progs[0]
        self.assertEqual(first.channel_id, "ESPN.us")
        self.assertEqual(first.start, "20261213203000 +0000")
        self.assertEqual(first.stop, "20261213223000 +0000")
        self.assertEqual(first.title, "NBA: Lakers vs Celtics")
        self.assertEqual(first.sub_title, "Game 7")
        self.assertEqual(first.desc, "Basketball playoff game at TD Garden")
        self.assertEqual(first.categories, ["Sports", "Basketball"])
        self.assertEqual(first.icon, "https://www.example.com/lakers-celtics.png")
        self.assertEqual(espn_progs[1].title, "NHL Weekly Highlights")
        self.assertEqual(espn_progs[1].sub_title, "")
        self.assertEqual(espn_progs[1].icon, "")

        sky_progs = programmes["SkySports.uk"]
        self.assertEqual(len(sky_progs), 1)
        self.assertEqual(sky_progs[0].title, "Premier League: Liverpool vs Arsenal")
        self.assertEqual(sky_progs[0].categories, ["Sports", "Soccer"])

    def test_malformed_and_empty_content(self) -> None:
        self.assertEqual(parse_xmltv("this is not xml at all <<<"), ({}, {}))
        self.assertEqual(parse_xmltv(""), ({}, {}))
        self.assertEqual(parse_xmltv("<tv><channel>"), ({}, {}))


class TestMatchIptvChannels(unittest.TestCase):
    def setUp(self) -> None:
        self.channel_names, self.programmes = parse_xmltv(SAMPLE_XMLTV)

    def test_match_by_tvg_id_and_normalized_name_fallback(self) -> None:
        channels = [
            IPTVChannel(
                name="US| ESPN FHD 60FPS",
                url="http://iptv.example.com/live/espn.m3u8",
                tvg_id="ESPN.us",
                tvg_name="US| ESPN FHD 60FPS",
                tvg_logo="https://img/espn.png",
                group_title="US | SPORTS",
                chno="10",
                kodi_props={"inputstream": "inputstream.adaptive"},
                vlc_opts={"http-user-agent": "CustomAgent/1.0"},
            ),
            IPTVChannel(
                name="UK: Sky Sports | UHD",
                url="http://iptv.example.com/live/sky.m3u8",
                tvg_name="Sky Sports",
            ),
            IPTVChannel(name="No URL Channel", url=""),
        ]
        live = match_iptv_channels(channels, self.channel_names, self.programmes)

        # Channel without a URL is skipped
        self.assertEqual(len(live), 2)

        # (1) tvg_id exact match
        espn = live[0]
        self.assertEqual(espn.channel_id, "ESPN.us")
        self.assertEqual(espn.name, "ESPN")
        self.assertEqual(espn.original_name, "US| ESPN FHD 60FPS")
        self.assertEqual(espn.url, "http://iptv.example.com/live/espn.m3u8")
        self.assertEqual(espn.tvg_logo, "https://img/espn.png")
        self.assertEqual(espn.group_title, "US | SPORTS")
        self.assertEqual(espn.chno, "10")
        self.assertEqual(espn.kodi_props, {"inputstream": "inputstream.adaptive"})
        self.assertEqual(espn.vlc_opts, {"http-user-agent": "CustomAgent/1.0"})
        self.assertEqual(len(espn.programmes), 2)
        self.assertTrue(all(p.channel_id == "ESPN.us" for p in espn.programmes))
        self.assertEqual(espn.programmes[0].title, "NBA: Lakers vs Celtics")

        # (2) normalized-name fallback (no tvg_id -> iptv_{index})
        sky = live[1]
        self.assertEqual(sky.channel_id, "iptv_1")
        self.assertEqual(sky.name, "Sky Sports")
        self.assertEqual(len(sky.programmes), 1)
        self.assertEqual(sky.programmes[0].channel_id, "iptv_1")
        self.assertEqual(
            sky.programmes[0].title, "Premier League: Liverpool vs Arsenal"
        )

    def test_tvg_id_match_takes_priority_over_name_match(self) -> None:
        channels = [
            IPTVChannel(
                name="UK: Sky Sports | UHD",
                url="http://iptv.example.com/live/x.m3u8",
                tvg_id="ESPN.us",
                tvg_name="Sky Sports",
            )
        ]
        live = match_iptv_channels(channels, self.channel_names, self.programmes)
        self.assertEqual(len(live[0].programmes), 2)
        self.assertEqual(live[0].programmes[0].title, "NBA: Lakers vs Celtics")

    def test_clean_names_disabled_keeps_raw_name(self) -> None:
        channels = [
            IPTVChannel(
                name="US| ESPN FHD 60FPS",
                url="http://iptv.example.com/live/espn.m3u8",
                tvg_id="ESPN.us",
            )
        ]
        live = match_iptv_channels(
            channels, self.channel_names, self.programmes, clean_names=False
        )
        self.assertEqual(live[0].name, "US| ESPN FHD 60FPS")
        self.assertEqual(len(live[0].programmes), 2)

    def test_no_epg_data_yields_empty_programmes(self) -> None:
        channels = [IPTVChannel(name="Fox News", url="http://iptv.example.com/live/fox.m3u8")]
        live = match_iptv_channels(channels, {}, {})
        self.assertEqual(live[0].name, "Fox News")
        self.assertEqual(live[0].programmes, [])


class TestLoadersAndEndToEnd(unittest.TestCase):
    def test_load_iptv_playlist_via_fake_http(self) -> None:
        def fake_http(url: str, headers: dict) -> bytes:
            self.assertEqual(url, "http://example.com/list.m3u")
            self.assertIn("User-Agent", headers)
            return SAMPLE_M3U.encode("utf-8")

        with tempfile.TemporaryDirectory() as tmpdir:
            cfg = SyncConfig(
                iptv_source_type=0,
                iptv_url="http://example.com/list.m3u",
                addon_data_dir=tmpdir,
            )
            channels = load_iptv_playlist(cfg, http_get_bytes=fake_http)

            # No group filters: the VOD entry is kept (allow_vod_urls=True)
            self.assertEqual(len(channels), 3)
            self.assertEqual(channels[0].tvg_id, "ESPN.us")
            self.assertEqual(channels[0].name, "US| ESPN FHD 60FPS")
            self.assertEqual(
                channels[0].kodi_props.get("inputstream"), "inputstream.adaptive"
            )
            self.assertEqual(
                channels[0].vlc_opts.get("http-user-agent"), "CustomAgent/1.0"
            )
            self.assertEqual(channels[2].url, "http://iptv.example.com/movie/12345.mp4")
            # Disk cache written under addon_data_dir
            self.assertTrue(
                os.path.isfile(os.path.join(tmpdir, "iptv_source_cache.m3u8"))
            )

    def test_load_xmltv_epg_source_types(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            # 0 = no EPG
            self.assertIsNone(load_xmltv_epg(SyncConfig(iptv_epg_source_type=0)))

            # 1 = local file, plain and gzip-aware
            plain_path = os.path.join(tmpdir, "epg.xml")
            with open(plain_path, "w", encoding="utf-8") as f:
                f.write(SAMPLE_XMLTV)
            cfg_plain = SyncConfig(iptv_epg_source_type=1, iptv_epg_location=plain_path)
            self.assertEqual(load_xmltv_epg(cfg_plain), SAMPLE_XMLTV)

            gz_path = os.path.join(tmpdir, "epg.xml.gz")
            with open(gz_path, "wb") as f:
                f.write(gzip.compress(SAMPLE_XMLTV.encode("utf-8")))
            cfg_gz = SyncConfig(iptv_epg_source_type=1, iptv_epg_location=gz_path)
            self.assertEqual(load_xmltv_epg(cfg_gz), SAMPLE_XMLTV)

            # missing local file -> None (errors swallowed)
            cfg_missing = SyncConfig(
                iptv_epg_source_type=1,
                iptv_epg_location=os.path.join(tmpdir, "nope.xml"),
            )
            self.assertIsNone(load_xmltv_epg(cfg_missing))

            # 2 = remote URL via http_get_bytes, plain and gzip
            def fake_http(url: str, headers: dict) -> bytes:
                self.assertEqual(url, "http://example.com/epg.xml")
                return SAMPLE_XMLTV.encode("utf-8")

            cfg_remote = SyncConfig(
                iptv_epg_source_type=2,
                iptv_epg_location="http://example.com/epg.xml",
            )
            self.assertEqual(
                load_xmltv_epg(cfg_remote, http_get_bytes=fake_http), SAMPLE_XMLTV
            )

            def fake_http_gz(url: str, headers: dict) -> bytes:
                return gzip.compress(SAMPLE_XMLTV.encode("utf-8"))

            self.assertEqual(
                load_xmltv_epg(cfg_remote, http_get_bytes=fake_http_gz), SAMPLE_XMLTV
            )

            # failing fetch -> None (errors swallowed)
            def fake_http_fail(url: str, headers: dict) -> bytes:
                raise OSError("simulated network failure")

            self.assertIsNone(
                load_xmltv_epg(cfg_remote, http_get_bytes=fake_http_fail)
            )

    def test_build_iptv_live_channels_end_to_end(self) -> None:
        def fake_http(url: str, headers: dict) -> bytes:
            if url == "http://example.com/list.m3u":
                return SAMPLE_M3U.encode("utf-8")
            if url == "http://example.com/epg.xml":
                return SAMPLE_XMLTV.encode("utf-8")
            raise OSError(f"unexpected url {url}")

        with tempfile.TemporaryDirectory() as tmpdir:
            cfg = SyncConfig(
                iptv_source_type=0,
                iptv_url="http://example.com/list.m3u",
                iptv_epg_source_type=2,
                iptv_epg_location="http://example.com/epg.xml",
                iptv_clean_names=True,
                addon_data_dir=tmpdir,
            )
            live = build_iptv_live_channels(cfg, http_get_bytes=fake_http)

            self.assertEqual(len(live), 3)

            espn = live[0]
            self.assertEqual(espn.channel_id, "ESPN.us")
            self.assertEqual(espn.name, "ESPN")
            self.assertEqual(espn.url, "http://iptv.example.com/live/espn.m3u8")
            self.assertEqual(len(espn.programmes), 2)
            self.assertTrue(all(p.channel_id == "ESPN.us" for p in espn.programmes))
            self.assertEqual(espn.programmes[0].title, "NBA: Lakers vs Celtics")

            # Sky Sports matched by normalized name fallback (no tvg-id)
            sky = live[1]
            self.assertEqual(sky.channel_id, "iptv_1")
            self.assertEqual(sky.name, "Sky Sports")
            self.assertEqual(len(sky.programmes), 1)
            self.assertEqual(sky.programmes[0].channel_id, "iptv_1")
            self.assertEqual(
                sky.programmes[0].title, "Premier League: Liverpool vs Arsenal"
            )

            # VOD entry kept but has no EPG data
            movie = live[2]
            self.assertEqual(movie.name, "Some Movie Part 2")
            self.assertEqual(movie.programmes, [])

    def test_build_iptv_live_channels_without_epg(self) -> None:
        def fake_http(url: str, headers: dict) -> bytes:
            return SAMPLE_M3U.encode("utf-8")

        with tempfile.TemporaryDirectory() as tmpdir:
            cfg = SyncConfig(
                iptv_source_type=0,
                iptv_url="http://example.com/list.m3u",
                iptv_epg_source_type=0,
                addon_data_dir=tmpdir,
            )
            live = build_iptv_live_channels(cfg, http_get_bytes=fake_http)
            self.assertEqual(len(live), 3)
            self.assertTrue(all(c.programmes == [] for c in live))
            self.assertEqual(live[0].name, "ESPN")


if __name__ == "__main__":
    unittest.main()
