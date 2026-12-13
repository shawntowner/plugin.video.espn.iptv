"""Comprehensive offline unit and integration tests for plugin.video.espn.iptv."""

import json
import os
import socket
import sys
import tempfile
import threading
import types
import unittest
import xml.etree.ElementTree as ET
from datetime import date, datetime, timezone

ADDON_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ADDON_ROOT not in sys.path:
    sys.path.insert(0, ADDON_ROOT)

from resources.lib.espn_client import (
    ScheduleClient,
    parse_espn_golf_events,
    parse_espn_motorsport_events,
    parse_espn_team_events,
    parse_motogp_sessions,
)
from resources.lib.generators import (
    build_iptv_manager_channels,
    build_iptv_manager_epg,
    build_m3u8,
    build_xmltv,
)
from resources.lib.iptv_manager import IPTVManagerInterface
from resources.lib.leagues import LEAGUES_BY_KEY
from resources.lib.m3u_parser import (
    compute_quality_score,
    extract_region_tag,
    normalize_channel_name,
    parse_m3u_content,
)
from resources.lib.matcher import EventMatcher
from resources.lib.models import BroadcastInfo, SportEvent, SyncConfig
from resources.lib.sync import run_sync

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
        # VOD movie should be filtered out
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


class TestESPNAndMotoGPParsers(unittest.TestCase):
    def test_team_sport_parser(self) -> None:
        payload = {
            "events": [
                {
                    "id": "401700111",
                    "name": "Los Angeles Lakers at Boston Celtics",
                    "shortName": "LAL @ BOS",
                    "date": "2026-12-13T23:30Z",
                    "competitions": [
                        {
                            "date": "2026-12-13T23:30Z",
                            "venue": {
                                "fullName": "TD Garden",
                                "address": {"city": "Boston", "state": "MA"},
                            },
                            "status": {
                                "type": {
                                    "state": "in",
                                    "shortDetail": "Q2 - 05:10",
                                    "completed": False,
                                }
                            },
                            "competitors": [
                                {
                                    "homeAway": "home",
                                    "score": "54",
                                    "team": {
                                        "displayName": "Boston Celtics",
                                        "shortDisplayName": "Celtics",
                                        "abbreviation": "BOS",
                                        "logo": "https://img/bos.png",
                                    },
                                },
                                {
                                    "homeAway": "away",
                                    "score": "51",
                                    "team": {
                                        "displayName": "Los Angeles Lakers",
                                        "shortDisplayName": "Lakers",
                                        "abbreviation": "LAL",
                                    },
                                },
                            ],
                            "broadcasts": [{"market": "national", "names": ["ESPN"]}],
                            "geoBroadcasts": [
                                {
                                    "type": {"shortName": "TV"},
                                    "market": {"type": "National"},
                                    "media": {"shortName": "ESPN"},
                                }
                            ],
                        }
                    ],
                }
            ]
        }
        events = parse_espn_team_events(payload, LEAGUES_BY_KEY["nba"], [date(2026, 12, 13)])
        self.assertEqual(len(events), 1)
        ev = events[0]
        self.assertEqual(ev.event_id, "nba_401700111")
        self.assertEqual(ev.status, "in_progress")
        self.assertEqual(ev.home_team, "Boston Celtics")
        self.assertEqual(ev.away_team, "Los Angeles Lakers")
        self.assertEqual(ev.broadcast_names, ["ESPN"])
        self.assertIn("TD Garden", ev.venue)

    def test_golf_parser(self) -> None:
        payload = {
            "events": [
                {
                    "id": "401800001",
                    "name": "Hero World Challenge",
                    "shortName": "Hero World",
                    "date": "2026-12-10T12:00Z",
                    "endDate": "2026-12-13T23:59Z",
                    "courses": [{"name": "Albany Golf Course"}],
                    "competitions": [
                        {
                            "status": {"period": 4, "type": {"state": "in", "detail": "Round 4"}},
                            "broadcasts": [{"market": "national", "names": ["Golf Channel", "NBC"]}],
                        }
                    ],
                }
            ]
        }
        events = parse_espn_golf_events(payload, LEAGUES_BY_KEY["pga"], [date(2026, 12, 13)])
        self.assertEqual(len(events), 1)
        self.assertIn("Round 4", events[0].name)
        self.assertIn("Golf Channel", events[0].broadcast_names)

    def test_motorsport_f1_sessions_parser(self) -> None:
        payload = {
            "events": [
                {
                    "id": "600041",
                    "name": "Abu Dhabi Grand Prix",
                    "shortName": "Abu Dhabi GP",
                    "circuit": {"fullName": "Yas Marina Circuit"},
                    "competitions": [
                        {
                            "id": "600041_q",
                            "date": "2026-12-12T14:00Z",
                            "type": {"text": "Qualifying", "abbreviation": "Qual"},
                            "status": {"type": {"state": "post", "completed": True}},
                            "broadcasts": [{"market": "national", "names": ["ESPN2"]}],
                        },
                        {
                            "id": "600041_r",
                            "date": "2026-12-13T13:00Z",
                            "type": {"text": "Race", "abbreviation": "Race"},
                            "status": {"type": {"state": "pre"}},
                            "broadcasts": [{"market": "national", "names": ["ESPN"]}],
                        },
                    ],
                }
            ]
        }
        events = parse_espn_motorsport_events(payload, LEAGUES_BY_KEY["f1"], [date(2026, 12, 13)])
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].session_name, "Race")
        self.assertIn("ESPN", events[0].broadcast_names)

    def test_motogp_pulselive_parser(self) -> None:
        gp_obj = {
            "id": "ev-valencia",
            "name": "Valencia Grand Prix",
            "short_name": "Valencia GP",
            "circuit": {"name": "Circuit Ricardo Tormo"},
        }
        sessions = [
            {
                "id": "sess-moto3",
                "type": "RAC",
                "date": "2026-12-13T10:00:00Z",
                "category": {"name": "Moto3"},
                "status": "NOT_STARTED",
            },
            {
                "id": "sess-motogp",
                "type": "RAC",
                "date": "2026-12-13T13:00:00Z",
                "category": {"name": "MotoGP"},
                "status": "NOT_STARTED",
            },
        ]
        events = parse_motogp_sessions(
            gp_obj, sessions, LEAGUES_BY_KEY["motogp"], [date(2026, 12, 13)]
        )
        self.assertEqual(len(events), 1)
        self.assertIn("Grand Prix Race", events[0].name)
        self.assertIn("TNT Sports 2", events[0].broadcast_names)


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
            short_name="DAL @ PHI",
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
            short_name="NYR @ TOR",
            start_utc=self.now,
            end_utc=self.now.replace(hour=21),
            broadcasts=[BroadcastInfo("ESPN")],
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
            name="Arsenal at Liverpool",
            short_name="ARS @ LIV",
            start_utc=self.now,
            end_utc=self.now.replace(hour=20),
            broadcasts=[BroadcastInfo("USA")],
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
            short_name="MIA @ DEN",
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
            short_name="LAL @ BOS",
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
        # Direct matchup channel is feed 1; ESPN FHD is feed 2
        self.assertEqual(matched[0].iptv_channel.url, "http://iptv.example.com/live/nba_04.m3u8")
        self.assertEqual(matched[1].iptv_channel.url, "http://iptv.example.com/live/espn_fhd.m3u8")

        # Team fallback for Warriors when no broadcast listed
        gsw_ev = SportEvent(
            event_id="nba_gsw",
            league_key="nba",
            league_name="NBA",
            sport="basketball",
            name="Golden State Warriors at Sacramento Kings",
            short_name="GSW @ SAC",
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
            name="Portland Thorns at Gotham FC",
            short_name="POR @ GFC",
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

        m3u_text = build_m3u8(matched, epg_url="/tmp/epg.xml", stream_mode=0)
        self.assertIn("#EXTM3U", m3u_text)
        self.assertIn('tvg-chno="900"', m3u_text)
        self.assertIn("#KODIPROP:inputstream=inputstream.adaptive", m3u_text)
        self.assertIn("http://iptv.example.com/live/espn_fhd.m3u8", m3u_text)

        xml_text = build_xmltv(matched, now_utc=now)
        root = ET.fromstring(xml_text)
        self.assertEqual(root.tag, "tv")
        self.assertEqual(len(root.findall("channel")), 1)
        # Pre-game + Live + Post-game
        self.assertEqual(len(root.findall("programme")), 3)

        # Test real localhost TCP socket transfer to a mock IPTV Manager listener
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
    def test_full_sync_pipeline(self) -> None:
        now = datetime(2026, 12, 13, 18, 0, tzinfo=timezone.utc)

        def fake_http_json(url: str):
            if "basketball/nba" in url:
                return {
                    "events": [
                        {
                            "id": "999",
                            "name": "Los Angeles Lakers at Boston Celtics",
                            "shortName": "LAL @ BOS",
                            "date": "2026-12-13T20:00Z",
                            "competitions": [
                                {
                                    "date": "2026-12-13T20:00Z",
                                    "status": {"type": {"state": "pre", "detail": "8:00 PM UTC"}},
                                    "competitors": [
                                        {
                                            "homeAway": "home",
                                            "team": {
                                                "displayName": "Boston Celtics",
                                                "shortDisplayName": "Celtics",
                                                "abbreviation": "BOS",
                                            },
                                        },
                                        {
                                            "homeAway": "away",
                                            "team": {
                                                "displayName": "Los Angeles Lakers",
                                                "shortDisplayName": "Lakers",
                                                "abbreviation": "LAL",
                                            },
                                        },
                                    ],
                                    "broadcasts": [{"market": "national", "names": ["ESPN"]}],
                                }
                            ],
                        }
                    ]
                }
            if "motogp.pulselive.com/motogp/v1/results/seasons" in url:
                return [{"id": "s-2026", "year": 2026, "current": True}]
            if "motogp.pulselive.com/motogp/v1/results/events" in url:
                return [
                    {
                        "id": "gp-1",
                        "name": "Valencia Grand Prix",
                        "short_name": "Valencia GP",
                        "date_start": "2026-12-11T00:00:00Z",
                        "date_end": "2026-12-13T23:59:59Z",
                        "circuit": {"name": "Ricardo Tormo"},
                    }
                ]
            if "motogp.pulselive.com/motogp/v1/results/categories" in url:
                return [{"id": "cat-gp", "name": "MotoGP"}]
            if "motogp.pulselive.com/motogp/v1/results/sessions" in url:
                return [
                    {
                        "id": "race-1",
                        "type": "RAC",
                        "date": "2026-12-13T19:00:00Z",
                        "category": {"name": "MotoGP"},
                        "status": "NOT_STARTED",
                    }
                ]
            if "football/nfl" in url:
                raise OSError("Simulated transient API error")
            return {"events": []}

        with tempfile.TemporaryDirectory() as tmpdir:
            cfg = SyncConfig(
                enabled_leagues=["nba", "motogp", "nfl"],
                output_dir=tmpdir,
                addon_data_dir=tmpdir,
                channel_start_number=900,
            )
            client = ScheduleClient(http_get_json=fake_http_json, max_workers=3)
            result = run_sync(
                cfg,
                schedule_client=client,
                m3u_text_override=SAMPLE_M3U,
                now_utc=now,
            )

            self.assertEqual(len(result.matched_channels), 2)
            self.assertIn("nfl", result.league_errors)
            self.assertTrue(os.path.isfile(os.path.join(tmpdir, "channels.m3u8")))
            self.assertTrue(os.path.isfile(os.path.join(tmpdir, "epg.xml")))
            self.assertTrue(os.path.isfile(os.path.join(tmpdir, "iptv_manager_cache.json")))
            self.assertTrue(os.path.isfile(os.path.join(tmpdir, "match_report.txt")))
            self.assertTrue(os.path.isfile(os.path.join(tmpdir, "aliases.json")))

            # Verify MotoGP matched US FS1 when US is the top preferred region
            motogp_ch = [c for c in result.matched_channels if c.event.league_key == "motogp"][0]
            self.assertEqual(
                motogp_ch.iptv_channel.url, "http://iptv.example.com/live/fs1.m3u8"
            )

            # Verify MotoGP prefers UK TNT Sports 2 when UK is the top preferred region
            cfg_uk = SyncConfig(
                enabled_leagues=["motogp"],
                preferred_regions=["UK", "US"],
                output_dir=tmpdir,
                addon_data_dir=tmpdir,
            )
            result_uk = run_sync(
                cfg_uk,
                schedule_client=client,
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
                    "espn.iptv.nba_1": {
                        "url": "http://iptv.example.com/live/espn_fhd.m3u8",
                        "name": "NBA: LAL @ BOS (ESPN)",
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

                def getSettingString(self, _k):
                    return ""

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
                    ["plugin://plugin.video.espn.iptv/play", "7", "?channel_id=espn.iptv.nba_1"]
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


if __name__ == "__main__":
    unittest.main()
