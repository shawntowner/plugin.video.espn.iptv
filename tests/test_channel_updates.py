"""Regression tests for channel grouping, expiry, and post-sync callbacks."""

import os
import sys
import tempfile
import types
import unittest
from datetime import datetime, timedelta, timezone

ADDON_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ADDON_ROOT not in sys.path:
    sys.path.insert(0, ADDON_ROOT)

from resources.lib.generators import build_iptv_manager_channels, build_m3u8
from resources.lib.m3u_parser import parse_m3u_content
from resources.lib.matcher import EventMatcher
from resources.lib.models import BroadcastInfo, SportEvent, SyncConfig
from resources.lib.sync import run_sync


M3U = """#EXTM3U
#EXTINF:-1 group-title=\"US | SPORTS\",ESPN
http://iptv.example.com/live/espn.m3u8
"""


def make_event(
    event_id: str,
    start_utc: datetime,
    end_utc: datetime,
    *,
    league_key: str = "nba",
    league_name: str = "NBA",
    status: str = "scheduled",
) -> SportEvent:
    return SportEvent(
        event_id=event_id,
        league_key=league_key,
        league_name=league_name,
        sport="basketball",
        name=f"{event_id} matchup",
        short_name=f"{event_id} matchup",
        start_utc=start_utc,
        end_utc=end_utc,
        status=status,
        broadcasts=[BroadcastInfo("ESPN")],
    )


class TestChannelGroupingAndExpiry(unittest.TestCase):
    def setUp(self) -> None:
        self.now = datetime(2026, 12, 13, 18, 0, tzinfo=timezone.utc)
        self.channels = parse_m3u_content(M3U)

    def matcher(self, **overrides) -> EventMatcher:
        values = {
            "group_mode": 2,
            "finished_event_retention_minutes": 90,
            "health_check_enabled": False,
        }
        values.update(overrides)
        return EventMatcher(self.channels, SyncConfig(**values))

    def test_defaults_use_dual_groups_and_90_minute_retention(self) -> None:
        config = SyncConfig()
        self.assertEqual(config.group_mode, 2)
        self.assertEqual(config.finished_event_retention_minutes, 90)

    def test_dual_groups_are_in_m3u_and_iptv_manager_payload(self) -> None:
        event = make_event(
            "nba_dual",
            self.now + timedelta(hours=1),
            self.now + timedelta(hours=3),
        )
        matched, unmatched = self.matcher().match_all([event], now_utc=self.now)

        self.assertEqual(unmatched, [])
        self.assertEqual(matched[0].group_names, ["Live Sports", "NBA"])
        payload = build_iptv_manager_channels(matched)
        self.assertEqual(payload["streams"][0]["group"], ["Live Sports", "NBA"])
        self.assertIn('group-title="Live Sports;NBA"', build_m3u8(matched))

    def test_single_group_mode_is_preserved(self) -> None:
        event = make_event(
            "nba_single",
            self.now + timedelta(hours=1),
            self.now + timedelta(hours=3),
        )
        matched, _ = self.matcher(group_mode=0).match_all([event], now_utc=self.now)

        payload = build_iptv_manager_channels(matched)
        self.assertEqual(payload["streams"][0]["group"], ["Live Sports"])
        self.assertIn('group-title="Live Sports"', build_m3u8(matched))

    def test_events_are_removed_at_90_minutes_after_end(self) -> None:
        events = [
            make_event(
                "nba_at_boundary",
                self.now - timedelta(hours=3),
                self.now - timedelta(minutes=90),
                status="final",
            ),
            make_event(
                "nba_within_window",
                self.now - timedelta(hours=3),
                self.now - timedelta(minutes=89),
                status="final",
            ),
            make_event(
                "nba_stale_in_progress",
                self.now - timedelta(hours=4),
                self.now - timedelta(hours=2),
                status="in_progress",
            ),
            make_event(
                "nba_upcoming",
                self.now + timedelta(hours=1),
                self.now + timedelta(hours=3),
            ),
        ]
        matched, unmatched = self.matcher().match_all(events, now_utc=self.now)

        self.assertEqual(
            {mc.event.event_id for mc in matched},
            {"nba_within_window", "nba_upcoming"},
        )
        self.assertEqual(unmatched, [])


class TestGeneratedCallback(unittest.TestCase):
    def test_callback_runs_after_all_outputs_are_written(self) -> None:
        now = datetime(2026, 12, 13, 18, 0, tzinfo=timezone.utc)
        event = make_event(
            "nba_callback",
            now + timedelta(hours=1),
            now + timedelta(hours=3),
        )

        class FakeScheduleClient:
            def fetch_all(self, _leagues, _target_dates):
                return [event], {}

        with tempfile.TemporaryDirectory() as tmpdir:
            callback_checks = []

            def on_generated() -> None:
                callback_checks.append(
                    all(
                        os.path.isfile(os.path.join(tmpdir, filename))
                        for filename in (
                            "channels.m3u8",
                            "epg.xml",
                            "iptv_manager_cache.json",
                            "match_report.txt",
                        )
                    )
                )

            config = SyncConfig(
                sportsdb_api_key="test-key",
                enabled_leagues=["nba"],
                output_dir=tmpdir,
                addon_data_dir=tmpdir,
                health_check_enabled=False,
                generate_matchup_thumbnails=False,
            )
            result = run_sync(
                config,
                schedule_client=FakeScheduleClient(),
                m3u_text_override=M3U,
                now_utc=now,
                on_generated=on_generated,
            )

            self.assertEqual(len(result.matched_channels), 1)
            self.assertEqual(callback_checks, [True])


class TestIPTVManagerReload(unittest.TestCase):
    def test_official_refresh_command_and_integration_guard(self) -> None:
        commands = []
        fake_xbmc = types.ModuleType("xbmc")
        fake_xbmc.LOGINFO = 1
        fake_xbmc.LOGERROR = 3
        fake_xbmc.log = lambda *_args, **_kwargs: None
        fake_xbmc.getCondVisibility = lambda _condition: True
        fake_xbmc.executebuiltin = commands.append

        fake_xbmcaddon = types.ModuleType("xbmcaddon")
        fake_xbmcaddon.Addon = type("Addon", (), {"__init__": lambda self, *_args: None})
        fake_xbmcgui = types.ModuleType("xbmcgui")
        fake_xbmcgui.ListItem = type("ListItem", (), {})
        fake_xbmcgui.NOTIFICATION_INFO = "info"
        fake_xbmcgui.NOTIFICATION_ERROR = "error"
        fake_xbmcvfs = types.ModuleType("xbmcvfs")
        fake_xbmcvfs.translatePath = lambda path: path

        replacements = {
            "xbmc": fake_xbmc,
            "xbmcaddon": fake_xbmcaddon,
            "xbmcgui": fake_xbmcgui,
            "xbmcvfs": fake_xbmcvfs,
        }
        saved_modules = {name: sys.modules.get(name) for name in replacements}
        saved_bridge = sys.modules.pop("resources.lib.kodi_bridge", None)
        try:
            sys.modules.update(replacements)
            import resources.lib.kodi_bridge as kodi_bridge

            self.assertTrue(kodi_bridge.reload_iptv_manager(SyncConfig()))
            self.assertEqual(commands, ["RunScript(service.iptv.manager,refresh)"])
            self.assertFalse(
                kodi_bridge.reload_iptv_manager(SyncConfig(iptv_manager_enabled=False))
            )
            self.assertEqual(len(commands), 1)

            fake_xbmc.getCondVisibility = lambda _condition: False
            self.assertFalse(kodi_bridge.reload_iptv_manager())
            self.assertEqual(len(commands), 1)
        finally:
            sys.modules.pop("resources.lib.kodi_bridge", None)
            if saved_bridge is not None:
                sys.modules["resources.lib.kodi_bridge"] = saved_bridge
            for name, previous in saved_modules.items():
                if previous is None:
                    sys.modules.pop(name, None)
                else:
                    sys.modules[name] = previous


if __name__ == "__main__":
    unittest.main()
