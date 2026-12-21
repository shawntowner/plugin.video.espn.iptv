"""Comprehensive offline unit and integration tests for SportsDB Live Sports PVR."""

import http.server
import json
import os
import socket
import struct
import sys
import tempfile
import threading
import time
import types
import unittest
import urllib.request
import xml.etree.ElementTree as ET
import zlib
from datetime import date, datetime, timezone

ADDON_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ADDON_ROOT not in sys.path:
    sys.path.insert(0, ADDON_ROOT)

from resources.lib.formatting import format_event_listing, format_event_time_and_date
from resources.lib.generators import (
    build_iptv_manager_channels,
    build_iptv_manager_epg,
    build_m3u8,
    build_match_report,
    build_xmltv,
)
from resources.lib.health_checker import ChannelHealthChecker
from resources.lib.iptv_manager import IPTVManagerInterface
from resources.lib.leagues import LEAGUES_BY_KEY
from resources.lib.m3u_parser import (
    compute_quality_score,
    extract_region_tag,
    normalize_channel_name,
    parse_m3u_content,
)
from resources.lib.matcher import EventMatcher
from resources.lib.models import BroadcastInfo, IPTVChannel, SportEvent, SyncConfig
from resources.lib.sportsdb_client import (
    ScheduleClient,
    parse_sportsdb_golf_events,
    parse_sportsdb_motorsport_events,
    parse_sportsdb_team_events,
)
from resources.lib.sync import run_sync
from resources.lib.thumbnails import (
    CANVAS_HEIGHT,
    CANVAS_WIDTH,
    MatchupThumbnailGenerator,
    _decode_png_rgba,
    _encode_png_rgba,
    compose_matchup_png,
)

SAMPLE_M3U = """#EXTM3U
#EXTINF:-1 tvg-id="ESPN.us" tvg-name="US| ESPN FHD 60FPS" tvg-logo="https://img/espn.png" group-title="US | SPORTS",US| ESPN FHD 60FPS
#KODIPROP:inputstream=inputstream.adaptive
#EXTVLCOPT:http-user-agent=CustomAgent/1.0
http://iptv.example.com/live/espn_fhd.m3u8
#EXTINF:-1 tvg-id="ESPN.sd" group-title="US | SPORTS",US| ESPN SD
http://iptv.example.com/live/espn_sd.m3u8
#EXTINF:-1 tvg-id="ESPN2.us" group-title="US | SPORTS",US| ESPN 2 HD
http://iptv.example.com/live/espn2.m3u8
#EXTINF:-1 tvg-id="ESPNU.us" group-title="US | SPORTS",US| ESPNU HD
http://iptv.example.com/live/espnu.m3u8
#EXTINF:-1 tvg-id="FOXNews.us" group-title="US | NEWS",US| Fox News HD
http://iptv.example.com/live/foxnews.m3u8
#EXTINF:-1 tvg-id="FS1.us" group-title="US | SPORTS",US| Fox Sports 1 FHD
http://iptv.example.com/live/fs1.m3u8
#EXTINF:-1 tvg-id="FOX.us" group-title="US | LOCALS",US| FOX 5 WNYW HD
http://iptv.example.com/live/fox5.m3u8
#EXTINF:-1 tvg-id="MSNBC.us" group-title="US | NEWS",US| MSNBC HD
http://iptv.example.com/live/msnbc.m3u8
#EXTINF:-1 tvg-id="NBC.us" group-title="US | LOCALS",US| NBC 4 WNBC FHD
http://iptv.example.com/live/nbc4.m3u8
#EXTINF:-1 tvg-id="USA.us" group-title="US | ENTERTAINMENT",US| USA Network FHD
http://iptv.example.com/live/usa_net.m3u8
#EXTINF:-1 tvg-id="TNT.us" group-title="US | ENTERTAINMENT",US| TNT HD
http://iptv.example.com/live/tnt_us.m3u8
#EXTINF:-1 tvg-id="TNTSports2.uk" group-title="UK | SPORTS",UK| TNT Sports 2 FHD 50FPS
http://iptv.example.com/live/tnt_sports_2_uk.m3u8
#EXTINF:-1 tvg-id="CBSSN.us" group-title="US | SPORTS",US| CBS Sports Network HD
http://iptv.example.com/live/cbssn.m3u8
#EXTINF:-1 tvg-id="CBS.us" group-title="US | LOCALS",US| CBS 2 WCBS FHD
http://iptv.example.com/live/cbs2.m3u8
#EXTINF:-1 tvg-id="Golf.us" group-title="US | SPORTS",US| Golf Channel HD
http://iptv.example.com/live/golf_ch.m3u8
#EXTINF:-1 tvg-id="SkyF1.uk" group-title="UK | SPORTS",UK| Sky Sports F1 UHD 4K
http://iptv.example.com/live/sky_f1_4k.m3u8
#EXTINF:-1 tvg-id="NBA04" group-title="NBA LEAGUE PASS",NBA 04: Los Angeles Lakers vs Boston Celtics [1080p]
http://iptv.example.com/live/nba_04.m3u8
#EXTINF:-1 tvg-id="NBATeam1" group-title="NBA TEAMS",NBA: Golden State Warriors
http://iptv.example.com/live/nba_warriors.m3u8
#EXTINF:-1 tvg-id="Movie1" group-title="VOD | MOVIES",Some Movie, Part 2
http://iptv.example.com/movie/12345.mp4
#EXTINF:-1 tvg-name="Special, Comma Name" group-title="US | SPORTS",US| Sky Sports Premier League HD
http://iptv.example.com/live/sky_pl.m3u8
"""


class TestM3UParser(unittest.TestCase):
    def test_parse_filters_and_props(self) -> None:
        channels = parse_m3u_content(SAMPLE_M3U, exclude_groups=["VOD", "Movies"])
        urls = [c.url for c in channels]
        self.assertNotIn("http://iptv.example.com/movie/12345.mp4", urls)
        self.assertEqual(len(channels), 19)

        espn = channels[0]
        self.assertEqual(espn.name, "US| ESPN FHD 60FPS")
        self.assertEqual(espn.clean_name, "ESPN")
        self.assertEqual(espn.region_tag, "US")
        self.assertEqual(espn.kodi_props.get("inputstream"), "inputstream.adaptive")
        self.assertEqual(espn.vlc_opts.get("http-user-agent"), "CustomAgent/1.0")
        self.assertGreater(espn.quality_score, channels[1].quality_score)

    def test_comma_inside_quoted_attribute(self) -> None:
        channels = parse_m3u_content(SAMPLE_M3U, exclude_groups=["VOD"])
        last = channels[-1]
        self.assertEqual(last.tvg_name, "Special, Comma Name")
        self.assertEqual(last.name, "US| Sky Sports Premier League HD")
        self.assertEqual(last.clean_name, "Sky Sports Premier League")

    def test_normalization_and_region(self) -> None:
        self.assertEqual(extract_region_tag("[UK] Sky Sports F1 UHD"), "UK")
        self.assertEqual(normalize_channel_name("US| 01 | ESPN 2 FHD 60FPS [EAST]"), "ESPN 2")
        self.assertGreater(
            compute_quality_score("US| ESPN 4K UHD 60FPS"),
            compute_quality_score("US| ESPN HD BACKUP"),
        )


class TestSportsDBV2Parsers(unittest.TestCase):
    def test_team_sport_parser_with_tv_map(self) -> None:
        raw_events = [
            {
                "idEvent": "2280111",
                "strEvent": "Boston Celtics vs Los Angeles Lakers",
                "strHomeTeam": "Boston Celtics",
                "strAwayTeam": "Los Angeles Lakers",
                "intHomeScore": "54",
                "intAwayScore": "51",
                "strStatus": "Q2",
                "strProgress": "Q2 - 05:10",
                "dateEvent": "2026-12-13",
                "strTime": "23:30:00",
                "strTimestamp": "2026-12-13T23:30:00+00:00",
                "strVenue": "TD Garden",
                "strCity": "Boston",
                "strCountry": "United States",
                "strHomeTeamBadge": "https://img/bos.png",
            }
        ]
        tv_map = {
            "2280111": [
                {"idEvent": "2280111", "strChannel": "ESPN", "strCountry": "United States"},
                {"idEvent": "2280111", "strChannel": "Sky Sports Main Event", "strCountry": "United Kingdom"},
            ]
        }
        events = parse_sportsdb_team_events(
            raw_events,
            LEAGUES_BY_KEY["nba"],
            [date(2026, 12, 13)],
            tv_by_event_id=tv_map,
        )
        self.assertEqual(len(events), 1)
        ev = events[0]
        self.assertEqual(ev.event_id, "nba_2280111")
        self.assertEqual(ev.status, "in_progress")
        self.assertEqual(ev.home_team, "Boston Celtics")
        self.assertEqual(ev.away_team, "Los Angeles Lakers")
        self.assertEqual(ev.short_name, "Lakers @ Celtics")
        self.assertIn("ESPN", ev.broadcast_names)
        self.assertIn("Sky Sports Main Event", ev.broadcast_names)
        self.assertIn("TD Garden", ev.venue)
        self.assertEqual(ev.logo_url, "https://img/bos.png")

    def test_golf_parser_multiday_round(self) -> None:
        raw_events = [
            {
                "idEvent": "2280501",
                "strEvent": "Hero World Challenge",
                "dateEvent": "2026-12-10",
                "dateEventEnd": "2026-12-13",
                "strTime": "12:00:00",
                "strStatus": "In Progress",
                "strVenue": "Albany Golf Course",
                "strTVStation": "Golf Channel, NBC",
            }
        ]
        events = parse_sportsdb_golf_events(
            raw_events, LEAGUES_BY_KEY["pga"], [date(2026, 12, 13)]
        )
        self.assertEqual(len(events), 1)
        self.assertIn("Round 4", events[0].name)
        self.assertIn("Golf Channel", events[0].broadcast_names)
        self.assertIn("NBC", events[0].broadcast_names)

    def test_motorsport_f1_and_motogp_parsers(self) -> None:
        f1_events = [
            {
                "idEvent": "600041",
                "strEvent": "Abu Dhabi Grand Prix Qualifying",
                "dateEvent": "2026-12-12",
                "strTime": "14:00:00",
                "strVenue": "Yas Marina Circuit",
                "strStatus": "FT",
                "strTV": "ESPN2",
            },
            {
                "idEvent": "600042",
                "strEvent": "Abu Dhabi Grand Prix",
                "dateEvent": "2026-12-13",
                "strTime": "13:00:00",
                "strVenue": "Yas Marina Circuit",
                "strStatus": "Not Started",
                "strTV": "ESPN",
            },
        ]
        parsed_f1 = parse_sportsdb_motorsport_events(
            f1_events, LEAGUES_BY_KEY["f1"], [date(2026, 12, 13)]
        )
        self.assertEqual(len(parsed_f1), 1)
        self.assertEqual(parsed_f1[0].session_name, "Race")
        self.assertIn("ESPN", parsed_f1[0].broadcast_names)

        motogp_events = [
            {
                "idEvent": "700010",
                "strEvent": "Valencia Grand Prix Sprint",
                "dateEvent": "2026-12-13",
                "strTime": "13:00:00",
                "strVenue": "Circuit Ricardo Tormo",
                "strStatus": "NS",
            }
        ]
        parsed_gp = parse_sportsdb_motorsport_events(
            motogp_events, LEAGUES_BY_KEY["motogp"], [date(2026, 12, 13)]
        )
        self.assertEqual(len(parsed_gp), 1)
        self.assertEqual(parsed_gp[0].session_name, "Sprint Race")
        self.assertIn("TNT Sports 2", parsed_gp[0].broadcast_names)

    def test_missing_api_key_raises(self) -> None:
        client = ScheduleClient(api_key="")
        with self.assertRaises(ValueError):
            client.fetch_all(["nba"], [date(2026, 12, 13)])


class TestEventMatcher(unittest.TestCase):
    def setUp(self) -> None:
        self.channels = parse_m3u_content(SAMPLE_M3U, exclude_groups=["VOD"])
        self.now = datetime(2026, 12, 13, 18, 0, tzinfo=timezone.utc)

    def test_no_false_positives_and_quality_preference(self) -> None:
        cfg = SyncConfig(preferred_regions=["US", "CA", "UK"], prefer_direct_event_channels=True)
        matcher = EventMatcher(self.channels, cfg)

        # FOX should match FOX 5 WNYW, NOT Fox News or FS1
        fox_ev = SportEvent(
            event_id="nfl_1",
            league_key="nfl",
            league_name="NFL",
            sport="football",
            name="Dallas Cowboys at Philadelphia Eagles",
            short_name="Cowboys @ Eagles",
            start_utc=self.now,
            end_utc=self.now.replace(hour=21),
            broadcasts=[BroadcastInfo("FOX")],
        )
        ranked = matcher.match_event(fox_ev)
        self.assertTrue(ranked)
        self.assertEqual(ranked[0][1].url, "http://iptv.example.com/live/fox5.m3u8")
        matched_urls = {r[1].url for r in ranked}
        self.assertNotIn("http://iptv.example.com/live/foxnews.m3u8", matched_urls)
        self.assertNotIn("http://iptv.example.com/live/fs1.m3u8", matched_urls)

        # ESPN should pick ESPN FHD 60FPS over ESPN SD and NEVER match ESPN2 or ESPNU
        espn_ev = SportEvent(
            event_id="nhl_1",
            league_key="nhl",
            league_name="NHL",
            sport="hockey",
            name="New York Rangers at Toronto Maple Leafs",
            short_name="Rangers @ Maple Leafs",
            start_utc=self.now,
            end_utc=self.now.replace(hour=21),
            broadcasts=[BroadcastInfo("ESPN USA")],
        )
        ranked_espn = matcher.match_event(espn_ev)
        self.assertEqual(ranked_espn[0][1].url, "http://iptv.example.com/live/espn_fhd.m3u8")
        espn_urls = {r[1].url for r in ranked_espn}
        self.assertNotIn("http://iptv.example.com/live/espn2.m3u8", espn_urls)
        self.assertNotIn("http://iptv.example.com/live/espnu.m3u8", espn_urls)

        # USA Network should match USA Network FHD, NOT every "US| ..." channel
        usa_ev = SportEvent(
            event_id="epl_1",
            league_key="epl",
            league_name="EPL",
            sport="soccer",
            name="Liverpool vs Arsenal",
            short_name="Liverpool vs Arsenal",
            start_utc=self.now,
            end_utc=self.now.replace(hour=20),
            broadcasts=[BroadcastInfo("USA Network")],
        )
        ranked_usa = matcher.match_event(usa_ev)
        self.assertEqual(len(ranked_usa), 1)
        self.assertEqual(ranked_usa[0][1].url, "http://iptv.example.com/live/usa_net.m3u8")

        # TNT (US) must NOT match UK TNT Sports 2
        tnt_ev = SportEvent(
            event_id="nba_tnt",
            league_key="nba",
            league_name="NBA",
            sport="basketball",
            name="Miami Heat at Denver Nuggets",
            short_name="Heat @ Nuggets",
            start_utc=self.now,
            end_utc=self.now.replace(hour=21),
            broadcasts=[BroadcastInfo("TNT")],
        )
        ranked_tnt = matcher.match_event(tnt_ev)
        self.assertEqual(ranked_tnt[0][1].url, "http://iptv.example.com/live/tnt_us.m3u8")
        self.assertNotIn(
            "http://iptv.example.com/live/tnt_sports_2_uk.m3u8",
            {r[1].url for r in ranked_tnt},
        )

    def test_direct_matchup_beats_generic_network_and_team_fallback(self) -> None:
        cfg = SyncConfig(prefer_direct_event_channels=True, max_feeds_per_event=2)
        matcher = EventMatcher(self.channels, cfg)

        lakers_ev = SportEvent(
            event_id="nba_lal_bos",
            league_key="nba",
            league_name="NBA",
            sport="basketball",
            name="Los Angeles Lakers at Boston Celtics",
            short_name="Lakers @ Celtics",
            start_utc=self.now,
            end_utc=self.now.replace(hour=21),
            home_team="Boston Celtics",
            away_team="Los Angeles Lakers",
            home_short="Celtics",
            away_short="Lakers",
            broadcasts=[BroadcastInfo("ESPN")],
        )
        matched, unmatched = matcher.match_all([lakers_ev], now_utc=self.now)
        self.assertEqual(len(unmatched), 0)
        self.assertEqual(len(matched), 2)
        self.assertEqual(matched[0].iptv_channel.url, "http://iptv.example.com/live/nba_04.m3u8")
        self.assertEqual(matched[1].iptv_channel.url, "http://iptv.example.com/live/espn_fhd.m3u8")

        # Team fallback for Warriors when no broadcast listed
        gsw_ev = SportEvent(
            event_id="nba_gsw",
            league_key="nba",
            league_name="NBA",
            sport="basketball",
            name="Golden State Warriors at Sacramento Kings",
            short_name="Warriors @ Kings",
            start_utc=self.now,
            end_utc=self.now.replace(hour=21),
            home_team="Sacramento Kings",
            away_team="Golden State Warriors",
            home_short="Kings",
            away_short="Warriors",
            broadcasts=[],
        )
        ranked_gsw = matcher.match_event(gsw_ev)
        self.assertTrue(ranked_gsw)
        self.assertEqual(ranked_gsw[0][1].url, "http://iptv.example.com/live/nba_warriors.m3u8")

    def test_custom_aliases(self) -> None:
        cfg = SyncConfig()
        matcher = EventMatcher(
            self.channels,
            cfg,
            custom_aliases={"my custom net": ["CBS Sports Network"]},
        )
        ev = SportEvent(
            event_id="nwsl_1",
            league_key="nwsl",
            league_name="NWSL",
            sport="soccer",
            name="Gotham FC vs Portland Thorns",
            short_name="Gotham vs Portland Thorns",
            start_utc=self.now,
            end_utc=self.now.replace(hour=20),
            broadcasts=[BroadcastInfo("My Custom Net")],
        )
        ranked = matcher.match_event(ev)
        self.assertEqual(ranked[0][1].url, "http://iptv.example.com/live/cbssn.m3u8")
        self.assertEqual(ranked[0][3], "custom_alias")


class TestGeneratorsAndIPTVManagerSocket(unittest.TestCase):
    def test_m3u8_xmltv_and_real_socket_exchange(self) -> None:
        now = datetime(2026, 12, 13, 18, 0, tzinfo=timezone.utc)
        channels = parse_m3u_content(SAMPLE_M3U, exclude_groups=["VOD"])
        cfg = SyncConfig(channel_start_number=900)
        matcher = EventMatcher(channels, cfg)

        ev = SportEvent(
            event_id="f1_race",
            league_key="f1",
            league_name="F1",
            sport="racing",
            name="Abu Dhabi Grand Prix - Race",
            short_name="Abu Dhabi GP (Race)",
            start_utc=datetime(2026, 12, 13, 19, 0, tzinfo=timezone.utc),
            end_utc=datetime(2026, 12, 13, 21, 0, tzinfo=timezone.utc),
            venue="Yas Marina Circuit",
            broadcasts=[BroadcastInfo("ESPN"), BroadcastInfo("Sky Sports F1", "fallback")],
            logo_url="https://img/f1.png",
        )
        matched, _ = matcher.match_all([ev], now_utc=now)
        self.assertEqual(len(matched), 1)
        self.assertEqual(matched[0].channel_id, "sportsdb.iptv.f1_race")

        m3u_text = build_m3u8(matched, epg_url="/tmp/epg.xml", stream_mode=0)
        self.assertIn("#EXTM3U", m3u_text)
        self.assertIn('tvg-chno="900"', m3u_text)
        self.assertIn("#KODIPROP:inputstream=inputstream.adaptive", m3u_text)
        self.assertIn("http://iptv.example.com/live/espn_fhd.m3u8", m3u_text)

        xml_text = build_xmltv(matched, now_utc=now)
        self.assertIn("SportsDB Live Sports PVR", xml_text)
        root = ET.fromstring(xml_text)
        self.assertEqual(root.tag, "tv")
        self.assertEqual(len(root.findall("channel")), 1)
        self.assertEqual(len(root.findall("programme")), 3)

        ch_payload = build_iptv_manager_channels(matched, stream_mode=0)
        epg_payload = build_iptv_manager_epg(matched, now_utc=now)

        received = {}

        def _run_server(srv_sock: socket.socket, key: str) -> None:
            conn, _ = srv_sock.accept()
            chunks = []
            while True:
                data = conn.recv(4096)
                if not data:
                    break
                chunks.append(data)
            conn.close()
            srv_sock.close()
            received[key] = json.loads(b"".join(chunks).decode("utf-8"))

        for key in ("channels", "epg"):
            srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            srv.bind(("127.0.0.1", 0))
            port = srv.getsockname()[1]
            srv.listen(1)
            t = threading.Thread(target=_run_server, args=(srv, key))
            t.start()
            iface = IPTVManagerInterface(port, lambda: ch_payload, lambda: epg_payload)
            if key == "channels":
                iface.send_channels()
            else:
                iface.send_epg()
            t.join(timeout=5)

        self.assertEqual(received["channels"]["version"], 1)
        self.assertEqual(len(received["channels"]["streams"]), 1)
        self.assertEqual(received["epg"]["version"], 1)
        self.assertIn(matched[0].channel_id, received["epg"]["epg"])


class TestEndToEndSyncAndAddonRouter(unittest.TestCase):
    def test_full_sync_pipeline_with_v2_header_and_dynamic_league(self) -> None:
        now = datetime(2026, 12, 13, 18, 0, tzinfo=timezone.utc)
        seen_headers = []

        def fake_http_json(url: str, headers: dict):
            seen_headers.append((url, dict(headers)))
            self.assertEqual(headers.get("X-API-KEY"), "test-v2-secret")

            if url.endswith("/all/leagues"):
                return {
                    "all": [
                        {
                            "idLeague": "5999",
                            "strLeague": "NCAA Division I Basketball Women",
                            "strSport": "Basketball",
                        }
                    ]
                }
            if "/filter/tv/day/2026-12-13" in url:
                return {
                    "filter": [
                        {
                            "idEvent": "999",
                            "strChannel": "ESPN",
                            "strCountry": "United States",
                        },
                        {
                            "idEvent": "888",
                            "strChannel": "ESPN2",
                            "strCountry": "United States",
                        },
                    ]
                }
            if url.endswith("/livescore/all"):
                return {
                    "livescore": [
                        {
                            "idEvent": "999",
                            "strStatus": "Q2",
                            "strProgress": "Q2 04:12",
                            "intHomeScore": "48",
                            "intAwayScore": "45",
                        }
                    ]
                }
            # NBA (4387)
            if "/schedule/next/league/4387" in url:
                return {
                    "schedule": [
                        {
                            "idEvent": "999",
                            "strEvent": "Boston Celtics vs Los Angeles Lakers",
                            "strHomeTeam": "Boston Celtics",
                            "strAwayTeam": "Los Angeles Lakers",
                            "dateEvent": "2026-12-13",
                            "strTime": "20:00:00",
                            "strStatus": "Not Started",
                        }
                    ]
                }
            if "/schedule/previous/league/4387" in url:
                return {"schedule": []}
            # MotoGP (4407)
            if "/schedule/next/league/4407" in url:
                return {
                    "events": [
                        {
                            "idEvent": "race-1",
                            "strEvent": "Valencia Grand Prix",
                            "dateEvent": "2026-12-13",
                            "strTime": "19:00:00",
                            "strVenue": "Circuit Ricardo Tormo",
                            "strStatus": "NS",
                        }
                    ]
                }
            if "/schedule/previous/league/4407" in url:
                return {"events": []}
            # Dynamic NCAAW (5999)
            if "/schedule/next/league/5999" in url:
                return {
                    "schedule": [
                        {
                            "idEvent": "888",
                            "strEvent": "UConn Huskies vs South Carolina Gamecocks",
                            "strHomeTeam": "UConn Huskies",
                            "strAwayTeam": "South Carolina Gamecocks",
                            "dateEvent": "2026-12-13",
                            "strTime": "21:00:00",
                            "strStatus": "NS",
                        }
                    ]
                }
            if "/schedule/previous/league/5999" in url:
                return {"schedule": []}
            # NFL (4391) simulated failure on both next and previous
            if "/league/4391" in url:
                raise OSError("Simulated transient API error")
            return {"schedule": []}

        with tempfile.TemporaryDirectory() as tmpdir:
            cfg = SyncConfig(
                sportsdb_api_key="test-v2-secret",
                enabled_leagues=["nba", "motogp", "ncaaw", "nfl"],
                output_dir=tmpdir,
                addon_data_dir=tmpdir,
                channel_start_number=900,
                health_check_enabled=False,
                generate_matchup_thumbnails=False,
            )
            client = ScheduleClient(
                api_key="test-v2-secret",
                http_get_json=fake_http_json,
                max_workers=3,
                preferred_regions=cfg.preferred_regions,
            )
            result = run_sync(
                cfg,
                schedule_client=client,
                m3u_text_override=SAMPLE_M3U,
                now_utc=now,
            )

            self.assertGreater(len(seen_headers), 0)
            self.assertEqual(len(result.matched_channels), 3)
            self.assertIn("nfl", result.league_errors)
            self.assertTrue(os.path.isfile(os.path.join(tmpdir, "channels.m3u8")))
            self.assertTrue(os.path.isfile(os.path.join(tmpdir, "epg.xml")))
            self.assertTrue(os.path.isfile(os.path.join(tmpdir, "iptv_manager_cache.json")))
            self.assertTrue(os.path.isfile(os.path.join(tmpdir, "match_report.txt")))
            self.assertTrue(os.path.isfile(os.path.join(tmpdir, "aliases.json")))

            # Verify live score overlay upgraded NBA game to in_progress with live score
            nba_ch = [c for c in result.matched_channels if c.event.league_key == "nba"][0]
            self.assertEqual(nba_ch.event.status, "in_progress")
            self.assertEqual(nba_ch.event.home_score, "48")
            self.assertEqual(nba_ch.event.away_score, "45")

            # Verify NCAAW dynamically resolved league ID 5999 and matched ESPN2
            ncaaw_ch = [c for c in result.matched_channels if c.event.league_key == "ncaaw"][0]
            self.assertEqual(ncaaw_ch.iptv_channel.url, "http://iptv.example.com/live/espn2.m3u8")

            # Verify MotoGP matched US FS1 when US is the top preferred region
            motogp_ch = [c for c in result.matched_channels if c.event.league_key == "motogp"][0]
            self.assertEqual(
                motogp_ch.iptv_channel.url, "http://iptv.example.com/live/fs1.m3u8"
            )

            # Verify MotoGP prefers UK TNT Sports 2 when UK is the top preferred region
            cfg_uk = SyncConfig(
                sportsdb_api_key="test-v2-secret",
                enabled_leagues=["motogp"],
                preferred_regions=["UK", "US"],
                output_dir=tmpdir,
                addon_data_dir=tmpdir,
                health_check_enabled=False,
                generate_matchup_thumbnails=False,
            )
            client_uk = ScheduleClient(
                api_key="test-v2-secret",
                http_get_json=fake_http_json,
                max_workers=2,
                preferred_regions=cfg_uk.preferred_regions,
            )
            result_uk = run_sync(
                cfg_uk,
                schedule_client=client_uk,
                m3u_text_override=SAMPLE_M3U,
                now_utc=now,
            )
            self.assertEqual(
                result_uk.matched_channels[0].iptv_channel.url,
                "http://iptv.example.com/live/tnt_sports_2_uk.m3u8",
            )

    def test_addon_router_play_with_mocked_kodi(self) -> None:
        """Verify addon.py /play route resolves a playable ListItem using mocked xbmc modules."""
        with tempfile.TemporaryDirectory() as tmpdir:
            cache_data = {
                "synced_at_ts": 9999999999,
                "channels": {"version": 1, "streams": []},
                "epg": {"version": 1, "epg": {}},
                "stream_map": {
                    "sportsdb.iptv.nba_1": {
                        "url": "http://iptv.example.com/live/espn_fhd.m3u8",
                        "name": "NBA: Lakers @ Celtics (ESPN)",
                        "logo": "https://img/bos.png",
                        "kodi_props": {"inputstream": "inputstream.adaptive"},
                        "vlc_opts": {"http-user-agent": "TestUA"},
                    }
                },
            }
            with open(os.path.join(tmpdir, "iptv_manager_cache.json"), "w", encoding="utf-8") as f:
                json.dump(cache_data, f)

            resolved = {}

            class FakeListItem:
                def __init__(self, label="", path=""):
                    self.label = label
                    self.path = path
                    self.props = {}
                    self.art = {}

                def setProperty(self, k, v):
                    self.props[k] = v

                def setArt(self, d):
                    self.art.update(d)

            class FakeAddon:
                def __init__(self, *_a):
                    pass

                def getAddonInfo(self, key):
                    return tmpdir if key == "profile" else "plugin.video.espn.iptv"

                def getSettingBool(self, _k):
                    return True

                def getSettingInt(self, k):
                    return 1 if k == "max_feeds_per_event" else 0

                def getSettingString(self, k):
                    return "test-key" if k == "sportsdb_api_key" else ""

            fake_xbmc = types.ModuleType("xbmc")
            fake_xbmc.LOGINFO = 1
            fake_xbmc.LOGERROR = 3
            fake_xbmc.log = lambda *_a, **_kw: None
            fake_xbmc.getCondVisibility = lambda _c: False

            fake_xbmcaddon = types.ModuleType("xbmcaddon")
            fake_xbmcaddon.Addon = FakeAddon

            fake_xbmcgui = types.ModuleType("xbmcgui")
            fake_xbmcgui.ListItem = FakeListItem
            fake_xbmcgui.NOTIFICATION_INFO = "info"
            fake_xbmcgui.NOTIFICATION_ERROR = "error"

            fake_xbmcplugin = types.ModuleType("xbmcplugin")
            fake_xbmcplugin.setResolvedUrl = lambda h, ok, item: resolved.update(
                {"handle": h, "ok": ok, "item": item}
            )

            fake_xbmcvfs = types.ModuleType("xbmcvfs")
            fake_xbmcvfs.translatePath = lambda p: p

            saved = {}
            for name, mod in [
                ("xbmc", fake_xbmc),
                ("xbmcaddon", fake_xbmcaddon),
                ("xbmcgui", fake_xbmcgui),
                ("xbmcplugin", fake_xbmcplugin),
                ("xbmcvfs", fake_xbmcvfs),
            ]:
                saved[name] = sys.modules.get(name)
                sys.modules[name] = mod

            try:
                for mod_name in ("addon", "resources.lib.kodi_bridge"):
                    sys.modules.pop(mod_name, None)
                import addon as addon_mod

                addon_mod.router(
                    ["plugin://plugin.video.espn.iptv/play", "7", "?channel_id=sportsdb.iptv.nba_1"]
                )
                self.assertTrue(resolved["ok"])
                self.assertEqual(resolved["handle"], 7)
                self.assertIn("User-Agent=TestUA", resolved["item"].path)
                self.assertEqual(resolved["item"].props.get("inputstream"), "inputstream.adaptive")
            finally:
                for name, prev in saved.items():
                    if prev is None:
                        sys.modules.pop(name, None)
                    else:
                        sys.modules[name] = prev


class TestIptvSimpleAutoConfig(unittest.TestCase):
    def _load_bridge(self, pvr_profile: str, pvr_settings: dict):
        class FakePvrAddon:
            def __init__(self, _addon_id):
                pass

            def setSetting(self, key, value):
                pvr_settings[key] = value

            def getSetting(self, key):
                return pvr_settings.get(key, "")

            def getAddonInfo(self, key):
                return pvr_profile if key == "profile" else "pvr.iptvsimple"

        fake_xbmc = types.ModuleType("xbmc")
        fake_xbmc.LOGINFO = 1
        fake_xbmc.LOGERROR = 3
        fake_xbmc.log = lambda *_a, **_kw: None
        fake_xbmc.getCondVisibility = lambda _c: True
        fake_xbmc.executebuiltin = lambda _command: None
        fake_xbmcaddon = types.ModuleType("xbmcaddon")
        fake_xbmcaddon.Addon = FakePvrAddon
        fake_xbmcgui = types.ModuleType("xbmcgui")
        fake_xbmcgui.NOTIFICATION_INFO = "info"
        fake_xbmcgui.NOTIFICATION_ERROR = "error"
        fake_xbmcvfs = types.ModuleType("xbmcvfs")
        fake_xbmcvfs.translatePath = lambda p: p

        saved = {}
        for name, mod in [
            ("xbmc", fake_xbmc),
            ("xbmcaddon", fake_xbmcaddon),
            ("xbmcgui", fake_xbmcgui),
            ("xbmcvfs", fake_xbmcvfs),
        ]:
            saved[name] = sys.modules.get(name)
            sys.modules[name] = mod
        sys.modules.pop("resources.lib.kodi_bridge", None)
        import resources.lib.kodi_bridge as kb
        return kb, saved

    def _restore_bridge(self, saved: dict) -> None:
        sys.modules.pop("resources.lib.kodi_bridge", None)
        for name, prev in saved.items():
            if prev is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = prev

    def test_existing_instance_is_merged_and_refreshed(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            addon_data = os.path.join(tmpdir, "addon_data")
            pvr_profile = os.path.join(tmpdir, "pvr_profile")
            os.makedirs(addon_data)
            os.makedirs(pvr_profile)
            generated_m3u = os.path.join(addon_data, "channels.m3u8")
            generated_epg = os.path.join(addon_data, "epg.xml")
            original_m3u = os.path.join(tmpdir, "original.m3u")
            original_epg = os.path.join(tmpdir, "original.xml")
            with open(original_m3u, "w", encoding="utf-8") as f:
                f.write('#EXTM3U\n#EXTINF:-1 tvg-id="old" group-title="News",Old News\nhttp://old\n')
            with open(original_epg, "w", encoding="utf-8") as f:
                f.write('<tv><channel id="old"><display-name>Old News</display-name></channel><programme channel="old" start="20260101000000 +0000"><title>Old programme</title></programme></tv>')
            with open(generated_m3u, "w", encoding="utf-8") as f:
                f.write('#EXTM3U\n#EXTINF:-1 tvg-id="sports_1" group-title="Live Sports;NBA",Sports Game\nhttp://sports\n')
            with open(generated_epg, "w", encoding="utf-8") as f:
                f.write('<tv><channel id="sports_1"><display-name>Sports Game</display-name></channel><programme channel="sports_1" start="20260102000000 +0000"><title>Sports programme</title></programme></tv>')

            instance_xml = os.path.join(pvr_profile, "instance-settings-1.xml")
            with open(instance_xml, "w", encoding="utf-8") as f:
                f.write(f'''<settings version="1"><section id="pvr.iptvsimple"><group id="general">
                <setting id="m3uPath" type="string"><value>{original_m3u}</value></setting>
                <setting id="epgPath" type="string"><value>{original_epg}</value></setting>
                <setting id="otherSetting" type="string"><value>keep-me</value></setting>
                </group></section></settings>''')

            kb, saved = self._load_bridge(pvr_profile, {})
            try:
                cfg = SyncConfig(addon_data_dir=addon_data, output_dir=addon_data)
                ok, changed, _message = kb.ensure_iptvsimple_configured(cfg)
                self.assertTrue(ok)
                self.assertTrue(changed)
                merged_m3u = kb.read_setting(instance_xml, "m3uPath")
                merged_epg = kb.read_setting(instance_xml, "epgPath")
                self.assertNotEqual(merged_m3u, original_m3u)
                self.assertEqual(kb.read_setting(instance_xml, "otherSetting"), "keep-me")
                with open(original_m3u, encoding="utf-8") as f:
                    self.assertIn("Old News", f.read())
                with open(merged_m3u, encoding="utf-8") as f:
                    merged_text = f.read()
                self.assertIn("Old News", merged_text)
                self.assertIn("Sports Game", merged_text)
                with open(merged_epg, encoding="utf-8") as f:
                    merged_epg_text = f.read()
                self.assertIn("Old programme", merged_epg_text)
                self.assertIn("Sports programme", merged_epg_text)

                # An unchanged second pass is a no-op.
                ok, changed, _message = kb.ensure_iptvsimple_configured(cfg)
                self.assertTrue(ok)
                self.assertFalse(changed)

                # A later sports refresh updates the merged copy, not the original.
                with open(generated_m3u, "a", encoding="utf-8") as f:
                    f.write('#EXTINF:-1 tvg-id="sports_2" group-title="Live Sports;NFL",Second Game\nhttp://sports2\n')
                ok, changed, _message = kb.ensure_iptvsimple_configured(cfg)
                self.assertTrue(ok)
                self.assertTrue(changed)
                with open(merged_m3u, encoding="utf-8") as f:
                    refreshed = f.read()
                self.assertEqual(refreshed.count("Sports Game"), 1)
                self.assertIn("Second Game", refreshed)
                self.assertIn("Old News", refreshed)
            finally:
                self._restore_bridge(saved)

    def test_creates_default_config_when_none_exists(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            addon_data = os.path.join(tmpdir, "addon_data")
            pvr_profile = os.path.join(tmpdir, "pvr_profile")
            os.makedirs(addon_data)
            os.makedirs(pvr_profile)
            pvr_settings = {}
            kb, saved = self._load_bridge(pvr_profile, pvr_settings)
            try:
                cfg = SyncConfig(addon_data_dir=addon_data, output_dir=addon_data)
                ok, changed, _message = kb.ensure_iptvsimple_configured(cfg)
                self.assertTrue(ok)
                self.assertTrue(changed)
                self.assertEqual(pvr_settings["m3uPath"], os.path.join(addon_data, "channels.m3u8"))
                self.assertEqual(pvr_settings["epgPath"], os.path.join(addon_data, "epg.xml"))
                ok, changed, _message = kb.ensure_iptvsimple_configured(cfg)
                self.assertTrue(ok)
                self.assertFalse(changed)
            finally:
                self._restore_bridge(saved)


def _make_solid_png(width: int, height: int, rgba_tuple: tuple) -> bytes:
    r, g, b, a = rgba_tuple
    buf = bytes([r, g, b, a]) * (width * height)
    return _encode_png_rgba(buf, width, height)


def _make_indexed_png(width: int, height: int, rgb_tuple: tuple) -> bytes:
    """Create a color-type-3 (PLTE + tRNS) indexed PNG to test pure-Python palette decoding."""
    def _chunk(ctype: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 3, 0, 0, 0)
    plte = bytes([0, 0, 0, rgb_tuple[0], rgb_tuple[1], rgb_tuple[2]])
    trns = bytes([0, 255])
    # Border transparent (index 0), interior opaque (index 1)
    rows = bytearray()
    for y in range(height):
        rows.append(0)
        for x in range(width):
            rows.append(1 if 2 <= x < width - 2 and 2 <= y < height - 2 else 0)
    idat = zlib.compress(bytes(rows))
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"PLTE", plte)
        + _chunk(b"tRNS", trns)
        + _chunk(b"IDAT", idat)
        + _chunk(b"IEND", b"")
    )


class TestChannelListingFormatting(unittest.TestCase):
    def test_detailed_team_and_event_channel_listings(self) -> None:
        channels = parse_m3u_content(SAMPLE_M3U, exclude_groups=["VOD"])
        now = datetime(2026, 12, 13, 18, 0, tzinfo=timezone.utc)
        cfg = SyncConfig(
            channel_name_format=0,
            display_timezone="UTC",
            max_feeds_per_event=2,
            health_check_enabled=False,
            # This test covers formatting, including an older completed event.
            finished_event_retention_minutes=240,
        )
        matcher = EventMatcher(channels, cfg)

        nba_ev = SportEvent(
            event_id="nba_1",
            league_key="nba",
            league_name="NBA",
            sport="basketball",
            name="Los Angeles Lakers at Boston Celtics",
            short_name="Lakers @ Celtics",
            start_utc=datetime(2026, 12, 13, 19, 30, tzinfo=timezone.utc),
            end_utc=datetime(2026, 12, 13, 22, 15, tzinfo=timezone.utc),
            venue="TD Garden (Boston, United States)",
            home_team="Boston Celtics",
            away_team="Los Angeles Lakers",
            home_short="Celtics",
            away_short="Lakers",
            broadcasts=[BroadcastInfo("ESPN")],
        )
        epl_ev = SportEvent(
            event_id="epl_1",
            league_key="epl",
            league_name="EPL",
            sport="soccer",
            name="Liverpool vs Arsenal",
            short_name="Liverpool vs Arsenal",
            start_utc=datetime(2026, 12, 13, 14, 0, tzinfo=timezone.utc),
            end_utc=datetime(2026, 12, 13, 16, 10, tzinfo=timezone.utc),
            venue="Anfield (Liverpool, England)",
            home_team="Liverpool",
            away_team="Arsenal",
            broadcasts=[BroadcastInfo("USA Network")],
        )
        f1_ev = SportEvent(
            event_id="f1_1",
            league_key="f1",
            league_name="F1",
            sport="racing",
            name="Abu Dhabi Grand Prix - Race",
            short_name="Abu Dhabi GP (Race)",
            start_utc=datetime(2026, 12, 13, 13, 0, tzinfo=timezone.utc),
            end_utc=datetime(2026, 12, 13, 15, 0, tzinfo=timezone.utc),
            venue="Yas Marina Circuit",
            broadcasts=[BroadcastInfo("ESPN")],
        )
        no_venue_ev = SportEvent(
            event_id="nhl_1",
            league_key="nhl",
            league_name="NHL",
            sport="hockey",
            name="New York Rangers at Toronto Maple Leafs",
            short_name="Rangers @ Maple Leafs",
            start_utc=datetime(2026, 12, 13, 23, 0, tzinfo=timezone.utc),
            end_utc=datetime(2026, 12, 14, 1, 45, tzinfo=timezone.utc),
            venue="",
            home_team="Toronto Maple Leafs",
            away_team="New York Rangers",
            broadcasts=[BroadcastInfo("ESPN")],
        )

        matched, _ = matcher.match_all([nba_ev, epl_ev, f1_ev, no_venue_ev], now_utc=now)
        by_id = {m.channel_id: m for m in matched}

        # US team matchup: Away vs Home at Time on Date at Location
        self.assertEqual(
            by_id["sportsdb.iptv.nba_1"].display_name,
            "Los Angeles Lakers vs Boston Celtics at 7:30 PM UTC on Dec 13, 2026 at TD Garden (Boston, United States)",
        )
        # Second feed appends [Feed 2]
        self.assertTrue(by_id["sportsdb.iptv.nba_1_f2"].display_name.endswith(" [Feed 2]"))
        # Soccer team matchup: Home vs Away at Time on Date at Location
        self.assertEqual(
            by_id["sportsdb.iptv.epl_1"].display_name,
            "Liverpool vs Arsenal at 2:00 PM UTC on Dec 13, 2026 at Anfield (Liverpool, England)",
        )
        # Non-team event: Event Name at Time on Date at Location
        self.assertEqual(
            by_id["sportsdb.iptv.f1_1"].display_name,
            "Abu Dhabi Grand Prix - Race at 1:00 PM UTC on Dec 13, 2026 at Yas Marina Circuit",
        )
        # No venue: omits trailing " at "
        self.assertEqual(
            by_id["sportsdb.iptv.nhl_1"].display_name,
            "New York Rangers vs Toronto Maple Leafs at 11:00 PM UTC on Dec 13, 2026",
        )

        # Verify legacy compact formats (1, 2, 3) still work
        for fmt_code, expected_substr in (
            (1, "NBA: Lakers @ Celtics ("),
            (2, "Lakers @ Celtics ("),
            (3, "NBA: Lakers @ Celtics"),
        ):
            cfg_fmt = SyncConfig(channel_name_format=fmt_code, display_timezone="UTC")
            m_fmt = EventMatcher(channels, cfg_fmt)
            res_fmt, _ = m_fmt.match_all([nba_ev], now_utc=now)
            self.assertIn(expected_substr, res_fmt[0].display_name)

        # Verify XMLTV and M3U8 carry the revised listing and EPG details
        m3u_text = build_m3u8([by_id["sportsdb.iptv.nba_1"]])
        self.assertIn(
            "Los Angeles Lakers vs Boston Celtics at 7:30 PM UTC on Dec 13, 2026 at TD Garden (Boston, United States)",
            m3u_text,
        )
        xml_text = build_xmltv([by_id["sportsdb.iptv.nba_1"]], now_utc=now, tz_name="UTC")
        self.assertIn("<title lang=\"en\">Los Angeles Lakers vs Boston Celtics</title>", xml_text)
        self.assertIn("TD Garden (Boston, United States)", xml_text)

    def test_timezone_conversion(self) -> None:
        dt = datetime(2026, 12, 13, 23, 30, tzinfo=timezone.utc)
        t_utc, d_utc = format_event_time_and_date(dt, tz_name="UTC")
        self.assertEqual(t_utc, "11:30 PM UTC")
        self.assertEqual(d_utc, "Dec 13, 2026")

        listing = format_event_listing(
            home_team="Boston Celtics",
            away_team="Los Angeles Lakers",
            league_key="nba",
            event_name="Los Angeles Lakers at Boston Celtics",
            start_utc=dt,
            venue="TD Garden",
            tz_name="America/New_York",
        )
        # 23:30 UTC in December is 6:30 PM EST in America/New_York
        self.assertEqual(
            listing,
            "Los Angeles Lakers vs Boston Celtics at 6:30 PM EST on Dec 13, 2026 at TD Garden",
        )


class TestMatchupThumbnails(unittest.TestCase):
    def test_pillow_and_pure_python_dual_team_composition(self) -> None:
        red_badge = _make_solid_png(64, 64, (220, 25, 25, 255))
        blue_badge = _make_indexed_png(64, 64, (25, 80, 230))

        for prefer_pil in (True, False):
            png = compose_matchup_png(red_badge, blue_badge, prefer_pillow=prefer_pil)
            self.assertIsNotNone(png)
            self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))

            decoded = _decode_png_rgba(png)
            self.assertIsNotNone(decoded)
            w, h, rgba = decoded
            self.assertEqual((w, h), (CANVAS_WIDTH, CANVAS_HEIGHT))

            # Sample center of left badge (132, 144) -> predominantly red
            li = (144 * w + 132) * 4
            self.assertGreater(rgba[li], 170)
            self.assertLess(rgba[li + 2], 80)

            # Sample center of right badge (380, 144) -> predominantly blue
            ri = (144 * w + 380) * 4
            self.assertGreater(rgba[ri + 2], 170)
            self.assertLess(rgba[ri], 80)

    def test_thumbnail_generator_caching_and_kodi_special_uri(self) -> None:
        red_badge = _make_solid_png(48, 48, (220, 30, 30, 255))
        green_badge = _make_solid_png(48, 48, (20, 180, 60, 255))
        downloads = []

        def fake_dl(url: str) -> bytes:
            downloads.append(url)
            if "away" in url:
                return red_badge
            if "home" in url:
                return green_badge
            raise OSError("404")

        with tempfile.TemporaryDirectory() as tmpdir:
            gen = MatchupThumbnailGenerator(
                addon_data_dir=tmpdir,
                addon_profile_uri="special://profile/addon_data/plugin.video.espn.iptv/",
                download_fn=fake_dl,
            )
            ev = SportEvent(
                event_id="nba_lal_bos",
                league_key="nba",
                league_name="NBA",
                sport="basketball",
                name="Los Angeles Lakers at Boston Celtics",
                short_name="Lakers @ Celtics",
                start_utc=datetime(2026, 12, 13, 20, 0, tzinfo=timezone.utc),
                end_utc=datetime(2026, 12, 13, 22, 30, tzinfo=timezone.utc),
                home_team="Boston Celtics",
                away_team="Los Angeles Lakers",
                home_logo_url="https://img.example/home.png",
                away_logo_url="https://img.example/away.png",
                broadcasts=[BroadcastInfo("ESPN")],
            )
            channels = parse_m3u_content(SAMPLE_M3U, exclude_groups=["VOD"])
            matcher = EventMatcher(channels, SyncConfig(max_feeds_per_event=2))
            matched, _ = matcher.match_all([ev], now_utc=datetime(2026, 12, 13, 18, 0, tzinfo=timezone.utc))

            count = gen.populate_thumbnails(matched)
            self.assertEqual(count, 2)
            # Both feeds share the same matchup graphic and use Kodi special:// URI
            self.assertTrue(
                matched[0].thumbnail_url.startswith(
                    "special://profile/addon_data/plugin.video.espn.iptv/thumbs/matchups/matchup_"
                )
            )
            self.assertEqual(matched[0].thumbnail_url, matched[1].thumbnail_url)
            self.assertEqual(len(downloads), 2)

            # Second call hits disk cache with zero new downloads
            downloads.clear()
            count2 = gen.populate_thumbnails(matched)
            self.assertEqual(count2, 2)
            self.assertEqual(len(downloads), 0)

            # Verify M3U8 and XMLTV embed the dual-team thumbnail URI
            m3u_text = build_m3u8([matched[0]])
            self.assertIn(matched[0].thumbnail_url, m3u_text)
            xml_text = build_xmltv([matched[0]], tz_name="UTC")
            self.assertIn(matched[0].thumbnail_url, xml_text)

    def test_schedule_client_backfills_missing_team_badges(self) -> None:
        def fake_http(url: str, _headers: dict):
            if "/schedule/next/league/4387" in url:
                return {
                    "schedule": [
                        {
                            "idEvent": "555",
                            "strEvent": "Boston Celtics vs Los Angeles Lakers",
                            "idHomeTeam": "134860",
                            "idAwayTeam": "134867",
                            "strHomeTeam": "Boston Celtics",
                            "strAwayTeam": "Los Angeles Lakers",
                            "dateEvent": "2026-12-13",
                            "strTime": "20:00:00",
                            "strStatus": "NS",
                        }
                    ]
                }
            if "/list/teams/4387" in url:
                return {
                    "list": [
                        {"idTeam": "134860", "strTeam": "Boston Celtics", "strBadge": "https://img/bos.png"},
                        {"idTeam": "134867", "strTeam": "Los Angeles Lakers", "strBadge": "https://img/lal.png"},
                    ]
                }
            return {"schedule": []}

        client = ScheduleClient(api_key="k", http_get_json=fake_http)
        events = client.fetch_league_events(LEAGUES_BY_KEY["nba"], [date(2026, 12, 13)])
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].home_logo_url, "https://img/bos.png")
        self.assertEqual(events[0].away_logo_url, "https://img/lal.png")


class _MockIPTVHandler(http.server.BaseHTTPRequestHandler):
    hit_counts: dict = {}

    def log_message(self, format, *args):
        return

    def do_GET(self):
        cls = self.__class__
        cls.hit_counts[self.path] = cls.hit_counts.get(self.path, 0) + 1

        if self.path == "/dead.m3u8":
            self.send_response(404)
            self.end_headers()
            return

        if self.path == "/html_error.m3u8":
            body = b"<!DOCTYPE html><html><body>Stream Offline</body></html>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if self.path == "/broken_seg_hls.m3u8":
            body = b"#EXTM3U\n#EXT-X-VERSION:3\n#EXTINF:4.0,\n/seg_503.ts\n"
            self.send_response(200)
            self.send_header("Content-Type", "application/vnd.apple.mpegurl")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if self.path == "/seg_503.ts":
            self.send_response(503)
            self.end_headers()
            return

        if self.path == "/slow_sd.m3u8":
            time.sleep(0.32)
            body = (
                b"#EXTM3U\n"
                b"#EXT-X-STREAM-INF:BANDWIDTH=900000,RESOLUTION=854x480,FRAME-RATE=30.0\n"
                b"/media_ok.m3u8\n"
            )
            self.send_response(200)
            self.send_header("Content-Type", "application/vnd.apple.mpegurl")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if self.path == "/fast_fhd.m3u8":
            body = (
                b"#EXTM3U\n"
                b"#EXT-X-STREAM-INF:BANDWIDTH=8000000,RESOLUTION=1920x1080,FRAME-RATE=60.0\n"
                b"/media_ok.m3u8\n"
            )
            self.send_response(200)
            self.send_header("Content-Type", "application/vnd.apple.mpegurl")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if self.path == "/media_ok.m3u8":
            body = b"#EXTM3U\n#EXT-X-VERSION:3\n#EXTINF:4.0,\n/seg_ok.ts\n"
            self.send_response(200)
            self.send_header("Content-Type", "application/vnd.apple.mpegurl")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if self.path in ("/seg_ok.ts", "/direct_ts.ts"):
            # Valid MPEG-TS packets: 0x47 sync byte every 188 bytes
            packet = b"\x47" + (b"\x1f\xff\x10" + b"\x00" * 184)
            body = packet * 16
            self.send_response(200)
            self.send_header("Content-Type", "video/mp2t")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        self.send_response(404)
        self.end_headers()


class TestChannelHealthChecker(unittest.TestCase):
    @staticmethod
    def _direct_fetch_prefix(url: str, headers: dict, timeout: float, max_bytes: int):
        """Fetch directly from loopback test server without routing through env HTTP_PROXY."""
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        req = urllib.request.Request(url, headers=headers, method="GET")
        t0 = time.monotonic()
        with opener.open(req, timeout=timeout) as resp:
            status = int(getattr(resp, "status", 200) or 200)
            final_url = resp.geturl() or url
            content_type = resp.headers.get("Content-Type") or ""
            data = resp.read(max_bytes)
            latency_ms = (time.monotonic() - t0) * 1000.0
        return status, final_url, content_type, data, latency_ms

    @classmethod
    def setUpClass(cls) -> None:
        _MockIPTVHandler.hit_counts = {}
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _MockIPTVHandler)
        cls.port = cls.server.server_address[1]
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self) -> None:
        _MockIPTVHandler.hit_counts.clear()

    def test_probes_detect_dead_html_broken_segment_hls_and_mpegts(self) -> None:
        checker = ChannelHealthChecker(timeout=3.0, fetch_prefix_fn=self._direct_fetch_prefix)

        dead = checker.probe_channel(IPTVChannel(name="Dead", url=f"{self.base}/dead.m3u8"))
        self.assertFalse(dead.alive)
        self.assertEqual(dead.status_code, 404)

        html_err = checker.probe_channel(IPTVChannel(name="HTML", url=f"{self.base}/html_error.m3u8"))
        self.assertFalse(html_err.alive)
        self.assertIn("HTML", html_err.error)

        broken_seg = checker.probe_channel(
            IPTVChannel(name="BrokenSeg", url=f"{self.base}/broken_seg_hls.m3u8")
        )
        self.assertFalse(broken_seg.alive)
        self.assertIn("503", broken_seg.error)

        fast_fhd = checker.probe_channel(IPTVChannel(name="FHD", url=f"{self.base}/fast_fhd.m3u8"))
        self.assertTrue(fast_fhd.alive)
        self.assertEqual(fast_fhd.stream_type, "hls")
        self.assertEqual(fast_fhd.resolution_height, 1080)
        self.assertEqual(fast_fhd.fps, 60.0)
        self.assertEqual(fast_fhd.bandwidth_kbps, 8000)

        slow_sd = checker.probe_channel(IPTVChannel(name="SlowSD", url=f"{self.base}/slow_sd.m3u8"))
        self.assertTrue(slow_sd.alive)
        self.assertEqual(slow_sd.resolution_height, 480)
        self.assertGreater(fast_fhd.health_score, slow_sd.health_score)

        mpegts = checker.probe_channel(IPTVChannel(name="TS", url=f"{self.base}/direct_ts.ts"))
        self.assertTrue(mpegts.alive)
        self.assertEqual(mpegts.stream_type, "mpegts")

    def test_matcher_promotes_healthy_and_better_quality_channel(self) -> None:
        now = datetime(2026, 12, 13, 18, 0, tzinfo=timezone.utc)
        m3u = f"""#EXTM3U
#EXTINF:-1 group-title="US | SPORTS",US| ESPN 4K UHD 60FPS
{self.base}/dead.m3u8
#EXTINF:-1 group-title="US | SPORTS",US| ESPN 4K RAW
{self.base}/html_error.m3u8
#EXTINF:-1 group-title="US | SPORTS",US| ESPN FHD 60FPS
{self.base}/slow_sd.m3u8
#EXTINF:-1 group-title="US | SPORTS",US| ESPN HD
{self.base}/fast_fhd.m3u8
#EXTINF:-1 group-title="US | SPORTS",US| TNT HD
{self.base}/broken_seg_hls.m3u8
#EXTINF:-1 group-title="US | SPORTS",US| TNT SD
{self.base}/direct_ts.ts
"""
        channels = parse_m3u_content(m3u)
        ev_espn = SportEvent(
            event_id="nba_espn",
            league_key="nba",
            league_name="NBA",
            sport="basketball",
            name="Los Angeles Lakers at Boston Celtics",
            short_name="Lakers @ Celtics",
            start_utc=now,
            end_utc=now.replace(hour=21),
            venue="TD Garden",
            home_team="Boston Celtics",
            away_team="Los Angeles Lakers",
            broadcasts=[BroadcastInfo("ESPN")],
        )
        ev_tnt = SportEvent(
            event_id="nba_tnt",
            league_key="nba",
            league_name="NBA",
            sport="basketball",
            name="Miami Heat at Denver Nuggets",
            short_name="Heat @ Nuggets",
            start_utc=now,
            end_utc=now.replace(hour=21),
            venue="Ball Arena",
            home_team="Denver Nuggets",
            away_team="Miami Heat",
            broadcasts=[BroadcastInfo("TNT")],
        )

        cfg = SyncConfig(health_check_enabled=True, health_check_max_candidates=5, display_timezone="UTC")
        matcher = EventMatcher(channels, cfg)
        checker = ChannelHealthChecker(timeout=3.0, fetch_prefix_fn=self._direct_fetch_prefix)

        matched, unmatched = matcher.match_all([ev_espn, ev_tnt], now_utc=now, health_checker=checker)
        self.assertEqual(len(unmatched), 0)
        by_id = {m.channel_id: m for m in matched}

        # For ESPN: dead 4K & HTML 4K rejected, and genuine 1080p60 fast_fhd beats mislabeled slow 480p FHD!
        espn_sel = by_id["sportsdb.iptv.nba_espn"]
        self.assertEqual(espn_sel.iptv_channel.url, f"{self.base}/fast_fhd.m3u8")
        self.assertTrue(espn_sel.health.alive)
        self.assertIn("Promoted over unhealthy", espn_sel.health_note)

        # For TNT: broken-segment HD rejected in favor of live MPEG-TS stream!
        tnt_sel = by_id["sportsdb.iptv.nba_tnt"]
        self.assertEqual(tnt_sel.iptv_channel.url, f"{self.base}/direct_ts.ts")
        self.assertTrue(tnt_sel.health.alive)
        self.assertEqual(tnt_sel.health.stream_type, "mpegts")

    def test_all_unhealthy_fallback_vs_skip_unhealthy_and_disk_cache(self) -> None:
        now = datetime(2026, 12, 13, 18, 0, tzinfo=timezone.utc)
        m3u = f"""#EXTM3U
#EXTINF:-1 group-title="US | SPORTS",US| ESPN FHD
{self.base}/dead.m3u8
"""
        channels = parse_m3u_content(m3u)
        ev = SportEvent(
            event_id="nba_dead",
            league_key="nba",
            league_name="NBA",
            sport="basketball",
            name="Team A at Team B",
            short_name="A @ B",
            start_utc=now,
            end_utc=now.replace(hour=21),
            broadcasts=[BroadcastInfo("ESPN")],
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            cache_file = os.path.join(tmpdir, "health_cache.json")

            # Default skip_unhealthy=False falls back to top candidate with warning note
            cfg_fb = SyncConfig(health_check_enabled=True, health_check_skip_unhealthy=False)
            checker1 = ChannelHealthChecker(
                timeout=3.0,
                cache_path=cache_file,
                cache_minutes=10,
                fetch_prefix_fn=self._direct_fetch_prefix,
            )
            matched_fb, unmatched_fb = EventMatcher(channels, cfg_fb).match_all(
                [ev], now_utc=now, health_checker=checker1
            )
            checker1.save_disk_cache()
            self.assertEqual(len(matched_fb), 1)
            self.assertEqual(len(unmatched_fb), 0)
            self.assertFalse(matched_fb[0].health.alive)
            self.assertIn("Fallback", matched_fb[0].health_note)
            self.assertEqual(_MockIPTVHandler.hit_counts.get("/dead.m3u8"), 1)

            # Second checker reuses disk cache (0 additional HTTP hits) and skip_unhealthy=True excludes event
            cfg_skip = SyncConfig(health_check_enabled=True, health_check_skip_unhealthy=True)
            checker2 = ChannelHealthChecker(
                timeout=3.0,
                cache_path=cache_file,
                cache_minutes=10,
                fetch_prefix_fn=self._direct_fetch_prefix,
            )
            matched_sk, unmatched_sk = EventMatcher(channels, cfg_skip).match_all(
                [ev], now_utc=now, health_checker=checker2
            )
            self.assertEqual(len(matched_sk), 0)
            self.assertEqual(len(unmatched_sk), 1)
            self.assertEqual(_MockIPTVHandler.hit_counts.get("/dead.m3u8"), 1)

    def test_end_to_end_sync_with_health_check_and_dual_thumbnails(self) -> None:
        now = datetime(2026, 12, 13, 18, 0, tzinfo=timezone.utc)
        m3u = f"""#EXTM3U
#EXTINF:-1 group-title="US | SPORTS",US| ESPN 4K UHD 60FPS
{self.base}/dead.m3u8
#EXTINF:-1 group-title="US | SPORTS",US| ESPN FHD
{self.base}/fast_fhd.m3u8
"""
        badge_a = _make_solid_png(40, 40, (200, 40, 40, 255))
        badge_b = _make_solid_png(40, 40, (40, 90, 220, 255))

        def fake_json(url: str, _headers: dict):
            if "/filter/tv/day/2026-12-13" in url:
                return {"filter": [{"idEvent": "101", "strChannel": "ESPN", "strCountry": "United States"}]}
            if "/schedule/next/league/4387" in url:
                return {
                    "schedule": [
                        {
                            "idEvent": "101",
                            "strEvent": "Boston Celtics vs Los Angeles Lakers",
                            "strHomeTeam": "Boston Celtics",
                            "strAwayTeam": "Los Angeles Lakers",
                            "strHomeTeamBadge": "https://badges.local/bos.png",
                            "strAwayTeamBadge": "https://badges.local/lal.png",
                            "dateEvent": "2026-12-13",
                            "strTime": "20:00:00",
                            "strVenue": "TD Garden",
                            "strCity": "Boston",
                            "strCountry": "United States",
                            "strStatus": "Not Started",
                        }
                    ]
                }
            return {"schedule": []}

        with tempfile.TemporaryDirectory() as tmpdir:
            cfg = SyncConfig(
                sportsdb_api_key="k",
                enabled_leagues=["nba"],
                output_dir=tmpdir,
                addon_data_dir=tmpdir,
                display_timezone="UTC",
                health_check_enabled=True,
                generate_matchup_thumbnails=True,
            )
            client = ScheduleClient(api_key="k", http_get_json=fake_json)
            thumb_gen = MatchupThumbnailGenerator(
                addon_data_dir=tmpdir,
                download_fn=lambda u: badge_a if "lal" in u else badge_b,
            )
            checker = ChannelHealthChecker(
                timeout=3.0,
                fetch_prefix_fn=self._direct_fetch_prefix,
            )
            result = run_sync(
                cfg,
                schedule_client=client,
                m3u_text_override=m3u,
                now_utc=now,
                health_checker=checker,
                thumbnail_generator=thumb_gen,
            )

            self.assertEqual(len(result.matched_channels), 1)
            self.assertEqual(result.health_checked_count, 2)
            self.assertEqual(result.health_healthy_count, 1)
            self.assertEqual(result.health_promoted_count, 1)
            self.assertEqual(result.thumbnails_generated_count, 1)

            mc = result.matched_channels[0]
            self.assertEqual(mc.iptv_channel.url, f"{self.base}/fast_fhd.m3u8")
            self.assertEqual(
                mc.display_name,
                "Los Angeles Lakers vs Boston Celtics at 8:00 PM UTC on Dec 13, 2026 at TD Garden (Boston, United States)",
            )
            self.assertTrue(mc.thumbnail_url.startswith("file://"))

            report = build_match_report(result, tz_name="UTC")
            self.assertIn("Health Checked:", report)
            self.assertIn("1080p", report)
            self.assertIn("Promoted over unhealthy", report)
            self.assertIn("Dual-Thumb", report)


if __name__ == "__main__":
    unittest.main()
