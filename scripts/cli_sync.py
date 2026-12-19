#!/usr/bin/env python3
"""Standalone CLI runner to test SportsDB Live Sports PVR outside Kodi."""

import argparse
import os
import sys

# Ensure addon root is on sys.path
ADDON_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ADDON_ROOT not in sys.path:
    sys.path.insert(0, ADDON_ROOT)

from resources.lib.leagues import DEFAULT_LEAGUE_KEYS
from resources.lib.models import SyncConfig
from resources.lib.sync import run_sync


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run SportsDB Live Sports PVR sync from the command line."
    )
    parser.add_argument(
        "--api-key",
        default=os.environ.get("SPORTSDB_API_KEY", ""),
        help="TheSportsDB v2 API key (or set SPORTSDB_API_KEY env var)",
    )
    src = parser.add_mutually_exclusive_group(required=True)
    src.add_argument("--m3u-url", help="Remote M3U/M3U8 playlist URL")
    src.add_argument("--m3u-file", help="Local M3U/M3U8 playlist file path")
    parser.add_argument(
        "--output-dir",
        default=os.path.join(ADDON_ROOT, "out"),
        help="Directory to write channels.m3u8, epg.xml, and match_report.txt",
    )
    parser.add_argument(
        "--leagues",
        default=",".join(DEFAULT_LEAGUE_KEYS),
        help="Comma-separated league keys (default: all supported leagues)",
    )
    parser.add_argument(
        "--lookahead-days",
        type=int,
        default=0,
        help="Extra days beyond today (default: 0)",
    )
    parser.add_argument(
        "--max-feeds",
        type=int,
        default=1,
        help="Max IPTV feeds per sporting event (default: 1)",
    )
    parser.add_argument(
        "--regions",
        default="US,CA,UK",
        help="Comma-separated preferred region priority (default: US,CA,UK)",
    )
    parser.add_argument(
        "--start-chno",
        type=int,
        default=900,
        help="Starting PVR channel number (default: 900)",
    )
    parser.add_argument(
        "--channel-name-format",
        type=int,
        default=0,
        choices=[0, 1, 2, 3],
        help="0=Team vs Team at Time on Date at Location (default), 1=LEAGUE: Matchup (Net), 2=Matchup (Net), 3=LEAGUE: Matchup",
    )
    parser.add_argument(
        "--timezone",
        default="",
        help="Display timezone (default: local system timezone; e.g. 'UTC', 'America/New_York')",
    )
    parser.add_argument(
        "--no-thumbnails",
        action="store_true",
        help="Disable dual-team matchup thumbnail generation",
    )
    parser.add_argument(
        "--no-health-check",
        action="store_true",
        help="Disable IPTV stream health probing",
    )
    parser.add_argument(
        "--health-timeout",
        type=int,
        default=5,
        help="Health check timeout in seconds (default: 5)",
    )
    parser.add_argument(
        "--health-max-candidates",
        type=int,
        default=5,
        help="Max candidate IPTV channels to probe per event (default: 5)",
    )
    parser.add_argument(
        "--skip-unhealthy",
        action="store_true",
        help="Exclude events when all candidate streams fail health checks",
    )
    args = parser.parse_args()

    if not (args.api_key or "").strip():
        parser.error("A TheSportsDB v2 API key is required via --api-key or SPORTSDB_API_KEY.")

    config = SyncConfig(
        sportsdb_api_key=args.api_key.strip(),
        m3u_source_type=1 if args.m3u_file else 0,
        m3u_url=args.m3u_url or "",
        m3u_file=args.m3u_file or "",
        enabled_leagues=[k.strip() for k in args.leagues.split(",") if k.strip()],
        preferred_regions=[r.strip() for r in args.regions.split(",") if r.strip()],
        max_feeds_per_event=args.max_feeds,
        lookahead_days=args.lookahead_days,
        channel_start_number=args.start_chno,
        channel_name_format=args.channel_name_format,
        display_timezone=args.timezone,
        generate_matchup_thumbnails=not args.no_thumbnails,
        health_check_enabled=not args.no_health_check,
        health_check_timeout=args.health_timeout,
        health_check_max_candidates=args.health_max_candidates,
        health_check_skip_unhealthy=args.skip_unhealthy,
        output_dir=args.output_dir,
        addon_data_dir=args.output_dir,
    )

    result = run_sync(config)
    print(f"Synced {len(result.matched_channels)} channels from {result.total_events} events.")
    if result.health_checked_count > 0:
        print(
            f"Health: {result.health_healthy_count}/{result.health_checked_count} unique streams healthy "
            f"({result.health_promoted_count} upgraded)"
        )
    if result.thumbnails_generated_count > 0:
        print(f"Thumbs: {result.thumbnails_generated_count} dual-team matchup thumbnails generated")
    print(f"M3U8:   {result.m3u_output_path}")
    print(f"XMLTV:  {result.epg_output_path}")
    print(f"Report: {result.report_path}")
    if result.league_errors:
        print("League errors:", result.league_errors)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
