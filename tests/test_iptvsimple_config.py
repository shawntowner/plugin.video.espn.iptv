"""Tests for Kodi-independent IPTV Simple playlist/config merging."""

import os
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

ADDON_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ADDON_ROOT not in sys.path:
    sys.path.insert(0, ADDON_ROOT)

from resources.lib.iptvsimple_config import (
    extract_m3u_epg_location,
    merge_epg_text,
    merge_m3u_text,
    read_setting,
    write_settings,
)


class TestPlaylistMerging(unittest.TestCase):
    def test_m3u_merge_preserves_base_and_replaces_matching_sports_ids(self) -> None:
        base = (
            '#EXTM3U url-tvg="old.xml"\n'
            '#EXTINF:-1 tvg-id="old" group-title="News",Old News\n'
            'http://old\n'
            '#EXTINF:-1 tvg-id="sports_1",Old Sports\n'
            'http://old-sports\n'
        )
        generated = (
            '#EXTM3U\n'
            '#EXTINF:-1 tvg-id="sports_1" group-title="Live Sports;NBA",New Sports\n'
            'http://new-sports\n'
        )
        merged = merge_m3u_text(base, generated, "/merged.xml")
        self.assertIn("Old News", merged)
        self.assertIn("New Sports", merged)
        self.assertNotIn("Old Sports", merged)
        self.assertEqual(merged.count('tvg-id="sports_1"'), 1)
        self.assertIn('url-tvg="/merged.xml"', merged)

    def test_epg_header_is_discovered_and_documents_are_merged(self) -> None:
        base_m3u = '#EXTM3U url-tvg="guide.xml"\n#EXTINF:-1,Old\nhttp://old\n'
        self.assertEqual(extract_m3u_epg_location(base_m3u), "guide.xml")
        base_epg = (
            '<?xml version="1.0"?><tv><channel id="old"><display-name>Old</display-name></channel>'
            '<programme channel="old" start="1"><title>Old programme</title></programme></tv>'
        )
        generated_epg = (
            '<tv><channel id="sports_1"><display-name>Sports</display-name></channel>'
            '<programme channel="sports_1" start="2"><title>Sports programme</title></programme></tv>'
        )
        merged = merge_epg_text(base_epg, generated_epg)
        root = ET.fromstring(merged[merged.index("<tv"):])
        self.assertEqual({channel.get("id") for channel in root.findall("channel")}, {"old", "sports_1"})
        self.assertEqual(len(root.findall("programme")), 2)


class TestXmlSettings(unittest.TestCase):
    def test_settings_update_preserves_unrelated_values(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, "instance-settings-1.xml")
            with open(path, "w", encoding="utf-8") as f:
                f.write(
                    '<settings version="1"><section id="pvr.iptvsimple"><group id="general">'
                    '<setting id="m3uPath" type="string"><value>/old.m3u</value></setting>'
                    '<setting id="otherSetting" type="string"><value>keep</value></setting>'
                    '</group></section></settings>'
                )
            write_settings(path, {"m3uPath": "/new.m3u", "epgPath": "/new.xml"})
            self.assertEqual(read_setting(path, "m3uPath"), "/new.m3u")
            self.assertEqual(read_setting(path, "epgPath"), "/new.xml")
            self.assertEqual(read_setting(path, "otherSetting"), "keep")


if __name__ == "__main__":
    unittest.main()
